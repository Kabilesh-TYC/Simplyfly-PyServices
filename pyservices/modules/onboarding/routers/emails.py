"""Group 6 — Emails (PRD API §10)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, HttpError, Page
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.routers.airports import (
    Limit,
    Page_,
    PathId,
    Users,
    comma_list,
    has_permission,
    recorder_for,
)
from pyservices.modules.onboarding.schemas.common import EmailListItem, LocalDate
from pyservices.modules.onboarding.schemas.emails import EmailAction, EmailDetail, EmailQueued
from pyservices.modules.onboarding.services import emails as service
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
MailingEditor = Annotated[AuthUser, Depends(require("airport_mailing.edit"))]
Company = Annotated[OnboardingSettings, Depends(company_settings)]
Sort = Literal[service.SORTS]  # type: ignore[valid-type]

# §10.3: the preview page may show inline styles and images, nothing else (no script, no form, no frame).
PREVIEW_CSP = "sandbox; default-src 'none'; img-src data: https:; style-src 'unsafe-inline'"


def email_filters(
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
    cycle: Annotated[uuid.UUID | None, Query(alias="cycleId")] = None,
    kind: str | None = None,
    status: str | None = None,
    triggered_by: Annotated[str | None, Query(alias="triggeredBy")] = None,
    has_bounces: Annotated[bool | None, Query(alias="hasBounces")] = None,
    sent_from: Annotated[LocalDate | None, Query(alias="sentFrom")] = None,
    sent_to: Annotated[LocalDate | None, Query(alias="sentTo")] = None,
) -> service.EmailFilters:
    """The §10.1 query; ``kind``, ``status`` and ``triggeredBy`` are comma lists."""
    return service.EmailFilters(
        airport_id=None if airport is None else str(airport),
        cycle_id=None if cycle is None else str(cycle),
        kind=comma_list("kind", kind, service.EMAIL_KINDS),
        status=comma_list("status", status, service.EMAIL_STATUSES),
        triggered_by=comma_list("triggeredBy", triggered_by, service.TRIGGERS),
        has_bounces=has_bounces,
        sent_from=sent_from,
        sent_to=sent_to,
    )


Filters = Annotated[service.EmailFilters, Depends(email_filters)]


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


@router.get("/emails", response_model=Page[EmailListItem])
def list_emails(
    request: Request,
    session: DbSession,
    user: Viewer,
    users: Users,
    filters: Filters,
    sort: Sort = "-createdAt",
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[EmailListItem]:
    return service.list_emails(
        session,
        filters,
        sort,
        page,
        limit,
        can_see_deleted=_can_see_deleted(request, session, user),
        timezone=load_settings(session)["mailing.timezone"],
        users=users,
    )


@router.get("/emails/{email_id}", response_model=EmailDetail)
def get_email(email_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users) -> EmailDetail:
    email = service.visible_email(session, str(email_id), can_see_deleted=_can_see_deleted(request, session, user))
    return service.email_detail(session, email, users)


@router.get("/emails/{email_id}/preview")
def preview_email(
    email_id: PathId,
    request: Request,
    session: DbSession,
    user: Viewer,
    format: Literal["html", "text"] = "html",  # the query parameter of §10.3
) -> Response:
    """§10.3: re-rendered with ``••••`` placeholders for the form URL and the reply address; no history entry."""
    email = service.visible_email(session, str(email_id), can_see_deleted=_can_see_deleted(request, session, user))
    try:
        rendered = service.render_stored(email, preview=True)
    except ValidationError as exc:  # O19: a stored context without a value the template needs; names, never values
        fields = sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]})
        raise HttpError(
            409,
            "cannot_render",
            f"This email cannot be shown: it was stored without {', '.join(fields) or 'a value it needs'}.",
        ) from None
    if format == "text":
        return Response(content=rendered.text, media_type="text/plain; charset=utf-8")
    return Response(
        content=rendered.html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Security-Policy": PREVIEW_CSP},
    )


@router.get("/templates/{template_key}/versions/{version}/preview")
def preview_template(
    template_key: str,
    version: str,
    session: DbSession,
    user: Viewer,
    company: Company,
    format: Literal["html", "text"] = "html",
) -> Response:
    """B95: a template version (``latest`` = the newest) for a sample airport, as §10.3 shows a stored email: the
    same placeholders and policy; nothing is stored. Unknown template or version → 404."""
    rendered = service.preview_template(template_key, version, company)
    if format == "text":
        return Response(content=rendered.text, media_type="text/plain; charset=utf-8")
    return Response(
        content=rendered.html,
        media_type="text/html; charset=utf-8",
        headers={"Content-Security-Policy": PREVIEW_CSP},
    )


@router.post("/emails/{email_id}/mark-sent", response_model=EmailDetail)
def mark_sent(
    email_id: PathId, body: EmailAction, request: Request, session: DbSession, user: MailingEditor, users: Users
) -> EmailDetail:
    email = service.mark_sent(
        session,
        str(email_id),
        body.lock_version,
        recorder_for(request, session, reason=body.reason),
        load_settings(session),
        clock.utcnow(),
    )
    return service.email_detail(session, email, users)


@router.post("/emails/{email_id}/requeue", response_model=EmailQueued, status_code=202)
def requeue(
    email_id: PathId, body: EmailAction, request: Request, session: DbSession, user: MailingEditor
) -> EmailQueued:
    email = service.requeue(
        session, str(email_id), body.lock_version, recorder_for(request, session, reason=body.reason), clock.utcnow()
    )
    return EmailQueued(email_id=email.id)
