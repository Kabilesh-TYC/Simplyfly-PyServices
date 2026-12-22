"""The mail check job (PRD mail settings §8, §13.2, B111): each requested account is tested once, its result kept,
nothing sent, and only fixed texts stored."""

import smtplib
from collections.abc import Callable
from functools import partial

import httpx
import pytest
from cryptography.fernet import Fernet
from fakes import FakeGraph, FakeImap, add_mail_account, mail_account
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.jobs import run_job
from pyservices.core.models.core import CoreChangeSet, CoreJobRun, CoreMailAccount
from pyservices.modules.onboarding.jobs import mail_check
from pyservices.modules.onboarding.jobs.mail_check import CheckFailed, check_gmail, check_microsoft

from .conftest import NOW

MICROSOFT = {"address": "avex@simplyfly.test", "tenant_id": "t", "client_id": "c", "secret": "graph-secret-value"}


def requested(session: Session, cipher: Crypto, provider: str = "gmail", **values) -> CoreMailAccount:
    row = add_mail_account(session, cipher, provider, active=False, **values)
    row.check_requested_at, row.check_requested_by = NOW, "boss"
    session.flush()
    return row


def run(session: Session, app_settings: Settings, checkers: dict) -> CoreJobRun:
    session.flush()
    fn = partial(mail_check.run, settings=app_settings, checkers=checkers)
    result = run_job("onboarding", "mail_check", fn, trigger="schedule", connection=session.connection())
    session.expire_all()
    return result


def test_has_work_only_while_a_check_waits(db_session: Session, crypto: Crypto) -> None:
    add_mail_account(db_session, crypto)
    assert mail_check.has_work(db_session) is False
    requested(db_session, crypto, "microsoft", **MICROSOFT)
    assert mail_check.has_work(db_session) is True


def test_each_requested_account_is_checked_once(db_session: Session, crypto: Crypto, app_settings: Settings) -> None:
    gmail = requested(db_session, crypto)
    microsoft = requested(db_session, crypto, "microsoft", **MICROSOFT)
    seen: list[tuple[str, str]] = []

    def ok(account) -> None:
        seen.append((account.provider, account.secret.get_secret_value()))

    def refused(account) -> None:
        raise CheckFailed("sign-in refused")

    changes = db_session.scalar(select(func.count()).select_from(CoreChangeSet))
    result = run(db_session, app_settings, {"gmail": ok, "microsoft": refused})
    assert result.status == "succeeded" and result.summary == {"checked": 2, "ok": 1, "failed": 1}
    assert seen == [("gmail", "abcdabcdabcdabcd")]
    gmail, microsoft = db_session.get(CoreMailAccount, gmail.id), db_session.get(CoreMailAccount, microsoft.id)
    assert (gmail.last_check_at, gmail.last_check_ok, gmail.last_check_error) == (NOW, True, None)
    assert (microsoft.last_check_ok, microsoft.last_check_error) == (False, "sign-in refused")
    assert gmail.check_requested_at is None and microsoft.check_requested_by is None
    assert (gmail.lock_version, microsoft.lock_version) == (1, 1)  # the check changes no business data
    assert db_session.scalar(select(func.count()).select_from(CoreChangeSet)) == changes
    assert mail_check.has_work(db_session) is False


def test_an_unreadable_secret_is_reported_without_a_check(db_session: Session, app_settings: Settings) -> None:
    row = requested(db_session, Crypto([("x1", Fernet.generate_key())]))

    def never(account) -> None:
        raise AssertionError("not called")

    run(db_session, app_settings, {"gmail": never})
    assert db_session.get(CoreMailAccount, row.id).last_check_error == "secret unreadable"


# --- Microsoft 365 -------------------------------------------------------------------------------------------------


def microsoft_check(fake: FakeGraph) -> None:
    account = mail_account("microsoft", address="avex@simplyfly.test", tenant_id="t", client_id="c")
    check_microsoft(account, auth=fake.auth(), transport=fake.transport)


def test_microsoft_check_opens_each_folder_and_sends_nothing() -> None:
    fake = FakeGraph(httpx.Response(200, json={"id": "i"}), httpx.Response(200, json={"id": "j"}))
    microsoft_check(fake)
    assert [(r.method, r.url.path, r.url.params.get("$select")) for r in fake.requests] == [
        ("GET", "/v1.0/users/avex@simplyfly.test/mailFolders/inbox", "id"),
        ("GET", "/v1.0/users/avex@simplyfly.test/mailFolders/junkemail", "id"),
    ]


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "server text avex@simplyfly.test"}})


@pytest.mark.parametrize(
    ("answers", "token", "expected"),
    [
        ((_error(403, "ErrorAccessDenied"),), None, "no access to mailbox"),
        ((_error(404, "ErrorInvalidUser"),), None, "mailbox not found"),
        ((httpx.Response(200, json={}), _error(404, "ErrorItemNotFound")), None, "folder not found: junkemail"),
        ((_error(503, "ServiceUnavailable"),), None, "graph unavailable"),
        ((), lambda r: httpx.Response(401, json={"error": "invalid_client"}), "sign-in refused"),
    ],
    ids=["403", "no-mailbox", "no-folder", "503", "sign-in"],
)
def test_microsoft_check_failures(answers: tuple, token: Callable | None, expected: str) -> None:
    fake = FakeGraph(*answers, **({"token": token} if token else {}))
    with pytest.raises(CheckFailed) as info:
        microsoft_check(fake)
    assert str(info.value) == expected and info.value.__context__ is None


# --- Gmail ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def gmail_imap(monkeypatch: pytest.MonkeyPatch) -> FakeImap:
    import imaplib

    fake = FakeImap()
    fake.folder("[Gmail]/All Mail")
    fake.folder("[Gmail]/Spam")
    monkeypatch.setattr(imaplib, "IMAP4_SSL", lambda host, port, timeout=None: fake)
    return fake


def test_gmail_check_signs_in_twice_and_sends_nothing(fake_smtp, gmail_imap: FakeImap) -> None:
    check_gmail(mail_account(address="desk@gmail.test", secret="abcdabcdabcdabcd"))
    [smtp] = fake_smtp.instances
    assert smtp.login_args == ("desk@gmail.test", "abcdabcdabcdabcd") and smtp.sent == []
    assert gmail_imap.commands == ["LOGIN", "EXAMINE [Gmail]/All Mail", "EXAMINE [Gmail]/Spam", "LOGOUT"]


def test_gmail_check_failures(fake_smtp, gmail_imap: FakeImap) -> None:
    account = mail_account(address="desk@gmail.test")
    fake_smtp.login_error = smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")
    with pytest.raises(CheckFailed, match="^smtp login$"):
        check_gmail(account)
    fake_smtp.login_error = None
    with pytest.raises(CheckFailed, match="^folder not found: Junk$"):
        check_gmail(mail_account(address="desk@gmail.test", folders=("[Gmail]/All Mail", "Junk")))
    assert gmail_imap.commands[-1] == "LOGOUT"
