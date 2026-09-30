"""Application settings.

Core settings live here. A module that needs its own settings defines a separate
``BaseSettings`` subclass with its own env prefix (see ``modules/onboarding/settings.py``)
and reuses ``BASE_SETTINGS_CONFIG`` so every settings class reads the same ``.env`` file.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_SETTINGS_CONFIG = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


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
