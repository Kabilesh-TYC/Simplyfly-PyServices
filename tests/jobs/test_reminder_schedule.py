"""A different wait before each reminder (PRD reminder schedule §3, B113)."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from api.factory import Data
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle

from .conftest import NOW
from .test_scheduler import ready, sent_request, summary

DAY = timedelta(days=1)
MINUTE = timedelta(minutes=1)
AFTER_MAX = ["no_response", "pause_airport", "keep_reminding"]


def waiting(data: Data, *ago: timedelta, last: str = "sent") -> tuple[OnboardingAirport, OnboardingCycle]:
    """An airport whose request and reminders ended ``ago`` (oldest first), the newest in status ``last``."""
    airport = ready(data)
    cycle = sent_request(data, airport, ago[0] / DAY, reminders_sent=len(ago) - 1)
    for sequence, since in enumerate(ago[1:], start=2):
        status = last if sequence == len(ago) else "sent"
        ended = {"sent": "sent_at", "failed": "failed_at", "unknown": "sending_started_at"}[status]
        data.email(airport, cycle, kind="reminder", sequence_in_cycle=sequence, status=status, **{ended: NOW - since})
    return airport, cycle


@pytest.mark.parametrize(
    ("schedule", "ago", "wait"),
    [
        ([2, 1, 7], [], 2),  # day 2
        ([2, 1, 7], [2], 1),  # day 3
        ([2, 1, 7], [2, 1], 7),  # day 10
        (None, [], 2),  # the default, [2, 1]
        (None, [2], 1),
    ],
)
def test_each_reminder_has_its_own_wait(
    run_scheduler: Callable, data: Data, schedule: list[int] | None, ago: list[int], wait: int
) -> None:
    """``ago``: the waits before; the next reminder goes ``wait`` days after the newest email, and not before."""
    if schedule is not None:
        data.setting("reminders.schedule_days", schedule)

    def sends(newest: timedelta) -> list[timedelta]:
        times = [newest]
        for days in reversed(ago):
            times.insert(0, times[0] + days * DAY)
        return times

    waiting(data, *sends(wait * DAY))
    early, _ = waiting(data, *sends(wait * DAY - MINUTE))
    summary(run_scheduler(), airportsChecked=2, remindersQueued=1)
    assert data.mailing(early).next_send_due_at == NOW + MINUTE


@pytest.mark.parametrize("after_max", AFTER_MAX)
def test_list_used_up(run_scheduler: Callable, data: Data, db_session: Session, after_max: str) -> None:
    """The default list: closed 7 days after the last reminder, or reminded on, each after the last wait."""
    data.setting("reminders.after_max", after_max)
    airport, cycle = waiting(data, 10 * DAY, 8 * DAY, 7 * DAY)
    early, early_cycle = waiting(data, 10 * DAY, 8 * DAY, 7 * DAY - MINUTE)
    if after_max == "keep_reminding":
        summary(run_scheduler(), airportsChecked=2, remindersQueued=2)
        assert db_session.get(OnboardingCycle, cycle.id).reminders_sent == 3
        recent, _ = waiting(data, 4 * DAY, 2 * DAY, DAY / 2)
        run_scheduler()
        assert data.mailing(recent).next_send_due_at == NOW + DAY / 2
        return
    summary(run_scheduler(), airportsChecked=2, noResponse=1)
    assert db_session.get(OnboardingCycle, cycle.id).status == "no_response"
    assert db_session.get(OnboardingCycle, early_cycle.id).status == "awaiting_answer"
    assert data.mailing(airport).pause_code == ("no_response" if after_max == "pause_airport" else None)
    assert data.mailing(early).next_send_due_at is None


@pytest.mark.parametrize("after_max", AFTER_MAX)
def test_empty_list_sends_none_and_closes(
    run_scheduler: Callable, data: Data, db_session: Session, after_max: str
) -> None:
    data.setting("reminders.schedule_days", [])
    data.setting("reminders.after_max", after_max)
    _, cycle = waiting(data, 7 * DAY)
    recent, _ = waiting(data, 6 * DAY)
    summary(run_scheduler(), airportsChecked=2, noResponse=1)
    assert db_session.get(OnboardingCycle, cycle.id).status == "no_response"
    assert data.mailing(recent).next_send_due_at is None


@pytest.mark.parametrize("status", ["failed", "unknown"])
def test_after_a_failed_reminder_the_next_waits_its_full_time(run_scheduler: Callable, data: Data, status: str) -> None:
    """Reminder 1 failed on day 2: reminder 2 is due on day 3, not at once (counted from the request it was day 1)."""
    data.setting("reminders.schedule_days", [2, 1, 7])
    airport, _ = waiting(data, 2 * DAY, timedelta(), last=status)
    waiting(data, 3 * DAY, DAY, last=status)
    summary(run_scheduler(), airportsChecked=2, remindersQueued=1)
    assert data.mailing(airport).next_send_due_at == NOW + DAY


def test_a_reminder_by_hand_uses_up_an_entry(run_scheduler: Callable, data: Data) -> None:
    """By hand on day 1: the next automatic one is reminder 2, its wait counted from the one by hand."""
    data.setting("reminders.schedule_days", [2, 5, 7])
    airport, _ = waiting(data, 2 * DAY, DAY)
    summary(run_scheduler(), airportsChecked=1)
    assert data.mailing(airport).next_send_due_at == NOW + 4 * DAY


def test_a_changed_list_applies_to_open_cycles(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    data.setting("reminders.schedule_days", [2, 1])
    airport, cycle = waiting(data, 5 * DAY, 3 * DAY, 2 * DAY)
    run_scheduler()
    assert data.mailing(airport).next_send_due_at is None  # both used
    data.setting("reminders.schedule_days", [2, 1, 4])  # longer: a third one
    run_scheduler()
    assert data.mailing(airport).next_send_due_at == NOW + 2 * DAY
    data.setting("reminders.schedule_days", [2])  # shorter: at its limit, closed only after the final wait
    summary(run_scheduler(), airportsChecked=1)
    assert data.mailing(airport).next_send_due_at is None
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"


def test_an_airports_own_list(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    """B116: reminded and closed by its own list; the other airport by the setting ([2, 1])."""
    own, _ = waiting(data, 3 * DAY)
    data.mailing(own).reminder_days_override = [4]
    due, _ = waiting(data, 4 * DAY)
    data.mailing(due).reminder_days_override = [4]
    done, cycle = waiting(data, 10 * DAY, 7 * DAY)  # one reminder sent, 7 days ago
    data.mailing(done).reminder_days_override = [4]
    waiting(data, 3 * DAY)
    data.commit()
    summary(run_scheduler(), airportsChecked=4, remindersQueued=2, noResponse=1)
    assert data.mailing(own).next_send_due_at == NOW + DAY
    assert db_session.get(OnboardingCycle, cycle.id).status == "no_response"
