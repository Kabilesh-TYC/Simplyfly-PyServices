"""Group 5 — Airport mailing and cycles (PRD API §9); §9.6 and §9.8 queue email (MS4)."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle
from pyservices.modules.onboarding.routers.airports import (
    MODULE,
    PathId,
    Users,
    has_permission,
    recorder,
    recorder_for,
)
from pyservices.modules.onboarding.schemas.common import AirportMailing, Cycle
from pyservices.modules.onboarding.schemas.emails import EmailQueued
from pyservices.modules.onboarding.schemas.mailing import (
    CycleCancel,
    CycleDetail,
    CycleList,
    CycleStart,
    CycleStarted,
    MailingPause,
    MailingResume,
    MailingUpdate,
    ReminderRequest,
)
from pyservices.modules.onboarding.services import mailing as service
from pyservices.modules.onboarding.services.airports import lock_airport, visible_airport
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
MailingEditor = Annotated[AuthUser, Depends(require("airport_mailing.edit"))]
ReminderSender = Annotated[AuthUser, Depends(require("reminders.send"))]
Company = Annotated[OnboardingSettings, Depends(company_settings)]


def email_recorder_for(request: Request, session: Session, reason: str | None) -> service.EmailRecorderFor:
    """The change set of §9.6 / §9.8: ``admin_edit``, timeline = the airport, related = the queued email."""
    return lambda airport_id, email_id: ChangeRecorder(
        session,
        module=MODULE,
        actor=request.state.actor,
        source="admin_edit",
        reason=reason,
        timeline=("airport", airport_id),
        related=("email", email_id),
    )


def _view(session: Session, airport: OnboardingAirport) -> AirportMailing:
    return service.mailing_view(
        session, airport, service.mailing_of(session, airport.id), service.load_settings(session), clock.utcnow()
    )


@router.get("/airports/{airport_id}/mailing", response_model=AirportMailing)
def get_mailing(airport_id: PathId, request: Request, session: DbSession, user: Viewer) -> AirportMailing:
    can_see_deleted = has_permission(request, session, user, "records.delete")
    return _view(session, visible_airport(session, str(airport_id), can_see_deleted=can_see_deleted))


@router.patch("/airports/{airport_id}/mailing", response_model=AirportMailing)
def update_mailing(
    airport_id: PathId, body: MailingUpdate, request: Request, session: DbSession, user: MailingEditor
) -> AirportMailing:
    airport = lock_airport(session, str(airport_id))
    changes = {field: getattr(body, field) for field in ("auto_mailing_enabled", "interval_days_override")}
    changes = {field: value for field, value in changes.items() if field in body.model_fields_set}
    service.update_mailing(
        session,
        airport,
        changes,
        body.lock_version,
        recorder(request, session, airport.id, reason=body.reason),
        service.load_settings(session),
        clock.utcnow(),
    )
    return _view(session, airport)


@router.post("/airports/{airport_id}/mailing/pause", response_model=AirportMailing)
def pause_mailing(
    airport_id: PathId, body: MailingPause, request: Request, session: DbSession, user: MailingEditor
) -> AirportMailing:
    airport = lock_airport(session, str(airport_id))
    service.pause_mailing(
        session,
        airport,
        body.until,
        body.reason,
        body.lock_version,
        recorder(request, session, airport.id, reason=body.reason),
        service.load_settings(session),
        clock.utcnow(),
    )
    return _view(session, airport)


@router.post("/airports/{airport_id}/mailing/resume", response_model=AirportMailing)
def resume_mailing(
    airport_id: PathId, body: MailingResume, request: Request, session: DbSession, user: MailingEditor
) -> AirportMailing:
    airport = lock_airport(session, str(airport_id))
    service.resume_mailing(
        session,
        airport,
        body.lock_version,
        recorder(request, session, airport.id, reason=body.reason),
        service.load_settings(session),
        clock.utcnow(),
    )
    return _view(session, airport)


@router.get("/airports/{airport_id}/cycles", response_model=CycleList)
def list_cycles(airport_id: PathId, request: Request, session: DbSession, user: Viewer) -> CycleList:
    can_see_deleted = has_permission(request, session, user, "records.delete")
    airport = visible_airport(session, str(airport_id), can_see_deleted=can_see_deleted)
    return CycleList(items=service.list_cycles(session, airport.id))


@router.get("/cycles/{cycle_id}", response_model=CycleDetail)
def get_cycle(cycle_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users) -> CycleDetail:
    cycle = session.get(OnboardingCycle, str(cycle_id))
    if cycle is None:
        raise NotFound("cycle not found")
    # The cycle follows its airport (§7.3, B26).
    visible_airport(session, cycle.airport_id, can_see_deleted=has_permission(request, session, user, "records.delete"))
    emails = service.email_list_items(session, service.cycle_emails(session, cycle.id), users)
    return CycleDetail(**service.cycle_view(session, cycle).model_dump(), emails=emails)


@router.post("/cycles/{cycle_id}/cancel", response_model=Cycle)
def cancel_cycle(
    cycle_id: PathId, body: CycleCancel, request: Request, session: DbSession, user: MailingEditor
) -> Cycle:
    cycle = service.cancel_cycle(
        session,
        str(cycle_id),
        body.reason,
        body.lock_version,
        recorder_for(request, session, reason=body.reason),
        service.load_settings(session),
        clock.utcnow(),
    )
    return service.cycle_view(session, cycle)


@router.post("/airports/{airport_id}/cycles", response_model=CycleStarted, status_code=202)
def start_cycle(
    airport_id: PathId, body: CycleStart, request: Request, session: DbSession, user: MailingEditor, company: Company
) -> CycleStarted:
    """§9.6: start a new cycle now; its request is queued (no SMTP call in a request)."""
    cycle, email = service.start_cycle_now(
        session,
        str(airport_id),
        user_id=request.state.actor.user_id,
        recorder_for=email_recorder_for(request, session, body.reason),
        settings=service.load_settings(session),
        company=company,
        now=clock.utcnow(),
    )
    return CycleStarted(cycle_id=cycle.id, email_id=email.id)


@router.post("/airports/{airport_id}/send-reminder", response_model=EmailQueued, status_code=202)
def send_reminder(
    airport_id: PathId,
    body: ReminderRequest,
    request: Request,
    session: DbSession,
    user: ReminderSender,
    company: Company,
) -> EmailQueued:
    """§9.8: queue a reminder now."""
    email = service.send_reminder(
        session,
        str(airport_id),
        user_id=request.state.actor.user_id,
        recorder_for=email_recorder_for(request, session, body.reason),
        settings=service.load_settings(session),
        company=company,
        now=clock.utcnow(),
    )
    return EmailQueued(email_id=email.id)
