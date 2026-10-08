"""Group 3 — Airports (PRD API §7), and the request helpers the MS2 routers share."""

import uuid
from collections.abc import Sequence
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Query, Request, Response
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import NodeAdmins, permission_service, require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute, HttpError, Page, forbidden
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding import options
from pyservices.modules.onboarding.schemas.airports import (
    Airport,
    AirportCreate,
    AirportDelete,
    AirportListItem,
    AirportRestore,
    AirportUpdate,
    Facets,
)
from pyservices.modules.onboarding.services import airports as service
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

MODULE = "onboarding"
API_PREFIX = "/api/v1/onboarding"
MSG_INVALID = "The request is invalid."

# --- Shared request helpers ----------------------------------------------------------------------------------------

# Ids in paths: a malformed id -> 400 bad_request (§3.3).
PathId = Annotated[uuid.UUID, Path()]


def has_permission(request: Request, session: Session, user: AuthUser, key: str) -> bool:
    return permission_service(request, session).has(user, key)


def require_permission(request: Request, session: Session, user: AuthUser, key: str) -> None:
    if not has_permission(request, session, user, key):
        raise forbidden()


def recorder(
    request: Request, session: Session, airport_id: str, *, reason: str | None = None, source: str = "admin_edit"
) -> ChangeRecorder:
    """The request's one change set (§3.6): the user's ``Actor``, ``source``, timeline = the airport, ``reason``."""
    return ChangeRecorder(
        session,
        module=MODULE,
        actor=request.state.actor,
        source=source,
        reason=reason,
        timeline=("airport", airport_id),
    )


def recorder_for(request: Request, session: Session, *, reason: str | None = None) -> service.RecorderFor:
    return lambda airport_id: recorder(request, session, airport_id, reason=reason)


def comma_list(field: str, value: str | None, allowed: Sequence[str] | None = None) -> tuple[str, ...] | None:
    """A comma-list filter (§3.5): values trimmed, empty ones dropped; a value not in ``allowed`` -> 422."""
    if value is None:
        return None
    values = tuple(dict.fromkeys(part.strip() for part in value.split(",") if part.strip()))
    if not values:
        return None
    if allowed is not None and any(item not in allowed for item in values):
        raise HttpError(422, "validation_failed", MSG_INVALID, [{"field": field, "message": "unknown value"}])
    return values


def trimmed(value: str | None) -> str | None:
    """§3.1 input normalisation for a query string: trimmed, ``""`` -> null."""
    return value.strip() or None if value is not None else None


def users(node_admins: NodeAdmins) -> service.UserRefs:
    return service.UserRefs(node_admins)


Users = Annotated[service.UserRefs, Depends(users)]
Page_ = Annotated[int, Query(ge=1)]
Limit = Annotated[int, Query(ge=1, le=100)]

# --- §7.1, §7.2 ------------------------------------------------------------------------------------------------------

SORTS = tuple(f"{sign}{name}" for name in service.SORT_COLUMNS for sign in ("", "-"))
Sort = Literal[SORTS]  # type: ignore[valid-type]


def airport_filters(
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("view"))],
    q: Annotated[str | None, Query(max_length=100)] = None,
    icao_code: Annotated[str | None, Query(alias="icaoCode", max_length=4)] = None,
    state: str | None = None,
    operator_type: Annotated[str | None, Query(alias="operatorType")] = None,
    answer_status: Annotated[str | None, Query(alias="answerStatus")] = None,
    mailing_state: Annotated[str | None, Query(alias="mailingState")] = None,
    is_active: Annotated[bool | None, Query(alias="isActive")] = None,
    email_contactable: Annotated[bool | None, Query(alias="emailContactable")] = None,
    deleted: Literal["exclude", "only"] = "exclude",
) -> service.AirportFilters:
    """The §7.1 filters (shared with the facets); ``deleted=only`` needs ``records.delete`` (403 otherwise)."""
    if deleted == "only":
        require_permission(request, session, user, "records.delete")
    return service.AirportFilters(
        q=trimmed(q),
        icao_code=trimmed(icao_code),
        state=comma_list("state", state),
        operator_type=comma_list("operatorType", operator_type, options.OPERATOR_TYPES),
        answer_status=comma_list("answerStatus", answer_status, options.ANSWER_STATUSES),
        mailing_state=comma_list("mailingState", mailing_state, options.MAILING_STATES),
        is_active=is_active,
        email_contactable=email_contactable,
        deleted=deleted,
    )


Filters = Annotated[service.AirportFilters, Depends(airport_filters)]


@router.get("/airports", response_model=Page[AirportListItem])
def list_airports(
    session: DbSession,
    filters: Filters,
    sort: Sort = "icaoCode",
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[AirportListItem]:
    return service.list_airports(session, filters, sort, page, limit, load_settings(session), clock.utcnow())


@router.get("/airports/facets", response_model=Facets)
def airport_facets(session: DbSession, filters: Filters) -> Facets:
    return service.facets(session, filters, load_settings(session), clock.utcnow())


# --- §7.3-§7.7 -------------------------------------------------------------------------------------------------------


def detail(session: Session, airport_id: str, users: service.UserRefs) -> Airport:
    airport = service.visible_airport(session, airport_id, can_see_deleted=True)
    return service.airport_detail(session, airport, load_settings(session), clock.utcnow(), users)


@router.get("/airports/{airport_id}", response_model=Airport)
def get_airport(
    airport_id: PathId,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("view"))],
    users: Users,
) -> Airport:
    can_see_deleted = has_permission(request, session, user, "records.delete")
    airport = service.visible_airport(session, str(airport_id), can_see_deleted=can_see_deleted)
    return service.airport_detail(session, airport, load_settings(session), clock.utcnow(), users)


@router.post("/airports", response_model=Airport, status_code=201)
def create_airport(
    body: AirportCreate,
    request: Request,
    response: Response,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("airports.edit"))],
    users: Users,
) -> Airport:
    if body.mailing is not None or any(item.mail_role is not None for item in body.recipients):
        require_permission(request, session, user, "airport_mailing.edit")
    airport = service.create_airport(session, body, recorder_for(request, session), clock.utcnow())
    response.headers["Location"] = f"{API_PREFIX}/airports/{airport.id}"
    return detail(session, airport.id, users)


@router.patch("/airports/{airport_id}", response_model=Airport)
def update_airport(
    airport_id: PathId,
    body: AirportUpdate,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("airports.edit"))],
    users: Users,
) -> Airport:
    airport_id = str(airport_id)
    service.update_airport(session, airport_id, body, recorder(request, session, airport_id, reason=body.reason))
    return detail(session, airport_id, users)


@router.post("/airports/{airport_id}/delete", response_model=Airport)
def delete_airport(
    airport_id: PathId,
    body: AirportDelete,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("records.delete"))],
    users: Users,
) -> Airport:
    airport_id = str(airport_id)
    changes = recorder(request, session, airport_id, reason=body.reason)
    service.delete_airport(session, airport_id, body.lock_version, changes, clock.utcnow())
    return detail(session, airport_id, users)


@router.post("/airports/{airport_id}/restore", response_model=Airport)
def restore_airport(
    airport_id: PathId,
    body: AirportRestore,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("records.delete"))],
    users: Users,
) -> Airport:
    airport_id = str(airport_id)
    changes = recorder(request, session, airport_id, reason=body.reason)
    service.restore_airport(session, airport_id, body.lock_version, body.reason, changes)
    return detail(session, airport_id, users)
