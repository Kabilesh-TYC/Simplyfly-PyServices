from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter


@dataclass(frozen=True)
class Module:
    """A feature module mounted by ``create_app`` at ``/api/v1/<name>``."""

    name: str
    router: APIRouter
    template_dir: Path | None = None
    # Reserved: prefix for this module's database tables once persistence is added.
    table_prefix: str | None = None
