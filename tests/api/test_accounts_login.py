"""PyServices' own login endpoints (plan-pyservices-login §2, B104): ``/api/v1/accounts/...`` with
``AUTH_SOURCE=local``.

Each answer is checked against Node's contract (``Backend/controllers/loginController.js``,
``Backend/routes/userRoute.js``): status, body, message and the ``refreshToken`` cookie. Needs the local MySQL test
database (rolled-back ``accounts_*`` rows); passwords and secrets are invented test values.
"""

import time
from collections.abc import Callable
from datetime import timedelta

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from pyservices.accounts.crypto import decrypt_request
from pyservices.accounts.models import AccountsLoginFailure, AccountsRefreshToken
from pyservices.accounts.service import MAX_FAILURES
from pyservices.core import clock

from .conftest import API_KEY, LOCAL_ACCESS, LOCAL_REFRESH, SECRET

BASE = "/api/v1/accounts"
LOGIN = f"{BASE}/user/login"
REFRESH = f"{BASE}/auth/refresh-token"
PROFILE = f"{BASE}/user/profile"
LOGOUT = f"{BASE}/user/logout"
PASSWORD = "Correct-Horse-9!"
EMAIL = "lata.iyer@example.org"


@pytest.fixture
def client(local_app: FastAPI) -> TestClient:
    return TestClient(local_app)


@pytest.fixture
def lata(local_admin: Callable[..., str]) -> str:
    return local_admin(email=EMAIL, password=PASSWORD, role="superadmin")


def sign_in(client: TestClient, email: str = EMAIL, password: str = PASSWORD):
    return client.post(LOGIN, json={"email": email, "password": password})


def refresh_cookie(response) -> str:
    """The refreshToken value from Set-Cookie (the test client won't send a Secure cookie back over http)."""
    return response.cookies["refreshToken"]


def with_cookie(client: TestClient, token: str) -> TestClient:
    client.cookies.set("refreshToken", token)
    return client


# --- Only in local mode ----------------------------------------------------------------------------------------------


def test_node_mode_has_no_login_routes(db_app: FastAPI) -> None:
    """AUTH_SOURCE=node: the paths don't exist; the app's ordinary 404, identical to any unknown path (apart from the
    request id), so nothing shows that a Python login exists."""
    node_client = TestClient(db_app)

    def without_request_id(response) -> dict:
        return {key: value for key, value in response.json().items() if key != "requestId"}

    login = node_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    unknown = node_client.post(f"{BASE}/no-such-path")
    assert login.status_code == unknown.status_code == 404
    assert without_request_id(login) == without_request_id(unknown)
    assert login.json()["code"] == "not_found"
    for path in (REFRESH, PROFILE, LOGOUT):
        assert node_client.request("POST" if path == REFRESH else "GET", path).status_code == 404


# --- POST /user/login --------------------------------------------------------------------------------------------


def test_login_answers_like_node(client: TestClient, lata: str) -> None:
    response = sign_in(client)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"success", "message", "data"}
    assert (body["success"], body["message"]) == (True, "Login successful")
    data = decrypt_request(body["data"], API_KEY)
    assert set(data) == {"accessToken", "role"} and data["role"] == "superadmin"
    claims = jwt.decode(data["accessToken"], LOCAL_ACCESS, algorithms=["HS256"])
    assert (claims["userId"], claims["type"]) == (lata, "access")
    assert claims["exp"] - claims["iat"] == 15 * 60
    assert response.headers["Cache-Control"] == "no-store"


def test_login_sets_nodes_cookie(client: TestClient, lata: str) -> None:
    response = sign_in(client)
    cookie = response.headers["set-cookie"]
    assert cookie.startswith("refreshToken=")
    for attribute in ("HttpOnly", "Max-Age=2592000", "Path=/", "SameSite=lax", "Secure"):
        assert attribute in cookie
    claims = jwt.decode(refresh_cookie(response), LOCAL_REFRESH, algorithms=["HS256"])
    assert (claims["userId"], claims["type"], claims["exp"] - claims["iat"]) == (lata, "refresh", 7 * 24 * 3600)


def test_access_token_works_on_the_api(client: TestClient, lata: str) -> None:
    token = decrypt_request(sign_in(client).json()["data"], API_KEY)["accessToken"]
    me = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["userId"] == lata


def test_email_is_matched_case_insensitively(client: TestClient, lata: str) -> None:
    assert sign_in(client, email="LATA.Iyer@Example.ORG").status_code == 200


@pytest.mark.parametrize("password", ["wrong-password", PASSWORD.lower(), f" {PASSWORD}", f"{PASSWORD} "])
def test_wrong_password_is_nodes_403(client: TestClient, lata: str, password: str) -> None:
    """The password is used exactly as typed: no trimming (a CamelModel would have trimmed it)."""
    response = sign_in(client, password=password)
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Invalid email or password"}
    assert "set-cookie" not in response.headers


def test_a_password_with_spaces_works_when_it_is_the_password(client: TestClient, local_admin) -> None:
    local_admin(email="space@example.org", password=" padded secret ")
    assert sign_in(client, email="space@example.org", password=" padded secret ").status_code == 200


def test_unknown_or_deleted_account_gets_the_same_403(client: TestClient, local_admin) -> None:
    local_admin(email="gone@example.org", password=PASSWORD, deleted=True)
    for email in ("nobody@example.org", "gone@example.org"):
        response = sign_in(client, email=email)
        assert response.status_code == 403
        assert response.json() == {"success": False, "message": "Invalid email or password"}


def test_invalid_input_is_nodes_422(client: TestClient) -> None:
    response = client.post(LOGIN, json={"email": "not-an-email", "password": ""})
    assert response.status_code == 422
    assert response.json() == {
        "success": False,
        "errors": [
            {
                "type": "field",
                "value": "not-an-email",
                "msg": "Invalid email format.",
                "path": "email",
                "location": "body",
            },
            {"type": "field", "value": "", "msg": "Please enter a password", "path": "password", "location": "body"},
        ],
    }


def test_422_never_echoes_a_password(client: TestClient) -> None:
    response = client.post(LOGIN, json={"email": "bad", "password": "s3cret-value"})
    assert response.status_code == 422
    assert "s3cret-value" not in response.text


def test_missing_body_is_422(client: TestClient) -> None:
    response = client.post(LOGIN)
    assert response.status_code == 422
    assert [error["path"] for error in response.json()["errors"]] == ["email", "password"]


# --- The lockout (§2.2) ----------------------------------------------------------------------------------------


def failures(db_session: Session, email: str = EMAIL) -> int:
    return db_session.scalar(select(func.count()).where(AccountsLoginFailure.email == email))


def test_ten_failures_lock_the_email(client: TestClient, lata: str, db_session: Session) -> None:
    for _ in range(MAX_FAILURES):
        assert sign_in(client, password="wrong").status_code == 403
    response = sign_in(client)  # the right password, but locked
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Invalid email or password"}


def test_the_lock_ends_after_the_window(client: TestClient, lata: str, db_session: Session) -> None:
    for _ in range(MAX_FAILURES):
        sign_in(client, password="wrong")
    db_session.execute(update(AccountsLoginFailure).values(failed_at=clock.utcnow() - timedelta(minutes=16)))
    db_session.commit()
    assert sign_in(client).status_code == 200
    assert failures(db_session) == 0  # a success clears the email's failures


def test_failures_of_one_email_do_not_lock_another(client: TestClient, lata: str, local_admin) -> None:
    local_admin(email="other@example.org", password=PASSWORD)
    for _ in range(MAX_FAILURES):
        sign_in(client, email="other@example.org", password="wrong")
    assert sign_in(client).status_code == 200


# --- POST /auth/refresh-token --------------------------------------------------------------------------------------


def test_refresh_gives_a_new_access_token(client: TestClient, lata: str) -> None:
    token = refresh_cookie(sign_in(client))
    time.sleep(1)  # a new iat, so a new token
    response = with_cookie(client, token).post(REFRESH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"success", "message", "accessToken"}
    assert (body["success"], body["message"]) == (True, "Token refreshed successfully")
    assert jwt.decode(body["accessToken"], LOCAL_ACCESS, algorithms=["HS256"])["userId"] == lata


def test_refresh_without_cookie(client: TestClient) -> None:
    response = client.post(REFRESH)
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Refresh token is required"}


@pytest.mark.parametrize("token", ["garbage", "a.b.c"])
def test_refresh_with_a_bad_token_clears_the_cookie(client: TestClient, token: str) -> None:
    response = with_cookie(client, token).post(REFRESH)
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Invalid refresh token"}
    assert response.headers["set-cookie"].startswith('refreshToken=""') or "Max-Age=0" in response.headers["set-cookie"]


def test_a_node_signed_refresh_token_is_refused(client: TestClient, lata: str) -> None:
    now = int(time.time())
    forged = jwt.encode({"userId": lata, "type": "refresh", "iat": now, "exp": now + 600}, SECRET, algorithm="HS256")
    assert with_cookie(client, forged).post(REFRESH).json()["message"] == "Invalid refresh token"


def test_an_access_token_is_not_a_refresh_token(client: TestClient, lata: str) -> None:
    now = int(time.time())
    wrong_type = jwt.encode({"userId": lata, "type": "access", "iat": now, "exp": now + 600}, LOCAL_REFRESH)
    assert with_cookie(client, wrong_type).post(REFRESH).json()["message"] == "Invalid refresh token"


def test_a_new_login_retires_the_previous_refresh_token(client: TestClient, lata: str) -> None:
    first = refresh_cookie(sign_in(client))
    time.sleep(1)
    sign_in(client)
    response = with_cookie(client, first).post(REFRESH)
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Refresh token not found"}


def test_an_expired_stored_token(client: TestClient, lata: str, db_session: Session) -> None:
    token = refresh_cookie(sign_in(client))
    db_session.execute(update(AccountsRefreshToken).values(expires_at=clock.utcnow() - timedelta(seconds=1)))
    db_session.commit()
    assert with_cookie(client, token).post(REFRESH).json() == {"success": False, "message": "Refresh token expired"}


def test_a_deleted_admin_can_no_longer_refresh(client: TestClient, lata: str, db_session: Session) -> None:
    from pyservices.accounts.models import AccountsAdmin

    token = refresh_cookie(sign_in(client))
    db_session.execute(update(AccountsAdmin).where(AccountsAdmin.user_id == lata).values(deleted_at=clock.utcnow()))
    db_session.commit()
    assert with_cookie(client, token).post(REFRESH).json()["message"] == "Invalid refresh token"
    assert db_session.scalar(select(func.count()).where(AccountsRefreshToken.user_id == lata)) == 0


def test_refresh_tokens_are_stored_only_as_hashes(client: TestClient, lata: str, db_session: Session) -> None:
    token = refresh_cookie(sign_in(client))
    stored = db_session.scalar(select(AccountsRefreshToken.token_hash).where(AccountsRefreshToken.user_id == lata))
    assert stored is not None and len(stored) == 32 and token.encode() not in stored


# --- GET /user/profile -------------------------------------------------------------------------------------------


def test_profile_answers_like_node(client: TestClient, lata: str) -> None:
    token = refresh_cookie(sign_in(client))
    response = with_cookie(client, token).get(PROFILE)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"success", "data"} and body["success"] is True
    data = decrypt_request(body["data"], API_KEY)
    assert set(data) == {"role", "accessToken", "id"}
    assert (data["role"], data["id"]) == ("superadmin", lata)
    assert jwt.decode(data["accessToken"], LOCAL_ACCESS, algorithms=["HS256"])["type"] == "access"


def test_profile_without_cookie(client: TestClient) -> None:
    response = client.get(PROFILE)
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Unauthorized"}


def test_profile_with_a_bad_cookie(client: TestClient) -> None:
    response = with_cookie(client, "garbage").get(PROFILE)
    assert response.status_code == 403
    assert response.json() == {"success": False, "message": "Invalid refresh token"}


# --- GET /user/logout --------------------------------------------------------------------------------------------


def test_logout_retires_the_token(client: TestClient, lata: str) -> None:
    token = refresh_cookie(sign_in(client))
    response = with_cookie(client, token).get(LOGOUT)
    assert response.status_code == 204
    assert "refreshToken=" in response.headers["set-cookie"]
    assert with_cookie(client, token).post(REFRESH).json()["message"] == "Refresh token not found"


def test_logout_without_cookie_is_still_204(client: TestClient) -> None:
    assert client.get(LOGOUT).status_code == 204
