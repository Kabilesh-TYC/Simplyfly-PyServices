"""The mail provider in use and its account (PRD mail settings §5, B111).

A superadmin enters one account per provider on the Settings page (``core_mail_accounts``). ``current_choice`` says
what the sender, the inbox reader, the dashboard and ``GET /inbox`` use:

- ``account``: the row in use, complete. With ``decrypt=True`` (worker runs, the check job) it carries the decrypted
  ``MailAccount``; with ``decrypt=False`` (API reads) only its address and folders.
- ``file``: no row in use, in development: emails are written as ``.eml`` files and nothing is read. Never from a row,
  so a production database cannot make a server stop sending.
- ``not_set_up``: anything else (no row in use outside development, details missing, the secret unreadable). Nothing
  is sent (emails wait, B31) and nothing is read.

Secrets: decrypted only inside a worker run or a check, kept in a ``SecretStr``, never logged, returned or recorded.
A secret that cannot be decrypted with this server's ``ENCRYPTION_KEYS`` (a database copied from another server)
counts as not set up: a laptop holding a production copy cannot send as production.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.config import MailProviderName, Settings
from pyservices.core.exceptions import ConfigMissing, DecryptionFailed, NotFound
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import MSG_VALIDATION_FAILED, HttpError
from pyservices.core.ids import new_id
from pyservices.core.locking import check_upsert_version
from pyservices.core.mailer import FILE_BACKEND_FROM
from pyservices.core.models.core import CoreMailAccount

Provider = MailProviderName
PROVIDER_NAMES: dict[str, str] = {"gmail": "Gmail", "microsoft": "Microsoft 365"}
DEFAULT_FOLDERS: dict[str, tuple[str, ...]] = {
    "gmail": ("[Gmail]/All Mail", "[Gmail]/Spam"),
    "microsoft": ("inbox", "junkemail"),
}
SECRET_MAX_BYTES = 500

NO_PROVIDER = "no provider in use"
INCOMPLETE = "details incomplete"
UNREADABLE = "secret unreadable"
NOT_OFFERED = "provider not offered"  # B112: MAIL_PROVIDERS no longer names the provider in use


@dataclass(frozen=True)
class MailAccount:
    """A complete account, decrypted. Lives only inside one worker run or check."""

    provider: Provider
    address: str  # From, the base of reply addresses, the mailbox read
    folders: tuple[str, ...]
    secret: SecretStr = field(repr=False)
    tenant_id: str | None = None
    client_id: str | None = None


@dataclass(frozen=True)
class MailChoice:
    kind: Literal["file", "account", "not_set_up"]
    provider: Provider | None = None  # the row in use (None for file and for no row)
    address: str | None = None  # the row in use's address (also when not set up because of the secret)
    folders: tuple[str, ...] = ()  # read by the inbox reader; () for file and not set up
    reason: str | None = None  # not_set_up only
    account: MailAccount | None = None  # account kind with decrypt=True only

    @property
    def mailbox(self) -> str | None:
        """The mailbox the inbox reader reads (also our own address in it), or None when nothing is read."""
        return self.address if self.kind == "account" else None

    @property
    def sender_address(self) -> str | None:
        """The From address and the base of reply addresses: the account's, the file mailer's stand-in for File, or
        None when mail is not set up."""
        return FILE_BACKEND_FROM if self.kind == "file" else self.mailbox


def missing_details(row: CoreMailAccount) -> list[str]:
    """What a row lacks to be used, as API field names (``address``, ``secret``, ``tenantId``, ``clientId``)."""
    missing = []
    if not row.address:
        missing.append("address")
    if row.secret_enc is None:
        missing.append("secret")
    if row.provider == "microsoft":
        if not row.tenant_id:
            missing.append("tenantId")
        if not row.client_id:
            missing.append("clientId")
    return missing


def not_ready(row: CoreMailAccount, cipher: crypto.Crypto | None = None) -> list[str]:
    """What keeps the row from being put in use: ``missing_details`` plus ``secretUnreadable``; empty when ready."""
    missing = missing_details(row)
    if row.secret_enc is not None and decrypt_secret(row, cipher) is None:
        missing.append("secretUnreadable")
    return missing


def decrypt_secret(row: CoreMailAccount, cipher: crypto.Crypto | None = None) -> SecretStr | None:
    """The row's secret, or None when it has none or it cannot be decrypted here (other ``ENCRYPTION_KEYS``, or none
    set). Nothing about the failure is kept: no exception text, no context."""
    if row.secret_enc is None:
        return None
    try:
        return SecretStr((cipher or crypto.get_crypto()).decrypt_text(row.secret_enc))
    except (DecryptionFailed, ConfigMissing, ValueError):
        return None


def encrypt_secret(row: CoreMailAccount, secret: str, cipher: crypto.Crypto | None = None) -> None:
    """Sets ``secret_enc`` and ``enc_key_id`` with the current key."""
    cipher = cipher or crypto.get_crypto()
    row.secret_enc = cipher.encrypt_text(secret, SECRET_MAX_BYTES)
    row.enc_key_id = cipher.current_key_id


def account_rows(session: Session) -> dict[str, CoreMailAccount]:
    return {row.provider: row for row in session.scalars(select(CoreMailAccount))}


def _account(row: CoreMailAccount, secret: SecretStr) -> MailAccount:
    return MailAccount(
        provider=row.provider,  # type: ignore[arg-type]  # ck_cma_provider
        address=row.address or "",
        folders=tuple(row.folders),
        secret=secret,
        tenant_id=row.tenant_id,
        client_id=row.client_id,
    )


def choice_for(row: CoreMailAccount | None, settings: Settings, *, decrypt: bool, cipher=None) -> MailChoice:
    """``current_choice`` for a given row in use (or None)."""
    if row is None:
        if settings.is_development:
            return MailChoice("file")
        return MailChoice("not_set_up", reason=NO_PROVIDER)
    provider = row.provider  # type: ignore[assignment]
    if provider not in settings.offered_mail_providers:  # B112: mail waits until an offered provider is in use
        return MailChoice("not_set_up", provider=provider, address=row.address, reason=NOT_OFFERED)
    if missing_details(row):
        return MailChoice("not_set_up", provider=provider, address=row.address, reason=INCOMPLETE)
    if not decrypt:
        return MailChoice("account", provider=provider, address=row.address, folders=tuple(row.folders))
    secret = decrypt_secret(row, cipher)
    if secret is None:
        return MailChoice("not_set_up", provider=provider, address=row.address, reason=UNREADABLE)
    return MailChoice(
        "account",
        provider=provider,
        address=row.address,
        folders=tuple(row.folders),
        account=_account(row, secret),
    )


def current_choice(
    session: Session, settings: Settings, *, decrypt: bool, cipher: crypto.Crypto | None = None
) -> MailChoice:
    """What mail is sent and read through now (module docstring)."""
    row = session.scalars(select(CoreMailAccount).where(CoreMailAccount.active.is_(True))).one_or_none()
    return choice_for(row, settings, decrypt=decrypt, cipher=cipher)


def folders_ok(folders: Sequence[object]) -> bool:
    """1–10 distinct strings of 1–100 characters (as ``string_list`` settings)."""
    return (
        1 <= len(folders) <= 10
        and all(isinstance(f, str) and 1 <= len(f) <= 100 and f == f.strip() for f in folders)
        and len(set(folders)) == len(folders)
    )


# --- Saving and switching (PRD mail settings §7, §11) ----------------------------------------------------------------

ENTITY_TYPE = "core_mail_accounts"
GMAIL_APP_PASSWORD_LENGTH = 16
HISTORY_FIELDS = (("address", "address"), ("tenant_id", "tenantId"), ("client_id", "clientId"), ("folders", "folders"))


@dataclass(frozen=True)
class AccountInput:
    """A save from the Settings page. ``secret`` None keeps the saved one."""

    address: str | None
    tenant_id: str | None
    client_id: str | None
    secret: SecretStr | None = field(repr=False)
    folders: list[str]
    lock_version: int | None


def _label(provider: str) -> str:
    return f"Mail provider: {PROVIDER_NAMES[provider]}"


def check_offered(settings: Settings, provider: str) -> None:
    """422 ``provider_not_offered`` when ``MAIL_PROVIDERS`` does not name ``provider`` (B112)."""
    if provider not in settings.offered_mail_providers:
        raise HttpError(422, "provider_not_offered", "This server does not offer this mail provider.")


def _incomplete(missing: Sequence[str]) -> HttpError:
    return HttpError(
        422,
        "mail_account_incomplete",
        "The account is not complete.",
        [{"field": name, "message": "missing"} for name in missing],
    )


def _invalid(field_name: str, message: str) -> HttpError:
    return HttpError(422, "validation_failed", MSG_VALIDATION_FAILED, [{"field": field_name, "message": message}])


def normalised_secret(provider: str, secret: SecretStr) -> str:
    """Gmail: the app password without its spaces, 16 letters. Microsoft: as typed, 1-500 bytes. 422 naming the field
    only, never the value."""
    value = secret.get_secret_value()
    if provider == "gmail":
        value = value.replace(" ", "")
        if len(value) != GMAIL_APP_PASSWORD_LENGTH or not (value.isascii() and value.isalpha()):
            raise _invalid("secret", "A Gmail app password is 16 letters.")
        return value
    if not value or len(value.encode("utf-8")) > SECRET_MAX_BYTES or value != value.strip():
        raise _invalid("secret", f"The client secret must be 1 to {SECRET_MAX_BYTES} characters.")
    return value


def _locked_rows(session: Session) -> dict[str, CoreMailAccount]:
    rows = session.scalars(select(CoreMailAccount).with_for_update().execution_options(populate_existing=True))
    return {row.provider: row for row in rows}


def save_account(
    session: Session,
    settings: Settings,
    provider: str,
    data: AccountInput,
    recorder: ChangeRecorder,
    cipher: crypto.Crypto | None = None,
    *,
    use: bool = False,
) -> CoreMailAccount:
    """Creates or updates the provider's row (§7.2). Not offered (B112) or the account in use left incomplete → 422;
    stale → 409. ``use``: also put it in use in the same transaction when it is ready (§16, the page's one Save); an
    account not ready is saved and left out of use."""
    check_offered(settings, provider)
    if provider == "gmail" and (data.tenant_id or data.client_id):
        raise _invalid("tenantId" if data.tenant_id else "clientId", "Only a Microsoft 365 account has this.")
    if not folders_ok(data.folders):
        raise _invalid("folders", "1 to 10 different folder names of 1 to 100 characters.")
    secret = normalised_secret(provider, data.secret) if data.secret is not None else None
    row = _locked_rows(session).get(provider)
    check_upsert_version(row, data.lock_version)
    user_id = recorder.actor.user_id
    created = row is None
    if row is None:
        row = CoreMailAccount(id=new_id(), provider=provider, folders=[], active=False, created_by=user_id)
        session.add(row)
    old = {name: getattr(row, name) for name, _ in HISTORY_FIELDS}
    had_secret = row.secret_enc is not None
    row.address = data.address.lower() if data.address else None
    row.tenant_id = data.tenant_id.lower() if data.tenant_id else None
    row.client_id = data.client_id.lower() if data.client_id else None
    row.folders = list(data.folders)
    if secret is not None:
        encrypt_secret(row, secret, cipher)
        row.secret_set_at = clock.utcnow()
        row.secret_set_by = user_id
        # The last check described the old secret.
        row.last_check_at = row.last_check_ok = row.last_check_error = None
    if row.active and missing_details(row):
        raise HttpError(422, "mail_account_in_use", "The provider in use must keep all its details.")
    row.updated_by = user_id
    if not created:
        row.lock_version += 1
    session.flush()
    label = _label(provider)
    if created:
        values = {api: getattr(row, name) for name, api in HISTORY_FIELDS}
        recorder.added(ENTITY_TYPE, row.id, label, {**values, "secret": "set" if secret is not None else None})
    else:
        for name, api in HISTORY_FIELDS:
            recorder.changed(ENTITY_TYPE, row.id, label, api, old[name], getattr(row, name))
        if secret is not None:  # never the value: only that it was set or replaced (§11)
            recorder.changed(
                ENTITY_TYPE,
                row.id,
                label,
                "secret",
                "set" if had_secret else "not set",
                ("replaced" if had_secret else "set"),
            )
    if use and not row.active and not not_ready(row, cipher):
        set_in_use(session, settings, provider, recorder, cipher)
    return row


def set_in_use(
    session: Session,
    settings: Settings,
    provider: str,
    recorder: ChangeRecorder,
    cipher: crypto.Crypto | None = None,
) -> None:
    """Puts ``provider`` in use (§7.3): ``file`` (development only) takes every row out of use."""
    rows = _locked_rows(session)
    if provider == "file":
        if not settings.is_development:
            raise HttpError(422, "file_not_available", "File is for development only.")
        target = None
    else:
        check_offered(settings, provider)
        target = rows.get(provider) or CoreMailAccount(provider=provider)  # no row: everything is missing
        missing = not_ready(target, cipher)
        if missing:
            raise _incomplete(missing)
        if target.active:
            return
    user_id = recorder.actor.user_id
    for row in rows.values():
        if row.active and row is not target:
            row.active = False
            row.lock_version += 1
            row.updated_by = user_id
            recorder.changed(ENTITY_TYPE, row.id, _label(row.provider), "inUse", True, False)
    session.flush()  # the old row out of use first: at most one row may be in use (uq_core_mail_accounts_one_active)
    if target is not None:
        target.active = True
        target.lock_version += 1
        target.updated_by = user_id
        recorder.changed(ENTITY_TYPE, target.id, _label(target.provider), "inUse", False, True)
        session.flush()


def request_check(session: Session, settings: Settings, provider: str, user_id: str | None) -> None:
    """Asks the ``mail_check`` job to test the account (§7.4). Not offered (B112) or not complete → 422; no row → 404.
    Asking again while one waits restarts its time. Not recorded in history; ``lock_version`` does not move."""
    check_offered(settings, provider)
    row = _locked_rows(session).get(provider)
    if row is None:
        raise NotFound("mail account not found")
    missing = missing_details(row)
    if missing:
        raise _incomplete(missing)
    # Asked again while one waits (the worker was down): the clock restarts, so the page waits for it again.
    row.check_requested_at = clock.utcnow()
    row.check_requested_by = user_id
    session.flush()
