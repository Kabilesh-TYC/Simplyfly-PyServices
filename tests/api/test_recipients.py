"""Group 4 — Recipients (PRD API §8, §25) and the rules after every recipient change (§8.8)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.modules.onboarding.models import OnboardingAirport

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, assert_sensitive_only_in_secrets, history

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
RECIPIENT_KEYS = {
    "id",
    "airportId",
    "name",
    "designation",
    "designationOther",
    "email",
    "phone",
    "mailRole",
    "doNotContact",
    "doNotContactReason",
    "bounce",
    "usable",
    "source",
    "sourceInboundEmailId",
    "createdAt",
    "updatedAt",
    "lockVersion",
    "deletedAt",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def recipients_url(airport: OnboardingAirport) -> str:
    return f"{BASE}/airports/{airport.id}/recipients"


def pause_of(data: Data, airport: OnboardingAirport) -> tuple:
    mailing = data.mailing(airport)
    data.session.refresh(mailing)
    return mailing.pause_code, mailing.paused_until, mailing.pause_source, mailing.pause_reason


NO_TO_PAUSE = ("no_to_recipient", None, "system", "No usable To recipient")
NOT_PAUSED = (None, None, None, None)


# --- GET /airports/{id}/recipients (§8.1) ---------------------------------------------------------------------------


def test_list_order_shape_and_deleted(client: TestClient, admin: str, data: Data, grant: Callable[..., None]) -> None:
    airport = data.airport()
    cc = data.recipient(airport, designation="terminal_manager")
    none = data.recipient(airport, designation="other", mail_role="none")
    to = data.recipient(airport)
    gone = data.recipient(airport, deleted_at=NOW, deleted_by=admin)
    response = client.get(recipients_url(airport), headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"items"}
    assert [item["id"] for item in body["items"]] == [to.id, cc.id, none.id]
    assert set(body["items"][0]) == RECIPIENT_KEYS
    assert body["items"][0]["bounce"] == {"bouncedAt": None, "reason": None, "count": 0}
    assert [item["usable"] for item in body["items"]] == [True, True, False]
    assert_error(
        client.get(recipients_url(airport), params={"deleted": "include"}, headers=bearer(admin)), 403, "forbidden"
    )
    grant(admin, "onboarding.records.delete")
    response = client.get(recipients_url(airport), params={"deleted": "include"}, headers=bearer(admin))
    assert gone.id in [item["id"] for item in response.json()["items"]]


def test_list_errors(client: TestClient, admin: str, boss: str, data: Data) -> None:
    airport = data.airport()
    assert_error(client.get(recipients_url(airport)), 403, "forbidden")
    expired = client.get(recipients_url(airport), headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    assert_error(client.get(f"{BASE}/airports/{MISSING_ID}/recipients", headers=bearer(admin)), 404, "not_found")
    assert_error(
        client.get(recipients_url(airport), params={"deleted": "all"}, headers=bearer(admin)), 422, "validation_failed"
    )
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    data.recipient(deleted)
    assert_error(client.get(recipients_url(deleted), headers=bearer(admin)), 404, "not_found")
    response = client.get(recipients_url(deleted), params={"deleted": "include"}, headers=bearer(boss))
    assert response.status_code == 200 and len(response.json()["items"]) == 1


# --- POST /airports/{id}/recipients (§8.2) --------------------------------------------------------------------------


def test_create_success_defaults_and_history(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    body = {"designation": "apd", "email": " Asha.Rao@Example.org ", "name": "Asha Rao", "phone": "+91 98765 43210"}
    response = client.post(recipients_url(airport), json=body, headers=bearer(boss))
    assert response.status_code == 201, response.text
    assert_headers(response)
    created = response.json()
    assert set(created) == RECIPIENT_KEYS  # no warnings key without a warning
    assert (created["email"], created["mailRole"], created["source"], created["usable"]) == (
        "Asha.Rao@Example.org",
        "to",
        "manual",
        True,
    )
    other = client.post(
        recipients_url(airport),
        json={"designation": "other", "designationOther": "Ops", "email": "o@example.org"},
        headers=bearer(boss),
    ).json()
    assert other["mailRole"] == "cc"
    change_sets = history(db_session, airport.id)
    assert len(change_sets) == 2
    change_set, changes = change_sets[0]
    assert change_set.source == "admin_edit"
    assert {c.action for c in changes} == {"added"}
    assert {c.field for c in changes if c.is_sensitive} == {"name", "email", "phone"}
    assert_sensitive_only_in_secrets(db_session, crypto, changes)


def test_create_warning_email_used_by_other_airport(client: TestClient, boss: str, data: Data) -> None:
    first = data.airport(icao_code="VOXX")
    data.recipient(first, email="shared@example.org")
    gone = data.airport(icao_code="VOYY", deleted_at=NOW, deleted_by=boss)  # deleted airports do not count
    data.recipient(gone, email="shared@example.org")
    airport = data.airport()
    response = client.post(
        recipients_url(airport), json={"designation": "apd", "email": "SHARED@example.org"}, headers=bearer(boss)
    )
    assert response.status_code == 201, response.text
    assert response.json()["warnings"] == [{"code": "email_used_by_other_airport", "icaoCodes": ["VOXX"]}]


def test_create_errors(client: TestClient, boss: str, admin: str, data: Data, grant: Callable[..., None]) -> None:
    airport = data.airport()
    data.recipient(airport, email="dup@example.org")
    url = recipients_url(airport)
    response = client.post(url, json={"designation": "apd", "email": "DUP@example.org"}, headers=bearer(boss))
    assert_error(response, 409, "recipient_exists")
    body = assert_error(
        client.post(url, json={"designation": "apd", "email": "bad@exa mple.org"}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert body["details"] == [{"field": "email", "message": "invalid email address"}]
    assert "exa mple" not in response.text + str(body)
    body = assert_error(
        client.post(url, json={"designation": "other", "email": "x@example.org"}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert body["details"] == [{"field": "designationOther", "message": "required when designation is other"}]
    missing = f"{BASE}/airports/{MISSING_ID}/recipients"
    assert_error(
        client.post(missing, json={"designation": "apd", "email": "x@example.org"}, headers=bearer(boss)),
        404,
        "not_found",
    )
    assert_error(
        client.post(url, json={"designation": "apd", "email": "x@example.org"}, headers=bearer(admin)), 403, "forbidden"
    )
    grant(admin, "onboarding.airports.edit")
    with_role = {"designation": "apd", "email": "x@example.org", "mailRole": "cc"}
    assert_error(client.post(url, json=with_role, headers=bearer(admin)), 403, "forbidden")
    assert (
        client.post(url, json={"designation": "apd", "email": "x@example.org"}, headers=bearer(admin)).status_code
        == 201
    )


# --- Recipient actions (§8.3-§8.7) -----------------------------------------------------------------------------------


def test_update_success_and_errors(client: TestClient, boss: str, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport)  # a usable To, so §8.8 changes nothing
    recipient = data.recipient(airport, designation="terminal_manager")
    url = f"{BASE}/recipients/{recipient.id}"
    response = client.patch(
        url,
        json={"lockVersion": 1, "designation": "apd", "phone": "044 1234 5678", "reason": "Promoted"},
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["designation"], body["mailRole"], body["phone"], body["lockVersion"]) == (
        "apd",
        "cc",
        "044 1234 5678",
        2,
    )
    [(change_set, changes)] = history(db_session, airport.id)
    assert change_set.reason == "Promoted"
    assert [(c.field, c.is_sensitive) for c in changes] == [("designation", False), ("phone", True)]
    body = assert_error(
        client.patch(url, json={"lockVersion": 2, "email": "n@example.org"}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert body["details"] == [{"field": "email", "message": "email cannot be changed"}]
    response = client.patch(url, json={"lockVersion": 2, "designation": "other"}, headers=bearer(boss))
    assert assert_error(response, 422, "validation_failed")["details"][0]["field"] == "designationOther"
    assert_error(client.patch(url, json={"lockVersion": 1, "name": "X"}, headers=bearer(boss)), 409, "stale")
    assert_error(client.patch(url, json={"lockVersion": 2, "name": "X"}, headers=bearer(admin)), 403, "forbidden")
    missing = f"{BASE}/recipients/{MISSING_ID}"
    assert_error(client.patch(missing, json={"lockVersion": 1, "name": "X"}, headers=bearer(boss)), 404, "not_found")


ACTIONS = [
    ("mail-role", {"mailRole": "cc"}),
    ("do-not-contact", {"doNotContact": True, "reason": "Asked not to be emailed"}),
    ("clear-bounce", {"reason": "Mailbox fixed"}),
    ("delete", {"reason": "Left the airport"}),
]


@pytest.mark.parametrize("action, body", ACTIONS)
def test_action_success_403_404_409_422(
    client: TestClient, boss: str, admin: str, data: Data, db_session: Session, action: str, body: dict
) -> None:
    airport = data.airport()
    data.recipient(airport)  # another usable To, so §8.8 changes nothing here
    recipient = data.recipient(airport, bounced_at=NOW, bounce_reason="550 mailbox unavailable", bounce_count=2)
    url = f"{BASE}/recipients/{recipient.id}/{action}"
    assert_error(client.post(url, json=body | {"lockVersion": 1}, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json=body | {"lockVersion": 9}, headers=bearer(boss)), 409, "stale")
    assert_error(client.post(url, json={"lockVersion": 1}, headers=bearer(boss)), 422, "validation_failed")
    missing = f"{BASE}/recipients/{MISSING_ID}/{action}"
    assert_error(client.post(missing, json=body | {"lockVersion": 1}, headers=bearer(boss)), 404, "not_found")
    response = client.post(url, json=body | {"lockVersion": 1}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    result = response.json()
    assert set(result) == RECIPIENT_KEYS and result["lockVersion"] == 2
    [(change_set, changes)] = history(db_session, airport.id)
    assert change_set.source == "admin_edit"
    assert {c.entity_type for c in changes} == {"onboarding_recipients"}
    if action == "mail-role":
        assert result["mailRole"] == "cc"
    elif action == "do-not-contact":
        assert (result["doNotContact"], result["doNotContactReason"]) == (True, "Asked not to be emailed")
    elif action == "clear-bounce":
        assert result["bounce"] == {"bouncedAt": None, "reason": None, "count": 2}
        assert_error(client.post(url, json=body | {"lockVersion": 2}, headers=bearer(boss)), 409, "wrong_state")
    else:
        assert result["deletedAt"] == "2026-10-07T06:30:00.000Z"
        assert_error(client.post(url, json=body | {"lockVersion": 2}, headers=bearer(boss)), 409, "wrong_state")


def test_do_not_contact_reason_rules(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    url = f"{BASE}/recipients/{recipient.id}/do-not-contact"
    body = assert_error(
        client.post(url, json={"lockVersion": 1, "doNotContact": True}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "reason", "message": "required when doNotContact is true"}]
    assert_error(
        client.post(url, json={"lockVersion": 1, "doNotContact": True, "reason": "r" * 256}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    client.post(url, json={"lockVersion": 1, "doNotContact": True, "reason": "No"}, headers=bearer(boss))
    off = client.post(url, json={"lockVersion": 2, "doNotContact": False}, headers=bearer(boss)).json()
    assert (off["doNotContact"], off["doNotContactReason"]) == (False, None)


@pytest.mark.parametrize(
    "method, path, body",
    [
        ("PATCH", "", {"name": "New Name"}),
        ("POST", "/mail-role", {"mailRole": "cc"}),
        ("POST", "/do-not-contact", {"doNotContact": True, "reason": "No"}),
        ("POST", "/clear-bounce", {"reason": "Fixed"}),
    ],
)
def test_actions_on_a_deleted_recipient_are_409_wrong_state(
    client: TestClient, boss: str, data: Data, db_session: Session, method: str, path: str, body: dict
) -> None:
    """B27: as §8.7, checked after the locks and before any change or the §8.8 rules."""
    airport = data.airport()  # no usable To: §8.8 would pause the airport if it ran
    recipient = data.recipient(airport, deleted_at=NOW, deleted_by=boss, bounced_at=NOW)
    response = client.request(
        method, f"{BASE}/recipients/{recipient.id}{path}", json=body | {"lockVersion": 1}, headers=bearer(boss)
    )
    assert_error(response, 409, "wrong_state")
    db_session.refresh(recipient)
    assert (recipient.lock_version, recipient.name, recipient.mail_role) == (1, "Test Person", "to")
    assert (recipient.do_not_contact, recipient.bounced_at) == (False, NOW)
    assert pause_of(data, airport) == NOT_PAUSED
    assert history(db_session, airport.id) == []


def test_recipient_of_a_deleted_airport_is_404(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(deleted_at=NOW, deleted_by=boss)
    recipient = data.recipient(airport)
    assert_error(
        client.patch(f"{BASE}/recipients/{recipient.id}", json={"lockVersion": 1, "name": "X"}, headers=bearer(boss)),
        404,
        "not_found",
    )
    for action, body in ACTIONS:
        response = client.post(
            f"{BASE}/recipients/{recipient.id}/{action}", json=body | {"lockVersion": 1}, headers=bearer(boss)
        )
        assert_error(response, 404, "not_found")
    response = client.post(
        recipients_url(airport), json={"designation": "apd", "email": "n@example.org"}, headers=bearer(boss)
    )
    assert_error(response, 404, "not_found")


# --- §8.8 ----------------------------------------------------------------------------------------------------------


def test_rule_2_pause_airport_when_the_last_to_goes(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    data.recipient(airport, designation="terminal_manager")  # a CC does not count
    response = client.post(
        f"{BASE}/recipients/{recipient.id}/mail-role", json={"mailRole": "cc", "lockVersion": 1}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert pause_of(data, airport) == NO_TO_PAUSE
    # Recorded in the same change set as the recipient change.
    [(_, changes)] = history(db_session, airport.id)
    assert [(c.entity_type, c.field) for c in changes] == [
        ("onboarding_recipients", "mail_role"),
        ("onboarding_airport_mailing", "pause_code"),
        ("onboarding_airport_mailing", "pause_source"),
        ("onboarding_airport_mailing", "pause_reason"),
    ]


def test_rule_2_use_cc_does_nothing(client: TestClient, boss: str, data: Data) -> None:
    data.setting("bounce.no_to_action", "use_cc")
    airport = data.airport()
    recipient = data.recipient(airport)
    client.post(
        f"{BASE}/recipients/{recipient.id}/delete", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss)
    )
    assert pause_of(data, airport) == NOT_PAUSED


@pytest.mark.parametrize(
    "airport_values",
    [{"is_active": False}, {"email_contactable": False, "not_contactable_reason": "No email"}],
)
def test_rule_2_only_for_active_contactable_airports(
    client: TestClient, boss: str, data: Data, airport_values: dict
) -> None:
    airport = data.airport(**airport_values)
    recipient = data.recipient(airport)
    client.post(
        f"{BASE}/recipients/{recipient.id}/delete", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss)
    )
    assert pause_of(data, airport) == NOT_PAUSED


def test_rule_2_keeps_an_existing_pause(client: TestClient, boss: str, data: Data) -> None:
    until = NOW + timedelta(days=3)
    airport = data.airport(
        mailing={"pause_code": "admin", "pause_source": "admin", "pause_reason": "Holiday", "paused_until": until}
    )
    recipient = data.recipient(airport)
    client.post(
        f"{BASE}/recipients/{recipient.id}/delete", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss)
    )
    assert pause_of(data, airport) == ("admin", until, "admin", "Holiday")


def test_rule_2_replaces_an_expired_dated_pause(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(
        mailing={"pause_code": "admin", "pause_source": "admin", "pause_reason": "Old", "paused_until": NOW}
    )
    recipient = data.recipient(airport)
    client.post(
        f"{BASE}/recipients/{recipient.id}/delete", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss)
    )
    assert pause_of(data, airport) == NO_TO_PAUSE


def test_rule_3_auto_lift_of_the_no_to_recipient_pause(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport(
        mailing=dict(zip(("pause_code", "paused_until", "pause_source", "pause_reason"), NO_TO_PAUSE, strict=True))
    )
    response = client.post(
        recipients_url(airport), json={"designation": "apd", "email": "n@example.org"}, headers=bearer(boss)
    )
    assert response.status_code == 201, response.text
    assert pause_of(data, airport) == NOT_PAUSED
    [(_, changes)] = history(db_session, airport.id)
    lifted = [(c.field, c.old_value, c.new_value) for c in changes if c.entity_type == "onboarding_airport_mailing"]
    assert lifted == [
        ("pause_code", "no_to_recipient", None),
        ("pause_source", "system", None),
        ("pause_reason", "No usable To recipient", None),
    ]


@pytest.mark.parametrize("code", ["admin", "restored", "no_response"])
def test_rule_3_never_lifts_other_pauses(client: TestClient, boss: str, data: Data, code: str) -> None:
    airport = data.airport(mailing={"pause_code": code, "pause_source": "system", "pause_reason": "Kept"})
    client.post(recipients_url(airport), json={"designation": "apd", "email": "n@example.org"}, headers=bearer(boss))
    assert pause_of(data, airport) == (code, None, "system", "Kept")


def test_rule_3_after_clear_bounce(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(
        mailing=dict(zip(("pause_code", "paused_until", "pause_source", "pause_reason"), NO_TO_PAUSE, strict=True))
    )
    recipient = data.recipient(airport, bounced_at=NOW, bounce_count=1)
    response = client.post(
        f"{BASE}/recipients/{recipient.id}/clear-bounce",
        json={"reason": "Fixed", "lockVersion": 1},
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    assert pause_of(data, airport) == NOT_PAUSED


def test_rule_4_queued_emails_are_not_changed(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    cycle = data.cycle(airport)
    email = data.email(airport, cycle, status="queued")
    client.post(
        f"{BASE}/recipients/{recipient.id}/delete", json={"reason": "x", "lockVersion": 1}, headers=bearer(boss)
    )
    data.session.refresh(email)
    assert (email.status, email.lock_version) == ("queued", 1)
