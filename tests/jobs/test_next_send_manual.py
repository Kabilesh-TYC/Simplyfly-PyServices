"""The scheduler sends on a day picked by a person (PRD next email date, B114)."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from api.factory import Data
from sqlalchemy.orm import Session

from .conftest import NOW, Clock
from .test_scheduler import emails_of, ready, sent_request, summary

DAY = timedelta(days=1)


@pytest.mark.parametrize("kind", ["reminder", "request"])
def test_sent_on_the_picked_day_then_automatic_again(
    run_scheduler: Callable, frozen: Clock, data: Data, db_session: Session, kind: str
) -> None:
    """Due by the rules already, but picked for two days from now: not before, then on that day."""
    if kind == "reminder":
        airport = ready(data)
        sent_request(data, airport, 2)
    else:
        airport = ready(data, last_confirmed_at=NOW - 180 * DAY)
    mailing = data.mailing(airport)
    mailing.next_send_due_at, mailing.next_send_kind, mailing.next_send_manual = NOW + 2 * DAY, kind, True
    data.commit()
    before = len(emails_of(db_session, airport))

    summary(run_scheduler(), airportsChecked=1)
    frozen.now = NOW + 2 * DAY - timedelta(minutes=1)
    summary(run_scheduler(), airportsChecked=1)
    assert data.mailing(airport).next_send_due_at == NOW + 2 * DAY

    frozen.now = NOW + 2 * DAY
    summary(run_scheduler(), airportsChecked=1, **{"remindersQueued" if kind == "reminder" else "cyclesStarted": 1})
    emails = emails_of(db_session, airport)
    assert len(emails) == before + 1 and emails[-1].kind == kind
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_kind, mailing.next_send_manual) == (None, None, False)

    emails[-1].status, emails[-1].sent_at = "sent", frozen.now
    data.commit()
    summary(run_scheduler(), airportsChecked=1)
    wait = 1 if kind == "reminder" else 2  # reminder 2, or reminder 1 of the new request
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_manual) == (frozen.now + wait * DAY, False)
