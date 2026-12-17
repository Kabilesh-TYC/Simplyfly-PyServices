"""The login endpoints of PyServices' own login (plan-pyservices-login §2.1, B104), mounted at ``/api/v1/accounts``
only when ``AUTH_SOURCE=local``.

They copy Node's contract (``Backend/controllers/loginController.js``, ``Backend/routes/userRoute.js``): the same paths
under the prefix, request bodies, status codes, messages, the ``refreshToken`` cookie and the encrypted ``data``. So
these routes read their own JSON and answer in Node's shapes, not through ``CamelModel`` (which would trim the
password) or the app's error format (§7 points 6 and 7 of the plan).

Deliberate differences from Node, all safer and invisible to the frontend:
- an expired or forged refresh token answers 403 ``Invalid refresh token`` (Node answers 500 for these);
- refresh and profile refuse an admin who was deleted since signing in;
- the lockout (§2.2) answers the usual 403 ``Invalid email or password``.
Nothing here logs an email, a password, a token or a hash.
"""

import logging
import re
from typing import Annotated, Any

from fastapi import APIRouter, Body, Request, Response
from sqlalchemy.orm import Session

from pyservices.accounts import service
from pyservices.accounts.crypto import encrypt_response
from pyservices.accounts.tokens import (
    InvalidToken,
    Secrets,
    issue_access,
    issue_refresh,
    secrets_of,
    verify_refresh,
)
from pyservices.core.config import Settings
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import ConfigMissing

logger = logging.getLogger(__name__)

router = APIRouter()

COOKIE = "refreshToken"
COOKIE_MAX_AGE = 30 * 24 * 60 * 60  # Node's cookie maxAge (30 days; the token inside lasts 7)
# Roughly what express-validator's isEmail accepts: one @, no spaces, a dot in the domain.
_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")

MSG_LOGIN_OK = "Login successful"
MSG_BAD_LOGIN = "Invalid email or password"
MSG_LOGIN_ERROR = "An error occurred during login. Please try again later."
MSG_REFRESH_REQUIRED = "Refresh token is required"
MSG_REFRESH_INVALID = "Invalid refresh token"
MSG_REFRESH_NOT_FOUND = "Refresh token not found"
MSG_REFRESH_EXPIRED = "Refresh token expired"
MSG_REFRESHED = "Token refreshed successfully"
MSG_REFRESH_ERROR = "Failed Login Again !"
MSG_UNAUTHORIZED = "Unauthorized"
MSG_USER_NOT_FOUND = "User not found"
MSG_SERVER_ERROR = "Internal server error"
MSG_LOGOUT_ERROR = "Logout failed"


def _json(status: int, body: dict[str, Any]) -> Utf8JSONResponse:
    return Utf8JSONResponse(status_code=status, content=body)


def _failure(status: int, message: str) -> Utf8JSONResponse:
    return _json(status, {"success": False, "message": message})


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _api_key(settings: Settings) -> str:
    if settings.api_secret_key is None:
        raise ConfigMissing("API_SECRET_KEY")
    return settings.api_secret_key.get_secret_value()


def _cookie_options(settings: Settings) -> dict[str, Any]:
    """Node's cookieOptions: httpOnly, secure outside development, sameSite lax, path /."""
    return {"httponly": True, "secure": not settings.is_development, "samesite": "lax", "path": "/"}


def _set_cookie(response: Response, settings: Settings, token: str) -> None:
    response.set_cookie(COOKIE, token, max_age=COOKIE_MAX_AGE, **_cookie_options(settings))


def _clear_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(COOKIE, **_cookie_options(settings))


def _field_error(path: str, message: str, body: dict[str, Any]) -> dict[str, Any]:
    """One express-validator error. The value is echoed as Node does, except a password, which is never echoed."""
    error: dict[str, Any] = {"type": "field", "msg": message, "path": path, "location": "body"}
    if path in body and path != "password":
        error["value"] = body[path]
    elif path == "password" and path in body:
        error["value"] = ""
    return error


# --- POST /user/login --------------------------------------------------------------------------------------------


@router.post("/user/login")
def login(request: Request, session: DbSession, payload: Annotated[Any, Body()] = None) -> Response:
    body = payload if isinstance(payload, dict) else {}
    email, password = body.get("email"), body.get("password")
    errors = []
    if not isinstance(email, str) or not _EMAIL_RE.fullmatch(email):
        errors.append(_field_error("email", "Invalid email format.", body))
    if not isinstance(password, str) or not password:
        errors.append(_field_error("password", "Please enter a password", body))
    if errors:
        return _json(422, {"success": False, "errors": errors})

    settings = _settings(request)
    try:
        admin = service.authenticate(session, email, password)  # type: ignore[arg-type]  # checked above
        if admin is None:
            return _failure(403, MSG_BAD_LOGIN)
        secrets = secrets_of(settings)
        access, refresh = issue_access(admin.user_id, secrets), issue_refresh(admin.user_id, secrets)
        service.store_refresh_token(session, admin.user_id, refresh)
        data = encrypt_response({"accessToken": access, "role": admin.role}, _api_key(settings))
    except Exception as exc:
        session.rollback()
        logger.error("accounts_login_failed", extra={"error": type(exc).__name__})
        return _failure(500, MSG_LOGIN_ERROR)
    response = _json(200, {"success": True, "message": MSG_LOGIN_OK, "data": data})
    _set_cookie(response, settings, refresh)
    return response


# --- POST /auth/refresh-token --------------------------------------------------------------------------------------


def _check_refresh(session: Session, secrets: Secrets, token: str) -> tuple[str | None, str | None]:
    """(user id, None) for a usable refresh token, else (None, Node's message)."""
    try:
        user_id = verify_refresh(token, secrets)
    except InvalidToken:  # expired too: Node answers 500 here, a 403 is what the frontend expects for "signed out"
        return None, MSG_REFRESH_INVALID
    stored = service.stored_refresh_token(session, user_id, token)
    if not stored.found:
        return None, MSG_REFRESH_NOT_FOUND
    if stored.expired:
        return None, MSG_REFRESH_EXPIRED
    if service.live_admin_by_user_id(session, user_id) is None:  # deleted since signing in
        service.forget_user_tokens(session, user_id)
        return None, MSG_REFRESH_INVALID
    return user_id, None


@router.post("/auth/refresh-token")
def refresh_token(request: Request, session: DbSession) -> Response:
    settings = _settings(request)
    token = request.cookies.get(COOKIE)
    if not token:
        return _failure(403, MSG_REFRESH_REQUIRED)
    try:
        secrets = secrets_of(settings)
        user_id, problem = _check_refresh(session, secrets, token)
        if user_id is not None:
            access = issue_access(user_id, secrets)
            return _json(200, {"success": True, "message": MSG_REFRESHED, "accessToken": access})
        response = _failure(403, problem or MSG_REFRESH_INVALID)
    except Exception as exc:
        session.rollback()
        logger.error("accounts_refresh_failed", extra={"error": type(exc).__name__})
        response = _failure(500, MSG_REFRESH_ERROR)
    _clear_cookie(response, settings)
    return response


# --- GET /user/profile -----------------------------------------------------------------------------------------


@router.get("/user/profile")
def profile(request: Request, session: DbSession) -> Response:
    """The session check on page load: a new access token and the role, from the refresh cookie."""
    settings = _settings(request)
    token = request.cookies.get(COOKIE)
    if not token:
        return _failure(403, MSG_UNAUTHORIZED)
    try:
        secrets = secrets_of(settings)
        try:
            user_id = verify_refresh(token, secrets)
        except InvalidToken:
            user_id = None
        stored = service.stored_refresh_token(session, user_id, token) if user_id else None
        if user_id is None or stored is None or not stored.found or stored.expired:
            response = _failure(403, MSG_REFRESH_INVALID)
            _clear_cookie(response, settings)
            return response
        admin = service.live_admin_by_user_id(session, user_id)
        if admin is None:
            return _failure(404, MSG_USER_NOT_FOUND)
        data = encrypt_response(
            {"role": admin.role, "accessToken": issue_access(user_id, secrets), "id": user_id}, _api_key(settings)
        )
    except Exception as exc:
        session.rollback()
        logger.error("accounts_profile_failed", extra={"error": type(exc).__name__})
        return _failure(500, MSG_SERVER_ERROR)
    return _json(200, {"success": True, "data": data})


# --- GET /user/logout ------------------------------------------------------------------------------------------


@router.get("/user/logout")
def logout(request: Request, session: DbSession) -> Response:
    settings = _settings(request)
    token = request.cookies.get(COOKIE)
    try:
        if token:
            service.forget_refresh_token(session, token)
    except Exception as exc:
        session.rollback()
        logger.error("accounts_logout_failed", extra={"error": type(exc).__name__})
        return _json(500, {"message": MSG_LOGOUT_ERROR})
    response = Response(status_code=204)
    _clear_cookie(response, settings)
    return response
