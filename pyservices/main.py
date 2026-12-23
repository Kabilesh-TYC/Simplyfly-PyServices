"""FastAPI entry point: ``uvicorn pyservices.main:create_app --factory``."""

import importlib
import importlib.metadata
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select, text

from pyservices import __version__
from pyservices.core import clock
from pyservices.core.auth import CurrentUser, install_auth_handlers, resolve_node_admins
from pyservices.core.config import Settings, check_auth_settings, check_settings, get_settings
from pyservices.core.db import get_engine
from pyservices.core.errors import Utf8JSONResponse, install_error_handlers
from pyservices.core.http import ApiRoute, CamelModel, install_http
from pyservices.core.logging import setup_logging
from pyservices.core.models.core import CoreJobRun
from pyservices.core.module import API_PREFIX, Module

logger = logging.getLogger(__name__)

WORKER_HEARTBEAT = timedelta(minutes=15)


def load_module(name: str) -> Module:
    """Import ``pyservices.modules.<name>`` and return its ``module`` object."""
    try:
        package = importlib.import_module(f"pyservices.modules.{name}")
    except ModuleNotFoundError as exc:
        raise ValueError(f"Unknown module in ENABLED_MODULES: {name!r}") from exc
    module = getattr(package, "module", None)
    if not isinstance(module, Module) or module.name != name:
        raise ValueError(f"pyservices.modules.{name} must export `module = Module(name={name!r}, ...)`")
    return module


# --- Group 1 — Platform, global part (PRD API §5.1, §5.2) ------------------------------------------------------------

platform_router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

CheckResult = Literal["ok", "fail"]


class HealthChecks(CamelModel):
    database: CheckResult
    node_admins: CheckResult
    worker: CheckResult


class Health(CamelModel):
    status: CheckResult
    version: str
    checks: HealthChecks


class Me(CamelModel):
    user_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    role: Literal["admin", "superadmin"]
    node_role: Literal["admin", "superadmin"]
    superadmin_confirmed: bool


def _check(name: str, probe: Callable[[], bool]) -> CheckResult:
    """``ok`` or ``fail``; never raises. A failure is logged with the error's class name only."""
    try:
        if probe():
            return "ok"
        logger.warning("health_check_failed", extra={"check": name})
    except Exception as exc:  # every error, ConfigMissing included (§5.1)
        logger.warning("health_check_failed", extra={"check": name, "error": type(exc).__name__})
    return "fail"


def _database_ok() -> bool:
    with get_engine().connect() as connection:
        return connection.execute(text("SELECT 1")).scalar_one() == 1


def _worker_ok() -> bool:
    """A scheduler run that succeeded and finished within the last 15 minutes."""
    query = (
        select(CoreJobRun.id)
        .where(
            CoreJobRun.job == "scheduler",
            CoreJobRun.status == "succeeded",
            CoreJobRun.finished_at >= clock.utcnow() - WORKER_HEARTBEAT,
        )
        .limit(1)
    )
    with get_engine().connect() as connection:
        return connection.execute(query).first() is not None


@platform_router.get("/health", response_model=Health, responses={503: {"model": Health}})
def health(request: Request) -> Utf8JSONResponse:
    """No login. 200 when every check is ``ok``, else 503 with the same body; never an error text."""
    checks = HealthChecks(
        database=_check("database", _database_ok),
        node_admins=_check("nodeAdmins", lambda: resolve_node_admins(request.app, request).check_schema()),
        worker=_check("worker", _worker_ok),
    )
    ok = all(result == "ok" for result in (checks.database, checks.node_admins, checks.worker))
    body = Health(status="ok" if ok else "fail", version=importlib.metadata.version("pyservices"), checks=checks)
    return Utf8JSONResponse(status_code=200 if ok else 503, content=body.model_dump(by_alias=True))


@platform_router.get("/me", response_model=Me)
def me(user: CurrentUser) -> Me:
    return Me(
        user_id=user.user_id,
        first_name=user.first_name,
        last_name=user.last_name,
        email=user.email,
        role=user.role,
        node_role=user.node_role,
        superadmin_confirmed=user.superadmin_confirmed,
    )


# --- The app -------------------------------------------------------------------------------------------------------


def _check_node_schema(app: FastAPI) -> None:
    """``check_schema()`` of the active admin directory (Node's ``Admins`` or ``accounts_admins``, B104) through
    ``get_node_admins``; any failure (ConfigMissing included) is logged, never raised."""
    error: str | None = None
    try:
        readable = resolve_node_admins(app).check_schema()
    except Exception as exc:
        readable, error = False, type(exc).__name__
    if not readable:
        logger.error("node_admins_schema_unreadable", extra={"error": error})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Start-up checks (§5.1, B23, B24): a malformed key stops the start (``ValueError`` naming the key only), and so
    does a missing or unsafe key of PyServices' own login when ``AUTH_SOURCE=local`` (B104); an unreadable admin
    directory is logged and the app still starts."""
    check_settings(app.state.settings)
    check_auth_settings(app.state.settings)
    await run_in_threadpool(_check_node_schema, app)
    yield


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings, file_tag="api")

    # Interactive docs and the schema exist only in development.
    docs = (
        {
            "docs_url": f"{API_PREFIX}/docs",
            "openapi_url": f"{API_PREFIX}/openapi.json",
            "swagger_ui_oauth2_redirect_url": f"{API_PREFIX}/docs/oauth2-redirect",
        }
        if settings.is_development
        else {"docs_url": None, "openapi_url": None}
    )
    app = FastAPI(title="SimplyFly PyServices", version=__version__, redoc_url=None, lifespan=lifespan, **docs)
    install_error_handlers(app)  # dev-only routes: ApiError -> {"error": ...}
    install_auth_handlers(app)
    install_http(app, settings)
    app.include_router(platform_router, prefix=API_PREFIX, tags=["platform"])
    # PyServices' own login (B104): mounted only when it is the active login; with AUTH_SOURCE=node these paths don't
    # exist (the app's ordinary 404) and nothing of the accounts package is read.
    if settings.auth_source == "local":
        from pyservices.accounts.admins import router as accounts_admins_router
        from pyservices.accounts.router import router as accounts_router

        app.include_router(accounts_router, prefix=f"{API_PREFIX}/accounts", tags=["accounts"])
        # Admin accounts from the Access page (B105): the app's own conventions, confirmed superadmins only.
        app.include_router(accounts_admins_router, prefix=f"{API_PREFIX}/accounts", tags=["accounts"])

    modules = [load_module(name) for name in settings.enabled_module_names]
    dev_mounted: list[str] = []
    for module in modules:
        prefix = f"{API_PREFIX}/{module.name}"
        app.include_router(module.router, prefix=prefix, tags=[module.name])
        if module.root_router is not None:
            app.include_router(module.root_router, tags=[module.name])
        # Dev routes are not registered at all unless enabled, so they 404 and stay out of OpenAPI.
        if module.dev_router is not None and settings.dev_routes_enabled:
            app.include_router(module.dev_router, prefix=prefix, tags=[f"{module.name} (dev only)"])
            dev_mounted.append(module.name)
    app.state.settings = settings
    app.state.modules = {m.name: m for m in modules}

    logger.info(
        "app created",
        extra={
            "environment": settings.environment,
            "modules": list(app.state.modules),
            "auth_source": settings.auth_source,  # B104: who signs people in (node / local)
        },
    )
    if dev_mounted:
        logger.info("dev routes mounted for: %s", ", ".join(dev_mounted), extra={"dev_routes": dev_mounted})
    else:
        if not settings.is_development:
            reason = f"ENVIRONMENT={settings.environment}"
        elif settings.dev_api_key is None:
            reason = "DEV_API_KEY not set"
        else:
            reason = "no enabled module has dev routes"
        logger.info("dev routes not mounted (%s)", reason, extra={"dev_routes": []})
    return app
