from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter

from pyservices.core.permissions import PermissionDef

# Every module is mounted under f"{API_PREFIX}/{module.name}".
API_PREFIX = "/api/v1"


@dataclass(frozen=True)
class Module:
    """A feature module mounted by ``create_app`` at ``/api/v1/<name>``."""

    name: str
    router: APIRouter
    template_dir: Path | None = None
    # Reserved: prefix for this module's database tables once persistence is added.
    table_prefix: str | None = None
    # Development-only routes, also mounted at /api/v1/<name>, but only when ENVIRONMENT=development
    # and DEV_API_KEY is set (see core/dev.py). Protect each route with `require_dev_api_key`.
    dev_router: APIRouter | None = None
    # Mounted at the root of the host, outside /api/v1, for the few addresses people see (B115: the /f/<token> links).
    root_router: APIRouter | None = None
    # The module's permission catalogue (PRD database §10.9, §12); `core.auth.require(..., module=name)` checks it.
    permissions: tuple[PermissionDef, ...] = ()
