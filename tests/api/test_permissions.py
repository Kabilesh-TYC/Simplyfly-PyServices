"""Group 12 — Permissions and superadmins (PRD API §16, DB §10.7, §10.9, §12, §25): catalogue, defaults, admins and
their overrides (the three lockVersion mismatch cases), superadmin confirm / revoke, flagged rows."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import (
    CoreAdminPermission,
    CoreChangeSet,
    CoreFieldChange,
    CorePermissionDefault,
    CoreSuperadmin,
)
from pyservices.modules.onboarding.permission_defs import ONBOARDING_PERMISSIONS

from .conftest import bearer
from .test_airports import assert_error, assert_headers

# Defaults, sources and the catalogue are checked against the real values: no `view` default row here (B44).
pytestmark = pytest.mark.without_view_default

BASE = "/api/v1/onboarding"
KEYS = [definition.key for definition in ONBOARDING_PERMISSIONS]
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
SUPERADMIN_KEYS = {
    "userId",
    "name",
    "active",
    "reason",
    "nodeRole",
    "flagged",
    "updatedAt",
    "updatedBy",
    "lockVersion",
}


def change_sets(db_session: Session, source: str) -> list[CoreChangeSet]:
    db_session.expire_all()
    return list(
        db_session.scalars(select(CoreChangeSet).where(CoreChangeSet.source == source).order_by(CoreChangeSet.id))
    )


def rows_of(db_session: Session, change_set: CoreChangeSet) -> list[tuple]:
    rows = db_session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set.id).order_by(CoreFieldChange.id)
    ).all()
    return [(row.entity_type, row.field, row.action, row.old_value, row.new_value) for row in rows]


def overrides(db_session: Session, user_id: str) -> dict[str, CoreAdminPermission]:
    db_session.expire_all()
    rows = db_session.scalars(select(CoreAdminPermission).where(CoreAdminPermission.admin_user_id == user_id))
    return {row.permission_key.removeprefix("onboarding."): row for row in rows}


def body(*changes: dict, reason: str = "Grant for the bank review") -> dict:
    return {"changes": list(changes), "reason": reason}


# --- GET /permissions/catalog -----------------------------------------------------------------------------------------


def test_catalog_in_db_order(client: TestClient, boss: str, admin: str) -> None:
    response = client.get(f"{BASE}/permissions/catalog", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = response.json()["items"]
    assert [item["key"] for item in items] == KEYS and len(items) == 20
    assert not any(item["alwaysOn"] for item in items)  # §16 (B44)
    assert items[0] == {
        "key": "view",
        "label": "View onboarding data",
        "description": "View onboarding data",
        "adminDefault": False,
        "alwaysOn": False,
        "group": "general",
    }
    assert_error(client.get(f"{BASE}/permissions/catalog", headers=bearer(admin)), 403, "forbidden")
    assert_error(client.get(f"{BASE}/permissions/catalog"), 403, "forbidden")
    expired = client.get(f"{BASE}/permissions/catalog", headers=bearer(boss, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


# --- Defaults ---------------------------------------------------------------------------------------------------------


def test_defaults_get_and_patch(client: TestClient, boss: str, admin: str, db_session: Session) -> None:
    response = client.get(f"{BASE}/permissions/defaults", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = {item["key"]: item for item in response.json()["items"]}
    assert list(items) == KEYS
    assert items["bank.reveal"] == {"key": "bank.reveal", "allowed": False, "source": "code", "lockVersion": None}
    assert_error(client.get(f"{BASE}/permissions/defaults", headers=bearer(admin)), 403, "forbidden")

    url = f"{BASE}/permissions/defaults"
    response = client.patch(
        url, json=body({"key": "bank.reveal", "allowed": True, "lockVersion": None}), headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    item = {i["key"]: i for i in response.json()["items"]}["bank.reveal"]
    assert item == {"key": "bank.reveal", "allowed": True, "source": "database", "lockVersion": 1}
    [added] = change_sets(db_session, "permissions")
    assert (added.module, added.actor_user_id, added.reason) == ("core", boss, "Grant for the bank review")
    assert rows_of(db_session, added) == [("core_permission_defaults", "onboarding.bank.reveal", "added", None, True)]
    response = client.patch(
        url, json=body({"key": "bank.reveal", "allowed": False, "lockVersion": 1}), headers=bearer(boss)
    )
    assert {i["key"]: i for i in response.json()["items"]}["bank.reveal"]["lockVersion"] == 2
    # null deletes the row: the code default applies again.
    response = client.patch(
        url, json=body({"key": "bank.reveal", "allowed": None, "lockVersion": 2}), headers=bearer(boss)
    )
    assert {i["key"]: i for i in response.json()["items"]}["bank.reveal"] == item | {
        "allowed": False,
        "source": "code",
        "lockVersion": None,
    }
    actions = [rows_of(db_session, cs)[0][2:] for cs in change_sets(db_session, "permissions")]
    assert actions == [("added", None, True), ("changed", True, False), ("removed", False, None)]


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"key": "nope.key", "allowed": True, "lockVersion": None}, 422, "validation_failed"),
        ({"key": "onboarding.bank.reveal", "allowed": True, "lockVersion": None}, 422, "validation_failed"),
        ({"key": "bank.reveal", "allowed": True, "lockVersion": 3}, 409, "stale"),  # no row, a number
    ],
)
def test_defaults_errors(
    client: TestClient, boss: str, db_session: Session, change: dict, status: int, code: str
) -> None:
    ok = {"key": "data.export", "allowed": True, "lockVersion": None}
    response = client.patch(f"{BASE}/permissions/defaults", json=body(ok, change), headers=bearer(boss))
    assert_error(response, status, code)
    db_session.expire_all()
    assert db_session.scalars(select(CorePermissionDefault)).all() == []  # all-or-nothing
    assert change_sets(db_session, "permissions") == []


# --- Admins -----------------------------------------------------------------------------------------------------------


def test_admins_list(
    client: TestClient,
    boss: str,
    admin: str,
    node_admins: Callable[..., str],
    grant: Callable[..., None],
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = node_admins(role="admin", first_name="Ravi", last_name="Iyer", email="ravi.iyer@example.org")
    node_admins(role="admin", first_name="Gone", last_name="Admin", deleted_at=NOW)  # not live
    node_admins(role="user", first_name="Plain", last_name="User")  # not an admin
    grant(admin, "onboarding.bank.reveal")
    grant(admin, "onboarding.data.export", False)
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)
    actor = Actor(type="admin", user_id=admin, name="Asha Rao", role="admin")
    ChangeRecorder(db_session, module="onboarding", actor=actor, source="access").viewed(
        "onboarding_recipients", new_id(), "VXXX: recipient", "email"
    )
    db_session.commit()
    response = client.get(f"{BASE}/admins", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    listed = {item["userId"]: item for item in response.json()["items"]}
    assert {admin, boss, other} <= set(listed) and not any(item["name"] == "Gone Admin" for item in listed.values())
    assert not any(item["name"] == "Plain User" for item in listed.values())
    assert listed[admin] == {
        "userId": admin,
        "name": "Asha Rao",
        "email": "asha.rao@example.org",
        "nodeRole": "admin",
        "role": "admin",
        "superadminConfirmed": False,
        "overrideCount": 2,
        "lastActivityAt": "2026-10-07T06:30:00.000Z",
    }
    assert (listed[boss]["role"], listed[boss]["superadminConfirmed"], listed[boss]["lastActivityAt"]) == (
        "superadmin",
        True,
        None,
    )
    by_name = client.get(f"{BASE}/admins", params={"q": "IYER"}, headers=bearer(boss)).json()["items"]
    assert [item["userId"] for item in by_name] == [other]
    by_email = client.get(f"{BASE}/admins", params={"q": "asha.rao@"}, headers=bearer(boss)).json()["items"]
    assert [item["userId"] for item in by_email] == [admin]
    assert_error(client.get(f"{BASE}/admins", headers=bearer(admin)), 403, "forbidden")
    long_q = client.get(f"{BASE}/admins", params={"q": "x" * 255}, headers=bearer(boss))
    assert_error(long_q, 422, "validation_failed")


def test_admin_permissions_get(
    client: TestClient, boss: str, admin: str, grant: Callable[..., None], db_session: Session
) -> None:
    grant(admin, "onboarding.bank.reveal")
    db_session.add(
        CorePermissionDefault(id=new_id(), module="onboarding", permission_key="onboarding.data.export", allowed=True)
    )
    db_session.commit()
    response = client.get(f"{BASE}/admins/{admin}/permissions", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    payload = response.json()
    assert (payload["userId"], payload["role"]) == (admin, "admin")
    items = {item["key"]: item for item in payload["items"]}
    assert list(items) == KEYS
    assert items["view"] == {"key": "view", "allowed": False, "source": "code", "lockVersion": None}
    assert items["bank.reveal"] == {"key": "bank.reveal", "allowed": True, "source": "admin", "lockVersion": 1}
    assert items["data.export"] == {"key": "data.export", "allowed": True, "source": "default", "lockVersion": None}
    assert items["history.restore"] == {
        "key": "history.restore",
        "allowed": False,
        "source": "code",
        "lockVersion": None,
    }
    boss_view = client.get(f"{BASE}/admins/{boss}/permissions", headers=bearer(boss)).json()
    assert boss_view["role"] == "superadmin" and {item["source"] for item in boss_view["items"]} == {"superadmin"}
    assert_error(client.get(f"{BASE}/admins/{admin}/permissions", headers=bearer(admin)), 403, "forbidden")


@pytest.mark.parametrize("kind", ["unknown", "deleted", "user_role"])
def test_admin_permissions_not_a_live_admin_404(
    client: TestClient, boss: str, node_admins: Callable[..., str], kind: str
) -> None:
    target = {
        "unknown": lambda: "node-nobody",
        "deleted": lambda: node_admins(role="admin", deleted_at=NOW),
        "user_role": lambda: node_admins(role="user"),
    }[kind]()
    assert_error(client.get(f"{BASE}/admins/{target}/permissions", headers=bearer(boss)), 404, "not_found")
    change = {"key": "bank.reveal", "allowed": True, "lockVersion": None}
    response = client.patch(f"{BASE}/admins/{target}/permissions", json=body(change), headers=bearer(boss))
    assert_error(response, 404, "not_found")


def test_admin_permissions_patch_and_history(client: TestClient, boss: str, admin: str, db_session: Session) -> None:
    url = f"{BASE}/admins/{admin}/permissions"
    changes = body(
        {"key": "bank.reveal", "allowed": True, "lockVersion": None},
        {"key": "answers.review", "allowed": False, "lockVersion": None},
    )
    response = client.patch(url, json=changes, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = {item["key"]: item for item in response.json()["items"]}
    assert items["bank.reveal"] == {"key": "bank.reveal", "allowed": True, "source": "admin", "lockVersion": 1}
    assert items["answers.review"]["allowed"] is False
    [change_set] = change_sets(db_session, "permissions")
    assert change_set.module == "core" and rows_of(db_session, change_set) == [
        ("core_admin_permissions", "onboarding.bank.reveal", "added", None, True),
        ("core_admin_permissions", "onboarding.answers.review", "added", None, False),
    ]
    # null deletes the override (history: removed).
    response = client.patch(
        url, json=body({"key": "bank.reveal", "allowed": None, "lockVersion": 1}), headers=bearer(boss)
    )
    assert {i["key"]: i for i in response.json()["items"]}["bank.reveal"]["source"] == "code"
    assert "bank.reveal" not in overrides(db_session, admin)
    assert rows_of(db_session, change_sets(db_session, "permissions")[1]) == [
        ("core_admin_permissions", "onboarding.bank.reveal", "removed", True, None)
    ]


@pytest.mark.parametrize(
    ("stored", "sent"),
    [(True, None), (False, 1), (True, 5)],
    ids=["row_exists_null_sent", "no_row_number_sent", "different_number"],
)
def test_admin_permissions_lock_version_mismatch(
    client: TestClient, boss: str, admin: str, grant: Callable[..., None], db_session: Session, stored: bool, sent
) -> None:
    """§16 / DB §10.7: each mismatch → 409 stale, nothing written (all-or-nothing)."""
    if stored:
        grant(admin, "onboarding.bank.reveal")
    changes = body(
        {"key": "data.export", "allowed": True, "lockVersion": None},  # valid on its own
        {"key": "bank.reveal", "allowed": False, "lockVersion": sent},
    )
    assert_error(client.patch(f"{BASE}/admins/{admin}/permissions", json=changes, headers=bearer(boss)), 409, "stale")
    assert set(overrides(db_session, admin)) == ({"bank.reveal"} if stored else set())
    assert change_sets(db_session, "permissions") == []


def test_admin_permissions_422(client: TestClient, boss: str, admin: str) -> None:
    url = f"{BASE}/admins/{admin}/permissions"
    unknown = body({"key": "nope", "allowed": True, "lockVersion": None})
    assert_error(client.patch(url, json=unknown, headers=bearer(boss)), 422, "validation_failed")
    assert_error(client.patch(url, json={"changes": [], "reason": "x"}, headers=bearer(boss)), 422, "validation_failed")
    view_on = body({"key": "view", "allowed": True, "lockVersion": None})
    assert_error(client.patch(url, json=view_on, headers=bearer(admin)), 403, "forbidden")


# --- Superadmins ------------------------------------------------------------------------------------------------------


def confirm(client: TestClient, user: str, target: str, **values):
    payload = {"reason": "Second superadmin for holidays"} | values
    return client.post(f"{BASE}/superadmins/{target}/confirm", json=payload, headers=bearer(user))


def revoke(client: TestClient, user: str, target: str, lock_version: int, reason: str = "Left the team"):
    payload = {"reason": reason, "lockVersion": lock_version}
    return client.post(f"{BASE}/superadmins/{target}/revoke", json=payload, headers=bearer(user))


def row_of(db_session: Session, user_id: str) -> CoreSuperadmin | None:
    db_session.expire_all()
    return db_session.scalar(select(CoreSuperadmin).where(CoreSuperadmin.admin_user_id == user_id))


def test_confirm_new_row_and_history(
    client: TestClient, boss: str, node_admins: Callable[..., str], db_session: Session
) -> None:
    target = node_admins(role="superadmin", first_name="Kiran", last_name="Das", email="kiran.das@example.org")
    response = confirm(client, boss, target)
    assert response.status_code == 200, response.text
    assert_headers(response)
    item = response.json()
    assert set(item) == SUPERADMIN_KEYS
    assert (item["userId"], item["name"], item["active"], item["nodeRole"], item["flagged"]) == (
        target,
        "Kiran Das",
        True,
        "superadmin",
        False,
    )
    assert (item["reason"], item["lockVersion"]) == ("Second superadmin for holidays", 1)
    assert item["updatedBy"] == {"userId": boss, "name": "Mira Sen"} and item["updatedAt"].endswith("Z")
    [change_set] = change_sets(db_session, "superadmins")
    assert (change_set.module, change_set.actor_user_id) == ("core", boss)
    assert rows_of(db_session, change_set) == [
        ("core_superadmins", "active", "changed", None, True),
        ("core_superadmins", "reason", "changed", None, "Second superadmin for holidays"),
    ]
    assert_error(confirm(client, boss, target, lockVersion=None), 409, "stale")  # a row exists now


def test_confirm_refusals(
    client: TestClient, boss: str, admin: str, node_admins: Callable[..., str], db_session: Session
) -> None:
    assert_error(confirm(client, boss, admin), 409, "not_node_superadmin")  # a Node admin
    assert_error(confirm(client, boss, "node-nobody"), 409, "not_node_superadmin")
    gone = node_admins(role="superadmin", deleted_at=NOW)
    assert_error(confirm(client, boss, gone), 409, "not_node_superadmin")
    target = node_admins(role="superadmin")
    assert_error(confirm(client, boss, target, lockVersion=1), 409, "stale")  # no row, a number
    assert_error(confirm(client, admin, target), 403, "forbidden")
    assert_error(confirm(client, boss, target, reason="x" * 501), 422, "validation_failed")
    assert row_of(db_session, target) is None and change_sets(db_session, "superadmins") == []


def test_confirm_upserts_an_inactive_row(
    client: TestClient,
    boss: str,
    node_admins: Callable[..., str],
    confirm_superadmin: Callable[..., None],
    db_session: Session,
) -> None:
    target = node_admins(role="superadmin")
    confirm_superadmin(target, active=False)
    assert_error(confirm(client, boss, target), 409, "stale")  # lockVersion required when a row exists
    assert_error(confirm(client, boss, target, lockVersion=4), 409, "stale")
    response = confirm(client, boss, target, lockVersion=1)
    assert response.status_code == 200, response.text
    assert (response.json()["active"], response.json()["lockVersion"]) == (True, 2)
    [change_set] = change_sets(db_session, "superadmins")
    assert rows_of(db_session, change_set)[0] == ("core_superadmins", "active", "changed", False, True)


def test_revoke(
    client: TestClient, boss: str, node_admins: Callable[..., str], confirm_superadmin: Callable[..., None], db_session
) -> None:
    other = node_admins(role="superadmin", first_name="Kiran", last_name="Das")
    confirm_superadmin(other)
    assert_error(revoke(client, boss, other, 9), 409, "stale")
    response = revoke(client, boss, other, 1)
    assert response.status_code == 200, response.text
    assert_headers(response)
    item = response.json()
    assert (item["active"], item["reason"], item["lockVersion"], item["flagged"]) == (False, "Left the team", 2, False)
    [change_set] = change_sets(db_session, "superadmins")
    assert rows_of(db_session, change_set) == [
        ("core_superadmins", "active", "changed", True, False),
        ("core_superadmins", "reason", "changed", "test", "Left the team"),
    ]
    assert_error(revoke(client, boss, other, 2), 409, "wrong_state")  # not active
    assert_error(revoke(client, boss, boss, 1), 409, "last_superadmin")  # the only active row
    assert row_of(db_session, boss).active is True
    assert_error(revoke(client, boss, "node-nobody", 1), 404, "not_found")
    missing_version = client.post(f"{BASE}/superadmins/{boss}/revoke", json={"reason": "x"}, headers=bearer(boss))
    assert_error(missing_version, 422, "validation_failed")


def test_superadmins_list_and_flagged(
    client: TestClient,
    boss: str,
    admin: str,
    node_admins: Callable[..., str],
    confirm_superadmin: Callable[..., None],
) -> None:
    demoted = node_admins(role="admin", first_name="Was", last_name="Super")  # Node role changed to admin
    confirm_superadmin(demoted)
    gone = node_admins(role="superadmin", first_name="Gone", last_name="Super", deleted_at=NOW)
    confirm_superadmin(gone)
    retired = node_admins(role="superadmin")
    confirm_superadmin(retired, active=False)
    response = client.get(f"{BASE}/superadmins", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = {item["userId"]: item for item in response.json()["items"]}
    assert all(set(item) == SUPERADMIN_KEYS for item in items.values())
    assert (items[boss]["nodeRole"], items[boss]["flagged"], items[boss]["name"]) == ("superadmin", False, "Mira Sen")
    assert (items[demoted]["nodeRole"], items[demoted]["flagged"]) == ("admin", True)
    assert (items[gone]["nodeRole"], items[gone]["flagged"], items[gone]["name"]) == (None, True, "Gone Super")
    assert (items[retired]["active"], items[retired]["flagged"]) == (False, False)
    assert items[boss]["updatedBy"] is None  # written by a fixture, not by a person
    assert_error(client.get(f"{BASE}/superadmins", headers=bearer(admin)), 403, "forbidden")
