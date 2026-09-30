"""FastAPI entry point: ``uvicorn pyservices.main:create_app --factory``."""

import importlib
import logging

from fastapi import APIRouter, FastAPI

from pyservices import __version__
from pyservices.core.config import Settings, get_settings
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

    app = FastAPI(title="SimplyFly PyServices", version=__version__)
    app.include_router(health_router, prefix=API_PREFIX, tags=["health"])

    modules = [load_module(name) for name in settings.enabled_module_names]
    for module in modules:
        app.include_router(module.router, prefix=f"{API_PREFIX}/{module.name}", tags=[module.name])
    app.state.settings = settings
    app.state.modules = {m.name: m for m in modules}

    logger.info("app created", extra={"environment": settings.environment, "modules": list(app.state.modules)})
    return app
