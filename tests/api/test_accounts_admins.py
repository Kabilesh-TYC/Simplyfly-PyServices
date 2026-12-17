"""``POST /api/v1/accounts/admins`` (B105): a confirmed superadmin creates an admin account from the Access page, with
``AUTH_SOURCE=local`` only. Needs the local MySQL test database (rolled back); passwords and secrets are invented.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.accounts.models import AccountsAdmin
from pyservices.accounts.tokens import check_password
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreSuperadmin

from .conftest import LOCAL_ACCESS, bearer

URL = "/api/v1/accounts/admins"
ADMINS = "/api/v1/onboarding/admins"
LOGIN = "/api/v1/accounts/user/login"
PASSWORD = "Tr0ub4dor & 3 horses"


@pytest.fixture
def boss_local(local_admin: Callable[..., str], confirm_superadmin: Callable[..., None]) -> str:
    """A confirmed local superadmin."""
    user_id = local_admin(role="superadmin", email="boss@example.org")
    confirm_superadmin(user_id)
    return user_id


def body(**values: Any) -> dict[str, Any]:
    return {
        "firstName": "Meera",
        "lastName": "Nair",
        "email": "Meera.Nair@Example.org",
        "role": "admin",
        "password": PASSWORD,
    } | values


def post(app: FastAPI, user_id: str, payload: dict[str, Any]):
    return TestClient(app).post(URL, json=payload, headers=bearer(user_id, secret=LOCAL_ACCESS))


def stored(db_session: Session, email: str) -> AccountsAdmin | None:
    return db_session.scalar(select(AccountsAdmin).where(AccountsAdmin.email == email))


def test_superadmin_creates_an_admin(local_app: FastAPI, boss_local: str, db_session: Session) -> None:
    response = post(local_app, boss_local, body())
    assert response.status_code == 201, response.text
    created = response.json()
    assert created == {
        "userId": created["userId"],
        "name": "Meera Nair",
        "email": "meera.nair@example.org",
        "role": "admin",
    }
    row = stored(db_session, "meera.nair@example.org")
    assert row is not None and row.user_id == created["userId"] and row.deleted_at is None
    assert row.password_hash.startswith("$2b$10$") and check_password(PASSWORD, row.password_hash)
    assert (row.created_by, row.updated_by) == (boss_local, boss_local)


def test_the_response_never_carries_the_password(local_app: FastAPI, boss_local: str) -> None:
    text = post(local_app, boss_local, body()).text
    assert PASSWORD not in text and "$2b$" not in text and "password" not in text.lower()


def test_the_new_admin_can_sign_in_and_is_listed(local_app: FastAPI, boss_local: str) -> None:
    user_id = post(local_app, boss_local, body()).json()["userId"]
    login = TestClient(local_app).post(LOGIN, json={"email": "meera.nair@example.org", "password": PASSWORD})
    assert login.status_code == 200, login.text
    listed = TestClient(local_app).get(ADMINS, headers=bearer(boss_local, secret=LOCAL_ACCESS)).json()
    assert user_id in {item["userId"] for item in listed["items"]}
    assert listed["canCreateAdmins"] is True


def test_a_new_superadmin_waits_for_confirmation(local_app: FastAPI, boss_local: str, db_session: Session) -> None:
    """N6, B43: the form can't make a working superadmin on its own."""
    user_id = post(local_app, boss_local, body(role="superadmin")).json()["userId"]
    assert db_session.scalar(select(CoreSuperadmin).where(CoreSuperadmin.admin_user_id == user_id)) is None
    me = TestClient(local_app).get("/api/v1/me", headers=bearer(user_id, secret=LOCAL_ACCESS)).json()
    assert (me["role"], me["nodeRole"]) == ("admin", "superadmin")


def test_history_records_the_account_without_the_password(
    local_app: FastAPI, boss_local: str, db_session: Session
) -> None:
    post(local_app, boss_local, body())
    row = stored(db_session, "meera.nair@example.org")
    changes = db_session.scalars(select(CoreFieldChange).where(CoreFieldChange.entity_id == row.id)).all()
    assert {change.field: change.new_value for change in changes} == {
        "first_name": "Meera",
        "last_name": "Nair",
        "email": "meera.nair@example.org",
        "role": "admin",
    }
    assert {(change.entity_type, change.action) for change in changes} == {("accounts_admins", "added")}
    change_set = db_session.get(CoreChangeSet, changes[0].change_set_id)
    assert (change_set.module, change_set.source, change_set.actor_user_id) == ("core", "admin_edit", boss_local)


def test_nothing_logs_the_password(local_app: FastAPI, boss_local: str, log_lines: Callable[[], list[str]]) -> None:
    post(local_app, boss_local, body())
    post(local_app, boss_local, body(password="short"))
    assert not any(PASSWORD in line or "short" in line for line in log_lines())


def test_a_taken_email_is_refused(
    local_app: FastAPI, boss_local: str, local_admin: Callable[..., str], db_session: Session
) -> None:
    local_admin(email="gone@example.org", deleted=True)  # a deleted account keeps its email
    for email in ("BOSS@example.org", "gone@example.org"):
        response = post(local_app, boss_local, body(email=email))
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "email_taken"


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"firstName": "  "}, "firstName"),
        ({"lastName": None}, "lastName"),
        ({"email": "not-an-email"}, "email"),
        ({"role": "owner"}, "role"),
        ({"password": "short-pass"}, "password"),
        ({"password": " " + PASSWORD}, "password"),
        ({"password": PASSWORD + " "}, "password"),
        ({"password": "é" * 37}, "password"),  # 74 bytes: past bcrypt's 72
        ({"password": 123456789012345}, "password"),
        ({"extra": "x"}, "extra"),
    ],
)
def test_invalid_input_is_refused_and_creates_nothing(
    local_app: FastAPI, boss_local: str, db_session: Session, changes: dict[str, Any], field: str
) -> None:
    response = post(local_app, boss_local, body(**changes))
    assert response.status_code == 422, response.text
    payload = response.json()
    assert payload["code"] == "validation_failed"
    assert field in {detail["field"] for detail in payload["details"]}
    assert PASSWORD not in response.text
    assert stored(db_session, "meera.nair@example.org") is None


def test_the_password_is_kept_as_typed(local_app: FastAPI, boss_local: str, db_session: Session) -> None:
    """Inner spaces count; nothing is trimmed or changed."""
    password = "two  spaces  inside"
    assert post(local_app, boss_local, body(password=password)).status_code == 201
    row = stored(db_session, "meera.nair@example.org")
    assert check_password(password, row.password_hash) and not check_password("two spaces inside", row.password_hash)


def test_an_admin_or_unconfirmed_superadmin_is_forbidden(
    local_app: FastAPI, local_admin: Callable[..., str], db_session: Session
) -> None:
    for role in ("admin", "superadmin"):  # a superadmin without a core_superadmins row is an admin here
        user_id = local_admin(role=role)
        assert post(local_app, user_id, body()).status_code == 403
    assert stored(db_session, "meera.nair@example.org") is None


def test_no_token_is_forbidden(local_app: FastAPI) -> None:
    assert TestClient(local_app).post(URL, json=body()).status_code == 403


def test_node_mode_has_no_such_route_and_no_create_flag(client: TestClient, boss: str) -> None:
    """With Node's login, admins are created in Node: the path doesn't exist and the Access page hides the button."""
    assert client.post(URL, json=body(), headers=bearer(boss)).status_code == 404
    assert client.get(ADMINS, headers=bearer(boss)).json()["canCreateAdmins"] is False
