"""Group 4 — Recipients (PRD API §8)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.routers.airports import (
    PathId,
    has_permission,
    recorder,
    recorder_for,
    require_permission,
)
from pyservices.modules.onboarding.schemas.recipients import (
    DoNotContactChange,
    MailRoleChange,
    ReasonAndVersion,
    Recipient,
    RecipientCreate,
    RecipientCreated,
    RecipientList,
    RecipientUpdate,
)
from pyservices.modules.onboarding.services import recipients as service
from pyservices.modules.onboarding.services.airports import visible_airport
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

MailingEditor = Annotated[AuthUser, Depends(require("airport_mailing.edit"))]


@router.get("/airports/{airport_id}/recipients", response_model=RecipientList)
def list_recipients(
    airport_id: PathId,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("view"))],
    deleted: Literal["exclude", "include"] = "exclude",
) -> RecipientList:
    """§8.1; ``deleted=include`` needs ``records.delete``, and the airport must be visible to the user (§7.3)."""
    can_delete = has_permission(request, session, user, "records.delete")
    if deleted == "include" and not can_delete:
        require_permission(request, session, user, "records.delete")
    airport = visible_airport(session, str(airport_id), can_see_deleted=can_delete)
    return RecipientList(items=service.list_recipients(session, airport.id, include_deleted=deleted == "include"))


@router.post("/airports/{airport_id}/recipients", response_model=RecipientCreated, status_code=201)
def create_recipient(
    airport_id: PathId,
    body: RecipientCreate,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("airports.edit"))],
) -> RecipientCreated:
    if body.mail_role is not None:
        require_permission(request, session, user, "airport_mailing.edit")
    airport_id = str(airport_id)
    recipient, warnings = service.create_recipient(
        session, airport_id, body, recorder(request, session, airport_id), load_settings(session), clock.utcnow()
    )
    return RecipientCreated(**service.recipient_view(recipient).model_dump(), warnings=warnings or None)


@router.patch("/recipients/{recipient_id}", response_model=Recipient)
def update_recipient(
    recipient_id: PathId,
    body: RecipientUpdate,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("airports.edit"))],
) -> Recipient:
    recipient = service.update_recipient(
        session,
        str(recipient_id),
        body,
        recorder_for(request, session, reason=body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return service.recipient_view(recipient)


@router.post("/recipients/{recipient_id}/mail-role", response_model=Recipient)
def set_mail_role(
    recipient_id: PathId, body: MailRoleChange, request: Request, session: DbSession, user: MailingEditor
) -> Recipient:
    recipient = service.set_mail_role(
        session,
        str(recipient_id),
        body.mail_role,
        body.lock_version,
        recorder_for(request, session, reason=body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return service.recipient_view(recipient)


@router.post("/recipients/{recipient_id}/do-not-contact", response_model=Recipient)
def set_do_not_contact(
    recipient_id: PathId, body: DoNotContactChange, request: Request, session: DbSession, user: MailingEditor
) -> Recipient:
    recipient = service.set_do_not_contact(
        session,
        str(recipient_id),
        body.do_not_contact,
        body.reason,
        body.lock_version,
        recorder_for(request, session, reason=body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return service.recipient_view(recipient)


@router.post("/recipients/{recipient_id}/clear-bounce", response_model=Recipient)
def clear_bounce(
    recipient_id: PathId, body: ReasonAndVersion, request: Request, session: DbSession, user: MailingEditor
) -> Recipient:
    recipient = service.clear_bounce(
        session,
        str(recipient_id),
        body.lock_version,
        recorder_for(request, session, reason=body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return service.recipient_view(recipient)


@router.post("/recipients/{recipient_id}/delete", response_model=Recipient)
def delete_recipient(
    recipient_id: PathId,
    body: ReasonAndVersion,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("records.delete"))],
) -> Recipient:
    recipient = service.delete_recipient(
        session,
        str(recipient_id),
        body.lock_version,
        recorder_for(request, session, reason=body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return service.recipient_view(recipient)
