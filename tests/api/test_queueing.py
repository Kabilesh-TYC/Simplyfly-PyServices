"""§9.6 start a cycle now and §9.8 send a reminder now (PRD API §9.6, §9.8, §24.1, §24.2, §25; B11 lock order)."""

import re
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Hmac, token_hash
from pyservices.modules.onboarding.emails import SUBJECT
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle, OnboardingEmail

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, history

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
RENDER_CONTEXT_KEYS = {
    "questionnaireVersion",
    "airportName",
    "icaoCode",
    "recipientName",
    "cin",
    "gstin",
    "senderName",
    "contactEmail",
    "contactPhone",
    "websiteUrl",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def start(client: TestClient, user: str, airport: OnboardingAirport, body: dict | None = None):
    return client.post(f"{BASE}/airports/{airport.id}/cycles", json=body or {"reason": "Ask now"}, headers=bearer(user))


def remind(client: TestClient, user: str, airport: OnboardingAirport, body: dict | None = None):
    return client.post(f"{BASE}/airports/{airport.id}/send-reminder", json=body or {}, headers=bearer(user))


def mailable(data: Data, **values) -> OnboardingAirport:
    """A live airport with a usable To (named) and CC recipient; mailing switched on."""
    airport = data.airport(**values)
    data.recipient(airport, name="Ms Director")
    data.recipient(airport, designation="terminal_manager")
    return airport


def assert_queued_email(email: OnboardingEmail, test_hmac: Hmac, *, kind: str, sequence: int, user: str) -> None:
    assert (email.kind, email.sequence_in_cycle, email.status, email.queued_at) == (kind, sequence, "queued", NOW)
    assert (email.triggered_by, email.triggered_by_user_id) == ("admin", user)
    assert (email.template_key, email.template_version) == ("reply", "4")  # B96 (3: B73, 2: B66)
    assert email.subject == (SUBJECT if kind == "request" else "Reminder: " + SUBJECT)
    # DB F3 / B9: the tokens are derived from the email id; only their hashes are stored.
    assert email.form_token_hash == token_hash(test_hmac.email_token(email.id, "form"))
    assert email.reply_token_hash == token_hash(test_hmac.email_token(email.id, "reply"))
    assert re.fullmatch(r"<[0-9a-f]{32}@pyservices\.simplyfly>", email.message_id)
    assert email.link_expires_at == NOW + timedelta(days=30)
    assert email.settings_snapshot["ignoreWindow"] is True
    assert (
        email.settings_snapshot["mailing.daily_limit"] == 150 and email.settings_snapshot["template.active"] == "reply"
    )
    assert all(
        key.startswith(("mailing.", "reminders.", "template.")) or key == "ignoreWindow"  # B94: template.version.*
        for key in email.settings_snapshot
    )
    assert set(email.render_context) == RENDER_CONTEXT_KEYS
    assert email.render_context["questionnaireVersion"] == "v3"


# --- POST /airports/{id}/cycles (§9.6) -------------------------------------------------------------------------------


def test_start_cycle(client: TestClient, boss: str, data: Data, db_session: Session, test_hmac: Hmac) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data, mailing={"next_send_due_at": NOW, "next_send_kind": "request"})
    response = start(client, boss, airport, {"reason": "  Ask now  "})
    assert response.status_code == 202, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"cycleId", "emailId"}
    cycle = db_session.get(OnboardingCycle, body["cycleId"])
    email = db_session.get(OnboardingEmail, body["emailId"])
    assert (cycle.cycle_number, cycle.purpose, cycle.status, cycle.started_at) == (
        1,
        "first_request",
        "awaiting_answer",
        NOW,
    )
    assert email.cycle_id == cycle.id
    assert_queued_email(email, test_hmac, kind="request", sequence=1, user=boss)
    assert email.render_context | {"questionnaireVersion": "v3"} == {
        "questionnaireVersion": "v3",
        "airportName": airport.name,
        "icaoCode": airport.icao_code,
        "recipientName": "Ms Director",  # the first usable To recipient
        "cin": "TEST-CIN-0001",
        "gstin": "TEST-GSTIN-0001",
        "senderName": "Test Sender",
        "contactEmail": "onboarding@example.com",
        "contactPhone": "+91 00000 00000",
        "websiteUrl": "https://example.com",
    }
    mailing = data.mailing(airport)
    db_session.refresh(mailing)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (None, None)
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Ask now")
    assert (change_set.related_type, change_set.related_id) == ("email", email.id)
    assert [(c.entity_type, c.action, c.field, c.new_value) for c in changes] == [
        ("onboarding_cycles", "added", "cycle_number", 1),
        ("onboarding_cycles", "added", "purpose", "first_request"),
        ("onboarding_cycles", "added", "status", "awaiting_answer"),
        ("onboarding_cycles", "added", "started_at", clock.iso_z(NOW)),
    ]


def test_start_cycle_revalidation_and_defaults(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    data.setting("mailing.enabled", True)
    airport = data.airport()
    data.recipient(airport, name=None)
    data.cycle(airport, status="closed")
    body = start(client, boss, airport).json()
    cycle = db_session.get(OnboardingCycle, body["cycleId"])
    assert (cycle.cycle_number, cycle.purpose) == (2, "revalidation")
    email = db_session.get(OnboardingEmail, body["emailId"])
    assert email.render_context["recipientName"] == "Airport Director"  # the To recipient has no name


def test_start_cycle_conflicts_in_order(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.daily_limit", 2)
    airport = data.airport(is_active=False, mailing={"pause_code": "admin", "pause_source": "admin"})
    cycle = data.cycle(airport)
    other = data.airport()
    counted = data.email(other, data.cycle(other), status="sent", sending_started_at=NOW, sent_at=NOW)
    data.email_recipient(counted)

    def expect(code: str) -> None:
        assert_error(start(client, boss, airport), 409, code)

    expect("not_mailable")
    airport.is_active = True
    data.commit()
    expect("cycle_open")
    cycle.status, cycle.closed_at = "closed", NOW
    data.commit()
    expect("paused")
    mailing = data.mailing(airport)
    mailing.pause_code = mailing.pause_source = None
    data.commit()
    expect("no_to_recipient")  # no usable recipient at all
    data.recipient(airport, designation="terminal_manager")  # a CC only, and no_to_action = pause_airport
    expect("no_to_recipient")
    data.recipient(airport)
    expect("mailing_disabled")
    data.setting("mailing.enabled", True)
    expect("daily_limit")  # 1 counted today + 2 usable addresses > 2
    counted.sending_started_at = NOW - timedelta(days=1)
    data.commit()
    assert start(client, boss, airport).status_code == 202


def test_start_cycle_no_to_with_use_cc(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.enabled", True)
    data.setting("bounce.no_to_action", "use_cc")
    airport = data.airport()
    data.recipient(airport, designation="terminal_manager")
    assert start(client, boss, airport).status_code == 202  # a usable CC is enough with use_cc


def test_start_cycle_not_mailable_cases(client: TestClient, boss: str, data: Data) -> None:
    not_contactable = {"email_contactable": False, "not_contactable_reason": "Military base"}
    assert_error(start(client, boss, mailable(data, **not_contactable)), 409, "not_mailable")
    # A write on a deleted airport → 404 (B26 / B31), not not_mailable.
    assert_error(start(client, boss, mailable(data, deleted_at=NOW, deleted_by="x")), 404, "not_found")


def test_start_cycle_errors(client: TestClient, admin: str, boss: str, data: Data) -> None:
    airport = mailable(data)
    assert_error(start(client, admin, airport), 403, "forbidden")  # airport_mailing.edit is off by default
    assert_error(client.post(f"{BASE}/airports/{airport.id}/cycles", json={"reason": "x"}), 403, "forbidden")
    expired = client.post(
        f"{BASE}/airports/{airport.id}/cycles", json={"reason": "x"}, headers=bearer(boss, expires_in=-10)
    )
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    response = client.post(f"{BASE}/airports/{MISSING_ID}/cycles", json={"reason": "x"}, headers=bearer(boss))
    assert_error(response, 404, "not_found")
    assert_error(start(client, boss, airport, {"reason": "  "}), 422, "validation_failed")
    assert_error(start(client, boss, airport, {"reason": "x", "lockVersion": 1}), 422, "validation_failed")


def test_start_cycle_twice_gives_one_cycle(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    """B11: two clicks → one 202 and one 409 ``cycle_open``; one cycle, one email."""
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    assert start(client, boss, airport).status_code == 202
    assert_error(start(client, boss, airport), 409, "cycle_open")
    count = select(func.count()).select_from(OnboardingCycle).where(OnboardingCycle.airport_id == airport.id)
    assert db_session.scalar(count) == 1
    emails = select(func.count()).select_from(OnboardingEmail).where(OnboardingEmail.airport_id == airport.id)
    assert db_session.scalar(emails) == 1


def statements_of(db_session: Session, call) -> list[str]:
    """The SQL statements a request runs on the test connection."""
    statements: list[str] = []
    connection = db_session.connection()

    def capture(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(" ".join(statement.split()))

    event.listen(connection, "before_cursor_execute", capture)
    try:
        call()
    finally:
        event.remove(connection, "before_cursor_execute", capture)
    return statements


def first_index(statements: list[str], pattern: str) -> int:
    return next(i for i, statement in enumerate(statements) if re.search(pattern, statement))


def test_start_cycle_locks_the_airport_before_any_check(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    """§3.6 / B11: the airport row is locked before the cycles are read, so a racing call waits and then sees the
    new cycle."""
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    statements = statements_of(db_session, lambda: start(client, boss, airport))
    lock = first_index(statements, r"FROM onboarding_airports WHERE onboarding_airports\.id = .* FOR UPDATE")
    assert lock < first_index(statements, r"FROM onboarding_cycles")
    assert lock < first_index(statements, r"INSERT INTO onboarding_cycles")


# --- POST /airports/{id}/send-reminder (§9.8) ------------------------------------------------------------------------


def awaiting(data: Data, airport: OnboardingAirport, **cycle_values) -> OnboardingCycle:
    cycle = data.cycle(airport, **cycle_values)
    data.email(
        airport, cycle, status="sent", sent_at=NOW - timedelta(days=3), sending_started_at=NOW - timedelta(days=3)
    )
    return cycle


def test_send_reminder(client: TestClient, admin: str, data: Data, db_session: Session, test_hmac: Hmac) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    cycle = awaiting(data, airport)
    response = remind(client, admin, airport, {"reason": "They asked"})  # reminders.send is on by default
    assert response.status_code == 202, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"emailId"}
    email = db_session.get(OnboardingEmail, body["emailId"])
    assert_queued_email(email, test_hmac, kind="reminder", sequence=2, user=admin)
    db_session.refresh(cycle)
    assert (cycle.reminders_sent, cycle.last_reminder_at, cycle.lock_version) == (1, NOW, 1)
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason, change_set.related_type, change_set.related_id) == (
        "admin_edit",
        "They asked",
        "email",
        email.id,
    )
    assert [(c.entity_type, c.field, c.old_value, c.new_value) for c in changes] == [
        ("onboarding_cycles", "reminders_sent", 0, 1),
        ("onboarding_cycles", "last_reminder_at", None, clock.iso_z(NOW)),
    ]


def test_send_reminder_without_reason(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    awaiting(data, airport)
    assert remind(client, boss, airport).status_code == 202
    [(change_set, _)] = history(db_session, airport.id)
    assert change_set.reason is None


def test_send_reminder_conflicts_in_order(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.daily_limit", 2)
    data.setting("reminders.schedule_days", [7])
    airport = data.airport(mailing={"pause_code": "admin", "pause_source": "admin"})
    other = data.airport()
    counted = data.email(other, data.cycle(other), status="sent", sending_started_at=NOW, sent_at=NOW)
    data.email_recipient(counted)

    def expect(code: str) -> None:
        assert_error(remind(client, boss, airport), 409, code)

    expect("mailing_disabled")
    data.setting("mailing.enabled", True)
    expect("paused")
    mailing = data.mailing(airport)
    mailing.pause_code = mailing.pause_source = None
    data.commit()
    expect("no_open_cycle")
    received = data.cycle(airport, status="answer_received")
    expect("no_open_cycle")  # open, but not awaiting an answer
    received.status, received.closed_at = "closed", NOW
    data.commit()
    cycle = data.cycle(airport, reminders_sent=1)
    queued = data.email(airport, cycle, status="queued")
    expect("already_queued")
    queued.status = "sending"
    data.commit()
    expect("already_queued")
    queued.status, queued.sent_at = "sent", NOW - timedelta(days=3)
    data.commit()
    expect("max_reminders")  # the only entry of reminders.schedule_days is used, after_max = no_response
    cycle.reminders_sent = 0
    data.commit()
    expect("no_to_recipient")
    data.recipient(airport)
    data.recipient(airport, designation="terminal_manager")
    expect("daily_limit")
    counted.sending_started_at = NOW - timedelta(days=1)
    data.commit()
    assert remind(client, boss, airport).status_code == 202


def test_send_reminder_keep_reminding_has_no_max(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.enabled", True)
    data.setting("reminders.after_max", "keep_reminding")
    airport = mailable(data)
    awaiting(data, airport, reminders_sent=5)
    assert remind(client, boss, airport).status_code == 202


@pytest.mark.parametrize("after_max", ["no_response", "pause_airport", "keep_reminding"])
def test_send_reminder_empty_list_allows_none(client: TestClient, boss: str, data: Data, after_max: str) -> None:
    """B113: no entries means no reminders, by hand either, whatever reminders.after_max says."""
    data.setting("mailing.enabled", True)
    data.setting("reminders.after_max", after_max)
    data.setting("reminders.schedule_days", [])
    airport = mailable(data)
    awaiting(data, airport)
    assert_error(remind(client, boss, airport), 409, "max_reminders")


def test_send_reminder_errors(client: TestClient, admin: str, boss: str, data: Data, grant) -> None:
    airport = mailable(data)
    grant(admin, "onboarding.reminders.send", False)
    assert_error(remind(client, admin, airport), 403, "forbidden")
    assert_error(client.post(f"{BASE}/airports/{airport.id}/send-reminder", json={}), 403, "forbidden")
    response = client.post(f"{BASE}/airports/{MISSING_ID}/send-reminder", json={}, headers=bearer(boss))
    assert_error(response, 404, "not_found")
    deleted = mailable(data, deleted_at=NOW, deleted_by=boss)
    assert_error(remind(client, boss, deleted), 404, "not_found")  # a write on a deleted airport (B26)
    assert_error(remind(client, boss, airport, {"reason": "r" * 2001}), 422, "validation_failed")


def test_send_reminder_twice_queues_one(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    """B11: two clicks queue one reminder; ``reminders_sent`` moves once."""
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    cycle = awaiting(data, airport)
    assert remind(client, boss, airport).status_code == 202
    assert_error(remind(client, boss, airport), 409, "already_queued")
    db_session.refresh(cycle)
    assert cycle.reminders_sent == 1
    reminders = select(func.count()).where(OnboardingEmail.cycle_id == cycle.id, OnboardingEmail.kind == "reminder")
    assert db_session.scalar(reminders) == 1


def test_send_reminder_locks_airport_then_cycle_before_checks(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    awaiting(data, airport)
    statements = statements_of(db_session, lambda: remind(client, boss, airport))
    airport_lock = first_index(statements, r"FROM onboarding_airports WHERE onboarding_airports\.id = .* FOR UPDATE")
    cycle_lock = first_index(statements, r"FROM onboarding_cycles .* FOR UPDATE")
    assert airport_lock < cycle_lock < first_index(statements, r"FROM onboarding_emails")
