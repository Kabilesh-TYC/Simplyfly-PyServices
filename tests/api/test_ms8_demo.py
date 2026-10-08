"""The MS8 demo, end to end (PRD API §27): a superadmin restores a field of an airport; grants ``bank.reveal`` to an
admin, who can then reveal a sensitive history value; changes a setting; and an admin holding ``history.restore``
cannot restore that settings change (403 ``superadmin_required``, B2) but can restore an airport field (A27)."""

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.models.core import CoreChangeSet, CoreFieldChange
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingRecipient

from .conftest import bearer
from .factory import Data

BASE = "/api/v1/onboarding"


def newest(db_session: Session, **where) -> CoreChangeSet:
    db_session.expire_all()
    query = select(CoreChangeSet).order_by(CoreChangeSet.id.desc()).limit(1)
    for name, value in where.items():
        query = query.where(getattr(CoreChangeSet, name) == value)
    return db_session.scalars(query).one()


def field_change(db_session: Session, change_set_id: str, field: str) -> str:
    return db_session.scalars(
        select(CoreFieldChange.id).where(CoreFieldChange.change_set_id == change_set_id, CoreFieldChange.field == field)
    ).one()


def test_ms8_demo(client: TestClient, boss: str, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VABB", name="Demo Test Airport")
    recipient = data.recipient(airport, name="Ravi Kumar")

    # 1. A wrong edit, then a restore of that field (preview first: nothing saved).
    response = client.patch(
        f"{BASE}/airports/{airport.id}", json={"lockVersion": 1, "name": "Wrong Name"}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    edit = newest(db_session, timeline_id=airport.id)
    body = {"fieldChangeIds": [field_change(db_session, edit.id, "name")], "expectedLockVersion": 2, "reason": "Typo"}
    preview = client.post(f"{BASE}/restore/preview", json=body, headers=bearer(boss))
    assert preview.json()["fields"] == [{"field": "name", "current": "Wrong Name", "restored": "Demo Test Airport"}]
    restored = client.post(f"{BASE}/restore", json=body, headers=bearer(boss))
    assert restored.status_code == 200, restored.text
    db_session.expire_all()
    assert db_session.get(OnboardingAirport, airport.id).name == "Demo Test Airport"
    timeline = client.get(f"{BASE}/airports/{airport.id}/timeline", headers=bearer(boss)).json()["items"]
    assert (timeline[0]["source"], timeline[0]["restoreOf"]) == ("restore", edit.id)

    # 2. A sensitive change: the admin cannot reveal it until a superadmin grants bank.reveal.
    lock = db_session.get(OnboardingRecipient, recipient.id).lock_version
    response = client.patch(
        f"{BASE}/recipients/{recipient.id}", json={"lockVersion": lock, "name": "Asha Rao"}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    name_change = field_change(db_session, newest(db_session, timeline_id=airport.id).id, "name")
    url = f"{BASE}/field-changes/{name_change}/reveal"
    assert client.post(url, json={"which": "old"}, headers=bearer(admin)).status_code == 403
    grant = {"changes": [{"key": "bank.reveal", "allowed": True, "lockVersion": None}], "reason": "Bank review"}
    granted = client.patch(f"{BASE}/admins/{admin}/permissions", json=grant, headers=bearer(boss))
    assert granted.status_code == 200, granted.text
    revealed = client.post(url, json={"which": "old"}, headers=bearer(admin))
    assert revealed.status_code == 200, revealed.text
    assert revealed.json() == {"value": "Ravi Kumar", "truncated": False, "hideAfterSeconds": 30}

    # 3. A setting changed by the superadmin.
    change = {"changes": [{"key": "mailing.daily_limit", "value": 80, "lockVersion": None}], "reason": "Warm-up"}
    changed = client.patch(f"{BASE}/settings", json=change, headers=bearer(boss))
    assert changed.status_code == 200, changed.text
    setting_change = field_change(db_session, newest(db_session, source="settings").id, "mailing.daily_limit")

    # 4. An admin with history.restore: the settings change needs a superadmin (B2); an airport field does not (A27).
    grant = {"changes": [{"key": "history.restore", "allowed": True, "lockVersion": None}], "reason": "Cover"}
    assert client.patch(f"{BASE}/admins/{admin}/permissions", json=grant, headers=bearer(boss)).status_code == 200
    body = {"fieldChangeIds": [setting_change], "expectedLockVersion": None, "reason": "Back to 150"}
    refused = client.post(f"{BASE}/restore", json=body, headers=bearer(admin))
    assert (refused.status_code, refused.json()["code"]) == (403, "superadmin_required")
    response = client.patch(
        f"{BASE}/airports/{airport.id}", json={"lockVersion": 3, "city": "Wrong City"}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    city = field_change(db_session, newest(db_session, timeline_id=airport.id).id, "city")
    body = {"fieldChangeIds": [city], "expectedLockVersion": 4, "reason": "Wrong city"}
    assert client.post(f"{BASE}/restore", json=body, headers=bearer(admin)).status_code == 200
    db_session.expire_all()
    assert db_session.get(OnboardingAirport, airport.id).city == "Test City"
