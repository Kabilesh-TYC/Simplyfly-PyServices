"""Picking the day of an airport's next email (PRD next email date, B114)."""

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, history
from .test_mailing import BASE, NOW, iso, mailing_url

DAY = timedelta(days=1)
PICKED = date(2026, 10, 15)  # a Thursday
PICKED_AT = datetime(2026, 10, 15, 4, 30, tzinfo=UTC)  # 10:00 in Asia/Kolkata, when the window opens


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def reminder_due(data: Data) -> tuple[OnboardingAirport, OnboardingCycle]:
    """The request went out a day ago: reminder 1 is due tomorrow."""
    data.setting("mailing.enabled", True)
    airport = data.airport()
    data.recipient(airport)
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="sent", sent_at=NOW - DAY, sending_started_at=NOW - DAY)
    recalculate_airport(data.session, airport.id)
    data.commit()
    return airport, cycle


def patch(client: TestClient, user: str, airport: OnboardingAirport, data: Data, **values):
    body = {"lockVersion": data.mailing(airport).lock_version, **values}
    return client.patch(mailing_url(airport), json=body, headers=bearer(user))


def picked(client: TestClient, user: str, airport: OnboardingAirport, data: Data) -> None:
    response = patch(client, user, airport, data, nextSendOn=str(PICKED))
    assert response.status_code == 200, response.text


def planned(data: Data, airport: OnboardingAirport) -> tuple[datetime | None, str | None, bool]:
    data.session.expire_all()
    mailing = data.mailing(airport)
    return mailing.next_send_due_at, mailing.next_send_kind, mailing.next_send_manual


def test_pick_a_reminder_day_and_go_back(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport, _ = reminder_due(data)
    response = patch(client, boss, airport, data, nextSendOn=str(PICKED), reason="They asked")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["nextSendDueAt"], body["nextSendKind"], body["nextSendManual"]) == (iso(PICKED_AT), "reminder", True)
    assert (body["sendingDays"], body["daysOff"]) == (["mon", "tue", "wed", "thu", "fri"], [])
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "They asked")
    assert [(c.field, c.old_value, c.new_value) for c in changes] == [
        ("next_send_due_at", iso(NOW + DAY), iso(PICKED_AT))
    ]
    body = patch(client, boss, airport, data, nextSendOn=None).json()
    assert (body["nextSendDueAt"], body["nextSendManual"]) == (iso(NOW + DAY), False)


def test_pick_a_request_day(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(last_confirmed_at=NOW - DAY)
    data.recipient(airport)
    recalculate_airport(data.session, airport.id)
    data.commit()
    picked(client, boss, airport, data)
    assert planned(data, airport) == (PICKED_AT, "request", True)


def test_today_goes_out_now(client: TestClient, boss: str, data: Data) -> None:
    airport, _ = reminder_due(data)
    assert patch(client, boss, airport, data, nextSendOn="2026-10-07").json()["nextSendDueAt"] == iso(NOW)


def test_kept_when_settings_change(client: TestClient, boss: str, data: Data) -> None:
    airport, _ = reminder_due(data)
    picked(client, boss, airport, data)
    data.setting("reminders.schedule_days", [5, 5])
    recalculate_airport(data.session, airport.id)
    data.commit()
    assert planned(data, airport) == (PICKED_AT, "reminder", True)


@pytest.mark.parametrize("event", ["answered", "cancelled", "all_used", "reminders_off", "automatic_off", "interval"])
def test_dropped(client: TestClient, boss: str, data: Data, event: str) -> None:
    airport, cycle = reminder_due(data)
    picked(client, boss, airport, data)
    expected: tuple = (None, None, False)
    if event == "answered":
        cycle.status = "answer_received"
    elif event == "cancelled":
        cycle.status, cycle.cancel_reason, cycle.closed_at = "cancelled", "x", NOW
        expected = (NOW + 60 * DAY, "request", False)  # mailing.default_interval_days
    elif event == "all_used":
        cycle.reminders_sent = 2
    elif event == "reminders_off":
        data.setting("reminders.enabled", False)
    elif event == "automatic_off":
        assert patch(client, boss, airport, data, autoMailingEnabled=False).status_code == 200
    else:
        assert patch(client, boss, airport, data, intervalDaysOverride=30).status_code == 200
        expected = (NOW + DAY, "reminder", False)
    data.commit()
    recalculate_airport(data.session, airport.id)
    data.commit()
    assert planned(data, airport) == expected


def test_a_reminder_by_hand_clears_it(client: TestClient, boss: str, data: Data) -> None:
    airport, _ = reminder_due(data)
    picked(client, boss, airport, data)
    response = client.post(f"{BASE}/airports/{airport.id}/send-reminder", json={}, headers=bearer(boss))
    assert response.status_code == 202, response.text
    assert planned(data, airport) == (None, None, False)


@pytest.mark.parametrize(
    "day",
    ["2026-10-06", "2026-10-10", "2026-10-16", "2028-10-09"],
    ids=["past", "weekend", "day off", "too far"],
)
def test_days_that_cannot_be_picked(client: TestClient, boss: str, data: Data, day: str) -> None:
    data.setting("mailing.blackout_dates", ["2026-10-16"])
    airport, _ = reminder_due(data)
    body = assert_error(patch(client, boss, airport, data, nextSendOn=day), 422, "validation_failed")
    assert [detail["field"] for detail in body["details"]] == ["nextSendOn"]
    assert planned(data, airport) == (NOW + DAY, "reminder", False)


def test_today_after_the_window(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.window_start", "09:00")
    data.setting("mailing.window_end", "12:00")  # it is 12:00
    airport, _ = reminder_due(data)
    assert_error(patch(client, boss, airport, data, nextSendOn="2026-10-07"), 422, "validation_failed")


def test_nothing_planned(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(mailing={"auto_mailing_enabled": False})
    assert_error(patch(client, boss, airport, data, nextSendOn=str(PICKED)), 409, "wrong_state")
    assert patch(client, boss, airport, data, nextSendOn=None).status_code == 200


def test_needs_the_permission(client: TestClient, admin: str, data: Data, grant) -> None:
    airport, _ = reminder_due(data)
    grant(admin, "onboarding.airport_mailing.edit", False)
    assert_error(patch(client, admin, airport, data, nextSendOn=str(PICKED)), 403, "forbidden")
