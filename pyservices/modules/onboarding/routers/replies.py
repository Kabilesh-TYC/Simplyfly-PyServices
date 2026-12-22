"""Group 10 — Replies (PRD API §14): list, detail, body, raw, assign, ignore, reprocess, inbox state."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, Page
from pyservices.core.mail_accounts import current_choice
from pyservices.core.permissions import AuthUser
from pyservices.core.storage import FileService, get_file_service
from pyservices.modules.onboarding.models import OnboardingInboundEmail
from pyservices.modules.onboarding.routers.airports import (
    Limit,
    Page_,
    PathId,
    Users,
    comma_list,
    has_permission,
    trimmed,
)
from pyservices.modules.onboarding.routers.files import disposition
from pyservices.modules.onboarding.schemas.common import LocalDate
from pyservices.modules.onboarding.schemas.replies import (
    InboxList,
    ReplyAssign,
    ReplyAssigned,
    ReplyDetail,
    ReplyIgnore,
    ReplyListItem,
    ReplyReprocess,
)
from pyservices.modules.onboarding.services import replies as service
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
Reviewer = Annotated[AuthUser, Depends(require("answers.review"))]
Matcher = Annotated[AuthUser, Depends(require("replies.match"))]
Files = Annotated[FileService, Depends(get_file_service)]
Sort = Literal[service.SORTS]  # type: ignore[valid-type]

# §14.3: the sanitised HTML may use inline styles, nothing else.
BODY_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'"


def reply_filters(
    match_status: Annotated[str | None, Query(alias="matchStatus")] = None,
    processing_status: Annotated[str | None, Query(alias="processingStatus")] = None,
    kind: str | None = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
    from_address: Annotated[str | None, Query(alias="from")] = None,
    received_from: Annotated[LocalDate | None, Query(alias="receivedFrom")] = None,
    received_to: Annotated[LocalDate | None, Query(alias="receivedTo")] = None,
    source: str | None = None,
) -> service.ReplyFilters:
    """The §14.1 query; ``matchStatus`` (default ``unmatched,ambiguous``), ``processingStatus``, ``kind`` and
    ``source`` (B88, default all three) are comma lists."""
    return service.ReplyFilters(
        match_status=comma_list("matchStatus", match_status, service.MATCH_STATUSES) or service.DEFAULT_MATCH_STATUSES,
        processing_status=comma_list("processingStatus", processing_status, service.PROCESSING_STATUSES),
        kind=comma_list("kind", kind, service.KINDS),
        airport_id=None if airport is None else str(airport),
        from_address=trimmed(from_address),
        received_from=received_from,
        received_to=received_to,
        source=comma_list("source", source, service.SOURCES) or service.SOURCES,
    )


Filters = Annotated[service.ReplyFilters, Depends(reply_filters)]


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


def _visible(request: Request, session: Session, user: AuthUser, reply_id: uuid.UUID) -> OnboardingInboundEmail:
    return service.visible_reply(session, str(reply_id), can_see_deleted=_can_see_deleted(request, session, user))


@router.get("/replies", response_model=Page[ReplyListItem])
def list_replies(
    request: Request,
    session: DbSession,
    user: Viewer,
    filters: Filters,
    sort: Sort = "-receivedAt",
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[ReplyListItem]:
    return service.list_replies(
        session,
        filters,
        sort,
        page,
        limit,
        can_see_deleted=_can_see_deleted(request, session, user),
        timezone=load_settings(session)["mailing.timezone"],
    )


@router.get("/replies/{reply_id}", response_model=ReplyDetail)
def get_reply(reply_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users) -> ReplyDetail:
    return service.reply_detail(session, _visible(request, session, user, reply_id), users)


@router.get("/replies/{reply_id}/body")
def reply_body(
    reply_id: PathId,
    request: Request,
    session: DbSession,
    user: Reviewer,
    format: Literal["text", "html"] = "text",  # the query parameter of §14.3
) -> Response:
    row = _visible(request, session, user, reply_id)
    content = service.reply_body(session, row, format, request.state.actor)
    if format == "html":
        return Response(
            content=content, media_type="text/html; charset=utf-8", headers={"Content-Security-Policy": BODY_CSP}
        )
    return Response(content=content, media_type="text/plain; charset=utf-8")


@router.get("/replies/{reply_id}/raw")
def reply_raw(reply_id: PathId, request: Request, session: DbSession, user: Reviewer, files: Files) -> Response:
    row = _visible(request, session, user, reply_id)
    data = service.reply_raw(session, files, row, request.state.actor)
    headers = {
        "Content-Disposition": disposition("attachment", f"reply-{row.id}.eml"),
        "X-Content-Type-Options": "nosniff",
    }
    return Response(content=data, media_type="message/rfc822", headers=headers)


@router.post(
    "/replies/{reply_id}/assign", response_model=ReplyAssigned, status_code=202, response_model_exclude_unset=True
)
def assign_reply(
    reply_id: PathId, body: ReplyAssign, request: Request, session: DbSession, user: Matcher, users: Users
) -> ReplyAssigned:
    """§14.5: ``warnings`` only when there is one (``confirmed_answer_set_stays``)."""
    row, warnings = service.assign_reply(session, str(reply_id), body, request.state.actor)
    detail = service.reply_detail(session, row, users)
    extra = {"warnings": warnings} if warnings else {}  # the key is omitted when there is no warning
    return ReplyAssigned(**detail.model_dump(), **extra)


@router.post("/replies/{reply_id}/ignore", response_model=ReplyDetail)
def ignore_reply(
    reply_id: PathId, body: ReplyIgnore, request: Request, session: DbSession, user: Matcher, users: Users
) -> ReplyDetail:
    row = service.ignore_reply(session, str(reply_id), body.reason, body.lock_version, request.state.actor)
    return service.reply_detail(session, row, users)


@router.post("/replies/{reply_id}/reprocess", response_model=ReplyDetail, status_code=202)
def reprocess_reply(
    reply_id: PathId, body: ReplyReprocess, request: Request, session: DbSession, user: Matcher, users: Users
) -> ReplyDetail:
    row = service.reprocess_reply(
        session, str(reply_id), body.kind, body.reason, body.lock_version, request.state.actor
    )
    return service.reply_detail(session, row, users)


@router.get("/inbox", response_model=InboxList)
def inbox(request: Request, session: DbSession, user: Viewer) -> InboxList:
    mail = current_choice(session, request.app.state.settings, decrypt=False)  # B111
    return service.inbox_folders(session, mail.mailbox, mail.folders)
