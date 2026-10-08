"""Group 5 — Airport mailing and cycles (PRD API §9.1-§9.5, §9.7). §9.6 and §9.8 queue email and are MS4."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound
from pyservices.core.http import ApiRoute
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle
from pyservices.modules.onboarding.routers.airports import PathId, Users, has_permission, recorder, recorder_for
from pyservices.modules.onboarding.schemas.common import AirportMailing, Cycle
from pyservices.modules.onboarding.schemas.mailing import (
    CycleCancel,
    CycleDetail,
    CycleList,
    MailingPause,
    MailingResume,
    MailingUpdate,
)
from pyservices.modules.onboarding.services import mailing as service
from pyservices.modules.onboarding.services.airports import lock_airport, visible_airport

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
MailingEditor = Annotated[AuthUser, Depends(require("airport_mailing.edit"))]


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
