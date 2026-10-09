"""Group 11 — History read API (PRD API §15.1-§15.3, §25): list, airport timeline (F13), change-set detail, the §4.8
masking (B12), summary lines and ``restorable`` (B26)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.ids import new_id

from .conftest import bearer
from .factory import Data, recorder
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
ITEM_KEYS = {
    "id",
    "occurredAt",
    "actor",
    "source",
    "reason",
    "timeline",
    "related",
    "restoreOf",
    "fieldChangeCount",
    "actionCounts",
    "summary",
}
FIELD_CHANGE_KEYS = {
    "id",
    "entityType",
    "entityId",
    "entityLabel",
    "field",
    "action",
    "oldValue",
    "newValue",
    "isSensitive",
    "restorable",
}
BULLETS = "••••"


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Sets the clock (change sets take ``occurred_at`` from it)."""

    def set_now(value: datetime) -> None:
        monkeypatch.setattr(clock, "utcnow", lambda: value)

    set_now(NOW)
    return set_now


def admin_actor(user_id: str) -> Actor:
    return Actor(type="admin", user_id=user_id, name="Asha Rao", email="asha.rao@example.org", role="admin")


def items(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return response.json()["items"]


# --- GET /history (§15.1) -------------------------------------------------------------------------------------------


def test_list_shape_order_and_access_rule(
    client: TestClient, admin: str, data: Data, db_session: Session, now: Callable[[datetime], None]
) -> None:
    airport = data.airport(icao_code="VABB")
    first = recorder(db_session, admin_actor(admin), airport.id, reason="Fix")
    first.changed("onboarding_airports", airport.id, "VABB", "name", "Old", "New")
    now(NOW + timedelta(minutes=1))
    access = ChangeRecorder(db_session, module="onboarding", actor=admin_actor(admin), source="access")
    access.viewed("onboarding_recipients", new_id(), "VABB: recipient", "email")
    now(NOW + timedelta(minutes=2))
    second = recorder(db_session, SYSTEM, airport.id, source="system")
    second.changed("onboarding_airport_mailing", new_id(), "VABB: mailing", "pause_code", None, "no_to_recipient")
    data.commit()
    response = client.get(f"{BASE}/history", headers=bearer(admin))
    assert_headers(response)
    body = response.json()
    assert set(body) == {"items", "total", "page", "limit", "totalPages"}
    listed = body["items"]
    assert [item["id"] for item in listed] == [second.change_set_id, first.change_set_id]  # newest first, no access
    assert set(listed[0]) == ITEM_KEYS
    assert listed[1]["actor"] == {"type": "admin", "userId": admin, "name": "Asha Rao", "role": "admin"}
    assert listed[1]["timeline"] == {"type": "airport", "id": airport.id, "label": "VABB"}
    assert listed[1]["summary"] == ["VABB: name Old → New"]
    assert (listed[1]["reason"], listed[1]["fieldChangeCount"], listed[1]["related"]) == ("Fix", 1, None)
    assert listed[0]["actor"] == {"type": "system", "userId": None, "name": "system", "role": None}
    explicit = items(client.get(f"{BASE}/history", params={"source": "access,system"}, headers=bearer(admin)))
    assert [item["id"] for item in explicit] == [second.change_set_id, access.change_set_id]


def test_list_filters(client: TestClient, admin: str, boss: str, data: Data, db_session: Session, now) -> None:
    airport = data.airport()
    other = data.airport()
    recipient = data.recipient(airport)
    by_admin = recorder(db_session, admin_actor(admin), airport.id)
    by_admin.changed("onboarding_airports", airport.id, "A", "city", "X", "Y")
    now(NOW + timedelta(days=1))  # 2026-10-08 12:00 IST
    # F13: no timeline, but a field change of the airport's recipient.
    imported = ChangeRecorder(db_session, module="onboarding", actor=SYSTEM, source="excel_import")
    imported.changed("onboarding_recipients", recipient.id, "A: recipient", "designation", "apd", "other")
    imported.changed("onboarding_airports", other.id, "B", "city", "P", "Q")
    data.commit()

    def ids(**params) -> list[str]:
        return [item["id"] for item in items(client.get(f"{BASE}/history", params=params, headers=bearer(admin)))]

    assert ids(actorUserId=admin) == [by_admin.change_set_id]
    assert ids(actorType="system") == [imported.change_set_id]
    assert ids(source="excel_import") == [imported.change_set_id]
    assert ids(airportId=airport.id) == [imported.change_set_id, by_admin.change_set_id]
    assert ids(airportId=other.id) == [imported.change_set_id]
    assert ids(entityType="onboarding_recipients") == [imported.change_set_id]
    assert ids(occurredFrom="2026-10-08") == [imported.change_set_id]
    assert ids(occurredTo="2026-10-07") == [by_admin.change_set_id]
    assert ids(occurredFrom="2026-10-07", occurredTo="2026-10-08") == [imported.change_set_id, by_admin.change_set_id]
    page = client.get(f"{BASE}/history", params={"limit": 1, "page": 2}, headers=bearer(admin)).json()
    assert (page["total"], page["totalPages"], [i["id"] for i in page["items"]]) == (2, 2, [by_admin.change_set_id])


@pytest.mark.parametrize(
    "params, field",
    [
        ({"source": "admin_edit,typo"}, "source"),
        ({"actorType": "robot"}, "actorType"),
        ({"occurredFrom": "07/10/2026"}, "occurredFrom"),
        ({"airportId": "abc"}, "airportId"),
        ({"limit": 101}, "limit"),
    ],
)
def test_list_422(client: TestClient, admin: str, params: dict, field: str) -> None:
    body = assert_error(client.get(f"{BASE}/history", params=params, headers=bearer(admin)), 422, "validation_failed")
    assert [detail["field"] for detail in body["details"]] == [field]


def test_list_403_and_401(client: TestClient, admin: str, grant: Callable[..., None]) -> None:
    assert_error(client.get(f"{BASE}/history"), 403, "forbidden")
    expired = client.get(f"{BASE}/history", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    grant(admin, "onboarding.history.view", False)
    assert_error(client.get(f"{BASE}/history", headers=bearer(admin)), 403, "forbidden")


def test_only_the_onboarding_module(client: TestClient, admin: str, db_session: Session, now) -> None:
    core = ChangeRecorder(db_session, module="core", actor=SYSTEM, source="settings")
    core.added("core_settings", new_id(), "mailing.enabled", {"mailing.enabled": True})
    db_session.commit()
    assert items(client.get(f"{BASE}/history", params={"source": "settings"}, headers=bearer(admin))) == []
    assert_error(client.get(f"{BASE}/change-sets/{core.change_set_id}", headers=bearer(admin)), 404, "not_found")


# --- GET /airports/{id}/timeline (§15.2) ------------------------------------------------------------------------------


def test_timeline(client: TestClient, admin: str, boss: str, data: Data, db_session: Session, now) -> None:
    airport = data.airport(icao_code="VABB")
    other = data.airport()
    changes = recorder(db_session, admin_actor(admin), airport.id)
    changes.changed("onboarding_airports", airport.id, "VABB", "city", "X", "Y")
    elsewhere = recorder(db_session, admin_actor(admin), other.id)
    elsewhere.changed("onboarding_airports", other.id, "VOXX", "city", "X", "Y")
    data.commit()
    url = f"{BASE}/airports/{airport.id}/timeline"
    response = client.get(url, params={"airportId": other.id}, headers=bearer(admin))  # the path wins
    assert_headers(response)
    assert [item["id"] for item in items(response)] == [changes.change_set_id]
    assert_error(client.get(url), 403, "forbidden")
    assert_error(client.get(f"{BASE}/airports/{MISSING_ID}/timeline", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(url, params={"source": "nope"}, headers=bearer(admin)), 422, "validation_failed")
    airport.deleted_at, airport.deleted_by = NOW, boss
    data.commit()
    assert_error(client.get(url, headers=bearer(admin)), 404, "not_found")
    assert [item["id"] for item in items(client.get(url, headers=bearer(boss)))] == [changes.change_set_id]


# --- GET /change-sets/{id} (§15.3) ------------------------------------------------------------------------------------


def test_detail_masking_per_the_table(client: TestClient, admin: str, data: Data, db_session: Session, now) -> None:
    """B12: every sensitive history value is shown masked; excel_description → ••••."""
    airport = data.airport(icao_code="VABB")
    recipient = data.recipient(airport)
    changes = recorder(db_session, admin_actor(admin), airport.id)
    changes.changed("onboarding_airports", airport.id, "VABB", "excel_description", None, "Phone 98765 43210 of R K")
    changes.changed("onboarding_airports", airport.id, "VABB", "apd_email", "old.apd@example.org", "new.apd@example.in")
    label = "VABB: recipient"
    changes.changed("onboarding_recipients", recipient.id, label, "name", "Ravi Kumar", "Asha Rao")
    changes.changed("onboarding_recipients", recipient.id, label, "phone", "+91 98765 43210", None)
    changes.changed("onboarding_recipients", recipient.id, label, "designation", "apd", "other")
    set_label = "VABB: answers v2"
    set_id = new_id()
    changes.changed(
        "onboarding_answer_sets", set_id, set_label, "bank.bank_aai_ans.1.account_number", None, "123456789012"
    )
    changes.changed("onboarding_answer_sets", set_id, set_label, "bank.bank_aai_ans.1.ifsc", None, "SBIN0001234")
    changes.changed("onboarding_answer_sets", set_id, set_label, "bank.bank_aai_ans.1.bank_branch", None, "SBI Fort")
    changes.changed("onboarding_answer_sets", set_id, set_label, "contacts.gha.1.organization_name", None, "Ground Co")
    changes.changed("onboarding_answer_sets", set_id, set_label, "bank.bank_aai_ans.1.provider_reference", None, "PR-1")
    data.commit()
    response = client.get(f"{BASE}/change-sets/{changes.change_set_id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == ITEM_KEYS | {"fieldChanges"}
    assert all(set(change) == FIELD_CHANGE_KEYS for change in body["fieldChanges"])
    shown = [(c["field"], c["oldValue"], c["newValue"], c["isSensitive"]) for c in body["fieldChanges"]]
    assert shown == [
        ("excel_description", None, BULLETS, True),
        ("apd_email", "o•••@example.org", "n•••@example.in", True),
        ("name", "R•••• K••••", "A•••• R••••", True),
        ("phone", "••••10", None, True),
        ("designation", "apd", "other", False),
        ("bank.bank_aai_ans.1.account_number", None, "••••9012", True),
        ("bank.bank_aai_ans.1.ifsc", None, "SBIN0••••••", True),
        ("bank.bank_aai_ans.1.bank_branch", None, "SBI Fort", True),
        ("contacts.gha.1.organization_name", None, "Ground Co", True),
        ("bank.bank_aai_ans.1.provider_reference", None, BULLETS, True),
    ]
    # Summary: the first five rows, masked; a missing side is "—".
    assert body["summary"] == [
        "VABB: excel_description — → ••••",
        "VABB: apd_email o•••@example.org → n•••@example.in",
        "VABB: recipient: name R•••• K•••• → A•••• R••••",
        "VABB: recipient: phone ••••10 → —",
        "VABB: recipient: designation apd → other",
    ]
    assert body["fieldChangeCount"] == 10
    for secret in ("98765", "Kumar", "old.apd", "123456789012", "SBIN0001234", "PR-1", "Ravi"):
        assert secret not in response.text


def test_summary_line_without_a_field_and_the_airport_actor(
    client: TestClient, admin: str, data: Data, db_session: Session, now
) -> None:
    airport = data.airport(icao_code="VABB")
    answer_set = data.answer_set(airport, channel="hosted_form", parse_method="form")
    submission = recorder(
        db_session,
        Actor(type="airport"),
        airport.id,
        source="airport_submission",
        related=("answer_set", answer_set.id),
    )
    submission.added_record("onboarding_answer_sets", answer_set.id, "VABB: answer set", {"answers": 9})
    submission.added("onboarding_answer_sets", answer_set.id, "VABB: answer set", {"answers.ppr_mandatory": True})
    data.commit()
    body = client.get(f"{BASE}/change-sets/{submission.change_set_id}", headers=bearer(admin)).json()
    assert body["summary"] == ["VABB: answer set: added", "VABB: answer set: answers.ppr_mandatory — → true"]
    assert body["actor"] == {"type": "airport", "userId": None, "name": "Airport web form", "role": None}
    assert body["related"] == {"type": "answer_set", "id": answer_set.id}


def test_summary_has_at_most_five_lines(client: TestClient, admin: str, data: Data, db_session: Session, now) -> None:
    airport = data.airport(icao_code="VABB")
    changes = recorder(db_session, admin_actor(admin), airport.id)
    for index in range(7):
        changes.changed("onboarding_airports", airport.id, "VABB", f"city{index}", "a", "b")
    data.commit()
    [item] = items(client.get(f"{BASE}/history", headers=bearer(admin)))
    assert item["fieldChangeCount"] == 7
    assert item["summary"] == [f"VABB: city{index} a → b" for index in range(5)]


def test_detail_errors(client: TestClient, admin: str, grant: Callable[..., None]) -> None:
    assert_error(client.get(f"{BASE}/change-sets/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/change-sets/nope", headers=bearer(admin)), 400, "bad_request")
    assert_error(client.get(f"{BASE}/change-sets/{MISSING_ID}"), 403, "forbidden")
    grant(admin, "onboarding.history.view", False)
    assert_error(client.get(f"{BASE}/change-sets/{MISSING_ID}", headers=bearer(admin)), 403, "forbidden")


def test_detail_restorable_cases(client: TestClient, admin: str, data: Data, db_session: Session, now) -> None:
    """B26: restorable on changed rows of the business records and fields §15.5 allows; never on added / removed rows,
    icao_code, deleted_at / deleted_by, a recipient's email, a truncated value, answer sets, or viewed rows."""
    airport = data.airport(icao_code="VABB")
    with_iata = data.airport(iata_code="BOM")
    recipient = data.recipient(airport)
    mailing = data.mailing(airport)
    changes = recorder(db_session, admin_actor(admin), airport.id)
    rows = [
        ("onboarding_airports", airport.id, "name", "Old", "New"),
        ("onboarding_airports", airport.id, "icao_code", "VAAA", "VABB"),
        ("onboarding_airports", airport.id, "deleted_at", None, NOW),
        ("onboarding_airports", airport.id, "iata_code", "AAA", None),  # current NULL, old not NULL
        ("onboarding_airports", airport.id, "iata_code", None, "AAA"),  # old NULL
        ("onboarding_airports", with_iata.id, "iata_code", "AAA", "BOM"),  # current not NULL
        ("onboarding_recipients", recipient.id, "name", "Ravi Kumar", "Asha Rao"),
        ("onboarding_recipients", recipient.id, "email", "a@example.org", "b@example.org"),
        ("onboarding_recipients", recipient.id, "phone", "1" * 2000, "+91 1234 567"),  # truncated (DB §10.6 rule 4)
        ("onboarding_airport_mailing", mailing.id, "pause_code", "admin", None),
        ("onboarding_airport_mailing", mailing.id, "auto_mailing_enabled", True, False),
        ("onboarding_answer_sets", new_id(), "answers.ppr_mandatory", True, False),
    ]
    for entity_type, entity_id, field, old, new in rows:
        changes.changed(entity_type, entity_id, "label", field, old, new)
    changes.added("onboarding_recipients", recipient.id, "label", {"designation": "apd"})
    changes.viewed("onboarding_recipients", recipient.id, "label", "email")
    data.commit()
    body = client.get(f"{BASE}/change-sets/{changes.change_set_id}", headers=bearer(admin)).json()
    restorable = [(c["entityType"], c["field"], c["action"], c["restorable"]) for c in body["fieldChanges"]]
    assert restorable == [
        ("onboarding_airports", "name", "changed", True),
        ("onboarding_airports", "icao_code", "changed", False),
        ("onboarding_airports", "deleted_at", "changed", False),
        ("onboarding_airports", "iata_code", "changed", True),
        ("onboarding_airports", "iata_code", "changed", False),
        ("onboarding_airports", "iata_code", "changed", False),
        ("onboarding_recipients", "name", "changed", True),
        ("onboarding_recipients", "email", "changed", False),
        ("onboarding_recipients", "phone", "changed", False),
        ("onboarding_airport_mailing", "pause_code", "changed", True),
        ("onboarding_airport_mailing", "auto_mailing_enabled", "changed", True),
        ("onboarding_answer_sets", "answers.ppr_mandatory", "changed", False),
        ("onboarding_recipients", "designation", "added", False),
        ("onboarding_recipients", "email", "viewed", False),
    ]
    phone = body["fieldChanges"][8]
    assert phone["oldValue"] == "••••11"  # a truncated value is masked the same way
