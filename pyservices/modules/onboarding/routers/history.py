"""Group 11 — History (PRD API §15): list, timeline, change-set detail, reveal, restore preview and restore, bank
access log."""

import dataclasses
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, HttpError, Page
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding import options
from pyservices.modules.onboarding.permission_defs import ONBOARDING_PERMISSIONS
from pyservices.modules.onboarding.routers.airports import Limit, Page_, PathId, comma_list, has_permission, trimmed
from pyservices.modules.onboarding.routers.answers import raw_body
from pyservices.modules.onboarding.schemas.common import LocalDate
from pyservices.modules.onboarding.schemas.history import (
    BankAccessItem,
    ChangeSetDetail,
    ChangeSetItem,
    FieldChangeReveal,
    MyWork,
    RestoreDone,
    RestorePreview,
    RestoreRequest,
    RevealedValue,
)
from pyservices.modules.onboarding.services import history_views as service
from pyservices.modules.onboarding.services import restore as restore_service
from pyservices.modules.onboarding.services.airports import visible_airport
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.settings_defs import settings_catalogue

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

HistoryViewer = Annotated[AuthUser, Depends(require("history.view"))]
MSG_SUPERADMIN = "Only a confirmed superadmin can see these change sets."
Revealer = Annotated[AuthUser, Depends(require("bank.reveal"))]
Restorer = Annotated[AuthUser, Depends(require("history.restore"))]
AccessLogViewer = Annotated[AuthUser, Depends(require("bank_access_log.view"))]


def history_filters(
    actor_user_id: Annotated[str | None, Query(alias="actorUserId", max_length=255)] = None,
    actor_type: Annotated[Literal["admin", "system", "airport"] | None, Query(alias="actorType")] = None,
    source: str | None = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,  # not "airport_id": the timeline path
    entity_type: Annotated[str | None, Query(alias="entityType", max_length=50)] = None,
    occurred_from: Annotated[LocalDate | None, Query(alias="occurredFrom")] = None,
    occurred_to: Annotated[LocalDate | None, Query(alias="occurredTo")] = None,
    module: Literal["onboarding", "core"] = "onboarding",
    actions: str | None = None,
) -> service.HistoryFilters:
    """The §15.1 query; ``source`` is a comma list (``access`` only when listed). B42: ``module=core`` (settings,
    permission and superadmin change sets) needs a confirmed superadmin (403 ``superadmin_required``). B48:
    ``actions`` is a comma list of field-change actions."""
    return service.HistoryFilters(
        actor_user_id=trimmed(actor_user_id),
        actor_type=actor_type,
        sources=comma_list("source", source, options.HISTORY_SOURCES),
        airport_id=None if airport is None else str(airport),
        entity_type=trimmed(entity_type),
        occurred_from=occurred_from,
        occurred_to=occurred_to,
        module=module,
        actions=comma_list("actions", actions, service.FIELD_CHANGE_ACTIONS),
    )


Filters = Annotated[service.HistoryFilters, Depends(history_filters)]


def check_module(filters: service.HistoryFilters, user: AuthUser) -> None:
    """B42: module ``core`` only for a confirmed superadmin."""
    if filters.module == service.CORE_MODULE and user.role != "superadmin":
        raise HttpError(403, "superadmin_required", MSG_SUPERADMIN)


def can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    """B59: the §7.3 rule for every history read: a deleted airport is hidden without ``records.delete``."""
    return has_permission(request, session, user, "records.delete")


def visible_filters(
    request: Request, session: Session, user: AuthUser, filters: service.HistoryFilters
) -> service.HistoryFilters:
    """B59, §15.1 (and the history export): with ``airportId`` the airport must be visible (404 otherwise); without
    it, a user without ``records.delete`` does not see change sets on a deleted airport's timeline."""
    see_deleted = can_see_deleted(request, session, user)
    if filters.airport_id is not None:
        visible_airport(session, filters.airport_id, can_see_deleted=see_deleted)
        return filters
    return dataclasses.replace(filters, hide_deleted_airports=not see_deleted)


@router.get("/history", response_model=Page[ChangeSetItem])
def list_history(
    request: Request, session: DbSession, user: HistoryViewer, filters: Filters, page: Page_ = 1, limit: Limit = 50
) -> Page[ChangeSetItem]:
    check_module(filters, user)
    filters = visible_filters(request, session, user, filters)
    return service.list_history(session, filters, page, limit, load_settings(session)["mailing.timezone"])


@router.get("/history/mine", response_model=MyWork)
def my_work(
    request: Request,
    session: DbSession,
    user: HistoryViewer,
    occurred_from: Annotated[LocalDate | None, Query(alias="occurredFrom")] = None,
    occurred_to: Annotated[LocalDate | None, Query(alias="occurredTo")] = None,
) -> MyWork:
    """§15.1a (B127): what the signed-in person did, in groups; the dates as in §15.1."""
    filters = service.HistoryFilters(actor_user_id=user.user_id, occurred_from=occurred_from, occurred_to=occurred_to)
    filters = visible_filters(request, session, user, filters)
    return service.my_work(session, filters, load_settings(session)["mailing.timezone"])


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
    check_module(filters, user)
    airport = visible_airport(session, str(airport_id), can_see_deleted=can_see_deleted(request, session, user))
    filters = service.HistoryFilters(**{**filters.__dict__, "airport_id": airport.id})
    return service.list_history(session, filters, page, limit, load_settings(session)["mailing.timezone"])


@router.get("/change-sets/{change_set_id}", response_model=ChangeSetDetail)
def change_set(
    change_set_id: PathId,
    request: Request,
    session: DbSession,
    user: HistoryViewer,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
) -> ChangeSetDetail:
    """§15.3; B48: with ``airportId`` the airport must be visible as in §7.3 (a deleted one needs ``records.delete``)
    and the change set is airport-scoped. B59: without it, a change set on a deleted airport's timeline → 404 without
    ``records.delete``."""
    see_deleted = can_see_deleted(request, session, user)
    airport_id = None
    if airport is not None:
        airport_id = visible_airport(session, str(airport), can_see_deleted=see_deleted).id
    return service.change_set_detail(
        session,
        str(change_set_id),
        superadmin=user.role == "superadmin",
        airport_id=airport_id,
        hide_deleted_airports=airport_id is None and not see_deleted,
    )


# --- §15.4 ------------------------------------------------------------------------------------------------------------


@router.post("/field-changes/{field_change_id}/reveal", response_model=RevealedValue)
def reveal_field_change(
    field_change_id: PathId, body: FieldChangeReveal, request: Request, session: DbSession, user: Revealer
) -> RevealedValue:
    return service.reveal_field_change(
        session, str(field_change_id), body.which, request.state.actor, superadmin=user.role == "superadmin"
    )


# --- §15.5 ------------------------------------------------------------------------------------------------------------


def _restore_context(
    request: Request, session: DbSession, user: AuthUser, body: RestoreRequest, raw: bytes
) -> restore_service.RestoreContext:
    return restore_service.RestoreContext(
        session=session,
        user=user,
        actor=request.state.actor,
        body=body,
        settings=load_settings(session),
        setting_defs=settings_catalogue(request.app.state.settings),
        permission_defs=ONBOARDING_PERMISSIONS,
        raw_payload=raw.decode("utf-8", errors="replace"),
        now=clock.utcnow(),
    )


@router.post("/restore/preview", response_model=RestorePreview)
def restore_preview(
    body: RestoreRequest,
    request: Request,
    session: DbSession,
    user: Restorer,
    raw: Annotated[bytes, Depends(raw_body)],
) -> RestorePreview:
    """Nothing saved; sensitive values masked."""
    return restore_service.preview(_restore_context(request, session, user, body, raw))


@router.post("/restore", response_model=RestoreDone)
def restore(
    body: RestoreRequest,
    request: Request,
    session: DbSession,
    user: Restorer,
    raw: Annotated[bytes, Depends(raw_body)],
) -> RestoreDone:
    return RestoreDone(change_set_id=restore_service.restore(_restore_context(request, session, user, body, raw)))


# --- §15.6 ------------------------------------------------------------------------------------------------------------


@router.get("/history/bank-access", response_model=Page[BankAccessItem])
def bank_access_log(
    session: DbSession,
    user: AccessLogViewer,
    actor_user_id: Annotated[str | None, Query(alias="actorUserId", max_length=255)] = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
    occurred_from: Annotated[LocalDate | None, Query(alias="occurredFrom")] = None,
    occurred_to: Annotated[LocalDate | None, Query(alias="occurredTo")] = None,
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[BankAccessItem]:
    filters = service.BankAccessFilters(
        actor_user_id=trimmed(actor_user_id),
        airport_id=None if airport is None else str(airport),
        occurred_from=occurred_from,
        occurred_to=occurred_to,
    )
    return service.list_bank_access(session, filters, page, limit, load_settings(session)["mailing.timezone"])
