"""Third-party vendors of an airport (B107): read with ``view``, saved with ``airports.edit``."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.routers.airports import PathId, has_permission, recorder
from pyservices.modules.onboarding.schemas.vendors import VendorList, VendorsSave
from pyservices.modules.onboarding.services import vendors as service
from pyservices.modules.onboarding.services.airports import visible_airport

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)


@router.get("/airports/{airport_id}/vendors", response_model=VendorList)
def list_vendors(
    airport_id: PathId,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("view"))],
) -> VendorList:
    """The airport's vendors; a deleted airport's only with ``records.delete`` (as the airport page, §7.3)."""
    can_delete = has_permission(request, session, user, "records.delete")
    airport = visible_airport(session, str(airport_id), can_see_deleted=can_delete)
    return VendorList(items=service.list_vendors(session, airport.id))


@router.patch("/airports/{airport_id}/vendors", response_model=VendorList)
def save_vendors(
    airport_id: PathId,
    body: VendorsSave,
    request: Request,
    session: DbSession,
    user: Annotated[AuthUser, Depends(require("airports.edit"))],
) -> VendorList:
    """Adds, changes and removes in one change set; a deleted airport is 404 (B26)."""
    airport_id = str(airport_id)
    return VendorList(items=service.save_vendors(session, airport_id, body, recorder(request, session, airport_id)))
