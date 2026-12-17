"""Authentication and permissions (PRD API §3.2, B24).

``current_user`` verifies the access token exactly like Node (HS256 only, ``exp`` required, ``userId`` a string,
``type == "access"``), looks the admin up in the active admin directory (live rows only, roles ``admin`` /
``superadmin``) and builds the ``AuthUser``. An expired token -> 401 ``{"error":"expired token"}`` (Node's exact body);
anything else -> 403. Only the ``Authorization: Bearer`` header is read, never a cookie. Nothing here logs a token.

``AUTH_SOURCE`` (B104) picks the directory and the secret: ``node`` = Node's ``Admins`` table and Node's
``ACCESS_TOKEN_SECRET``; ``local`` = PyServices' ``accounts_admins`` and ``LOCAL_ACCESS_TOKEN_SECRET``. Each mode
refuses the other's tokens, because they are signed with different secrets. The names ``get_node_admins`` /
``NodeAdmins`` are kept (tests override them); they mean "the active admin directory".
"""

import inspect
import threading
from collections.abc import Callable
from typing import Annotated

import jwt
from fastapi import Depends, FastAPI, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.admin_directory import AdminDirectory, build_admin_directory
from pyservices.core.config import Settings
from pyservices.core.db import DbSession, get_engine
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.history import Actor
from pyservices.core.http import forbidden
from pyservices.core.models.core import CoreSuperadmin
from pyservices.core.permissions import AuthUser, PermissionService

EXPIRED_TOKEN_BODY = {"error": "expired token"}
_ADMIN_ROLES = ("admin", "superadmin")
_node_admins_lock = threading.Lock()


class ExpiredToken(Exception):
    """Answered 401 with exactly ``EXPIRED_TOKEN_BODY`` (no other keys), like Node."""


async def _expired_token_handler(request: Request, exc: ExpiredToken) -> Response:
    return Utf8JSONResponse(status_code=401, content=EXPIRED_TOKEN_BODY)


def install_auth_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ExpiredToken, _expired_token_handler)


# --- The admin directory: one per app (Node's 60 s cache is shared by every request) ---------------------------------


def app_node_admins(app: FastAPI) -> AdminDirectory:
    """The app's active admin directory (``AUTH_SOURCE``, B104), built on first use from ``get_engine()``:
    ``accounts_admins`` for ``local``, Node's ``Admins`` (``NODE_DB_NAME``) for ``node``.
    ``ConfigMissing("NODE_DB_NAME")`` (``node`` only) / ``ConfigMissing("DATABASE_URL")`` when not set."""
    directory = getattr(app.state, "node_admins", None)
    if directory is not None:
        return directory
    with _node_admins_lock:
        directory = getattr(app.state, "node_admins", None)
        if directory is None:
            settings: Settings = app.state.settings
            directory = app.state.node_admins = build_admin_directory(settings, get_engine())
    return directory


def get_node_admins(request: Request, session: DbSession) -> AdminDirectory:
    """Dependency (tests override it): the app's directory bound to the route's session, so its lookups use the
    request's one connection (B54). Overrides take ``request: Request`` (or nothing): the health check and the
    start-up check call the override themselves, outside FastAPI's dependency injection."""
    return app_node_admins(request.app).bound(session)


def resolve_node_admins(app: FastAPI, request: Request | None = None) -> AdminDirectory:
    """``get_node_admins`` or its override, for code that runs outside dependency injection (health, lifespan): the
    unbound directory (on the engine; there is no request session)."""
    provider = app.dependency_overrides.get(get_node_admins, get_node_admins)
    if provider is get_node_admins:
        return app_node_admins(app)
    if not inspect.signature(provider).parameters:
        return provider()
    return provider(request or Request({"type": "http", "app": app, "headers": []}))


NodeAdmins = Annotated[AdminDirectory, Depends(get_node_admins)]


# --- current_user ------------------------------------------------------------------------------------------------


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    token = token.strip()
    return token if scheme.lower() == "bearer" and token else None


def access_token_secret(settings: Settings) -> str:
    """The secret access tokens are signed with: ``LOCAL_ACCESS_TOKEN_SECRET`` when ``AUTH_SOURCE=local``, else
    Node's ``ACCESS_TOKEN_SECRET`` (B104). ``ConfigMissing`` naming the key when it is not set."""
    if settings.auth_source == "local":
        secret, key_name = settings.local_access_token_secret, "LOCAL_ACCESS_TOKEN_SECRET"
    else:
        secret, key_name = settings.access_token_secret, "ACCESS_TOKEN_SECRET"
    if secret is None:
        raise ConfigMissing(key_name)
    return secret.get_secret_value()


def current_user(request: Request, session: DbSession, node_admins: NodeAdmins) -> AuthUser:
    """§3.2 steps 1-6. Takes the route's own session (``DbSession``, B24)."""
    # 1. Bearer header only (case-insensitive scheme); never a cookie.
    token = _bearer_token(request)
    if token is None:
        raise forbidden()
    # 2. The active login's access-token secret (Node's, or PyServices' own: B104), HS256 only, exp required.
    settings: Settings = request.app.state.settings
    secret = access_token_secret(settings)
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp"]})
    except jwt.ExpiredSignatureError:
        raise ExpiredToken() from None
    except jwt.PyJWTError:
        raise forbidden() from None
    # 3. userId a string, type "access".
    user_id = payload.get("userId")
    if not isinstance(user_id, str) or payload.get("type") != "access":
        raise forbidden()
    # 4.-5.
    user = admin_user(session, node_admins, user_id)
    if user is None:
        raise forbidden()
    # 6. AuthUser on request.state.user (the access log reads user_id), the Actor on request.state.actor.
    request.state.user = user
    request.state.actor = admin_actor(request, user)
    return user


def admin_user(session: Session, node_admins: AdminDirectory, user_id: str) -> AuthUser | None:
    """§3.2 steps 4-5 for ``user_id``: None without a live admin row (Node: 0 or more than 1) with role admin or
    superadmin. Also used where the user id comes from a stored record instead of a token (B89)."""
    # 4. A live admin row in the active directory (Node: 0 or more than 1 -> None) with role admin or superadmin.
    admin = node_admins.lookup_live(user_id)
    if admin is None or admin.role not in _ADMIN_ROLES:
        return None
    # 5. A superadmin (Node's or accounts_admins') is a superadmin here only with an active core_superadmins row.
    confirmed = (
        session.scalar(
            select(CoreSuperadmin.id).where(CoreSuperadmin.admin_user_id == user_id, CoreSuperadmin.active.is_(True))
        )
        is not None
    )
    return AuthUser(
        user_id=user_id,
        first_name=admin.first_name,
        last_name=admin.last_name,
        email=admin.email,
        node_role=admin.role,  # type: ignore[arg-type]  # checked against _ADMIN_ROLES above
        superadmin_confirmed=confirmed,
    )


def admin_actor(request: Request, user: AuthUser) -> Actor:
    """The change-history actor of ``user`` for this request."""
    return Actor(
        type="admin",
        user_id=user.user_id,
        name=user.display_name,
        email=user.email,
        role=user.role,
        ip=request.client.host if request.client else None,
    )


CurrentUser = Annotated[AuthUser, Depends(current_user)]


# --- Permissions -------------------------------------------------------------------------------------------------


def permission_service(request: Request, session: DbSession, module: str = "onboarding") -> PermissionService:
    """The request's ``PermissionService`` for ``module`` (one per module per request, so every check shares its
    cache)."""
    services: dict[str, PermissionService] | None = getattr(request.state, "permission_services", None)
    if services is None:
        services = request.state.permission_services = {}
    service = services.get(module)
    if service is None:
        defs = request.app.state.modules[module].permissions
        service = services[module] = PermissionService(session, module, defs)
    return service


def require(permission: str, *, module: str = "onboarding") -> Callable[..., AuthUser]:
    """``Depends(require("answers.review"))``: the user, or 403 without the permission (checked before the body)."""

    def dependency(request: Request, session: DbSession, user: CurrentUser) -> AuthUser:
        if not permission_service(request, session, module).has(user, permission):
            raise forbidden()
        return user

    return dependency


def require_any(*permissions: str, module: str = "onboarding") -> Callable[..., AuthUser]:
    """The user, or 403 unless they have at least one of ``permissions``."""

    def dependency(request: Request, session: DbSession, user: CurrentUser) -> AuthUser:
        service = permission_service(request, session, module)
        if not any(service.has(user, permission) for permission in permissions):
            raise forbidden()
        return user

    return dependency


def require_superadmin() -> Callable[..., AuthUser]:
    """The user, or 403 unless they are a confirmed superadmin."""

    def dependency(user: CurrentUser) -> AuthUser:
        if user.role != "superadmin":
            raise forbidden()
        return user

    return dependency
