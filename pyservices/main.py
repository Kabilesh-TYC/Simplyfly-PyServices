"""FastAPI entry point: ``uvicorn pyservices.main:create_app --factory``."""

import importlib
import logging

from fastapi import APIRouter, FastAPI

from pyservices import __version__
from pyservices.core.config import Settings, get_settings
from pyservices.core.errors import install_error_handlers
from pyservices.core.logging import setup_logging
from pyservices.core.module import Module

API_PREFIX = "/api/v1"

logger = logging.getLogger(__name__)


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


health_router = APIRouter()


@health_router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging()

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
    app = FastAPI(title="SimplyFly PyServices", version=__version__, redoc_url=None, **docs)
    install_error_handlers(app)
    app.include_router(health_router, prefix=API_PREFIX, tags=["health"])

    modules = [load_module(name) for name in settings.enabled_module_names]
    dev_mounted: list[str] = []
    for module in modules:
        prefix = f"{API_PREFIX}/{module.name}"
        app.include_router(module.router, prefix=prefix, tags=[module.name])
        # Dev routes are not registered at all unless enabled, so they 404 and stay out of OpenAPI.
        if module.dev_router is not None and settings.dev_routes_enabled:
            app.include_router(module.dev_router, prefix=prefix, tags=[f"{module.name} (dev only)"])
            dev_mounted.append(module.name)
    app.state.settings = settings
    app.state.modules = {m.name: m for m in modules}

    logger.info("app created", extra={"environment": settings.environment, "modules": list(app.state.modules)})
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
