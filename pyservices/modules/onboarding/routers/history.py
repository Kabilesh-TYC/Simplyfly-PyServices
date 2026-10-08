"""Group 11 — History, read part (PRD API §15.1-§15.3). Reveals, restore and the bank access log are MS8."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, Page
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding import options
from pyservices.modules.onboarding.routers.airports import Limit, Page_, PathId, comma_list, has_permission, trimmed
from pyservices.modules.onboarding.schemas.common import LocalDate
from pyservices.modules.onboarding.schemas.history import ChangeSetDetail, ChangeSetItem
from pyservices.modules.onboarding.services import history_views as service
from pyservices.modules.onboarding.services.airports import visible_airport
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

HistoryViewer = Annotated[AuthUser, Depends(require("history.view"))]


def history_filters(
    actor_user_id: Annotated[str | None, Query(alias="actorUserId", max_length=255)] = None,
    actor_type: Annotated[Literal["admin", "system", "airport"] | None, Query(alias="actorType")] = None,
    source: str | None = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,  # not "airport_id": the timeline path
    entity_type: Annotated[str | None, Query(alias="entityType", max_length=50)] = None,
    occurred_from: Annotated[LocalDate | None, Query(alias="occurredFrom")] = None,
    occurred_to: Annotated[LocalDate | None, Query(alias="occurredTo")] = None,
) -> service.HistoryFilters:
    """The §15.1 query; ``source`` is a comma list (``access`` only when listed)."""
    return service.HistoryFilters(
        actor_user_id=trimmed(actor_user_id),
        actor_type=actor_type,
        sources=comma_list("source", source, options.HISTORY_SOURCES),
        airport_id=None if airport is None else str(airport),
        entity_type=trimmed(entity_type),
        occurred_from=occurred_from,
        occurred_to=occurred_to,
    )


Filters = Annotated[service.HistoryFilters, Depends(history_filters)]


@router.get("/history", response_model=Page[ChangeSetItem])
def list_history(
    session: DbSession, user: HistoryViewer, filters: Filters, page: Page_ = 1, limit: Limit = 50
) -> Page[ChangeSetItem]:
    return service.list_history(session, filters, page, limit, load_settings(session)["mailing.timezone"])


@router.get("/airports/{airport_id}/timeline", response_model=Page[ChangeSetItem])
def airport_timeline(
    airport_id: PathId,
    request: Request,
    session: DbSession,
    user: HistoryViewer,
    filters: Filters,
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[ChangeSetItem]:
    """§15.2: §15.1 with ``airportId = id`` (F13); a deleted airport needs ``records.delete`` (§7.3)."""
    can_see_deleted = has_permission(request, session, user, "records.delete")
    airport = visible_airport(session, str(airport_id), can_see_deleted=can_see_deleted)
    filters = service.HistoryFilters(**{**filters.__dict__, "airport_id": airport.id})
    return service.list_history(session, filters, page, limit, load_settings(session)["mailing.timezone"])


@router.get("/change-sets/{change_set_id}", response_model=ChangeSetDetail)
def change_set(change_set_id: PathId, session: DbSession, user: HistoryViewer) -> ChangeSetDetail:
    return service.change_set_detail(session, str(change_set_id))
