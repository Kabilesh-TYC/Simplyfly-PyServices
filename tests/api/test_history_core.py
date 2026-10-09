"""MS8 follow-ups (B42, PRD API §15.1, §15.3, §15.4): module ``core`` change sets (settings, permissions,
superadmins) for confirmed superadmins only; an override row that is gone is not restorable."""

from collections.abc import Callable

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.models.core import CoreAdminPermission, CoreChangeSet

from .conftest import bearer
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"


def newest_core(db_session: Session, source: str) -> CoreChangeSet:
    db_session.expire_all()
    return db_session.scalars(
        select(CoreChangeSet)
        .where(CoreChangeSet.module == "core", CoreChangeSet.source == source)
        .order_by(CoreChangeSet.id.desc())
        .limit(1)
    ).one()


def test_history_module_core(client: TestClient, boss: str, admin: str, db_session: Session) -> None:
    change = {"changes": [{"key": "mailing.daily_limit", "value": 80, "lockVersion": None}], "reason": "Warm-up"}
    assert client.patch(f"{BASE}/settings", json=change, headers=bearer(boss)).status_code == 200
    settings_change = newest_core(db_session, "settings")

    response = client.get(f"{BASE}/history?module=core", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    [item] = response.json()["items"]
    assert (item["id"], item["source"], item["reason"]) == (settings_change.id, "settings", "Warm-up")
    assert item["summary"] == ["mailing.daily_limit: mailing.daily_limit — → 80"]
    onboarding = client.get(f"{BASE}/history", headers=bearer(boss)).json()["items"]
    assert settings_change.id not in {row["id"] for row in onboarding}  # module onboarding by default
    assert client.get(f"{BASE}/history?module=core&source=settings", headers=bearer(boss)).json()["total"] == 1
    assert client.get(f"{BASE}/history?module=core&source=permissions", headers=bearer(boss)).json()["total"] == 0

    # An admin with history.view: 403 superadmin_required; detail and reveal 404 (§15.3, §15.4).
    assert_error(client.get(f"{BASE}/history?module=core", headers=bearer(admin)), 403, "superadmin_required")
    assert_error(client.get(f"{BASE}/change-sets/{settings_change.id}", headers=bearer(admin)), 404, "not_found")
    detail = client.get(f"{BASE}/change-sets/{settings_change.id}", headers=bearer(boss))
    assert detail.status_code == 200, detail.text
    [field_change] = detail.json()["fieldChanges"]
    assert (field_change["entityType"], field_change["action"], field_change["restorable"]) == (
        "core_settings",
        "added",
        True,
    )
    body = assert_error(client.get(f"{BASE}/history?module=other", headers=bearer(boss)), 422, "validation_failed")
    assert [detail["field"] for detail in body["details"]] == ["module"]


def test_removed_override_not_restorable(
    client: TestClient, boss: str, admin: str, db_session: Session, node_admins: Callable
) -> None:
    grant = {"changes": [{"key": "bank.reveal", "allowed": True, "lockVersion": None}], "reason": "Bank review"}
    assert client.patch(f"{BASE}/admins/{admin}/permissions", json=grant, headers=bearer(boss)).status_code == 200
    granted = newest_core(db_session, "permissions")

    def restorable() -> bool:
        detail = client.get(f"{BASE}/change-sets/{granted.id}", headers=bearer(boss)).json()
        [row] = [fc for fc in detail["fieldChanges"] if fc["entityType"] == "core_admin_permissions"]
        return row["restorable"]

    assert restorable() is True  # the override row exists
    row = db_session.scalars(select(CoreAdminPermission).where(CoreAdminPermission.admin_user_id == admin)).one()
    remove = {"changes": [{"key": "bank.reveal", "allowed": None, "lockVersion": row.lock_version}], "reason": "Done"}
    response = client.patch(f"{BASE}/admins/{admin}/permissions", json=remove, headers=bearer(boss))
    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.scalars(select(CoreAdminPermission).where(CoreAdminPermission.admin_user_id == admin)).all() == []
    assert restorable() is False  # B42: the admin is known only from the row
