"""B64 (PRD API §23.3 step 3): the sender takes candidates in pages of 200 in ``mailing.send_order``, each page leaving
out the emails already handled in the run, until a page is empty; at most 2000 per run. Emails left ``queued`` (here:
of paused airports) no longer keep a later email from being sent."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from api.factory import Data
from fakes import FakeMailer
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.jobs import sender

from .conftest import NOW
from .test_sender import _mailing_on, airport_with, queued, reload, summary  # noqa: F401 (the autouse fixture)

PAUSED = {"pause_code": "admin", "pause_source": "admin"}


def paused_emails(data: Data, count: int) -> None:
    """``count`` queued reminders of one paused airport, all queued before the sendable email."""
    airport = airport_with(data, mailing=PAUSED)
    cycle = data.cycle(airport)
    for minute in range(count):
        data.email(airport, cycle, kind="reminder", queued_at=NOW - timedelta(hours=1, minutes=minute))


def test_the_limits() -> None:
    assert (sender.BATCH, sender.MAX_PER_RUN) == (200, 2000)


def test_a_sendable_email_after_more_than_a_page_of_skipped_ones_is_sent(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    paused_emails(data, sender.BATCH + 1)
    email = queued(data, db_session)  # queued at NOW: after every paused one
    summary(run_sender(), sent=1, skippedPaused=sender.BATCH + 1)
    assert reload(db_session, email).status == "sent"


def test_the_order_is_kept_across_pages(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sender, "BATCH", 2)
    first = queued(data, db_session, queued_at=NOW - timedelta(minutes=3))
    paused_emails(data, 3)  # one hour old: before both
    second = queued(data, db_session, queued_at=NOW - timedelta(minutes=1))
    run_sender()
    assert [outgoing.message_id for outgoing in mailer.sent] == [first.message_id, second.message_id]


def test_at_most_max_per_run_emails(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sender, "BATCH", 2)
    monkeypatch.setattr(sender, "MAX_PER_RUN", 5)
    paused_emails(data, 5)
    email = queued(data, db_session)
    summary(run_sender(), skippedPaused=5)
    assert (reload(db_session, email).status, mailer.attempts) == ("queued", [])
