"""Application settings.

Core settings live here. A module that needs its own settings defines a separate
``BaseSettings`` subclass with its own env prefix (see ``modules/onboarding/settings.py``)
and reuses ``BASE_SETTINGS_CONFIG`` so every settings class reads the same ``.env`` file.

Real environment variables always override values from the ``.env`` file.
"""

import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# The PyServices/ folder. This assumes the editable/source install that `uv sync` creates;
# a non-editable install (e.g. a built wheel in site-packages) must set PYSERVICES_ENV_FILE.
PROJECT_ROOT = Path(__file__).resolve().parents[2]

ENV_FILE_VAR = "PYSERVICES_ENV_FILE"


def resolve_env_file() -> Path:
    """``$PYSERVICES_ENV_FILE`` if set, otherwise ``PROJECT_ROOT / ".env"`` (independent of the cwd)."""
    override = os.environ.get(ENV_FILE_VAR)
    return Path(override) if override else PROJECT_ROOT / ".env"


BASE_SETTINGS_CONFIG = SettingsConfigDict(env_file=resolve_env_file(), env_file_encoding="utf-8", extra="ignore")


class Settings(BaseSettings):
    model_config = BASE_SETTINGS_CONFIG

    environment: str = "development"
    # Comma-separated so it can be set as a plain env var: ENABLED_MODULES=onboarding,other
    enabled_modules: str = "onboarding"
    frontend_url: str = "http://localhost:5174"
    public_base_url: str = "http://localhost:8000"

    @property
    def enabled_module_names(self) -> list[str]:
        return [name.strip() for name in self.enabled_modules.split(",") if name.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
