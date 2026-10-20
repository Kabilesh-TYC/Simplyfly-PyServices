"""Zoho Forms (PRD API §21a, B73): the webhook (on its own router, without the login dependency; the shared secret
in ``X-Zoho-Secret`` is the check) and the admin list, detail and assign of the deliveries."""

import hmac
import logging
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.orm import Session
from starlette.datastructures import UploadFile

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import FileTooLarge, NotFound
from pyservices.core.http import ApiRoute, HttpError, Page, forbidden
from pyservices.core.permissions import AuthUser
from pyservices.core.storage import FileService, get_file_service
from pyservices.modules.onboarding.routers.airports import Limit, Page_, PathId, Users, comma_list, has_permission
from pyservices.modules.onboarding.schemas.zoho_forms import ZohoAssign, ZohoSubmissionItem, ZohoWebhookOutcome
from pyservices.modules.onboarding.services import zoho_forms as service
from pyservices.modules.onboarding.services.mailing import load_settings

logger = logging.getLogger(__name__)

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)
# §21a.1: no login; the shared secret is the check.
webhook_router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
Matcher = Annotated[AuthUser, Depends(require("replies.match"))]
Files = Annotated[FileService, Depends(get_file_service)]
Sort = Literal[service.SORTS]  # type: ignore[valid-type]
MSG_NOT_MULTIPART = "The request is invalid."


def _unsupported() -> HttpError:
    return HttpError(422, "validation_failed", MSG_NOT_MULTIPART, [{"field": "body", "message": "multipart/form-data"}])


async def read_delivery(request: Request) -> service.Delivery:
    """§21a.1 checks, before anything is read or written: ``ZOHO_FORMS_WEBHOOK_SECRET`` not set → 404; the
    ``X-Zoho-Secret`` header missing or different (constant-time compare) → 403; a declared body over 26 MiB → 413;
    not ``multipart/form-data`` → 422. Then the fields and files (at most 20 files and 500 fields)."""
    secret = request.app.state.settings.zoho_forms_webhook_secret
    if secret is None:
        raise NotFound("not found")
    sent = request.headers.get(service.SECRET_HEADER)
    if sent is None or not hmac.compare_digest(sent.encode("utf-8"), secret.get_secret_value().encode("utf-8")):
        logger.warning("zoho_webhook_forbidden")
        raise forbidden()
    length = request.headers.get("content-length")
    if length is not None and length.isdigit() and int(length) > service.MAX_BODY:
        raise FileTooLarge("the request is larger than 26 MiB")
    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data"):
        raise _unsupported()
    try:
        form = await request.form(max_files=service.MAX_FILES, max_fields=service.MAX_FIELDS)
    except Exception:  # a malformed body or too many parts; the parser's text may quote the input
        raise _unsupported() from None
    fields: dict[str, str] = {}
    files: list[service.ReceivedFile] = []
    for name, value in form.multi_items():
        if isinstance(value, UploadFile):
            data = await value.read(service.ATTACHMENT_LIMIT + 1)  # one byte over the limit is enough to refuse it
            files.append(service.ReceivedFile(field=name, filename=value.filename or "", data=data))
        elif name in fields:
            fields[name] = f"{fields[name]}, {value}"  # a multiple-choice field sends one part per choice
        else:
            fields[name] = value
    await form.close()
    return service.Delivery(fields=fields, files=files)


@webhook_router.post("/webhooks/zoho-forms", response_model=ZohoWebhookOutcome)
def zoho_webhook(
    delivery: Annotated[service.Delivery, Depends(read_delivery)], session: DbSession, files: Files
) -> ZohoWebhookOutcome:
    """§21a.1: 200 for every delivery that passed the checks (also ``unmatched`` and ``failed``: it is stored and a
    person assigns it), so Zoho does not report it as failed."""
    return ZohoWebhookOutcome(status=service.receive(session, delivery, files, load_settings(session), clock.utcnow()))


def submission_filters(
    status: str | None = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
) -> service.SubmissionFilters:
    """``status`` is a comma list (default ``unmatched,failed``)."""
    return service.SubmissionFilters(
        status=comma_list("status", status, service.STATUSES) or service.DEFAULT_STATUSES,
        airport_id=None if airport is None else str(airport),
    )


Filters = Annotated[service.SubmissionFilters, Depends(submission_filters)]


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


@router.get("/zoho-submissions", response_model=Page[ZohoSubmissionItem])
def list_submissions(
    request: Request,
    session: DbSession,
    user: Viewer,
    users: Users,
    filters: Filters,
    sort: Sort = "-receivedAt",
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[ZohoSubmissionItem]:
    """§21a.2."""
    can_see_deleted = _can_see_deleted(request, session, user)
    return service.list_submissions(session, filters, sort, page, limit, can_see_deleted=can_see_deleted, users=users)


@router.get("/zoho-submissions/{submission_id}", response_model=ZohoSubmissionItem)
def get_submission(
    submission_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users
) -> ZohoSubmissionItem:
    """§21a.3."""
    can_see_deleted = _can_see_deleted(request, session, user)
    row = service.visible_submission(session, str(submission_id), can_see_deleted=can_see_deleted)
    [item] = service.submission_items(session, [row], users)
    return item


@router.post("/zoho-submissions/{submission_id}/assign", response_model=ZohoSubmissionItem)
def assign_submission(
    submission_id: PathId, body: ZohoAssign, request: Request, session: DbSession, user: Matcher, users: Users
) -> ZohoSubmissionItem:
    """§21a.4: the answer set is created in this request (database work only, A8)."""
    row = service.assign(session, str(submission_id), body, request.state.actor, load_settings(session), clock.utcnow())
    [item] = service.submission_items(session, [row], users)
    return item
