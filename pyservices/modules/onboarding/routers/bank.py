"""Group 8 — Bank (PRD API §12): masked accounts and their checks, reveals, validate and manual results, bank notices,
and the provider webhook (on its own router, without the login dependency, B40)."""

import uuid
from collections.abc import Mapping
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute, Page
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.bank import provider_registry
from pyservices.modules.onboarding.bank.base import BankVerifier
from pyservices.modules.onboarding.routers.airports import (
    MODULE,
    Limit,
    Page_,
    PathId,
    Users,
    comma_list,
    has_permission,
    recorder_for,
)
from pyservices.modules.onboarding.routers.answers import raw_body
from pyservices.modules.onboarding.schemas.bank import (
    AccountReveal,
    BankAccountMasked,
    BankNoticeItem,
    BankValidation,
    BankValidationItems,
    ManualValidation,
    NoticeApprove,
    NoticeDiscard,
    Revealed,
    ValidateRequest,
    ValidationQueued,
    ValidationReveal,
    WebhookOutcome,
)
from pyservices.modules.onboarding.schemas.emails import EmailDetail, EmailQueued
from pyservices.modules.onboarding.services import bank as service
from pyservices.modules.onboarding.services.emails import email_detail
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)
# §12.10 (B40): no login; the provider's signature is the check.
webhook_router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
Revealer = Annotated[AuthUser, Depends(require("bank.reveal"))]
Validator = Annotated[AuthUser, Depends(require("bank.validate"))]
Approver = Annotated[AuthUser, Depends(require("bank_notices.approve"))]
Company = Annotated[OnboardingSettings, Depends(company_settings)]
NoticeSort = Literal[service.NOTICE_SORTS]  # type: ignore[valid-type]


def get_verifiers(request: Request) -> Mapping[str, BankVerifier]:
    """The provider adapters (``bank.provider_registry``); tests override this dependency."""
    return provider_registry(request.app.state.settings)


Verifiers = Annotated[Mapping[str, BankVerifier], Depends(get_verifiers)]


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


def _validation_recorder(request: Request, session: Session, reason: str) -> service.RecorderFor:
    """The action's one change set: timeline = the airport, related = the validation it writes."""
    return lambda airport_id, validation_id: ChangeRecorder(
        session,
        module=MODULE,
        actor=request.state.actor,
        source="admin_edit",
        reason=reason,
        timeline=("airport", airport_id),
        related=("bank_validation", validation_id) if validation_id is not None else None,
    )


# --- §12.1-§12.4 -----------------------------------------------------------------------------------------------------


@router.get("/bank-accounts/{account_id}", response_model=BankAccountMasked)
def get_account(
    account_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users
) -> BankAccountMasked:
    can_see_deleted = _can_see_deleted(request, session, user)
    account = service.visible_account(session, str(account_id), can_see_deleted=can_see_deleted)
    return service.account_view(session, account, users)


@router.post("/bank-accounts/{account_id}/reveal", response_model=Revealed)
def reveal_account(
    account_id: PathId, body: AccountReveal, request: Request, session: DbSession, user: Revealer
) -> Revealed:
    can_see_deleted = _can_see_deleted(request, session, user)
    account = service.visible_account(session, str(account_id), can_see_deleted=can_see_deleted)
    return service.reveal_account(session, account, body.field, request.state.actor)


@router.get("/bank-accounts/{account_id}/validations", response_model=BankValidationItems)
def account_validations(
    account_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users
) -> BankValidationItems:
    can_see_deleted = _can_see_deleted(request, session, user)
    account = service.visible_account(session, str(account_id), can_see_deleted=can_see_deleted)
    return service.validations_of(session, account, users)


@router.post("/bank-validations/{validation_id}/reveal", response_model=Revealed)
def reveal_validation(
    validation_id: PathId, body: ValidationReveal, request: Request, session: DbSession, user: Revealer
) -> Revealed:
    can_see_deleted = _can_see_deleted(request, session, user)
    validation = service.visible_validation(session, str(validation_id), can_see_deleted=can_see_deleted)
    return service.reveal_validation(session, validation, body.field, request.state.actor)


# --- §12.5, §12.6 ----------------------------------------------------------------------------------------------------


@router.post("/bank-accounts/{account_id}/validate", response_model=ValidationQueued, status_code=202)
def validate(
    account_id: PathId, body: ValidateRequest, request: Request, session: DbSession, user: Validator
) -> ValidationQueued:
    validation = service.request_validation(
        session,
        str(account_id),
        body.method,
        _validation_recorder(request, session, body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return ValidationQueued(validation_id=validation.id)


@router.post("/bank-accounts/{account_id}/manual-validation", response_model=BankValidation, status_code=201)
def manual_validation(
    account_id: PathId,
    body: ManualValidation,
    request: Request,
    session: DbSession,
    user: Validator,
    users: Users,
    company: Company,
) -> BankValidation:
    validation = service.record_manual_result(
        session,
        str(account_id),
        body.status,
        _validation_recorder(request, session, body.reason),
        load_settings(session),
        company,
        clock.utcnow(),
    )
    return service.validation_view(validation, users)


# --- §12.7-§12.9 -----------------------------------------------------------------------------------------------------


@router.get("/bank-notices", response_model=Page[BankNoticeItem])
def list_notices(
    request: Request,
    session: DbSession,
    user: Viewer,
    users: Users,
    status: str | None = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
    sort: NoticeSort = "-createdAt",
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[BankNoticeItem]:
    return service.list_notices(
        session,
        statuses=comma_list("status", status, service.NOTICE_STATUSES) or ("awaiting_approval",),
        airport_id=None if airport is None else str(airport),
        sort=sort,
        page=page,
        limit=limit,
        can_see_deleted=_can_see_deleted(request, session, user),
        users=users,
    )


@router.post("/bank-notices/{email_id}/approve", response_model=EmailQueued, status_code=202)
def approve_notice(
    email_id: PathId, body: NoticeApprove, request: Request, session: DbSession, user: Approver
) -> EmailQueued:
    email = service.approve_notice(
        session,
        str(email_id),
        body.lock_version,
        recorder_for(request, session),
        load_settings(session),
        clock.utcnow(),
    )
    return EmailQueued(email_id=email.id)


@router.post("/bank-notices/{email_id}/discard", response_model=EmailDetail)
def discard_notice(
    email_id: PathId, body: NoticeDiscard, request: Request, session: DbSession, user: Approver, users: Users
) -> EmailDetail:
    email = service.discard_notice(
        session,
        str(email_id),
        body.lock_version,
        body.reason,
        recorder_for(request, session, reason=body.reason),
        clock.utcnow(),
    )
    return email_detail(session, email, users)


# --- §12.10 ----------------------------------------------------------------------------------------------------------


@webhook_router.post("/webhooks/bank-validation/{provider}", response_model=WebhookOutcome)
def bank_webhook(
    provider: str,
    request: Request,
    session: DbSession,
    verifiers: Verifiers,
    raw: Annotated[bytes, Depends(raw_body)],
) -> WebhookOutcome:
    status = service.handle_webhook(
        session, provider, request.headers, raw, verifiers, load_settings(session), clock.utcnow()
    )
    return WebhookOutcome(status=status)
