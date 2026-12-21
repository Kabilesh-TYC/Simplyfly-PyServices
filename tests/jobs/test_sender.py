"""Sender job (PRD API §23.3, §24.3, §25; B9 outcome table, B17 use_cc): checks, both commits, limits, the window,
address resolution, tokens re-derived from the email id, and render failures."""

import logging
import secrets
from collections.abc import Callable
from datetime import timedelta
from functools import partial

import pytest
from api.conftest import COMPANY
from api.factory import Data
from fakes import FakeMailer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import crypto as crypto_module
from pyservices.core.config import Settings
from pyservices.core.crypto import Hmac, token_hash
from pyservices.core.jobs import run_job
from pyservices.core.mailer import MailerNotConfiguredError, MailSendError
from pyservices.core.models.core import CoreChangeSet, CoreJobRun
from pyservices.core.templates import html_to_text
from pyservices.modules.onboarding.emails import SUBJECT
from pyservices.modules.onboarding.jobs import sender
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingEmailRecipient,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services.emails import queue_email
from pyservices.modules.onboarding.services.mailing import load_settings

from .conftest import NOW, SENDER_ADDRESS, Clock

ALL_ZERO = dict.fromkeys(sender.SUMMARY_KEYS, 0)


def summary(run: CoreJobRun, **counts: int) -> None:
    assert run.status == "succeeded", run.error
    assert run.summary == ALL_ZERO | counts


def airport_with(data: Data, *, to: int = 1, cc: int = 0, **values) -> OnboardingAirport:
    airport = data.airport(**values)
    for _ in range(to):
        data.recipient(airport)
    for _ in range(cc):
        data.recipient(airport, designation="terminal_manager")
    return airport


def queued(
    data: Data,
    db_session: Session,
    airport: OnboardingAirport | None = None,
    *,
    kind: str = "request",
    ignore_window: bool = False,
    **values,
) -> OnboardingEmail:
    """An email queued with ``queue_email`` (real tokens and render_context); ``values`` are set on it afterwards."""
    airport = airport or airport_with(data)
    cycle = data.cycle(airport)
    email = queue_email(
        db_session,
        kind=kind,
        airport=airport,
        cycle=cycle,
        triggered_by="system",
        user_id=None,
        ignore_window=ignore_window,
        settings=load_settings(db_session),
        company=COMPANY,
        now=NOW,
    )
    for field, value in values.items():
        setattr(email, field, value)
    db_session.commit()
    return email


@pytest.fixture(autouse=True)
def _mailing_on(data: Data) -> None:
    data.setting("mailing.enabled", True)


def reload(db_session: Session, email: OnboardingEmail) -> OnboardingEmail:
    return db_session.get(OnboardingEmail, email.id, populate_existing=True)


def written(db_session: Session, email: OnboardingEmail) -> list[tuple[str, str, str | None]]:
    rows = db_session.scalars(
        select(OnboardingEmailRecipient)
        .where(OnboardingEmailRecipient.email_id == email.id)
        .order_by(OnboardingEmailRecipient.role.desc(), OnboardingEmailRecipient.email_address)
    )
    return [(row.role, row.email_address, row.recipient_id) for row in rows]


# --- Accepted ---------------------------------------------------------------------------------------------------------


def test_sends_a_queued_email(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, test_hmac: Hmac
) -> None:
    airport = airport_with(data, cc=1)
    email = queued(data, db_session, airport)
    summary(run_sender(), sent=1)
    [outgoing] = mailer.sent
    to, cc = db_session.scalars(
        select(OnboardingRecipient)
        .where(OnboardingRecipient.airport_id == airport.id)
        .order_by(OnboardingRecipient.designation)
    ).all()
    assert (outgoing.to, outgoing.cc) == ([to.email], [cc.email])
    assert (outgoing.subject, outgoing.message_id) == (SUBJECT, email.message_id)  # the stored Message-ID (B9)
    reply_token = test_hmac.email_token(email.id, "reply")
    local, domain = SENDER_ADDRESS.split("@")
    assert outgoing.reply_to == f"{local}+onb-{reply_token}@{domain}"
    # B103: the newest template's text part is laid out for reading, with the answer block of the reply email
    assert outgoing.text.startswith("Simplyfly – Global Business Aviation Portal\n") and airport.name in outgoing.text
    assert "YOUR ANSWERS" in outgoing.text and outgoing.text != html_to_text(outgoing.html)
    email = reload(db_session, email)
    assert (email.status, email.sent_at, email.sending_started_at, email.attempt_count) == ("sent", NOW, NOW, 1)
    assert email.html_size_bytes == len(outgoing.html.encode()) and email.last_error is None
    assert email.link_expires_at == NOW + timedelta(days=30)
    assert written(db_session, email) == [("to", to.email, to.id), ("cc", cc.email, cc.id)]  # at send time
    mailing = data.mailing(airport)
    assert mailing.last_sent_at == NOW
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=7), "reminder")  # recalculated
    assert db_session.scalar(select(func.count()).select_from(CoreChangeSet)) == 0  # sending writes no history


def test_link_template_form_url(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, test_hmac: Hmac
) -> None:
    data.setting("template.active", "link")
    email = queued(data, db_session)
    run_sender()
    form_token = test_hmac.email_token(email.id, "form")
    assert f"https://pyservices.example.com/api/v1/onboarding/public/forms/{form_token}" in mailer.sent[0].html


def test_mailing_disabled_sends_nothing_but_marks_stuck(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    data.setting("mailing.enabled", False)
    waiting = queued(data, db_session)
    stuck = queued(data, db_session, status="sending", sending_started_at=NOW - timedelta(minutes=11))
    summary(run_sender(), stuckToUnknown=1)
    assert mailer.attempts == []
    assert (reload(db_session, waiting).status, reload(db_session, stuck).status) == ("queued", "unknown")


# --- Step 1: stuck → unknown -----------------------------------------------------------------------------------------


def test_stuck_sending_becomes_unknown_and_is_never_resent(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, frozen: Clock
) -> None:
    stuck = queued(data, db_session, status="sending", sending_started_at=NOW - timedelta(minutes=10, seconds=1))
    recent = queued(data, db_session, status="sending", sending_started_at=NOW - timedelta(minutes=9))
    summary(run_sender(), stuckToUnknown=1)
    assert (reload(db_session, stuck).status, reload(db_session, recent).status) == ("unknown", "sending")
    frozen.now = NOW + timedelta(hours=1)
    summary(run_sender(), stuckToUnknown=1)  # the other one now
    run_sender()
    assert mailer.attempts == []  # unknown is never resent automatically
    assert db_session.scalar(select(func.count()).select_from(CoreChangeSet)) == 0


# --- The B9 outcome table --------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "status", "last_error", "count"),
    [
        (MailSendError("rcpt", 450, True, "SMTPRecipientsRefused"), "queued", "send temporary: 450", "requeued"),
        (MailSendError("rcpt", 550, False, "SMTPRecipientsRefused"), "failed", "send 550", "failed"),
        (MailSendError("data", 451, True, "SMTPDataError"), "queued", "send temporary: 451", "requeued"),
        (MailSendError("data", 554, False, "SMTPDataError"), "failed", "send 554", "failed"),
    ],
)
def test_outcome_before_or_refused_data_continues_the_run(
    run_sender: Callable,
    mailer: FakeMailer,
    data: Data,
    db_session: Session,
    error: MailSendError,
    status: str,
    last_error: str,
    count: str,
) -> None:
    first = queued(data, db_session, queued_at=NOW - timedelta(minutes=2))
    second = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    mailer.fail_next(error)
    summary(run_sender(), **{count: 1, "sent": 1})
    first = reload(db_session, first)
    assert (first.status, first.last_error, first.attempt_count) == (status, last_error, 1)
    assert (first.failed_at is not None) == (status == "failed")
    assert reload(db_session, second).status == "sent"


# --- B31: not the email's fault -----------------------------------------------------------------------------------


class AlwaysFailing:
    """A mailer that raises the same exception on every send."""

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.attempts = 0

    def send(self, email) -> str:
        self.attempts += 1
        raise self.error


@pytest.mark.parametrize(
    ("error", "last_error"),
    [
        (MailSendError("connect", None, True, "ConnectionRefusedError"), "send connect: ConnectionRefusedError"),
        (MailSendError("tls", None, False, "SMTPNotSupportedError"), "send tls: SMTPNotSupportedError"),
        (MailSendError("login", 535, False, "SMTPAuthenticationError"), "send login: 535"),
        (MailSendError("login", 454, True, "SMTPAuthenticationError"), "send login: 454"),
        (MailSendError("mail_from", 550, False, "SMTPSenderRefused"), "send mail_from: 550"),
        (MailSendError("mail_from", None, True, "SMTPServerDisconnected"), "send mail_from: SMTPServerDisconnected"),
    ],
)
def test_not_the_emails_fault_requeues_without_an_attempt_and_stops(
    run_sender: Callable, data: Data, db_session: Session, error: MailSendError, last_error: str
) -> None:
    earlier = NOW - timedelta(hours=3)
    first = queued(data, db_session, queued_at=NOW - timedelta(minutes=2), attempt_count=1, sending_started_at=earlier)
    second = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    mailer = AlwaysFailing(error)
    summary(run_sender(mailer), requeued=1)
    assert mailer.attempts == 1  # the run stopped after the first email
    first = reload(db_session, first)
    assert (first.status, first.attempt_count, first.sending_started_at) == ("queued", 1, earlier)  # as before commit 1
    assert (first.last_error, first.failed_at) == (last_error, None)
    assert len(written(db_session, first)) == 1  # the recipient rows stay
    assert reload(db_session, second).status == "queued"


@pytest.mark.parametrize(
    "error",
    [
        MailSendError("login", 535, False, "SMTPAuthenticationError"),  # a wrong password
        MailSendError("connect", None, True, "ConnectionRefusedError"),  # an outage
    ],
    ids=["login-535", "connect-refused"],
)
def test_probe_three_runs_never_fail_an_email(
    run_sender: Callable, data: Data, db_session: Session, error: MailSendError
) -> None:
    """B31 probe: three queued emails, a mailer that always raises, three runs → all three still queued, no attempt."""
    emails = [queued(data, db_session, queued_at=NOW - timedelta(minutes=minutes)) for minutes in (3, 2, 1)]
    mailer = AlwaysFailing(error)
    for _ in range(3):
        summary(run_sender(mailer), requeued=1)
    for email in emails:
        email = reload(db_session, email)
        assert (email.status, email.attempt_count, email.failed_at) == ("queued", 0, None)


def test_probe_mailer_not_configured(run_sender: Callable, data: Data, db_session: Session) -> None:
    """B31 probe: the email is queued again (not left sending) and the run succeeds."""
    emails = [queued(data, db_session, queued_at=NOW - timedelta(minutes=minutes)) for minutes in (3, 2, 1)]
    mailer = AlwaysFailing(MailerNotConfiguredError("MAIL_BACKEND=smtp needs SMTP_USERNAME and SMTP_PASSWORD."))
    for _ in range(3):
        summary(run_sender(mailer), requeued=1)
    for email in emails:
        email = reload(db_session, email)
        assert (email.status, email.attempt_count, email.sending_started_at) == ("queued", 0, None)
        assert email.last_error in (None, "mailer not configured")
    assert reload(db_session, emails[0]).last_error == "mailer not configured"


def test_reply_address_not_configured_is_not_a_render_failure(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, app_settings: Settings
) -> None:
    smtp_settings = app_settings.model_copy(update={"mail_backend": "smtp", "mail_from_address": None})
    email = queued(data, db_session)
    fn = partial(sender.run, mailer=mailer, settings=smtp_settings)
    run = run_job("onboarding", "sender", fn, trigger="schedule", connection=db_session.connection())
    summary(run, requeued=1)
    email = reload(db_session, email)
    assert (email.status, email.attempt_count, email.last_error) == ("queued", 0, "mailer not configured")
    assert mailer.attempts == []


def test_any_other_mailer_exception_is_unknown(run_sender: Callable, data: Data, db_session: Session) -> None:
    first = queued(data, db_session, queued_at=NOW - timedelta(minutes=2))
    second = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    mailer = AlwaysFailing(RuntimeError("server text with an address@example.com"))
    summary(run_sender(mailer), unknown=1)  # the run itself does not fail
    first = reload(db_session, first)
    assert (first.status, first.last_error, first.attempt_count) == ("unknown", "send outcome unknown: RuntimeError", 1)
    assert reload(db_session, second).status == "queued" and mailer.attempts == 1


def test_data_without_reply_is_unknown_and_stops_the_run(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    first = queued(data, db_session, queued_at=NOW - timedelta(minutes=2))
    second = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    mailer.fail_next(MailSendError("data", None, True, "TimeoutError"))
    summary(run_sender(), unknown=1)
    first = reload(db_session, first)
    assert (first.status, first.last_error, first.sending_started_at) == (
        "unknown",
        "send outcome unknown: TimeoutError",
        NOW,
    )
    assert reload(db_session, second).status == "queued"
    summary(run_sender(), sent=1)  # the next run sends the other one and never retries the unknown one
    assert [email.message_id for email in mailer.sent] == [second.message_id]


def test_temporary_errors_fail_after_the_third_attempt(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    email = queued(data, db_session)
    for attempt in (1, 2, 3):
        mailer.fail_next(MailSendError("rcpt", 421, True, "SMTPRecipientsRefused"))
        run = run_sender()
        current = reload(db_session, email)
        assert current.attempt_count == attempt
        if attempt < 3:
            summary(run, requeued=1)
            assert current.status == "queued"
        else:
            summary(run, failed=1)
            assert (current.status, current.last_error, current.failed_at) == ("failed", "send temporary: 421", NOW)


def test_b9_the_same_tokens_and_message_id_on_every_attempt(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    data.setting("template.active", "link")  # the form link is in the HTML
    email = queued(data, db_session, airport_with(data, cc=1))
    hashes = (email.form_token_hash, email.reply_token_hash)
    mailer.fail_next(MailSendError("rcpt", 450, True, "SMTPRecipientsRefused"))
    run_sender()
    run_sender()
    first, second = mailer.attempts
    assert first.message_id == second.message_id == email.message_id
    assert first.reply_to == second.reply_to
    assert first.html == second.html  # the same form link and reply address
    email = reload(db_session, email)
    assert (email.form_token_hash, email.reply_token_hash) == hashes
    assert email.attempt_count == 2 and len(written(db_session, email)) == 2  # recipients not written twice


def test_tokens_survive_a_key_rotation_and_are_renewed_when_the_key_is_gone(
    run_sender: Callable,
    mailer: FakeMailer,
    data: Data,
    db_session: Session,
    test_hmac: Hmac,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kept = queued(data, db_session)
    renewed = queued(data, db_session, status="failed")  # waits while the first run sends the other one
    old_reply = test_hmac.email_token(kept.id, "reply")
    rotated = Hmac([("t2", secrets.token_bytes(32)), *[(key, test_hmac._keys[key]) for key in test_hmac.key_ids]])
    monkeypatch.setattr(crypto_module, "get_hmac", lambda: rotated)
    run_sender()
    assert f"+onb-{old_reply}@" in mailer.sent[0].reply_to  # the old key still reproduces the stored hash
    assert reload(db_session, kept).reply_token_hash == token_hash(old_reply)
    renewed.status = "queued"
    data.commit()
    only_new = Hmac([("t3", secrets.token_bytes(32))])
    monkeypatch.setattr(crypto_module, "get_hmac", lambda: only_new)
    run_sender()
    renewed = reload(db_session, renewed)
    assert renewed.reply_token_hash == token_hash(only_new.email_token(renewed.id, "reply"))
    assert renewed.form_token_hash == token_hash(only_new.email_token(renewed.id, "form"))


# --- Step 4a: withdrawn and paused -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        {"is_active": False},
        {"email_contactable": False, "not_contactable_reason": "Military base"},
        {"deleted_at": NOW, "deleted_by": "x"},
    ],
)
def test_withdrawn_airport_not_mailable(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, values: dict
) -> None:
    email = queued(data, db_session, airport_with(data, **values))
    summary(run_sender(), failed=1)
    email = reload(db_session, email)
    assert (email.status, email.last_error, email.failed_at) == ("failed", "withdrawn: airport not mailable", NOW)
    assert mailer.attempts == []


def test_withdrawn_cycle_closed(run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session) -> None:
    email = queued(data, db_session)
    cycle = db_session.get(OnboardingCycle, email.cycle_id)
    cycle.status, cycle.closed_at = "closed", NOW
    data.commit()
    summary(run_sender(), failed=1)
    assert reload(db_session, email).last_error == "withdrawn: cycle closed"


def test_paused_airport_is_skipped(run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session) -> None:
    email = queued(data, db_session, airport_with(data, mailing={"pause_code": "admin", "pause_source": "admin"}))
    summary(run_sender(), skippedPaused=1)
    assert reload(db_session, email).status == "queued" and mailer.attempts == []


# --- Step 4b: window -------------------------------------------------------------------------------------------------


def test_window_skips_unless_ignore_window(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, frozen: Clock
) -> None:
    frozen.now = NOW + timedelta(hours=6)  # 18:00 local: after window_end
    waiting = queued(data, db_session)
    first = queued(data, db_session, ignore_window=True)
    summary(run_sender(), sent=1, skippedWindow=1)
    assert (reload(db_session, waiting).status, reload(db_session, first).status) == ("queued", "sent")


def test_blackout_date_skips(run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session) -> None:
    data.setting("mailing.blackout_dates", ["2026-10-07"])
    email = queued(data, db_session)
    summary(run_sender(), skippedWindow=1)
    assert reload(db_session, email).status == "queued"


def test_weekend_skips(run_sender: Callable, data: Data, db_session: Session, frozen: Clock) -> None:
    frozen.now = NOW + timedelta(days=3)  # Saturday
    email = queued(data, db_session)
    summary(run_sender(), skippedWindow=1)
    assert reload(db_session, email).status == "queued"


# --- Step 4c: addresses ----------------------------------------------------------------------------------------------


def test_use_cc_turns_cc_into_to(run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session) -> None:
    data.setting("bounce.no_to_action", "use_cc")
    airport = airport_with(data, to=0, cc=2)
    email = queued(data, db_session, airport)
    summary(run_sender(), sent=1)
    [outgoing] = mailer.sent
    assert len(outgoing.to) == 2 and outgoing.cc == []
    assert [role for role, _, _ in written(db_session, email)] == ["to", "to"]


def test_no_to_skips_and_pauses(run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session) -> None:
    airport = airport_with(data, to=0, cc=1)
    email = queued(data, db_session, airport)
    summary(run_sender())
    assert reload(db_session, email).status == "queued" and mailer.attempts == []
    mailing = data.mailing(airport)
    assert (mailing.pause_code, mailing.pause_source) == ("no_to_recipient", "system")  # §8.8 step 2
    [change_set] = db_session.scalars(select(CoreChangeSet)).all()
    assert (change_set.source, change_set.timeline_id) == ("system", airport.id)


def test_requeue_adds_missing_addresses_only(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    airport = airport_with(data)
    email = queued(data, db_session, airport)
    mailer.fail_next(MailSendError("rcpt", 450, True, "SMTPRecipientsRefused"))
    run_sender()
    data.recipient(airport, designation="terminal_manager")
    run_sender()
    assert [role for role, _, _ in written(db_session, email)] == ["to", "cc"]


# --- Step 4d: limits -------------------------------------------------------------------------------------------------


def test_daily_limit_stops_the_run(run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session) -> None:
    data.setting("mailing.daily_limit", 3)
    first = queued(data, db_session, airport_with(data, cc=1), queued_at=NOW - timedelta(minutes=3))
    second = queued(data, db_session, airport_with(data, cc=1), queued_at=NOW - timedelta(minutes=2))
    third = queued(data, db_session, airport_with(data), queued_at=NOW - timedelta(minutes=1))
    summary(run_sender(), sent=1, limitReached=1)  # 2 addresses sent; 2 + 2 > 3 stops before the third
    statuses = [reload(db_session, email).status for email in (first, second, third)]
    assert statuses == ["sent", "queued", "queued"]


def test_daily_limit_counts_unknown_and_sending_since_local_midnight(
    run_sender: Callable, data: Data, db_session: Session
) -> None:
    data.setting("mailing.daily_limit", 2)
    other = data.airport()
    earlier = data.email(other, data.cycle(other), status="unknown", sending_started_at=NOW - timedelta(hours=6))
    data.email_recipient(earlier)  # 06:00 local today
    yesterday = data.email(
        other, data.cycle(other, status="closed"), status="sent", sending_started_at=NOW - timedelta(hours=13)
    )
    data.email_recipient(yesterday)  # 23:00 local yesterday: not counted
    email = queued(data, db_session, airport_with(data, cc=1))
    summary(run_sender(), limitReached=1)  # 1 + 2 > 2
    assert reload(db_session, email).status == "queued"


def test_hourly_limit(run_sender: Callable, data: Data, db_session: Session) -> None:
    data.setting("mailing.hourly_limit", 2)
    other = data.airport()
    recent = data.email(other, data.cycle(other), status="sent", sending_started_at=NOW - timedelta(minutes=59))
    data.email_recipient(recent)
    email = queued(data, db_session, airport_with(data, cc=1))
    summary(run_sender(), limitReached=1)
    recent.sending_started_at = NOW - timedelta(minutes=61)
    data.commit()
    summary(run_sender(), sent=1)
    assert reload(db_session, email).status == "sent"


# --- Step 3: send order ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("send_order", "expected"),
    [
        ("oldest_due", ["reminder", "request"]),
        ("requests_first", ["request", "reminder"]),
        ("reminders_first", ["reminder", "request"]),
    ],
)
def test_send_order(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, send_order: str, expected: list[str]
) -> None:
    data.setting("mailing.send_order", send_order)
    reminder = queued(data, db_session, kind="reminder", queued_at=NOW - timedelta(minutes=5))
    request = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    run_sender()
    kinds = {reminder.message_id: "reminder", request.message_id: "request"}
    assert [kinds[email.message_id] for email in mailer.sent] == expected


# --- Step 4f: render failures ----------------------------------------------------------------------------------------


def test_render_error_fails_the_email(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    email = queued(data, db_session)
    email.render_context = {**email.render_context, "cin": None}  # company details missing at queue time
    data.commit()
    with caplog.at_level(logging.WARNING):
        summary(run_sender(), failed=1)
    email = reload(db_session, email)
    assert (email.status, email.last_error, email.failed_at, email.attempt_count) == (
        "failed",
        "render_failed: ValidationError",
        NOW,
        1,
    )
    assert mailer.attempts == []
    assert "TEST-GSTIN" not in caplog.text  # the class only, never the validation text


def test_html_over_the_budget_fails_the_email(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sender, "EMAIL_SIZE_BUDGET_BYTES", 1_000)
    email = queued(data, db_session)
    summary(run_sender(), failed=1)
    assert reload(db_session, email).last_error == "render_failed: EmailTooLarge"
    assert mailer.attempts == []


def test_unknown_questionnaire_version_fails_the_render(run_sender: Callable, data: Data, db_session: Session) -> None:
    email = queued(data, db_session)
    email.render_context = {**email.render_context, "questionnaireVersion": "v99"}
    data.commit()
    summary(run_sender(), failed=1)
    assert reload(db_session, email).last_error == "render_failed: KeyError"
