"""Group 2 — Dashboard (PRD API §6)."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from pyservices.core import clock
from pyservices.core.auth import NodeAdmins, require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.core.mail_accounts import current_choice
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.routers.airports import has_permission
from pyservices.modules.onboarding.schemas.common import LocalDate
from pyservices.modules.onboarding.schemas.dashboard import Dashboard, DashboardWeek
from pyservices.modules.onboarding.services import dashboard as service
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)


@router.get("/dashboard", response_model=Dashboard)
def get_dashboard(
    request: Request,
    session: DbSession,
    node_admins: NodeAdmins,
    user: Annotated[AuthUser, Depends(require("view"))],
) -> Dashboard:
    superadmin = user.role == "superadmin"  # a confirmed superadmin (§3.2)
    mail = current_choice(session, request.app.state.settings, decrypt=False)
    return service.dashboard(
        session,
        load_settings(session),
        clock.utcnow(),
        mailbox=mail.mailbox,
        folders=mail.folders,
        with_jobs=superadmin,
        live_admins=node_admins.list_live() if superadmin else None,
        with_ai_spend=has_permission(request, session, user, "ai_spend.view"),
        with_bank_spend=has_permission(request, session, user, "bank.validate"),
    )


@router.get("/dashboard/week", response_model=DashboardWeek)
def get_dashboard_week(
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("view"))],
    from_: Annotated[LocalDate | None, Query(alias="from")] = None,
) -> DashboardWeek:
    """§6.2: the local week holding ``from`` (any day; snapped to its Monday), else the current week."""
    start: date | None = from_  # type: ignore[assignment]  # LocalDate validates to a date
    return service.week(session, load_settings(session), clock.utcnow(), start)
