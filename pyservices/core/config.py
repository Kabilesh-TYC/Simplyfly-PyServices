"""Application settings.

Core settings live here. A module that needs its own settings defines a separate
``BaseSettings`` subclass with its own env prefix (see ``modules/onboarding/settings.py``)
and reuses ``BASE_SETTINGS_CONFIG`` so every settings class reads the same ``.env`` file.

Real environment variables always override values from the ``.env`` file.
"""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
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
    # Enables the development-only routes (Module.dev_router) when ENVIRONMENT=development; see core/dev.py.
    dev_api_key: SecretStr | None = None

    # --- Mail (see core/mailer.py) ---
    # "file" writes .eml files instead of sending, so nothing leaves the machine by accident.
    mail_backend: Literal["file", "smtp"] = "file"
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    # Credentials are optional here so the app starts without them; SmtpMailer rejects
    # missing values when it sends.
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_timeout_seconds: float = 20
    mail_from_name: str = "SIMPLYFLY.AERO"
    mail_from_address: str | None = None  # defaults to smtp_username, see `sender_address`
    mail_file_dir: Path = Path("out/mail")  # relative paths resolve against PROJECT_ROOT

    @field_validator("dev_api_key", "smtp_username", "smtp_password", "mail_from_address", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # The blank `SMTP_USERNAME=` lines copied from .env.example mean "not set".
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("mail_file_dir")
    @classmethod
    def _resolve_mail_file_dir(cls, value: Path) -> Path:
        return value if value.is_absolute() else PROJECT_ROOT / value

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @property
    def dev_routes_enabled(self) -> bool:
        return self.is_development and self.dev_api_key is not None

    @property
    def sender_address(self) -> str | None:
        return self.mail_from_address or self.smtp_username

    @property
    def enabled_module_names(self) -> list[str]:
        return [name.strip() for name in self.enabled_modules.split(",") if name.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
