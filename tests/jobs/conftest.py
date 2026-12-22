"""Fixtures of the job tests (PRD API §25): jobs run with ``run_job(..., connection=…)`` on the rolled-back test
connection (DB §14.1, B16), mail goes to ``FakeMailer`` (or the file mailer under ``tmp_path``), the inbox is
``FakeImap`` serving ``.eml`` messages, stored files go under ``tmp_path``, keys are generated, and the clock is set by
each test."""

import imaplib
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

import pytest
from api.conftest import COMPANY
from api.factory import Data
from cryptography.fernet import Fernet
from fakes import FakeImap, FakeMailer, add_mail_account
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import crypto as crypto_module
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.jobs import queue_manual_run, run_job
from pyservices.core.models.core import CoreJobRun, CoreMailAccount
from pyservices.modules.onboarding.jobs import inbox_reader, scheduler, sender

NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata, inside the default window
SENDER_ADDRESS = "desk@example.com"
IMAP_PASSWORD = "testimappassword"  # for tests only: a Gmail app password is 16 letters
ALL_MAIL = "[Gmail]/All Mail"
SPAM = "[Gmail]/Spam"


class Clock:
    """``clock.utcnow`` for the test; move it by setting ``now``."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def frozen(monkeypatch: pytest.MonkeyPatch) -> Clock:
    current = Clock()
    monkeypatch.setattr(clock, "utcnow", current)
    return current


@pytest.fixture(autouse=True)
def crypto(monkeypatch: pytest.MonkeyPatch) -> Crypto:
    """A generated key for the history secrets (never a real key)."""
    cipher = Crypto([("t1", Fernet.generate_key())])
    monkeypatch.setattr(crypto_module, "get_crypto", lambda: cipher)
    return cipher


@pytest.fixture
def data(db_session: Session) -> Data:
    return Data(db_session)


@pytest.fixture
def app_settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        public_base_url="https://pyservices.example.com",
        mail_file_dir=tmp_path / "mail",
        mail_providers="microsoft,gmail",  # B112: the tests use both
        storage_local_dir=str(tmp_path / "storage"),
    )


@pytest.fixture
def account(db_session: Session, crypto: Crypto) -> CoreMailAccount:
    """The mail account in use (B111): Gmail ``SENDER_ADDRESS`` with ``IMAP_PASSWORD``, reading All Mail and Spam."""
    return add_mail_account(db_session, crypto, address=SENDER_ADDRESS, secret=IMAP_PASSWORD, folders=[ALL_MAIL, SPAM])


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


def _run(db_session: Session, job: str, fn: Callable[..., None]) -> CoreJobRun:
    db_session.flush()
    run = run_job("onboarding", job, fn, trigger="schedule", connection=db_session.connection())
    db_session.expire_all()
    return run


@pytest.fixture
def run_scheduler(db_session: Session) -> Callable[[], CoreJobRun]:
    return lambda: _run(db_session, "scheduler", partial(scheduler.run, company=COMPANY))


@pytest.fixture
def run_sender(
    db_session: Session, mailer: FakeMailer, app_settings: Settings, account: CoreMailAccount
) -> Callable[..., CoreJobRun]:
    def run(with_mailer: Any = None) -> CoreJobRun:
        fn = partial(sender.run, make_mailer=lambda choice, settings: with_mailer or mailer, settings=app_settings)
        return _run(db_session, "sender", fn)

    return run


@pytest.fixture
def imap() -> FakeImap:
    """The mailbox: both default folders exist (UIDVALIDITY 1), empty."""
    fake = FakeImap()
    fake.folder(ALL_MAIL)
    fake.folder(SPAM)
    return fake


@pytest.fixture
def run_inbox(
    db_session: Session,
    imap: FakeImap,
    app_settings: Settings,
    account: CoreMailAccount,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., CoreJobRun]:
    """Runs the inbox reader through the real ``open_imap``, whose ``imaplib.IMAP4_SSL`` is ``imap`` (``imap.opened``
    = the host, port and timeout used); ``manual=True`` queues and runs a manual run (always fetches)."""

    def ssl(host: str, port: int, timeout: float | None = None) -> FakeImap:
        imap.opened = (host, port, timeout)
        return imap

    monkeypatch.setattr(imaplib, "IMAP4_SSL", ssl)

    def run(*, manual: bool = False, connect: Any = None, ai: Any = None) -> CoreJobRun:
        """``ai``: the ``AiProvider`` the job gets in place of the configured adapter (``FakeAiProvider``)."""
        extra: dict[str, Any] = {"company": COMPANY, **({"connect": connect} if connect else {})}
        if ai is not None:
            extra["ai_provider"] = lambda name, settings: ai
        fn = partial(inbox_reader.run, settings=app_settings, **extra)
        if not manual:
            return _run(db_session, "inbox_reader", fn)
        queued, _ = queue_manual_run(db_session, "onboarding", "inbox_reader", "test-user")
        db_session.commit()
        connection = db_session.connection()
        result = run_job("onboarding", "inbox_reader", fn, trigger="manual", run_id=queued.id, connection=connection)
        db_session.expire_all()
        return result

    return run
