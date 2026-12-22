"""B57 (PRD API §23.2 step 2): "reminder limit reached" counts from the time the cycle's newest request / reminder
ended (``sent_at`` / ``failed_at`` / ``sending_started_at`` by status); step 2a still runs first."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from api.factory import Data
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle

from .conftest import NOW
from .test_scheduler import ready, sent_request, summary

LIMIT = 3  # at least the entries of reminders.schedule_days (default [2, 1]); FINAL_WAIT_DAYS is 7


def last_reminder(data: Data, airport: OnboardingAirport, cycle: OnboardingCycle, status: str, days_ago: float) -> None:
    """The cycle's newest email: a reminder that ended ``days_ago`` in ``status`` (``failed`` or ``unknown``)."""
    ended = NOW - timedelta(days=days_ago)
    values = {"failed_at": ended} if status == "failed" else {"sending_started_at": ended}
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status=status, **values)


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_limit_reached_after_the_interval_closes_as_no_response(
    run_scheduler: Callable, data: Data, db_session: Session, status: str
) -> None:
    airport = ready(data)
    cycle = sent_request(data, airport, 21, reminders_sent=LIMIT)
    last_reminder(data, airport, cycle, status, 7)
    summary(run_scheduler(), airportsChecked=1, noResponse=1)
    assert db_session.get(OnboardingCycle, cycle.id).status == "no_response"


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_not_before_the_interval(run_scheduler: Callable, data: Data, db_session: Session, status: str) -> None:
    airport = ready(data)
    cycle = sent_request(data, airport, 21, reminders_sent=LIMIT)
    last_reminder(data, airport, cycle, status, 6.9)
    summary(run_scheduler(), airportsChecked=1)
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"


def test_every_email_failed_still_takes_step_2a(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    airport = ready(data)
    cycle = data.cycle(airport, started_at=NOW - timedelta(days=21), reminders_sent=LIMIT)
    data.email(airport, cycle, status="failed", failed_at=NOW - timedelta(days=14))
    last_reminder(data, airport, cycle, "failed", 7)
    summary(run_scheduler(), airportsChecked=1, notDelivered=1)
    cycle = db_session.get(OnboardingCycle, cycle.id)
    assert (cycle.status, cycle.cancel_reason) == ("cancelled", "request not delivered")
