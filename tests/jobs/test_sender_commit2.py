"""B65 (PRD API §23.3 steps 1b, 4, 4g): commit 2 locks only the email row; for ``sent`` the mailing's ``last_sent_at``
and the airport's recalculation follow in their own transaction, whose failure is logged and redone by step 1b of the
next run; a lock wait timeout or deadlock on one email is counted ``lockFailed`` and the run goes on."""

import logging
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import pymysql
import pytest
from api.factory import Data
from fakes import FakeMailer
from sqlalchemy import event, select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pyservices.core.http import MYSQL_DEADLOCK, MYSQL_LOCK_WAIT_TIMEOUT
from pyservices.modules.onboarding.jobs import scheduler, sender
from pyservices.modules.onboarding.models import OnboardingAirportMailing, OnboardingEmail
from pyservices.modules.onboarding.services import mailing as mailing_service

from .conftest import NOW, Clock
from .test_sender import _mailing_on, queued, reload, summary  # noqa: F401 (the autouse fixture)


def mailing_of(db_session: Session, email: OnboardingEmail) -> OnboardingAirportMailing:
    db_session.expire_all()
    return db_session.scalars(
        select(OnboardingAirportMailing).where(OnboardingAirportMailing.airport_id == email.airport_id)
    ).one()


def lock_error(code: int) -> OperationalError:
    return OperationalError("SELECT …", {}, pymysql.err.OperationalError(code, "simulated"))


@pytest.fixture
def failing_follow_up(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """``recalculate_airport`` raises during the next follow-up only; returns the airport ids it was called with."""
    real = scheduler.recalculate_airport
    calls: list[str] = []

    def once(session: Session, airport_id: str, **kwargs: Any) -> None:
        calls.append(airport_id)
        if len(calls) == 1:
            raise RuntimeError("simulated")
        real(session, airport_id, **kwargs)

    monkeypatch.setattr(scheduler, "recalculate_airport", once)
    return calls


def test_commit_2_takes_no_airport_lock(
    run_sender: Callable, data: Data, db_session: Session, test_engine: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The statements of ``_finish`` (commit 2): one ``FOR UPDATE``, on ``onboarding_emails``; no lock helper."""
    queued(data, db_session)
    helpers: list[str] = []
    real_lock, real_mailing = sender._lock, mailing_service.lock_mailing
    statements: list[str] = []
    in_finish = [False]

    def spy_lock(*args: Any) -> Any:
        if in_finish[0]:
            helpers.append("_lock")
        return real_lock(*args)

    def spy_mailing(*args: Any) -> Any:
        if in_finish[0]:
            helpers.append("lock_mailing")
        return real_mailing(*args)

    real_finish = sender.Sender._finish

    def finish(self: sender.Sender, email_id: str, change: Any) -> None:
        in_finish[0] = True
        try:
            real_finish(self, email_id, change)
        finally:
            in_finish[0] = False

    def statement(conn: Any, cursor: Any, sql: str, *args: Any) -> None:
        if in_finish[0] and "FOR UPDATE" in sql:
            statements.append(sql.split("FROM", 1)[1].split()[0].strip("`"))

    monkeypatch.setattr(sender, "_lock", spy_lock)
    monkeypatch.setattr(mailing_service, "lock_mailing", spy_mailing)
    monkeypatch.setattr(sender.Sender, "_finish", finish)
    event.listen(test_engine, "before_cursor_execute", statement)
    try:
        summary(run_sender(), sent=1)
    finally:
        event.remove(test_engine, "before_cursor_execute", statement)
    assert (helpers, statements) == ([], ["onboarding_emails"])


def test_a_failing_follow_up_leaves_the_email_sent(
    run_sender: Callable, data: Data, db_session: Session, failing_follow_up: list[str]
) -> None:
    email = queued(data, db_session)
    summary(run_sender(), sent=1)
    email = reload(db_session, email)
    assert (email.status, email.sent_at, mailing_of(db_session, email).last_sent_at) == ("sent", NOW, None)


def test_a_failing_follow_up_is_logged(
    run_sender: Callable,
    data: Data,
    db_session: Session,
    failing_follow_up: list[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    email = queued(data, db_session)
    run_sender()
    [record] = [r for r in caplog.records if r.getMessage() == "sender_after_send_failed"]
    assert (record.email_id, record.error) == (email.id, "RuntimeError")


def test_step_1b_of_the_next_run_redoes_it(
    run_sender: Callable, frozen: Clock, data: Data, db_session: Session, failing_follow_up: list[str]
) -> None:
    email = queued(data, db_session)
    run_sender()
    frozen.now = NOW + timedelta(minutes=5)
    summary(run_sender())
    mailing = mailing_of(db_session, email)
    assert (mailing.last_sent_at, mailing.next_send_due_at, mailing.next_send_kind) == (
        NOW,
        NOW + timedelta(days=7),
        "reminder",
    )


def test_step_1b_leaves_a_follow_up_done_alone(
    run_sender: Callable, frozen: Clock, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued(data, db_session)
    run_sender()
    calls: list[str] = []
    monkeypatch.setattr(scheduler, "recalculate_airport", lambda session, airport_id, **kw: calls.append(airport_id))
    frozen.now = NOW + timedelta(minutes=5)
    run_sender()
    assert calls == []


def test_step_1b_looks_back_24_hours_only(
    run_sender: Callable, frozen: Clock, data: Data, db_session: Session, failing_follow_up: list[str]
) -> None:
    email = queued(data, db_session)
    run_sender()
    frozen.now = NOW + timedelta(hours=24, minutes=1)
    run_sender()
    assert (len(failing_follow_up), mailing_of(db_session, email).last_sent_at) == (1, None)


@pytest.mark.parametrize("code", [MYSQL_LOCK_WAIT_TIMEOUT, MYSQL_DEADLOCK])
def test_a_lock_failure_on_one_email_goes_on_with_the_next(
    run_sender: Callable,
    mailer: FakeMailer,
    data: Data,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    code: int,
) -> None:
    blocked = queued(data, db_session, queued_at=NOW - timedelta(minutes=2))
    other = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    real_lock = sender._lock

    def lock(session: Session, email_id: str) -> Any:
        if email_id == blocked.id:
            raise lock_error(code)
        return real_lock(session, email_id)

    monkeypatch.setattr(sender, "_lock", lock)
    summary(run_sender(), sent=1, lockFailed=1)
    assert (reload(db_session, blocked).status, reload(db_session, other).status) == ("queued", "sent")


def test_a_lock_failure_is_logged(
    run_sender: Callable,
    data: Data,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.WARNING)
    email = queued(data, db_session)

    def lock(session: Session, email_id: str) -> Any:
        raise lock_error(MYSQL_LOCK_WAIT_TIMEOUT)

    monkeypatch.setattr(sender, "_lock", lock)
    run_sender()
    [record] = [r for r in caplog.records if r.getMessage() == "sender_email_lock_failed"]
    assert (record.levelno, record.email_id, record.error) == (logging.WARNING, email.id, "OperationalError")


def test_another_operational_error_still_fails_the_run(
    run_sender: Callable, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    queued(data, db_session)

    def lock(session: Session, email_id: str) -> Any:
        raise lock_error(2013)  # lost connection: not a lock conflict

    monkeypatch.setattr(sender, "_lock", lock)
    assert run_sender().status == "failed"
