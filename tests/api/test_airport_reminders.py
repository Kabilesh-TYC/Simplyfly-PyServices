"""An airport's own reminders (PRD airport reminders, B116)."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
from pyservices.modules.onboarding.schemas.mailing import MailingUpdate
from pyservices.modules.onboarding.settings_defs import ONBOARDING_SETTINGS

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, history
from .test_mailing import NOW, iso, mailing_url
from .test_next_send_on import DAY, PICKED, PICKED_AT, patch, picked, planned, reminder_due
from .test_restore import ids_of, lock_of, newest_change_set, restore, restored_set


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def progress(body: dict) -> tuple[list[str | None], str | None]:
    return body["remindersSentAt"], body["remindersCountFrom"]


def sent_reminder(data: Data, airport, cycle, sequence: int, at: datetime, status: str = "sent") -> None:
    ended = {"sent": "sent_at", "failed": "failed_at"}.get(status)
    values = {ended: at} if ended else {}
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=sequence, status=status, **values)
    cycle.reminders_sent += 1
    data.commit()


def test_own_list_and_back_to_the_setting(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport, _ = reminder_due(data)
    other, _ = reminder_due(data)
    response = patch(client, boss, airport, data, reminderDaysOverride=[5, 3, 1], reason="Slow to answer")
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["reminderDaysOverride"], body["reminderDaysDefault"]) == ([5, 3, 1], [2, 1])
    assert progress(body) == ([], iso(NOW - DAY))
    assert (body["nextSendDueAt"], body["nextSendKind"]) == (iso(NOW + 4 * DAY), "reminder")
    [(change_set, changes)] = history(db_session, airport.id)
    assert change_set.reason == "Slow to answer"
    assert [(c.field, c.old_value, c.new_value) for c in changes] == [("reminder_days_override", None, [5, 3, 1])]

    data.setting("reminders.schedule_days", [9])
    for row in (airport, other):
        recalculate_airport(data.session, row.id)
    data.commit()
    assert planned(data, airport)[0] == NOW + 4 * DAY
    assert planned(data, other)[0] == NOW + 8 * DAY

    body = patch(client, boss, airport, data, reminderDaysOverride=None).json()
    assert (body["reminderDaysOverride"], body["nextSendDueAt"]) == (None, iso(NOW + 8 * DAY))


def test_longer_after_the_last_reminder(client: TestClient, boss: str, data: Data) -> None:
    """Both reminders are sent: a third is due, counted from the last one, and its day can be picked in one request."""
    airport, cycle = reminder_due(data)
    sent_reminder(data, airport, cycle, 2, NOW - DAY / 2)
    sent_reminder(data, airport, cycle, 3, NOW - DAY / 4)
    recalculate_airport(data.session, airport.id)
    data.commit()
    body = client.get(mailing_url(airport), headers=bearer(boss)).json()
    assert body["nextSendDueAt"] is None and "max_reminders_reached" in [b["code"] for b in body["blockers"]]
    assert progress(body) == ([iso(NOW - DAY / 2), iso(NOW - DAY / 4)], iso(NOW - DAY / 4))

    body = patch(client, boss, airport, data, reminderDaysOverride=[2, 1, 4]).json()
    assert body["nextSendDueAt"] == iso(NOW - DAY / 4 + 4 * DAY)
    assert "max_reminders_reached" not in [b["code"] for b in body["blockers"]]

    assert patch(client, boss, airport, data, reminderDaysOverride=None).json()["nextSendDueAt"] is None
    body = patch(client, boss, airport, data, reminderDaysOverride=[2, 1, 8], nextSendOn=str(PICKED)).json()
    assert (body["nextSendDueAt"], body["nextSendManual"]) == (iso(PICKED_AT), True)


@pytest.mark.parametrize("days", [[], [3]])
def test_no_longer_than_those_sent(client: TestClient, boss: str, data: Data, days: list[int]) -> None:
    airport, cycle = reminder_due(data)
    sent_reminder(data, airport, cycle, 2, NOW - DAY / 2)
    body = patch(client, boss, airport, data, reminderDaysOverride=days).json()
    assert body["nextSendDueAt"] is None and "max_reminders_reached" in [b["code"] for b in body["blockers"]]


def test_a_picked_day_stays(client: TestClient, boss: str, data: Data) -> None:
    airport, _ = reminder_due(data)
    picked(client, boss, airport, data)
    assert patch(client, boss, airport, data, reminderDaysOverride=[4, 4]).status_code == 200
    assert planned(data, airport) == (PICKED_AT, "reminder", True)
    assert patch(client, boss, airport, data, reminderDaysOverride=[]).status_code == 200
    assert planned(data, airport) == (None, None, False)


@pytest.mark.parametrize("case", ["failed", "queued", "reminders_off", "automatic_off", "answered", "no_request"])
def test_progress(client: TestClient, boss: str, data: Data, case: str) -> None:
    airport, cycle = reminder_due(data)
    expected: tuple = ([], None)
    if case == "failed":
        sent_reminder(data, airport, cycle, 2, NOW - DAY / 2, "failed")
        expected = ([None], iso(NOW - DAY / 2))
    elif case == "queued":
        sent_reminder(data, airport, cycle, 2, NOW, "queued")
        expected = ([None], None)
    elif case == "reminders_off":
        data.setting("reminders.enabled", False)
    elif case == "automatic_off":
        data.mailing(airport).auto_mailing_enabled = False
    elif case == "answered":
        cycle.status = "answer_received"
    else:
        airport = data.airport()
    data.commit()
    assert progress(client.get(mailing_url(airport), headers=bearer(boss)).json()) == expected


@pytest.mark.parametrize("days", [[0], [91], [1] * 11, ["x"], 2], ids=str)
def test_refused(client: TestClient, boss: str, data: Data, days: object) -> None:
    airport, _ = reminder_due(data)
    assert_error(patch(client, boss, airport, data, reminderDaysOverride=days), 422, "validation_failed")


def test_same_limits_as_the_setting() -> None:
    [definition] = [item for item in ONBOARDING_SETTINGS if item.key == "reminders.schedule_days"]
    schema = MailingUpdate.model_json_schema()["properties"]["reminderDaysOverride"]["anyOf"][0]
    limits = (schema["items"]["minimum"], schema["items"]["maximum"], schema["maxItems"])
    assert limits == (definition.min, definition.max, definition.max_items)


def test_restored(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport, _ = reminder_due(data)
    assert patch(client, boss, airport, data, reminderDaysOverride=[5]).status_code == 200
    assert patch(client, boss, airport, data, reminderDaysOverride=[6, 6]).status_code == 200
    edit = newest_change_set(db_session, airport.id)
    ids = ids_of(db_session, edit.id, "reminder_days_override")
    lock = lock_of(db_session, data.mailing(airport))
    restored_set(db_session, restore(client, boss, fieldChangeIds=ids, expectedLockVersion=lock))
    assert planned(data, airport)[0] == NOW + 4 * DAY
    assert data.mailing(airport).reminder_days_override == [5]
