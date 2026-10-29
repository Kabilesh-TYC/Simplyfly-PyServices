"""Group 16 — Exports (PRD API §20).

``GET /exports/{dataset}`` is one route per dataset (``airports``, ``recipients``, ``answers``, ``emails``,
``history``), each taking the filters of its list endpoint, so an unknown dataset is a 404 like any unknown path.
``POST /exports/bank`` is for confirmed superadmins (``bank.export_full``). Every file is built before the route
returns (§3.6) and sent with ``Content-Disposition: attachment`` and ``X-Content-Type-Options: nosniff``.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require, require_superadmin
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, Page
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.models import OnboardingAirport
from pyservices.modules.onboarding.routers import airports as airports_router
from pyservices.modules.onboarding.routers import emails as emails_router
from pyservices.modules.onboarding.routers import history as history_router
from pyservices.modules.onboarding.routers.airports import Users, has_permission, require_permission
from pyservices.modules.onboarding.schemas.airports import AirportListItem
from pyservices.modules.onboarding.schemas.common import EmailListItem
from pyservices.modules.onboarding.schemas.exports import BankExportRequest
from pyservices.modules.onboarding.schemas.history import ChangeSetItem
from pyservices.modules.onboarding.schemas.recipients import Recipient
from pyservices.modules.onboarding.services import airports as airport_service
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.services import exports as service
from pyservices.modules.onboarding.services import history_views
from pyservices.modules.onboarding.services.airports import visible_airport
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.services.recipients import list_recipients

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Exporter = Annotated[AuthUser, Depends(require("data.export"))]
Superadmin = Annotated[AuthUser, Depends(require_superadmin())]
Format = Annotated[Literal["csv", "xlsx"], Query()]


def _filters(request: Request) -> dict[str, str]:
    """The filters as the client sent them (``format`` aside), for the access record."""
    return {key: value for key, value in request.query_params.items() if key != "format"}


def _download(request: Request, session: Session, dataset: str, file_format: str, table: service.Table) -> Response:
    """Renders the file, records the ``exported`` access row and answers with the attachment."""
    content, media_type = service.render(table, file_format, dataset)
    return _send(request, session, dataset, file_format, content, media_type, len(table.rows))


def _send(
    request: Request, session: Session, dataset: str, file_format: str, content: bytes, media_type: str, row_count: int
) -> Response:
    """Records the ``exported`` access row and answers with the attachment."""
    timezone = load_settings(session)["mailing.timezone"]
    service.record_export(session, request.state.actor, dataset, file_format, row_count, _filters(request))
    name = service.file_name(dataset, clock.utcnow(), timezone, service.EXTENSIONS[file_format])
    headers = {"Content-Disposition": f'attachment; filename="{name}"', "X-Content-Type-Options": "nosniff"}
    return Response(content=content, media_type=media_type, headers=headers)


@router.get("/exports/airports")
def export_airports(
    request: Request, session: DbSession, user: Exporter, filters: airports_router.Filters, format: Format
) -> Response:
    """The filters of §7.1. CSV: the list's columns in its default order (``icaoCode``). XLSX: the master list's
    layout (B87), which the import reads back."""
    settings, now = load_settings(session), clock.utcnow()
    count = airport_service.list_airports(session, filters, "icaoCode", 1, 1, settings, now).total
    service.check_row_count(count)
    page = airport_service.list_airports(session, filters, "icaoCode", 1, max(count, 1), settings, now)
    if format == "xlsx":
        content = service.master_list_xlsx(session, [item.id for item in page.items])
        return _send(request, session, "airports", format, content, service.XLSX, len(page.items))
    return _download(request, session, "airports", format, service.table_of(AirportListItem, page.items))


@router.get("/exports/recipients")
def export_recipients(
    request: Request,
    session: DbSession,
    user: Exporter,
    format: Format,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
    deleted: Literal["exclude", "include"] = "exclude",
) -> Response:
    """``airportId`` (that airport, §7.3 visibility) or every live airport, in ICAO order; ``deleted=include`` needs
    ``records.delete`` (as §8.1)."""
    can_delete = has_permission(request, session, user, "records.delete")
    if deleted == "include" and not can_delete:
        require_permission(request, session, user, "records.delete")
    if airport is not None:
        airports = [visible_airport(session, str(airport), can_see_deleted=can_delete)]
    else:
        airports = list(
            session.scalars(
                select(OnboardingAirport)
                .where(OnboardingAirport.deleted_at.is_(None))
                .order_by(OnboardingAirport.icao_code, OnboardingAirport.id)
            )
        )
    items, icaos = [], []
    for row in airports:
        for recipient in list_recipients(session, row.id, include_deleted=deleted == "include"):
            items.append(recipient)
            icaos.append(row.icao_code)
    service.check_row_count(len(items))
    table = service.table_of(Recipient, items)
    rows = [[icao, *values] for icao, values in zip(icaos, table.rows, strict=True)]
    table = service.Table(["icaoCode", *table.headers], rows)
    return _download(request, session, "recipients", format, table)


@router.get("/exports/answers")
def export_answers(request: Request, session: DbSession, user: Exporter, format: Format) -> Response:
    """The current answers of live airports; bank accounts masked."""
    return _download(request, session, "answers", format, service.answers_table(session))


@router.get("/exports/emails")
def export_emails(
    request: Request,
    session: DbSession,
    user: Exporter,
    users: Users,
    filters: emails_router.Filters,
    format: Format,
) -> Response:
    """The filters of §10.1, newest first."""
    can_see_deleted = has_permission(request, session, user, "records.delete")
    timezone = load_settings(session)["mailing.timezone"]

    def page(limit: int) -> Page[EmailListItem]:
        return email_service.list_emails(
            session, filters, "-createdAt", 1, limit, can_see_deleted=can_see_deleted, timezone=timezone, users=users
        )

    count = page(1).total
    service.check_row_count(count)
    return _download(request, session, "emails", format, service.table_of(EmailListItem, page(max(count, 1)).items))


@router.get("/exports/history")
def export_history(
    request: Request, session: DbSession, user: Exporter, filters: history_router.Filters, format: Format
) -> Response:
    """The filters of §15.1 (``module`` too, B42) and its deleted-airport rule (B59); needs ``history.view`` as
    well."""
    require_permission(request, session, user, "history.view")
    history_router.check_module(filters, user)
    filters = history_router.visible_filters(request, session, user, filters)
    timezone = load_settings(session)["mailing.timezone"]
    count = history_views.list_history(session, filters, 1, 1, timezone).total
    service.check_row_count(count)
    page = history_views.list_history(session, filters, 1, max(count, 1), timezone)
    return _download(request, session, "history", format, service.table_of(ChangeSetItem, page.items))


@router.post("/exports/bank")
def export_bank(request: Request, session: DbSession, user: Superadmin, body: BankExportRequest) -> Response:
    """§20.2: the unmasked bank accounts as an encrypted XLSX; the password only in ``X-Export-Password``."""
    ids = [str(item) for item in body.airport_ids] if body.airport_ids is not None else None
    export, _ = service.bank_export(session, ids, body.reason, request.state.actor)
    timezone = load_settings(session)["mailing.timezone"]
    name = service.file_name("bank", clock.utcnow(), timezone, "xlsx")
    headers = {
        "Content-Disposition": f'attachment; filename="{name}"',
        "X-Content-Type-Options": "nosniff",
        "X-Export-Password": export.password,
    }
    return Response(content=export.content, media_type=service.XLSX, headers=headers)
