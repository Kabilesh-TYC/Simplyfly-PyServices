"""Reveal of a sensitive history value and the bank access log (PRD API §15.4, §15.6, B12, §25). Invented values only:
example.com / example.org addresses and fake numbers."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange
from pyservices.modules.onboarding.models import OnboardingAttachment

from .conftest import bearer
from .factory import Data, recorder
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
ITEM_KEYS = {"id", "occurredAt", "actor", "airport", "what", "entityId", "field", "rowCount"}


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    def set_now(value: datetime) -> None:
        monkeypatch.setattr(clock, "utcnow", lambda: value)

    set_now(NOW)
    return set_now


def admin_actor(user_id: str, name: str = "Asha Rao") -> Actor:
    return Actor(type="admin", user_id=user_id, name=name, email="asha.rao@example.org", role="admin")


def reveal(client: TestClient, user: str, field_change_id: str, which: str = "old"):
    return client.post(f"{BASE}/field-changes/{field_change_id}/reveal", json={"which": which}, headers=bearer(user))


def access_sets(db_session: Session) -> list[CoreChangeSet]:
    db_session.expire_all()
    return list(
        db_session.scalars(select(CoreChangeSet).where(CoreChangeSet.source == "access").order_by(CoreChangeSet.id))
    )


# --- §15.4 POST /field-changes/{id}/reveal ----------------------------------------------------------------------------


def test_reveal_old_and_new_with_the_access_row(
    client: TestClient, admin: str, grant: Callable, data: Data, db_session: Session, now
) -> None:
    grant(admin, "onboarding.bank.reveal")
    airport = data.airport(icao_code="VABB")
    recipient = data.recipient(airport)
    changes = recorder(db_session, admin_actor(admin), airport.id)
    changes.changed("onboarding_recipients", recipient.id, "VABB: recipient", "phone", "+91 98765 43210", None)
    changes.changed("onboarding_recipients", recipient.id, "VABB: recipient", "name", "Ravi Kumar", "Asha Rao")
    data.commit()
    phone, name = db_session.scalars(
        select(CoreFieldChange.id)
        .where(CoreFieldChange.change_set_id == changes.change_set_id)
        .order_by(CoreFieldChange.id)
    ).all()
    response = reveal(client, admin, name, "old")
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {"value": "Ravi Kumar", "truncated": False, "hideAfterSeconds": 30}
    assert reveal(client, admin, name, "new").json()["value"] == "Asha Rao"
    assert reveal(client, admin, phone, "new").json() == {"value": None, "truncated": False, "hideAfterSeconds": 30}
    first, second, third = access_sets(db_session)
    assert (first.actor_user_id, first.timeline_type, first.timeline_id) == (admin, "airport", airport.id)
    rows = db_session.scalars(select(CoreFieldChange).where(CoreFieldChange.change_set_id == first.id)).all()
    assert [(r.entity_type, r.entity_id, r.entity_label, r.field, r.action) for r in rows] == [
        ("core_field_changes", name, "VABB: recipient", "old_value", "viewed")
    ]
    assert rows[0].old_value is None and rows[0].new_value is None  # never the value


def test_reveal_truncated_value(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    changes = recorder(db_session, SYSTEM, airport.id, source="system")
    changes.changed("onboarding_recipients", recipient.id, "label", "name", "N" * 3000, "Asha Rao")
    data.commit()
    [row] = db_session.scalars(
        select(CoreFieldChange.id).where(CoreFieldChange.change_set_id == changes.change_set_id)
    ).all()
    body = reveal(client, boss, row, "old").json()
    assert body["truncated"] is True and set(body["value"]) == {"N"} and 0 < len(body["value"]) < 3000
    assert reveal(client, boss, row, "new").json()["truncated"] is False


def test_reveal_errors(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, grant: Callable[..., None]
) -> None:
    airport = data.airport()
    changes = recorder(db_session, SYSTEM, airport.id, source="system")
    changes.changed("onboarding_airports", airport.id, "label", "city", "Old City", "Test City")
    core = ChangeRecorder(db_session, module="core", actor=SYSTEM, source="settings")
    core.added("core_settings", new_id(), "mailing.enabled", {"mailing.enabled": True})
    data.commit()
    city = db_session.scalars(
        select(CoreFieldChange.id).where(CoreFieldChange.change_set_id == changes.change_set_id)
    ).one()
    other_module = db_session.scalars(
        select(CoreFieldChange.id).where(CoreFieldChange.change_set_id == core.change_set_id)
    ).one()
    body = assert_error(reveal(client, boss, city), 422, "validation_failed")  # not sensitive
    assert body["details"] == [{"field": "id", "message": "only a sensitive value is revealed"}]
    assert_error(reveal(client, admin, city), 403, "forbidden")  # bank.reveal is off by default
    assert_error(reveal(client, boss, MISSING_ID), 404, "not_found")
    # B42: a module "core" field change exists for confirmed superadmins only (and none of it is sensitive).
    assert_error(reveal(client, boss, other_module), 422, "validation_failed")
    grant(admin, "onboarding.bank.reveal")
    assert_error(reveal(client, admin, other_module), 404, "not_found")
    assert_error(reveal(client, boss, city, "both"), 422, "validation_failed")
    assert_error(client.post(f"{BASE}/field-changes/{city}/reveal", json={"which": "old"}), 403, "forbidden")
    expired = client.post(
        f"{BASE}/field-changes/{city}/reveal", json={"which": "old"}, headers=bearer(boss, expires_in=-10)
    )
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    assert access_sets(db_session) == []


# --- §15.6 GET /history/bank-access -----------------------------------------------------------------------------------


def bank_attachment(data: Data, db_session: Session, airport, question_key: str) -> str:
    answer_set = data.answer_set(airport)
    file = data.attachment(answer_set)
    attachment = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.file_id == file.id)).one()
    attachment.question_key = question_key
    data.commit()
    return attachment.id


def test_bank_access_log_kinds_filters_never_values(
    client: TestClient, admin: str, boss: str, grant: Callable, data: Data, db_session: Session, now
) -> None:
    grant(admin, "onboarding.bank_access_log.view")
    airport = data.airport(icao_code="VABB", name="Test Airport")
    other = data.airport(icao_code="VOXX")
    bank_file = bank_attachment(data, db_session, airport, "bank_aai_ans")
    slot_file = bank_attachment(data, db_session, airport, "slot_format")
    ids = {name: new_id() for name in ("account", "validation", "reply", "field_change")}

    def access(actor: Actor, airport_id: str | None, call: Callable[[ChangeRecorder], None]) -> str:
        timeline = ("airport", airport_id) if airport_id is not None else None
        changes = ChangeRecorder(db_session, module="onboarding", actor=actor, source="access", timeline=timeline)
        call(changes)
        return changes.change_set_id

    by_admin, by_boss = admin_actor(admin), admin_actor(boss, "Mira Sen")
    made = {
        "bank_reveal": access(
            by_admin, airport.id, lambda r: r.viewed("onboarding_answer_bank_accounts", ids["account"], "VABB", "ifsc")
        ),
        "validation_reveal": access(
            by_admin,
            airport.id,
            lambda r: r.viewed("onboarding_bank_validations", ids["validation"], "VABB", "name_at_bank"),
        ),
        "attachment_download": access(
            by_admin, airport.id, lambda r: r.viewed("onboarding_attachments", bank_file, "VABB", "download")
        ),
        "reply_body": access(
            by_boss, other.id, lambda r: r.viewed("onboarding_inbound_emails", ids["reply"], "VOXX", "body")
        ),
        "reply_raw": access(by_boss, None, lambda r: r.viewed("onboarding_inbound_emails", ids["reply"], None, "raw")),
        "history_reveal": access(
            by_boss, airport.id, lambda r: r.viewed("core_field_changes", ids["field_change"], "VABB", "old_value")
        ),
    }
    now(NOW + timedelta(days=1))  # 2026-10-08 12:00 IST
    made["bank_export"] = access(
        by_boss,
        None,
        lambda r: r.exported(
            "export", new_id(), None, {"what": "bank_export", "rowCount": 12, "airportIds": [airport.id]}
        ),
    )
    # Not bank data: a recipient's address, a slot-format attachment, a masked export.
    access(by_admin, airport.id, lambda r: r.viewed("onboarding_recipients", new_id(), "VABB", "email"))
    access(by_admin, airport.id, lambda r: r.viewed("onboarding_attachments", slot_file, "VABB", "download"))
    access(by_admin, None, lambda r: r.exported("export", new_id(), None, {"dataset": "answers", "rowCount": 3}))
    data.commit()

    response = client.get(f"{BASE}/history/bank-access", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (7, 1, 50, 1)
    items = body["items"]
    assert all(set(item) == ITEM_KEYS for item in items)
    assert items[0]["what"] == "bank_export"  # newest first
    by_what = {item["what"]: item for item in items}
    assert set(by_what) == set(made)
    assert {what: item["id"] for what, item in by_what.items()} == made
    assert by_what["bank_reveal"] == {
        "id": made["bank_reveal"],
        "occurredAt": "2026-10-07T06:30:00.000Z",
        "actor": {"type": "admin", "userId": admin, "name": "Asha Rao", "role": "admin"},
        "airport": {"id": airport.id, "icaoCode": "VABB", "name": "Test Airport"},
        "what": "bank_reveal",
        "entityId": ids["account"],
        "field": "ifsc",
        "rowCount": None,
    }
    assert (by_what["attachment_download"]["entityId"], by_what["attachment_download"]["field"]) == (
        bank_file,
        "download",
    )
    assert (by_what["reply_body"]["airport"]["icaoCode"], by_what["reply_raw"]["airport"]) == ("VOXX", None)
    assert (by_what["bank_export"]["rowCount"], by_what["bank_export"]["field"]) == (12, None)
    assert by_what["history_reveal"]["field"] == "old_value"

    def whats(**params) -> list[str]:
        result = client.get(f"{BASE}/history/bank-access", params=params, headers=bearer(admin))
        assert result.status_code == 200, result.text
        return sorted(item["what"] for item in result.json()["items"])

    assert whats(actorUserId=boss) == ["bank_export", "history_reveal", "reply_body", "reply_raw"]
    assert whats(airportId=airport.id) == ["attachment_download", "bank_reveal", "history_reveal", "validation_reveal"]
    assert whats(occurredFrom="2026-10-08") == ["bank_export"]
    assert len(whats(occurredTo="2026-10-07")) == 6
    paged = client.get(f"{BASE}/history/bank-access", params={"limit": 2, "page": 4}, headers=bearer(admin)).json()
    assert (paged["totalPages"], len(paged["items"])) == (4, 1)


def test_bank_access_log_errors(client: TestClient, admin: str, boss: str) -> None:
    assert_error(client.get(f"{BASE}/history/bank-access", headers=bearer(admin)), 403, "forbidden")  # off by default
    assert_error(client.get(f"{BASE}/history/bank-access"), 403, "forbidden")
    expired = client.get(f"{BASE}/history/bank-access", headers=bearer(boss, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    for params in ({"airportId": "abc"}, {"occurredFrom": "07/10/2026"}, {"limit": 0}):
        response = client.get(f"{BASE}/history/bank-access", params=params, headers=bearer(boss))
        assert_error(response, 422, "validation_failed")
    assert client.get(f"{BASE}/history/bank-access", headers=bearer(boss)).json()["items"] == []
