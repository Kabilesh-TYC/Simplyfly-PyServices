"""Group 13 — Settings (PRD API §17, DB §11, §25): who sees which keys, PATCH rules, history, and the
``bank_validation.provider`` choices computed from the provider registry (B41)."""

from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreSetting
from pyservices.modules.onboarding.settings_defs import ONBOARDING_SETTINGS

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"
ITEM_KEYS = {"key", "value", "isDefault", "updatedAt", "updatedBy", "lockVersion"}
MAILING_KEYS = [d.key for d in ONBOARDING_SETTINGS if d.group == "mailing"]


def patch(client: TestClient, user: str, *changes: dict, reason: str = "Tune the settings"):
    return client.patch(f"{BASE}/settings", json={"changes": list(changes), "reason": reason}, headers=bearer(user))


def stored(db_session: Session, key: str) -> CoreSetting | None:
    db_session.expire_all()
    return db_session.scalar(
        select(CoreSetting).where(CoreSetting.module == "onboarding", CoreSetting.setting_key == key)
    )


def settings_change_sets(db_session: Session) -> list[CoreChangeSet]:
    db_session.expire_all()
    return list(
        db_session.scalars(select(CoreChangeSet).where(CoreChangeSet.source == "settings").order_by(CoreChangeSet.id))
    )


def rows_of(db_session: Session, change_set: CoreChangeSet) -> list[tuple]:
    rows = db_session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set.id).order_by(CoreFieldChange.id)
    ).all()
    return [(row.entity_type, row.field, row.action, row.old_value, row.new_value) for row in rows]


# --- GET /settings, GET /settings/options -----------------------------------------------------------------------------


def test_superadmin_sees_every_key_in_catalogue_order(client: TestClient, boss: str, data: Data) -> None:
    data.setting("mailing.daily_limit", 120)
    response = client.get(f"{BASE}/settings", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = response.json()["items"]
    assert [item["key"] for item in items] == [definition.key for definition in ONBOARDING_SETTINGS]
    assert all(set(item) == ITEM_KEYS for item in items)
    by_key = {item["key"]: item for item in items}
    assert by_key["mailing.enabled"] == {
        "key": "mailing.enabled",
        "value": False,
        "isDefault": True,
        "updatedAt": None,
        "updatedBy": None,
        "lockVersion": None,
    }
    limit = by_key["mailing.daily_limit"]
    assert (limit["value"], limit["isDefault"], limit["lockVersion"]) == (120, False, 1)
    assert limit["updatedAt"].endswith("Z") and limit["updatedBy"] is None  # stored by the system


def test_options_shape_and_omitted_limits(client: TestClient, boss: str) -> None:
    response = client.get(f"{BASE}/settings/options", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    by_key = {item["key"]: item for item in response.json()["items"]}
    assert list(by_key) == [definition.key for definition in ONBOARDING_SETTINGS]
    assert by_key["mailing.daily_limit"] == {
        "key": "mailing.daily_limit",
        "type": "int",
        "default": 150,
        "min": 1,
        "max": 500,
        "nullable": False,
        "group": "mailing",
        "description": "Maximum number of addresses (To + CC) emailed per local day.",
    }
    schedule = by_key["reminders.schedule_days"]
    assert (schedule["type"], schedule["default"], schedule["min"], schedule["max"], schedule["maxItems"]) == (
        "int_list",
        [2, 1],
        1,
        90,
        10,
    )
    assert by_key["mailing.enabled"].keys() == {"key", "type", "default", "nullable", "group", "description"}
    assert by_key["mailing.cycle_anchor"]["choices"] == ["confirmed", "last_sent"]
    assert by_key["mailing.hourly_limit"]["nullable"] is True and by_key["mailing.hourly_limit"]["default"] is None


@pytest.mark.parametrize(("environment", "choices"), [("production", ["none"]), ("development", ["none", "fake"])])
def test_provider_choices_from_the_registry(
    make_db_app: Callable[..., FastAPI], boss: str, db_session: Session, environment: str, choices: list[str]
) -> None:
    """B41: none + the registered adapters (fake only in development), for the options and for validation."""
    client = TestClient(make_db_app(environment=environment))
    options = client.get(f"{BASE}/settings/options", headers=bearer(boss)).json()["items"]
    [provider] = [item for item in options if item["key"] == "bank_validation.provider"]
    assert provider["choices"] == choices
    response = patch(client, boss, {"key": "bank_validation.provider", "value": "fake", "lockVersion": None})
    if environment == "development":
        assert response.status_code == 200, response.text
        assert stored(db_session, "bank_validation.provider").value == "fake"
    else:
        body = assert_error(response, 422, "invalid_settings")
        assert body["details"] == [
            {"field": "bank_validation.provider", "message": "must be one of the allowed choices"}
        ]
        assert stored(db_session, "bank_validation.provider") is None


def test_admin_with_one_group_sees_and_changes_only_it(
    client: TestClient, admin: str, grant: Callable[..., None], db_session: Session
) -> None:
    grant(admin, "onboarding.mailing_settings.edit")
    items = client.get(f"{BASE}/settings", headers=bearer(admin)).json()["items"]
    assert [item["key"] for item in items] == MAILING_KEYS
    options = client.get(f"{BASE}/settings/options", headers=bearer(admin)).json()["items"]
    assert [item["key"] for item in options] == MAILING_KEYS
    response = patch(client, admin, {"key": "mailing.daily_limit", "value": 99, "lockVersion": None})
    assert response.status_code == 200, response.text
    assert [item["key"] for item in response.json()["items"]] == MAILING_KEYS
    changed = {item["key"]: item for item in response.json()["items"]}["mailing.daily_limit"]
    assert changed["value"] == 99 and changed["updatedBy"] == {"userId": admin, "name": "Asha Rao"}


def test_key_outside_the_groups_403_nothing_written(
    client: TestClient, admin: str, grant: Callable[..., None], db_session: Session
) -> None:
    grant(admin, "onboarding.mailing.toggle")
    assert [item["key"] for item in client.get(f"{BASE}/settings", headers=bearer(admin)).json()["items"]] == [
        "mailing.enabled"
    ]
    response = patch(
        client,
        admin,
        {"key": "mailing.enabled", "value": True, "lockVersion": None},
        {"key": "ai.timeout_seconds", "value": 40, "lockVersion": None},
    )
    assert_error(response, 403, "forbidden")
    assert stored(db_session, "mailing.enabled") is None and settings_change_sets(db_session) == []
    assert_error(
        patch(client, admin, {"key": "privacy.record_ip", "value": True, "lockVersion": None}), 403, "forbidden"
    )


def test_admin_without_a_group_403_everywhere(client: TestClient, admin: str) -> None:
    assert_error(client.get(f"{BASE}/settings", headers=bearer(admin)), 403, "forbidden")
    assert_error(client.get(f"{BASE}/settings/options", headers=bearer(admin)), 403, "forbidden")
    assert_error(patch(client, admin, {"key": "mailing.enabled", "value": True, "lockVersion": None}), 403, "forbidden")
    assert_error(client.get(f"{BASE}/settings"), 403, "forbidden")
    expired = client.get(f"{BASE}/settings", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


# --- PATCH /settings --------------------------------------------------------------------------------------------------


def test_patch_writes_one_change_set(client: TestClient, boss: str, db_session: Session) -> None:
    response = patch(
        client,
        boss,
        {"key": "mailing.daily_limit", "value": 80, "lockVersion": None},
        {"key": "mailing.hourly_limit", "value": 20, "lockVersion": None},
        reason="Warm-up of the new mailbox",
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert len(response.json()["items"]) == len(ONBOARDING_SETTINGS)
    [change_set] = settings_change_sets(db_session)
    assert (change_set.module, change_set.actor_user_id, change_set.reason) == (
        "core",
        boss,
        "Warm-up of the new mailbox",
    )
    limit = stored(db_session, "mailing.daily_limit")
    assert [row[:3] for row in rows_of(db_session, change_set)] == [
        ("core_settings", "mailing.daily_limit", "added"),
        ("core_settings", "mailing.hourly_limit", "added"),
    ]
    # A change of a stored row: its lockVersion; "changed" old → new.
    response = patch(client, boss, {"key": "mailing.daily_limit", "value": 90, "lockVersion": limit.lock_version})
    assert response.status_code == 200, response.text
    assert rows_of(db_session, settings_change_sets(db_session)[1]) == [
        ("core_settings", "mailing.daily_limit", "changed", 80, 90)
    ]


def test_reset_deletes_the_row(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    data.setting("mailing.daily_limit", 120)
    row = stored(db_session, "mailing.daily_limit")
    response = patch(client, boss, {"key": "mailing.daily_limit", "reset": True, "lockVersion": row.lock_version})
    assert response.status_code == 200, response.text
    item = {i["key"]: i for i in response.json()["items"]}["mailing.daily_limit"]
    assert (item["value"], item["isDefault"], item["lockVersion"]) == (150, True, None)
    assert stored(db_session, "mailing.daily_limit") is None
    [change_set] = settings_change_sets(db_session)
    assert rows_of(db_session, change_set) == [("core_settings", "mailing.daily_limit", "removed", 120, None)]


def test_stale(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    data.setting("mailing.daily_limit", 120)
    for version in (None, 7):  # a row exists: null or another number
        response = patch(client, boss, {"key": "mailing.daily_limit", "value": 100, "lockVersion": version})
        assert_error(response, 409, "stale")
    assert_error(patch(client, boss, {"key": "mailing.enabled", "value": True, "lockVersion": 1}), 409, "stale")
    assert stored(db_session, "mailing.daily_limit").value == 120 and settings_change_sets(db_session) == []


def test_invalid_settings_with_every_error(client: TestClient, boss: str, db_session: Session) -> None:
    response = patch(
        client,
        boss,
        {"key": "mailing.daily_limit", "value": 0, "lockVersion": None},
        {"key": "mailing.timezone", "value": "Mars/Base", "lockVersion": None},
        {"key": "mailing.enabled", "value": True, "lockVersion": None},
    )
    body = assert_error(response, 422, "invalid_settings")
    assert body["details"] == [
        {"field": "mailing.daily_limit", "message": "must be between 1 and 500"},
        {"field": "mailing.timezone", "message": "must be an IANA time zone name"},
    ]
    assert stored(db_session, "mailing.enabled") is None and settings_change_sets(db_session) == []


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"key": "mailing.nope", "value": 1, "lockVersion": None}, "changes.0.key"),
        ({"key": "mailing.daily_limit", "value": 10, "reset": True, "lockVersion": None}, "changes.0"),
        ({"key": "mailing.daily_limit", "lockVersion": None}, "changes.0"),
        ({"key": "mailing.daily_limit", "value": 10}, "changes.0.lockVersion"),
    ],
)
def test_422(client: TestClient, boss: str, change: dict, field: str) -> None:
    body = assert_error(patch(client, boss, change), 422, "validation_failed")
    assert [detail["field"] for detail in body["details"]] == [field]


def test_reason_required(client: TestClient, boss: str) -> None:
    response = client.patch(
        f"{BASE}/settings",
        json={"changes": [{"key": "mailing.enabled", "value": True, "lockVersion": None}]},
        headers=bearer(boss),
    )
    assert [detail["field"] for detail in assert_error(response, 422, "validation_failed")["details"]] == ["reason"]
