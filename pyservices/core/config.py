"""Application settings.

Core settings live here. A module that needs its own settings defines a separate
``BaseSettings`` subclass with its own env prefix (see ``modules/onboarding/settings.py``)
and reuses ``BASE_SETTINGS_CONFIG`` so every settings class reads the same ``.env`` file.

Real environment variables always override values from the ``.env`` file.
"""

import base64
import binascii
import os
import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from pyservices.core.exceptions import ConfigMissing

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
    # hide_input_in_errors: a ValidationError never echoes an input value (secrets included).
    model_config = SettingsConfigDict(**BASE_SETTINGS_CONFIG, hide_input_in_errors=True)

    environment: str = "development"
    # Comma-separated so it can be set as a plain env var: ENABLED_MODULES=onboarding,other
    enabled_modules: str = "onboarding"
    frontend_url: str = "http://localhost:5174"
    public_base_url: str = "http://localhost:8000"
    # Enables the development-only routes (Module.dev_router) when ENVIRONMENT=development; see core/dev.py.
    dev_api_key: SecretStr | None = None

    # --- Logging (B69, core/logging.py) ---
    # text = readable lines (console and files); json = JSON lines, for a log collection tool.
    log_format: Literal["text", "json"] = "text"
    # The API and the worker also write to <log_dir>/<YYYY-MM-Month>/week_<N>_<api|worker>.log; blank = no files.
    # Relative paths resolve against PROJECT_ROOT.
    log_dir: Path | None = PROJECT_ROOT / "logs"
    log_retention_months: int = Field(default=3, ge=0)  # month folders kept, the current one included; 0 = all

    # --- Mail (see core/mailer.py) ---
    # "file" writes .eml files instead of sending, so nothing leaves the machine by accident. "smtp" = Gmail (SMTP to
    # send, IMAP to read); "graph" = a Microsoft 365 mailbox through Microsoft Graph (B108, B109).
    mail_backend: Literal["file", "smtp", "graph"] = "file"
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

    # --- Microsoft Graph (MAIL_BACKEND=graph; B108, B109, core/graph.py) ---
    # The app registration (tenant, client, and a secret or a certificate) and the mailbox it sends from and reads.
    # Optional like the keys above: GraphMailer raises MailerNotConfiguredError on its first send when one is missing.
    azure_tenant_id: str | None = None
    azure_client_id: str | None = None
    azure_client_secret: SecretStr | None = None
    # A PEM file holding the certificate and its private key: the other way to sign in. Not both (check_settings).
    azure_certificate_path: Path | None = None  # relative paths resolve against PROJECT_ROOT
    azure_mailbox: str | None = None
    azure_timeout_seconds: float = 30

    # --- Database, Node login, encryption, storage (PRD database §3) ---
    # All optional: a component that needs a missing key raises ConfigMissing when first used.
    # No format validators here (a ValidationError would print the input); format checks are in check_settings().
    database_url: SecretStr | None = None
    migration_database_url: SecretStr | None = None
    test_database_url: SecretStr | None = None
    node_db_name: str | None = None
    test_node_db_name: str = "pyservices_test_node"
    access_token_secret: SecretStr | None = None

    # --- Who signs people in (plan-pyservices-login §3.1, B104) ---
    # node  = Node (SimplyFly) signs in; PyServices checks Node's tokens (ACCESS_TOKEN_SECRET) against Node's Admins
    #         table (NODE_DB_NAME). PyServices' own login is off: its routes are not mounted, its tables never read.
    # local = PyServices signs in (/api/v1/accounts/user/login, ...: the `accounts` package) with its own accounts
    #         (accounts_admins) and its own secrets (LOCAL_*); Node's database and Node's tokens are never used.
    auth_source: Literal["node", "local"] = "node"
    local_access_token_secret: SecretStr | None = None
    local_refresh_token_secret: SecretStr | None = None
    # The key of the encrypted `data` in login answers; equals Node's API_SECRET_KEY and the UI's VITE_API_SECRET_KEY.
    api_secret_key: SecretStr | None = None
    encryption_keys: SecretStr | None = None
    hmac_keys: SecretStr | None = None
    storage_backend: str = "local"
    storage_local_dir: str = "out/storage"
    s3_bucket: str | None = None
    s3_prefix: str = "pyservices"
    aws_region: str | None = None

    # --- Inbox, AI providers, IFSC lookup (PRD API §2) ---
    # Optional like the keys above; checked where they are used (ConfigMissing). IMAP_USERNAME / IMAP_PASSWORD default
    # to the SMTP values (see _imap_defaults_to_smtp).
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    imap_username: str | None = None
    imap_password: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    ifsc_data_file: str | None = None

    # --- Zoho Forms webhook (B73) ---
    # The value Zoho sends in the X-Zoho-Secret header; at least 32 characters. Not set = the webhook answers 404.
    zoho_forms_webhook_secret: SecretStr | None = None

    @field_validator(
        "dev_api_key",
        "smtp_username",
        "smtp_password",
        "mail_from_address",
        "azure_tenant_id",
        "azure_client_id",
        "azure_client_secret",
        "azure_certificate_path",
        "azure_mailbox",
        "database_url",
        "migration_database_url",
        "test_database_url",
        "node_db_name",
        "access_token_secret",
        "local_access_token_secret",
        "local_refresh_token_secret",
        "api_secret_key",
        "encryption_keys",
        "hmac_keys",
        "s3_bucket",
        "aws_region",
        "imap_username",
        "imap_password",
        "anthropic_api_key",
        "openai_api_key",
        "ifsc_data_file",
        "zoho_forms_webhook_secret",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # The blank `SMTP_USERNAME=` / `DATABASE_URL=` lines copied from .env.example mean "not set".
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _imap_defaults_to_smtp(self) -> "Settings":
        # The inbox is the sending Gmail account unless IMAP_USERNAME / IMAP_PASSWORD say otherwise (PRD API §2).
        if self.imap_username is None:
            self.imap_username = self.smtp_username
        if self.imap_password is None:
            self.imap_password = self.smtp_password
        return self

    @field_validator("mail_file_dir", "azure_certificate_path")
    @classmethod
    def _resolve_against_project_root(cls, value: Path | None) -> Path | None:
        return value if value is None or value.is_absolute() else PROJECT_ROOT / value

    @field_validator("log_dir", mode="before")
    @classmethod
    def _resolve_log_dir(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None  # LOG_DIR= : no log files
        path = Path(value) if isinstance(value, str) else value
        return path if not isinstance(path, Path) or path.is_absolute() else PROJECT_ROOT / path

    @property
    def is_development(self) -> bool:
        return self.environment == "development"

    @property
    def dev_routes_enabled(self) -> bool:
        return self.is_development and self.dev_api_key is not None

    @property
    def sender_address(self) -> str | None:
        """The From address and the base of reply addresses: ``AZURE_MAILBOX`` with ``MAIL_BACKEND=graph`` (B109: the
        Gmail keys stay untouched, so switching is ``MAIL_BACKEND`` alone), else ``MAIL_FROM_ADDRESS`` or
        ``SMTP_USERNAME``."""
        if self.mail_backend == "graph":
            return self.azure_mailbox
        return self.mail_from_address or self.smtp_username

    @property
    def sender_address_keys(self) -> str:
        """The keys behind ``sender_address``, for "not configured" messages."""
        return "AZURE_MAILBOX" if self.mail_backend == "graph" else "MAIL_FROM_ADDRESS or SMTP_USERNAME"

    @property
    def mailbox_address(self) -> str | None:
        """The mailbox the inbox reader reads (B108): ``AZURE_MAILBOX`` with ``MAIL_BACKEND=graph``, else
        ``IMAP_USERNAME``, which defaults to ``SMTP_USERNAME``. It names the ``onboarding_inbox_state`` rows and the
        ``mailbox`` of stored inbound emails."""
        if self.mail_backend == "graph":
            return self.azure_mailbox
        return self.imap_username

    @property
    def mailbox_address_keys(self) -> str:
        """The keys behind ``mailbox_address``, for "not configured" messages."""
        return "AZURE_MAILBOX" if self.mail_backend == "graph" else "IMAP_USERNAME or SMTP_USERNAME"

    @property
    def enabled_module_names(self) -> list[str]:
        return [name.strip() for name in self.enabled_modules.split(",") if name.strip()]


_KEY_ID_RE = re.compile(r"^[a-z0-9]{1,20}$")
_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_HMAC_MIN_BYTES = 32
ZOHO_SECRET_MIN_LENGTH = 32  # B73


def _decoded_fernet_key(key: str) -> bytes | None:
    try:
        decoded = base64.urlsafe_b64decode(key.encode("ascii"))
    except (binascii.Error, ValueError):
        return None
    return decoded if len(decoded) == 32 else None


def _decoded_hmac_key(key: str) -> bytes | None:
    try:
        decoded = base64.b64decode(key.encode("ascii"), validate=True)
    except (binascii.Error, ValueError):
        return None
    return decoded if len(decoded) >= _HMAC_MIN_BYTES else None


def _parse_key_list(raw: str, decode: Callable[[str], bytes | None]) -> list[tuple[str, bytes]] | None:
    """``id:key[,id:key...]`` → ``[(id, decoded key)]``, current first; None when an id is invalid or repeated, or a key
    is not accepted by ``decode``. Returns None instead of raising, so no exception ever carries a key."""
    keys: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for entry in raw.split(","):
        key_id, sep, key = entry.strip().partition(":")
        decoded = decode(key) if sep else None
        if decoded is None or not _KEY_ID_RE.fullmatch(key_id) or key_id in seen:
            return None
        seen.add(key_id)
        keys.append((key_id, decoded))
    return keys


_KEY_LISTS: dict[str, tuple[str, Callable[[str], bytes | None]]] = {
    "ENCRYPTION_KEYS": ("encryption_keys", _decoded_fernet_key),
    "HMAC_KEYS": ("hmac_keys", _decoded_hmac_key),
}


def read_key_list(settings: Settings, key_name: Literal["ENCRYPTION_KEYS", "HMAC_KEYS"]) -> list[tuple[str, bytes]]:
    """The decoded keys of ``ENCRYPTION_KEYS`` / ``HMAC_KEYS``, current first (§3).

    ``ConfigMissing(key_name)`` when the key is not set; ``ValueError(f"{key_name} is malformed")`` (key name only,
    raised outside any ``except`` block) when its format is wrong.
    """
    field, decode = _KEY_LISTS[key_name]
    secret: SecretStr | None = getattr(settings, field)
    if secret is None:
        raise ConfigMissing(key_name)
    keys = _parse_key_list(secret.get_secret_value(), decode)
    if keys is None:
        raise ValueError(f"{key_name} is malformed")
    return keys


def check_settings(settings: Settings) -> None:
    """Check the format of the keys that are set; raise ``ValueError(f"{KEY} is malformed")``.

    The message names the key only, and the error is raised outside any ``except`` block, so neither
    ``__cause__`` nor ``__context__`` carries the value. Missing keys are not checked here (ConfigMissing).
    """
    for key_name, (field, _) in _KEY_LISTS.items():
        if getattr(settings, field) is not None:
            read_key_list(settings, key_name)
    if settings.node_db_name is not None and not _DB_NAME_RE.fullmatch(settings.node_db_name):
        raise ValueError("NODE_DB_NAME is malformed")
    secret = settings.zoho_forms_webhook_secret
    if secret is not None and not _zoho_secret_ok(secret.get_secret_value()):
        raise ValueError("ZOHO_FORMS_WEBHOOK_SECRET is malformed")
    if settings.azure_client_secret is not None and settings.azure_certificate_path is not None:
        raise ValueError("AZURE_CLIENT_SECRET and AZURE_CERTIFICATE_PATH are both set; keep one")


def _zoho_secret_ok(value: str) -> bool:
    """At least 32 printable ASCII characters without spaces (it travels in an HTTP header)."""
    return len(value) >= ZOHO_SECRET_MIN_LENGTH and value.isascii() and value.isprintable() and " " not in value


LOCAL_SECRET_MIN_LENGTH = 32  # B104


def check_auth_settings(settings: Settings) -> None:
    """With ``AUTH_SOURCE=local``, PyServices' own login must have its keys (B104); raise ``ValueError`` naming the key
    only, never its value. With ``AUTH_SOURCE=node`` the ``LOCAL_*`` keys and ``API_SECRET_KEY`` are not read.

    The two ``LOCAL_*`` secrets must be at least 32 characters, differ from each other, and differ from Node's
    ``ACCESS_TOKEN_SECRET``: a shared secret would let a token of one login be accepted by the other.
    """
    if settings.auth_source != "local":
        return
    values: dict[str, str | None] = {}
    for key_name, field in (
        ("LOCAL_ACCESS_TOKEN_SECRET", "local_access_token_secret"),
        ("LOCAL_REFRESH_TOKEN_SECRET", "local_refresh_token_secret"),
        ("API_SECRET_KEY", "api_secret_key"),
    ):
        secret: SecretStr | None = getattr(settings, field)
        if secret is None:
            raise ValueError(f"{key_name} is required when AUTH_SOURCE=local")
        values[key_name] = secret.get_secret_value()
    node = None if settings.access_token_secret is None else settings.access_token_secret.get_secret_value()
    access, refresh = values["LOCAL_ACCESS_TOKEN_SECRET"], values["LOCAL_REFRESH_TOKEN_SECRET"]
    for key_name, value in (("LOCAL_ACCESS_TOKEN_SECRET", access), ("LOCAL_REFRESH_TOKEN_SECRET", refresh)):
        if len(value or "") < LOCAL_SECRET_MIN_LENGTH:
            raise ValueError(f"{key_name} must be at least {LOCAL_SECRET_MIN_LENGTH} characters")
        if value == node:
            raise ValueError(f"{key_name} must differ from ACCESS_TOKEN_SECRET")
    if access == refresh:
        raise ValueError("LOCAL_ACCESS_TOKEN_SECRET and LOCAL_REFRESH_TOKEN_SECRET must differ")


@lru_cache
def get_settings() -> Settings:
    return Settings()
