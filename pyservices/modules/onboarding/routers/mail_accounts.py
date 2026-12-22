"""Mail provider section of the Settings page (PRD mail settings §7, B111). Confirmed superadmins only.

One account per provider (``core_mail_accounts``); one of them in use, or File in development. Secrets are accepted
on save and never answered: the page sees ``secretSet``, when and by whom, and whether this server can read it.
Changes are recorded in module ``core``, source ``settings``, one change set per request (§11).
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from pyservices.core.auth import AuthUser, require_superadmin
from pyservices.core.config import Settings
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute
from pyservices.core.mail_accounts import (
    DEFAULT_FOLDERS,
    UNREADABLE,
    AccountInput,
    Provider,
    account_rows,
    choice_for,
    decrypt_secret,
    missing_details,
    request_check,
    save_account,
    set_in_use,
)
from pyservices.core.models.core import CoreMailAccount
from pyservices.modules.onboarding.routers.airports import Users
from pyservices.modules.onboarding.schemas.mail_accounts import (
    MailAccountCheck,
    MailAccountItem,
    MailAccounts,
    MailAccountSave,
    MailInUse,
)
from pyservices.modules.onboarding.services.airports import UserRefs

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

CORE_MODULE = "core"
Superadmin = Annotated[AuthUser, Depends(require_superadmin())]


def _item(provider: str, row: CoreMailAccount | None, users: UserRefs) -> MailAccountItem:
    if row is None:  # nothing saved yet: the provider's default folders
        return MailAccountItem(provider=provider, folders=list(DEFAULT_FOLDERS[provider]))
    has_secret = row.secret_enc is not None
    return MailAccountItem(
        provider=provider,
        address=row.address,
        tenant_id=row.tenant_id,
        client_id=row.client_id,
        folders=list(row.folders),
        secret_set=has_secret,
        secret_set_at=row.secret_set_at,
        secret_set_by=users(row.secret_set_by),
        # Decrypted in memory and dropped at once: only whether this server can read it is answered (§4).
        secret_readable=decrypt_secret(row) is not None if has_secret else None,
        complete=not missing_details(row),
        in_use=row.active,
        check=MailAccountCheck(
            requested_at=row.check_requested_at,
            at=row.last_check_at,
            ok=row.last_check_ok,
            error=row.last_check_error,
        ),
        lock_version=row.lock_version,
        updated_at=row.updated_at,
        updated_by=users(row.updated_by),
    )


def _view(session: Session, settings: Settings, users: UserRefs) -> MailAccounts:
    rows = account_rows(session)
    # B112: only the providers this server offers, in MAIL_PROVIDERS order
    items = [_item(provider, rows.get(provider), users) for provider in settings.offered_mail_providers]
    active = next((row for row in rows.values() if row.active), None)
    choice = choice_for(active, settings, decrypt=False)
    reason = choice.reason
    if choice.kind == "account" and any(item.in_use and item.secret_readable is False for item in items):
        reason = UNREADABLE  # each secret is decrypted once, by _item
    return MailAccounts(
        in_use="file" if choice.kind == "file" else choice.provider,
        not_set_up_reason=reason,
        accounts=items,
    )


def _recorder(session: Session, request: Request, reason: str | None) -> ChangeRecorder:
    return ChangeRecorder(session, module=CORE_MODULE, actor=request.state.actor, source="settings", reason=reason)


@router.get("/mail-accounts", response_model=MailAccounts)
def list_mail_accounts(request: Request, session: DbSession, user: Superadmin, users: Users) -> MailAccounts:
    return _view(session, request.app.state.settings, users)


@router.patch("/mail-accounts/{provider}", response_model=MailAccounts)
def save_mail_account(
    provider: Provider, body: MailAccountSave, request: Request, session: DbSession, user: Superadmin, users: Users
) -> MailAccounts:
    """Creates or updates the provider's account; a missing ``secret`` keeps the saved one (§7.2). ``use``: also puts it
    in use, in the same transaction, when it is ready (§16)."""
    data = AccountInput(
        address=body.address,
        tenant_id=body.tenant_id,
        client_id=body.client_id,
        secret=body.secret,
        folders=body.folders,
        lock_version=body.lock_version,
    )
    recorder = _recorder(session, request, body.reason)
    save_account(session, request.app.state.settings, provider, data, recorder, use=body.use)
    return _view(session, request.app.state.settings, users)


@router.post("/mail-accounts/in-use", response_model=MailAccounts)
def put_in_use(body: MailInUse, request: Request, session: DbSession, user: Superadmin, users: Users) -> MailAccounts:
    """Switches the provider in use (§7.3); the worker's next runs use it."""
    settings = request.app.state.settings
    set_in_use(session, settings, body.provider, _recorder(session, request, body.reason))
    return _view(session, settings, users)


@router.post("/mail-accounts/{provider}/check", response_model=MailAccounts, status_code=202)
def check_mail_account(
    provider: Provider, request: Request, session: DbSession, user: Superadmin, users: Users
) -> MailAccounts:
    """Asks the worker to test the account (§7.4, §8); the result shows in ``check`` within about 15 seconds."""
    request_check(session, request.app.state.settings, provider, request.state.actor.user_id)
    return _view(session, request.app.state.settings, users)
