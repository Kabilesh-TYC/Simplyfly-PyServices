"""§3.2 authentication and permissions, each rule its own test (§25 "Cross-cutting"), and the MS1 demo (§27).

Needs the local MySQL test database (stand-in Node ``Admins`` rows, rolled-back ``core_*`` rows).
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated

import pytest
from fastapi import APIRouter, Body, Depends, FastAPI, Request
from fastapi.testclient import TestClient

import pyservices.core.auth as auth
from pyservices.core.auth import CurrentUser, require, require_any, require_superadmin
from pyservices.core.db import DbSession
from pyservices.core.http import ApiRoute, RequestModel
from pyservices.core.permissions import AuthUser

from .conftest import SECRET, access_lines, bearer, make_token

ME = "/api/v1/me"
FORBIDDEN_KEYS = {"error", "message", "code", "requestId"}


def assert_forbidden(response) -> None:
    assert response.status_code == 403, response.text
    body = response.json()
    assert set(body) == FORBIDDEN_KEYS
    assert body["code"] == "forbidden"
    assert body["error"] == body["message"]
    assert body["requestId"] == response.headers["X-Request-ID"]
    assert response.headers["Cache-Control"] == "no-store"


# --- MS1 demo ----------------------------------------------------------------------------------------------------


def test_demo_stand_in_admin_gets_me(client: TestClient, admin: str) -> None:
    response = client.get(ME, headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "userId": admin,
        "firstName": "Asha",
        "lastName": "Rao",
        "email": "asha.rao@example.org",
        "role": "admin",
        "nodeRole": "admin",
        "superadminConfirmed": False,
    }
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]


def test_demo_expired_token_gets_exact_401(client: TestClient, admin: str) -> None:
    response = client.get(ME, headers=bearer(admin, expires_in=-60))
    assert response.status_code == 401
    assert response.content == b'{"error":"expired token"}'
    assert response.json() == {"error": "expired token"}
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]


# --- Step 1: the Bearer header ------------------------------------------------------------------------------------


def test_no_authorization_header_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(ME))


@pytest.mark.parametrize("header", ["Basic dXNlcjpwYXNz", "Token {token}", "{token}", "Bearer", "Bearer   "])
def test_other_scheme_is_403(client: TestClient, admin: str, header: str) -> None:
    assert_forbidden(client.get(ME, headers={"Authorization": header.format(token=make_token(admin))}))


def test_scheme_is_case_insensitive(client: TestClient, admin: str) -> None:
    response = client.get(ME, headers={"Authorization": f"bEaReR {make_token(admin)}"})
    assert response.status_code == 200


def test_cookie_is_never_read(client: TestClient, admin: str) -> None:
    token = make_token(admin)
    client.cookies.set("accessToken", token)
    client.cookies.set("refreshToken", token)
    assert_forbidden(client.get(ME))


# --- Step 2: the signature ----------------------------------------------------------------------------------------


def test_wrong_algorithm_hs512_is_403(client: TestClient, admin: str) -> None:
    assert_forbidden(client.get(ME, headers=bearer(admin, algorithm="HS512")))


def test_unsigned_token_is_403(client: TestClient, admin: str) -> None:
    assert_forbidden(client.get(ME, headers=bearer(admin, algorithm="none", secret="")))


def test_other_secret_is_403(client: TestClient, admin: str) -> None:
    assert_forbidden(client.get(ME, headers=bearer(admin, secret="another-secret-0123456789-0123456789")))


def test_token_without_exp_is_403(client: TestClient, admin: str) -> None:
    assert_forbidden(client.get(ME, headers=bearer(admin, expires_in=None)))


def test_malformed_token_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(ME, headers={"Authorization": "Bearer not.a.jwt"}))


def test_missing_secret_is_500_after_the_header_check(make_db_app: Callable[..., FastAPI], admin: str) -> None:
    client = TestClient(make_db_app(access_token_secret=None))
    assert_forbidden(client.get(ME))  # step 1 first
    response = client.get(ME, headers=bearer(admin))
    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"


# --- Step 3: the payload ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("token_type", ["refresh", "ACCESS", None])
def test_type_other_than_access_is_403(client: TestClient, admin: str, token_type: str | None) -> None:
    assert_forbidden(client.get(ME, headers=bearer(admin, type=token_type)))


def test_numeric_user_id_is_403(client: TestClient, node_admins: Callable[..., str]) -> None:
    node_admins("4242")  # even when a row with that id exists
    assert_forbidden(client.get(ME, headers=bearer(4242)))


def test_missing_user_id_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(ME, headers=bearer(None)))


# --- Step 4: the Node Admins row ------------------------------------------------------------------------------------


def test_unknown_admin_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(ME, headers=bearer("node-no-such-admin")))


def test_deleted_admin_is_403(client: TestClient, node_admins: Callable[..., str]) -> None:
    user_id = node_admins(deleted_at=datetime(2026, 1, 1, tzinfo=UTC))
    assert_forbidden(client.get(ME, headers=bearer(user_id)))


def test_duplicate_admin_is_403(client: TestClient, node_admins: Callable[..., str]) -> None:
    user_id = node_admins()
    node_admins(user_id)
    assert_forbidden(client.get(ME, headers=bearer(user_id)))


@pytest.mark.parametrize("role", ["user", "business_admin", "Admin", ""])
def test_role_other_than_admin_or_superadmin_is_403(
    client: TestClient, node_admins: Callable[..., str], role: str
) -> None:
    assert_forbidden(client.get(ME, headers=bearer(node_admins(role=role))))


# --- Step 5: superadmin confirmation --------------------------------------------------------------------------------


def test_unconfirmed_superadmin_is_treated_as_admin(client: TestClient, node_admins: Callable[..., str]) -> None:
    user_id = node_admins(role="superadmin")
    body = client.get(ME, headers=bearer(user_id)).json()
    assert (body["role"], body["nodeRole"], body["superadminConfirmed"]) == ("admin", "superadmin", False)
    perms = client.get("/api/v1/onboarding/my-permissions", headers=bearer(user_id)).json()
    assert perms["superadminCapabilities"] == []
    assert "bank.reveal" not in perms["permissions"]


def test_inactive_superadmin_row_is_not_confirmed(
    client: TestClient, node_admins: Callable[..., str], confirm_superadmin: Callable[..., None]
) -> None:
    user_id = node_admins(role="superadmin")
    confirm_superadmin(user_id, active=False)
    assert client.get(ME, headers=bearer(user_id)).json()["role"] == "admin"


def test_confirmed_superadmin(
    client: TestClient, node_admins: Callable[..., str], confirm_superadmin: Callable[..., None]
) -> None:
    user_id = node_admins(role="superadmin")
    confirm_superadmin(user_id)
    body = client.get(ME, headers=bearer(user_id)).json()
    assert (body["role"], body["nodeRole"], body["superadminConfirmed"]) == ("superadmin", "superadmin", True)


def test_admin_with_superadmin_row_stays_admin(
    client: TestClient, admin: str, confirm_superadmin: Callable[..., None]
) -> None:
    confirm_superadmin(admin)  # a Node admin is never a superadmin here
    body = client.get(ME, headers=bearer(admin)).json()
    assert (body["role"], body["nodeRole"], body["superadminConfirmed"]) == ("admin", "admin", True)


# --- Step 6 and the wiring (B24): user, Actor, one session, one PermissionService ----------------------------------


def _probe_router(seen: dict) -> APIRouter:
    router = APIRouter(route_class=ApiRoute)

    @router.get("/whoami")
    def whoami(request: Request, session: DbSession, user: CurrentUser) -> dict:
        seen.update(user=request.state.user, actor=request.state.actor, session=session)
        return {"ok": True}

    @router.get("/two-checks")
    def two_checks(
        request: Request,
        a: Annotated[AuthUser, Depends(require("answers.review"))],
        b: Annotated[AuthUser, Depends(require_any("bank.reveal", "replies.match"))],
    ) -> dict:
        seen.update(services=dict(request.state.permission_services))
        return {"ok": True}

    @router.get("/bank-reveal")
    def bank_reveal(user: Annotated[AuthUser, Depends(require("bank.reveal"))]) -> dict:
        return {"ok": True}

    @router.get("/any")
    def any_of(user: Annotated[AuthUser, Depends(require_any("bank.reveal", "data.export"))]) -> dict:
        return {"ok": True}

    @router.get("/superadmin")
    def superadmin_only(user: Annotated[AuthUser, Depends(require_superadmin())]) -> dict:
        return {"ok": True}

    class Body_(RequestModel):
        reason: str

    @router.post("/bank-reveal")
    def bank_reveal_post(
        body: Annotated[Body_, Body()], user: Annotated[AuthUser, Depends(require("bank.reveal"))]
    ) -> dict:
        return {"ok": True}

    return router


@pytest.fixture
def probe(db_app: FastAPI) -> tuple[TestClient, dict]:
    seen: dict = {}
    db_app.include_router(_probe_router(seen), prefix="/api/v1/probe")
    return TestClient(db_app), seen


def test_user_and_actor_on_request_state(probe: tuple[TestClient, dict], admin: str, session_calls: list) -> None:
    client, seen = probe
    assert client.get("/api/v1/probe/whoami", headers=bearer(admin)).status_code == 200
    user = seen["user"]
    assert isinstance(user, AuthUser) and user.user_id == admin and user.display_name == "Asha Rao"
    actor = seen["actor"]
    assert (actor.type, actor.user_id, actor.name, actor.email, actor.role) == (
        "admin",
        admin,
        "Asha Rao",
        "asha.rao@example.org",
        "admin",
    )
    assert actor.ip == "testclient"
    assert session_calls == [1]  # current_user used the route's own session (one per request)


def test_actor_role_is_effective_role(
    probe: tuple[TestClient, dict], node_admins: Callable[..., str], confirm_superadmin: Callable[..., None]
) -> None:
    client, seen = probe
    unconfirmed = node_admins(role="superadmin")
    client.get("/api/v1/probe/whoami", headers=bearer(unconfirmed))
    assert seen["actor"].role == "admin"
    confirmed = node_admins(role="superadmin")
    confirm_superadmin(confirmed)
    client.get("/api/v1/probe/whoami", headers=bearer(confirmed))
    assert seen["actor"].role == "superadmin"


def test_one_permission_service_per_request(probe: tuple[TestClient, dict], admin: str, monkeypatch) -> None:
    client, seen = probe
    built: list[str] = []
    original = auth.PermissionService

    def counting(session, module, defs):
        built.append(module)
        return original(session, module, defs)

    monkeypatch.setattr(auth, "PermissionService", counting)
    assert client.get("/api/v1/probe/two-checks", headers=bearer(admin)).status_code == 200
    assert built == ["onboarding"]
    assert list(seen["services"]) == ["onboarding"]
    client.get("/api/v1/probe/two-checks", headers=bearer(admin))
    assert built == ["onboarding", "onboarding"]  # a new one for the next request


def test_require_without_permission_is_403(probe: tuple[TestClient, dict], admin: str) -> None:
    client, _ = probe
    assert_forbidden(client.get("/api/v1/probe/bank-reveal", headers=bearer(admin)))


def test_require_with_granted_permission(
    probe: tuple[TestClient, dict], admin: str, grant: Callable[..., None]
) -> None:
    client, _ = probe
    grant(admin, "onboarding.bank.reveal")
    assert client.get("/api/v1/probe/bank-reveal", headers=bearer(admin)).status_code == 200


def test_require_any(probe: tuple[TestClient, dict], admin: str, grant: Callable[..., None]) -> None:
    client, _ = probe
    assert_forbidden(client.get("/api/v1/probe/any", headers=bearer(admin)))
    grant(admin, "onboarding.data.export")
    assert client.get("/api/v1/probe/any", headers=bearer(admin)).status_code == 200


def test_require_superadmin(
    probe: tuple[TestClient, dict], node_admins: Callable[..., str], confirm_superadmin: Callable[..., None]
) -> None:
    client, _ = probe
    unconfirmed = node_admins(role="superadmin")
    assert_forbidden(client.get("/api/v1/probe/superadmin", headers=bearer(unconfirmed)))
    confirmed = node_admins(role="superadmin")
    confirm_superadmin(confirmed)
    assert client.get("/api/v1/probe/superadmin", headers=bearer(confirmed)).status_code == 200


def test_permission_checked_before_the_body(probe: tuple[TestClient, dict], admin: str) -> None:
    client, _ = probe
    response = client.post("/api/v1/probe/bank-reveal", json={"unknownField": 1}, headers=bearer(admin))
    assert_forbidden(response)  # not 422


def test_no_token_before_the_body(probe: tuple[TestClient, dict]) -> None:
    client, _ = probe
    assert_forbidden(client.post("/api/v1/probe/bank-reveal", json={"unknownField": 1}))


def test_access_log_records_the_user_id(client: TestClient, admin: str, caplog) -> None:
    caplog.set_level("INFO", logger="pyservices.access")
    client.get(ME, headers=bearer(admin))
    client.get(ME)
    lines = access_lines(caplog)
    assert [(line["route"], line["status"], line["userId"]) for line in lines] == [
        (ME, 200, admin),
        (ME, 403, None),
    ]


def test_token_secret_comes_from_app_settings(make_db_app: Callable[..., FastAPI], admin: str) -> None:
    other = "a-different-app-secret-0123456789-012345"
    client = TestClient(make_db_app(access_token_secret=other))
    assert client.get(ME, headers=bearer(admin, secret=other)).status_code == 200
    assert_forbidden(client.get(ME, headers=bearer(admin, secret=SECRET)))
