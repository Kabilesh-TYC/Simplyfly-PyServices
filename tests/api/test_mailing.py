"""Group 5 — Airport mailing and cycles (PRD API §9.1-§9.5, §9.7, §25), the calculated statuses and the blockers
(§4.2)."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.modules.onboarding.models import OnboardingAirport

from .conftest import bearer
from .factory import Data
from .test_airports import MAILING_KEYS, assert_error, assert_headers, history

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata, inside the default window
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
CYCLE_KEYS = {
    "id",
    "airportId",
    "cycleNumber",
    "purpose",
    "status",
    "startedAt",
    "closedAt",
    "remindersSent",
    "lastReminderAt",
    "closingAnswerSetId",
    "cancelReason",
    "emailCount",
    "lockVersion",
}
EMAIL_ITEM_KEYS = {
    "id",
    "airport",
    "cycleId",
    "answerSetId",
    "kind",
    "sequenceInCycle",
    "status",
    "subject",
    "templateKey",
    "templateVersion",
    "triggeredBy",
    "queuedAt",
    "sentAt",
    "failedAt",
    "attemptCount",
    "recipients",
    "createdAt",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def mailing_url(airport: OnboardingAirport, action: str = "") -> str:
    return f"{BASE}/airports/{airport.id}/mailing{action}"


def iso(value: datetime) -> str:
    return clock.iso_z(value)


# --- GET /airports/{id}/mailing (§9.1) ------------------------------------------------------------------------------


def test_get_mailing(client: TestClient, admin: str, boss: str, data: Data) -> None:
    airport = data.airport(mailing={"interval_days_override": 90})
    response = client.get(mailing_url(airport), headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == MAILING_KEYS
    assert (body["intervalDaysOverride"], body["effectiveIntervalDays"], body["lockVersion"]) == (90, 90, 1)
    assert_error(client.get(mailing_url(airport)), 403, "forbidden")
    expired = client.get(mailing_url(airport), headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    assert_error(client.get(f"{BASE}/airports/{MISSING_ID}/mailing", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/airports/x/mailing", headers=bearer(admin)), 400, "bad_request")
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    assert_error(client.get(mailing_url(deleted), headers=bearer(admin)), 404, "not_found")
    assert client.get(mailing_url(deleted), headers=bearer(boss)).json()["state"] == "deleted"


# --- PATCH /airports/{id}/mailing (§9.2) ----------------------------------------------------------------------------


def test_update_mailing_recalculates_and_records(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport(mailing={"auto_mailing_enabled": False})
    data.recipient(airport)
    response = client.patch(
        mailing_url(airport), json={"lockVersion": 1, "autoMailingEnabled": True, "reason": "Go"}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    # B17: an airport never asked gets its first date only from §23.2 step 3 rule 2: now.
    assert (body["autoMailingEnabled"], body["nextSendDueAt"], body["nextSendKind"]) == (True, iso(NOW), "request")
    assert (body["state"], body["lockVersion"]) == ("scheduled", 2)
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Go")
    # next_send_* are scheduler fields: never recorded.
    assert [(c.field, c.old_value, c.new_value) for c in changes] == [("auto_mailing_enabled", False, True)]


def test_update_mailing_with_confirmed_answers_and_override(client: TestClient, boss: str, data: Data) -> None:
    confirmed = NOW - timedelta(days=10)
    airport = data.airport(last_confirmed_at=confirmed)
    data.recipient(airport)
    body = client.patch(
        mailing_url(airport), json={"lockVersion": 1, "intervalDaysOverride": 30}, headers=bearer(boss)
    ).json()
    assert (body["intervalDaysOverride"], body["effectiveIntervalDays"]) == (30, 30)
    assert body["nextSendDueAt"] == iso(confirmed + timedelta(days=30))
    body = client.patch(
        mailing_url(airport), json={"lockVersion": 2, "intervalDaysOverride": None}, headers=bearer(boss)
    ).json()
    assert (body["intervalDaysOverride"], body["effectiveIntervalDays"]) == (None, 60)
    assert body["nextSendDueAt"] == iso(confirmed + timedelta(days=60))


def test_update_mailing_errors(client: TestClient, boss: str, admin: str, data: Data) -> None:
    airport = data.airport()
    url = mailing_url(airport)
    assert_error(
        client.patch(url, json={"lockVersion": 1, "autoMailingEnabled": False}, headers=bearer(admin)), 403, "forbidden"
    )
    assert_error(
        client.patch(url, json={"lockVersion": 1, "intervalDaysOverride": 731}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert_error(
        client.patch(url, json={"lockVersion": 1, "autoMailingEnabled": None}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert_error(
        client.patch(url, json={"lockVersion": 4, "autoMailingEnabled": False}, headers=bearer(boss)), 409, "stale"
    )
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    response = client.patch(
        mailing_url(deleted), json={"lockVersion": 1, "autoMailingEnabled": False}, headers=bearer(boss)
    )
    assert_error(response, 404, "not_found")


# --- pause / resume (§9.3, §9.4) ------------------------------------------------------------------------------------


def test_pause_until_a_date_and_resume(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport)
    response = client.post(
        mailing_url(airport, "/pause"),
        json={"until": "2026-10-10", "reason": "Festival", "lockVersion": 1},
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    # paused_until = 00:00 of 2026-10-10 in Asia/Kolkata, in UTC.
    assert (body["pauseCode"], body["pauseSource"], body["pauseReason"]) == ("admin", "admin", "Festival")
    assert (body["pausedUntil"], body["state"]) == ("2026-10-09T18:30:00.000Z", "paused")
    assert {"code": "paused", "until": "2026-10-09T18:30:00.000Z"} in body["blockers"]
    response = client.post(mailing_url(airport, "/resume"), json={"lockVersion": 2}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["pauseCode"], body["pausedUntil"], body["pauseSource"], body["pauseReason"]) == (
        None,
        None,
        None,
        None,
    )
    assert (body["nextSendDueAt"], body["nextSendKind"]) == (iso(NOW), "request")  # recalculated
    pause, resume = history(db_session, airport.id)
    assert pause[0].reason == "Festival"
    assert [c.field for c in pause[1]] == ["pause_code", "paused_until", "pause_source", "pause_reason"]
    assert [c.new_value for c in resume[1]] == [None, None, None, None]


def test_pause_replaces_any_pause_and_until_rules(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(mailing={"pause_code": "no_to_recipient", "pause_source": "system", "pause_reason": "x"})
    url = mailing_url(airport, "/pause")
    for until in ("2026-10-07", "2026-10-06", "07-10-2026"):  # today (local) or earlier, or not YYYY-MM-DD
        response = client.post(url, json={"until": until, "reason": "r", "lockVersion": 1}, headers=bearer(boss))
        assert assert_error(response, 422, "validation_failed")["details"][0]["field"] == "until"
    response = client.post(url, json={"until": None, "reason": "r" * 256, "lockVersion": 1}, headers=bearer(boss))
    assert_error(response, 422, "validation_failed")
    assert_error(
        client.post(url, json={"reason": "r", "lockVersion": 1}, headers=bearer(boss)), 422, "validation_failed"
    )
    body = client.post(url, json={"until": None, "reason": "Indefinite", "lockVersion": 1}, headers=bearer(boss)).json()
    assert (body["pauseCode"], body["pausedUntil"], body["pauseSource"]) == ("admin", None, "admin")


def test_pause_resume_errors(client: TestClient, boss: str, admin: str, data: Data) -> None:
    airport = data.airport()
    pause, resume = mailing_url(airport, "/pause"), mailing_url(airport, "/resume")
    body = {"until": None, "reason": "r", "lockVersion": 1}
    assert_error(client.post(pause, json=body, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(resume, json={"lockVersion": 1}, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(pause, json=body | {"lockVersion": 2}, headers=bearer(boss)), 409, "stale")
    assert_error(client.post(resume, json={"lockVersion": 1}, headers=bearer(boss)), 409, "wrong_state")
    assert_error(client.post(resume, json={"lockVersion": "x"}, headers=bearer(boss)), 422, "validation_failed")
    missing = f"{BASE}/airports/{MISSING_ID}/mailing"
    assert_error(client.post(f"{missing}/pause", json=body, headers=bearer(boss)), 404, "not_found")
    assert_error(client.post(f"{missing}/resume", json={"lockVersion": 1}, headers=bearer(boss)), 404, "not_found")


def test_resume_lifts_any_pause_code(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(mailing={"pause_code": "no_response", "pause_source": "system", "pause_reason": "x"})
    response = client.post(
        mailing_url(airport, "/resume"), json={"lockVersion": 1, "reason": "Retry"}, headers=bearer(boss)
    )
    assert response.status_code == 200 and response.json()["pauseCode"] is None


# --- cycles (§9.5) ------------------------------------------------------------------------------------------------


def test_cycles_list_and_detail(client: TestClient, admin: str, boss: str, data: Data) -> None:
    airport = data.airport()
    first = data.cycle(airport, status="no_response")
    second = data.cycle(airport)
    request = data.email(airport, second, status="sent", sent_at=NOW, created_at=NOW - timedelta(days=8))
    data.email_recipient(request, "to")
    data.email_recipient(request, "cc", bounced_at=NOW)
    reminder = data.email(
        airport, second, kind="reminder", sequence_in_cycle=2, triggered_by="admin", triggered_by_user_id=boss
    )
    response = client.get(f"{BASE}/airports/{airport.id}/cycles", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = response.json()["items"]
    assert [item["id"] for item in items] == [second.id, first.id]  # newest first
    assert set(items[0]) == CYCLE_KEYS and items[0]["emailCount"] == 2
    response = client.get(f"{BASE}/cycles/{second.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    detail = response.json()
    assert set(detail) == CYCLE_KEYS | {"emails"}
    assert [email["id"] for email in detail["emails"]] == [request.id, reminder.id]  # oldest first
    sent, queued = detail["emails"]
    assert set(sent) == EMAIL_ITEM_KEYS
    assert sent["airport"] == {"id": airport.id, "icaoCode": airport.icao_code, "name": airport.name}
    assert sent["recipients"] == {"to": 1, "cc": 1, "bounced": 1}
    assert sent["triggeredBy"] == {"type": "system", "user": None}
    assert queued["triggeredBy"] == {"type": "admin", "user": {"userId": boss, "name": "Mira Sen"}}


def test_cycles_errors(client: TestClient, admin: str, boss: str, data: Data) -> None:
    assert_error(client.get(f"{BASE}/airports/{MISSING_ID}/cycles", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/cycles/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/cycles/bad", headers=bearer(admin)), 400, "bad_request")
    assert_error(client.get(f"{BASE}/cycles/{MISSING_ID}"), 403, "forbidden")
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    cycle = data.cycle(deleted, status="cancelled")
    assert_error(client.get(f"{BASE}/airports/{deleted.id}/cycles", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/cycles/{cycle.id}", headers=bearer(admin)), 404, "not_found")
    assert client.get(f"{BASE}/cycles/{cycle.id}", headers=bearer(boss)).status_code == 200


# --- POST /cycles/{id}/cancel (§9.7) --------------------------------------------------------------------------------


def test_cancel_cycle(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport)
    cycle = data.cycle(airport)
    sent = data.email(airport, cycle, status="sent", sent_at=NOW - timedelta(days=2))
    queued = data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    response = client.post(
        f"{BASE}/cycles/{cycle.id}/cancel", json={"reason": "Wrong contact", "lockVersion": 1}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == CYCLE_KEYS
    assert (body["status"], body["cancelReason"], body["closedAt"], body["lockVersion"]) == (
        "cancelled",
        "Wrong contact",
        iso(NOW),
        2,
    )
    for row in (sent, queued):
        db_session.refresh(row)
    assert (queued.status, queued.failed_at, queued.last_error) == ("failed", NOW, "withdrawn: cycle cancelled")
    assert sent.status == "sent"
    mailing = data.mailing(airport)
    db_session.refresh(mailing)
    # Recalculated: newest cycle cancelled -> closed_at + interval.
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=60), "request")
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Wrong contact")
    assert [(c.entity_type, c.field) for c in changes] == [
        ("onboarding_cycles", "status"),
        ("onboarding_cycles", "cancel_reason"),
        ("onboarding_cycles", "closed_at"),
    ]


def test_cancel_cycle_errors(client: TestClient, boss: str, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    received = data.cycle(airport, status="answer_received")
    url = f"{BASE}/cycles/{received.id}/cancel"
    body = {"reason": "x", "lockVersion": 1}
    assert_error(client.post(url, json=body, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json=body, headers=bearer(boss)), 409, "wrong_state")
    assert_error(client.post(url, json=body | {"lockVersion": 2}, headers=bearer(boss)), 409, "stale")
    assert_error(client.post(url, json=body | {"reason": "r" * 256}, headers=bearer(boss)), 422, "validation_failed")
    assert_error(client.post(f"{BASE}/cycles/{MISSING_ID}/cancel", json=body, headers=bearer(boss)), 404, "not_found")
    other = data.airport()
    cycle = data.cycle(other)
    queued = data.email(other, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    data.email(other, cycle, status="sending", sending_started_at=NOW)
    response = client.post(f"{BASE}/cycles/{cycle.id}/cancel", json=body, headers=bearer(boss))
    assert_error(response, 409, "email_sending")
    db_session.refresh(cycle)
    db_session.refresh(queued)
    assert (cycle.status, cycle.lock_version, queued.status) == ("awaiting_answer", 1, "queued")
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    gone = data.cycle(deleted)
    assert_error(client.post(f"{BASE}/cycles/{gone.id}/cancel", json=body, headers=bearer(boss)), 404, "not_found")


# --- §4.2 answerStatus and mailingState -----------------------------------------------------------------------------


def status_of(client: TestClient, user: str, airport: OnboardingAirport) -> tuple[str, str]:
    body = client.get(f"{BASE}/airports/{airport.id}", headers=bearer(user)).json()
    return body["answerStatus"], body["mailing"]["state"]


def test_answer_status_values(client: TestClient, boss: str, data: Data) -> None:
    not_contactable = data.airport(email_contactable=False, not_contactable_reason="No email")
    data.answer_set(not_contactable)  # first rule wins
    in_review = data.airport()
    data.cycle(in_review, status="answer_received")
    data.answer_set(in_review)
    awaiting = data.airport()
    data.cycle(awaiting)
    up_to_date = data.airport()
    confirmed = data.answer_set(up_to_date, status="confirmed", reviewed_at=NOW)
    up_to_date.current_answer_set_id = confirmed.id
    data.commit()
    data.cycle(up_to_date, status="closed")
    no_response = data.airport()
    data.cycle(no_response, status="closed")
    data.cycle(no_response, status="no_response")
    never = data.airport()
    data.cycle(never, status="cancelled")  # newest cycle not no_response, nothing confirmed
    expected = {
        not_contactable.id: "not_contactable",
        in_review.id: "in_review",
        awaiting.id: "awaiting_answer",
        up_to_date.id: "up_to_date",
        no_response.id: "no_response",
        never.id: "never_asked",
    }
    for airport_id, value in expected.items():
        airport = data.session.get(OnboardingAirport, airport_id)
        assert status_of(client, boss, airport)[0] == value


def test_mailing_state_values(client: TestClient, boss: str, data: Data) -> None:
    def with_to(airport: OnboardingAirport) -> OnboardingAirport:
        data.recipient(airport)
        return airport

    cases = {
        "deleted": with_to(data.airport(deleted_at=NOW, deleted_by=boss, is_active=False)),
        "inactive": with_to(data.airport(is_active=False)),
        "not_contactable": with_to(data.airport(email_contactable=False, not_contactable_reason="x")),
        "off": with_to(data.airport(mailing={"auto_mailing_enabled": False})),
        "paused": with_to(data.airport(mailing={"pause_code": "admin", "pause_source": "admin", "pause_reason": "x"})),
        "no_recipient": data.airport(),
        "scheduled": with_to(data.airport(mailing={"next_send_due_at": NOW, "next_send_kind": "request"})),
        "idle": with_to(data.airport()),
    }
    expired = with_to(data.airport(mailing={"pause_code": "admin", "pause_source": "admin", "paused_until": NOW}))
    for value, airport in cases.items():
        assert status_of(client, boss, airport)[1] == value, value
    assert status_of(client, boss, expired)[1] == "idle"  # a dated pause that has passed is not a pause


def test_use_cc_airport_with_a_usable_cc(client: TestClient, boss: str, data: Data) -> None:
    """B17: with bounce.no_to_action = use_cc a usable CC means no no_recipient state, no no_to_recipient blocker."""
    airport = data.airport()
    data.recipient(airport, designation="terminal_manager")
    body = client.get(mailing_url(airport), headers=bearer(boss)).json()
    assert body["state"] == "no_recipient"
    assert "no_to_recipient" in [blocker["code"] for blocker in body["blockers"]]
    data.setting("bounce.no_to_action", "use_cc")
    body = client.get(mailing_url(airport), headers=bearer(boss)).json()
    assert body["state"] == "idle"
    assert "no_to_recipient" not in [blocker["code"] for blocker in body["blockers"]]


# --- §4.2 blockers ----------------------------------------------------------------------------------------------------


def blockers(client: TestClient, user: str, airport: OnboardingAirport) -> list[dict]:
    response = client.get(mailing_url(airport), headers=bearer(user))
    assert response.status_code == 200, response.text
    return response.json()["blockers"]


def test_no_blockers_when_everything_is_ready(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.enabled", True)
    airport = data.airport()
    data.recipient(airport)
    assert blockers(client, boss, airport) == []


def test_each_blocker_in_order(client: TestClient, boss: str, data: Data) -> None:
    # Default settings: mailing.enabled is false. Everything else blocks too, in the order of §4.2.
    airport = data.airport(
        is_active=False,
        email_contactable=False,
        not_contactable_reason="x",
        mailing={
            "auto_mailing_enabled": False,
            "pause_code": "admin",
            "pause_source": "admin",
            "paused_until": NOW + timedelta(days=1),
        },
    )
    data.cycle(airport, reminders_sent=3)
    data.setting("mailing.window_days", ["mon"])
    data.setting("mailing.blackout_dates", ["2026-10-07"])
    assert blockers(client, boss, airport) == [
        {"code": "mailing_disabled", "until": None},
        {"code": "inactive", "until": None},
        {"code": "not_contactable", "until": None},
        {"code": "auto_off", "until": None},
        {"code": "paused", "until": iso(NOW + timedelta(days=1))},
        {"code": "no_to_recipient", "until": None},
        # Wednesday is not a window day: the next opening is Monday 2026-10-12 10:00 IST.
        {"code": "outside_window", "until": "2026-10-12T04:30:00.000Z"},
        # Today is a blackout date: the next window opening on another date is the same Monday.
        {"code": "blackout_date", "until": "2026-10-12T04:30:00.000Z"},
        {"code": "max_reminders_reached", "until": None},
    ]


def test_blackout_date_inside_the_window_hours(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.enabled", True)
    data.setting("mailing.blackout_dates", ["2026-10-07", "2026-10-08"])
    airport = data.airport()
    data.recipient(airport)
    # Wednesday 12:00 is inside the window hours; Thursday is a blackout date too -> Friday 10:00 IST.
    assert blockers(client, boss, airport) == [{"code": "blackout_date", "until": "2026-10-09T04:30:00.000Z"}]


def test_outside_window_after_hours(client: TestClient, boss: str, data: Data, monkeypatch: pytest.MonkeyPatch) -> None:
    data.setting("mailing.enabled", True)
    airport = data.airport()
    data.recipient(airport)
    evening = datetime(2026, 10, 7, 12, 0, tzinfo=UTC)  # 17:30 IST, after window_end 17:00
    monkeypatch.setattr(clock, "utcnow", lambda: evening)
    assert blockers(client, boss, airport) == [{"code": "outside_window", "until": "2026-10-08T04:30:00.000Z"}]


def test_daily_limit_reached(client: TestClient, boss: str, data: Data) -> None:
    """B26: today's counted addresses + the airport's usable addresses > mailing.daily_limit; until next midnight."""
    data.setting("mailing.enabled", True)
    data.setting("mailing.daily_limit", 3)
    other = data.airport()
    cycle = data.cycle(other)
    sent = data.email(other, cycle, status="sent", sending_started_at=NOW - timedelta(hours=1), sent_at=NOW)
    data.email_recipient(sent, "to")
    data.email_recipient(sent, "cc")
    yesterday = data.email(other, cycle, kind="reminder", status="sent", sending_started_at=NOW - timedelta(hours=13))
    data.email_recipient(yesterday, "to")  # 23:00 IST yesterday: not counted
    queued = data.email(other, cycle, kind="reminder", status="queued")
    data.email_recipient(queued, "to")  # not sending / sent / unknown: not counted
    airport = data.airport()
    data.recipient(airport)
    assert blockers(client, boss, airport) == []  # 2 + 1 = 3, not above 3
    data.recipient(airport, designation="terminal_manager")
    assert blockers(client, boss, airport) == [{"code": "daily_limit_reached", "until": "2026-10-07T18:30:00.000Z"}]


@pytest.mark.parametrize(
    "after_max, blocked", [("no_response", True), ("pause_airport", True), ("keep_reminding", False)]
)
def test_max_reminders_reached(client: TestClient, boss: str, data: Data, after_max: str, blocked: bool) -> None:
    data.setting("mailing.enabled", True)
    data.setting("reminders.after_max", after_max)
    airport = data.airport()
    data.recipient(airport)
    data.cycle(airport, reminders_sent=3)
    reached = [{"code": "max_reminders_reached", "until": None}]
    assert blockers(client, boss, airport) == (reached if blocked else [])
    data.setting("reminders.schedule_days", [])  # B113: no reminders at all, whatever after_max says
    assert blockers(client, boss, airport) == reached
