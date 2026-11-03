"""Group 7 — Answers and review (PRD API §11): the review queue, an answer set with its comparison, corrections,
confirm, reject, an airport's current answers and sets, and admin edit; the link for entering answers on the hosted
form (§21b.1, B89)."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute, Page
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.models import OnboardingAnswerSet
from pyservices.modules.onboarding.routers.airports import (
    MODULE,
    Limit,
    Page_,
    PathId,
    Users,
    comma_list,
    has_permission,
    require_permission,
)
from pyservices.modules.onboarding.schemas.answers import (
    AdminEdit,
    AnswerSet,
    AnswerSetConfirm,
    AnswerSetDetail,
    AnswerSetItems,
    AnswerSetListItem,
    AnswerSetReject,
    AnswerSetUpdate,
)
from pyservices.modules.onboarding.schemas.common import LocalDate
from pyservices.modules.onboarding.schemas.public_form import ManualEntryCreate, ManualEntryLink, ManualEntryReplies
from pyservices.modules.onboarding.services import answers as service
from pyservices.modules.onboarding.services import manual_entry
from pyservices.modules.onboarding.services.airports import invalid, visible_airport
from pyservices.modules.onboarding.services.mailing import cycle_view, load_settings
from pyservices.modules.onboarding.services.replies import reply_list_items

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
Reviewer = Annotated[AuthUser, Depends(require("answers.review"))]
Editor = Annotated[AuthUser, Depends(require("answers.edit"))]
Sort = Literal[service.SORTS]  # type: ignore[valid-type]
COMPARE_KEYWORDS = ("current", "previous")


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


def _bank_reveal_if_sent(request: Request, session: Session, user: AuthUser, body: AnswerSetUpdate | AdminEdit) -> None:
    """§11: ``bank.reveal`` too when ``bankAccounts`` is sent."""
    if "bank_accounts" in body.model_fields_set:
        require_permission(request, session, user, "bank.reveal")


def _recorder(
    request: Request, session: Session, answer_set_id: str, source: str, reason: str | None
) -> ChangeRecorder:
    """The request's one change set: timeline = the set's airport, related = the answer set."""
    airport_id = session.scalar(select(OnboardingAnswerSet.airport_id).where(OnboardingAnswerSet.id == answer_set_id))
    if airport_id is None:
        raise NotFound("answer set not found")
    return ChangeRecorder(
        session,
        module=MODULE,
        actor=request.state.actor,
        source=source,
        reason=reason,
        timeline=("airport", airport_id),
        related=("answer_set", answer_set_id),
    )


async def raw_body(request: Request) -> bytes:
    """The request body as received (§11.9 ``raw_payload``); FastAPI has read it already (this is its cached copy)."""
    return await request.body()


# --- §11.2, §11.3 ----------------------------------------------------------------------------------------------------


def answer_set_filters(
    status: str | None = None,
    airport: Annotated[uuid.UUID | None, Query(alias="airportId")] = None,
    channel: str | None = None,
    parse_method: Annotated[str | None, Query(alias="parseMethod")] = None,
    has_bank_warnings: Annotated[bool | None, Query(alias="hasBankWarnings")] = None,
    has_low_confidence: Annotated[bool | None, Query(alias="hasLowConfidence")] = None,
    ai_skipped_budget: Annotated[bool | None, Query(alias="aiSkippedBudget")] = None,
    submitted_from: Annotated[LocalDate | None, Query(alias="submittedFrom")] = None,
    submitted_to: Annotated[LocalDate | None, Query(alias="submittedTo")] = None,
) -> service.AnswerSetFilters:
    """The §11.2 query; ``status`` (default ``needs_review``), ``channel`` and ``parseMethod`` are comma lists."""
    return service.AnswerSetFilters(
        status=comma_list("status", status, service.STATUSES) or ("needs_review",),
        airport_id=None if airport is None else str(airport),
        channel=comma_list("channel", channel, service.CHANNELS),
        parse_method=comma_list("parseMethod", parse_method, service.PARSE_METHODS),
        has_bank_warnings=has_bank_warnings,
        has_low_confidence=has_low_confidence,
        ai_skipped_budget=ai_skipped_budget,
        submitted_from=submitted_from,
        submitted_to=submitted_to,
    )


Filters = Annotated[service.AnswerSetFilters, Depends(answer_set_filters)]


@router.get("/answer-sets", response_model=Page[AnswerSetListItem])
def list_answer_sets(
    session: DbSession,
    user: Viewer,
    users: Users,
    filters: Filters,
    sort: Sort = "submittedAt",
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[AnswerSetListItem]:
    timezone = load_settings(session)["mailing.timezone"]
    return service.list_answer_sets(session, filters, sort, page, limit, timezone, users)


@router.get("/answer-sets/{answer_set_id}", response_model=AnswerSetDetail)
def get_answer_set(
    answer_set_id: PathId,
    request: Request,
    session: DbSession,
    user: Viewer,
    users: Users,
    compare_to: Annotated[str, Query(alias="compareTo")] = "current",
) -> AnswerSetDetail:
    """§11.3: ``compareTo`` = ``current`` (default) | ``previous`` | an answer set id."""
    compare_to = compare_to.strip()
    if compare_to not in COMPARE_KEYWORDS:
        try:
            compare_to = str(uuid.UUID(compare_to))
        except ValueError:
            raise invalid("compareTo", "current, previous or an answer set id") from None
    can_see_deleted = _can_see_deleted(request, session, user)
    row = service.visible_answer_set(session, str(answer_set_id), can_see_deleted=can_see_deleted)
    return service.answer_set_view(session, row, users, compare_to=compare_to)


# --- §11.4-§11.6 -----------------------------------------------------------------------------------------------------


@router.patch("/answer-sets/{answer_set_id}", response_model=AnswerSet)
def update_answer_set(
    answer_set_id: PathId, body: AnswerSetUpdate, request: Request, session: DbSession, user: Reviewer, users: Users
) -> AnswerSet:
    _bank_reveal_if_sent(request, session, user, body)
    answer_set_id = str(answer_set_id)
    recorder = _recorder(request, session, answer_set_id, "admin_edit", body.reason)
    row = service.update_answer_set(session, answer_set_id, body, recorder, load_settings(session), clock.utcnow())
    return service.answer_set_view(session, row, users)


@router.post("/answer-sets/{answer_set_id}/confirm", response_model=AnswerSet)
def confirm_answer_set(
    answer_set_id: PathId, body: AnswerSetConfirm, request: Request, session: DbSession, user: Reviewer, users: Users
) -> AnswerSet:
    answer_set_id = str(answer_set_id)
    recorder = _recorder(request, session, answer_set_id, "review_confirmed", body.reason)
    row = service.confirm_answer_set(session, answer_set_id, body, recorder, load_settings(session), clock.utcnow())
    return service.answer_set_view(session, row, users)


@router.post("/answer-sets/{answer_set_id}/reject", response_model=AnswerSet)
def reject_answer_set(
    answer_set_id: PathId, body: AnswerSetReject, request: Request, session: DbSession, user: Reviewer, users: Users
) -> AnswerSet:
    answer_set_id = str(answer_set_id)
    recorder = _recorder(request, session, answer_set_id, "review_rejected", None)
    row = service.reject_for_review(session, answer_set_id, body, recorder, load_settings(session), clock.utcnow())
    return service.answer_set_view(session, row, users)


# --- §11.7-§11.9 -----------------------------------------------------------------------------------------------------


@router.get("/airports/{airport_id}/answers", response_model=AnswerSet)
def current_answers(airport_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users) -> AnswerSet:
    airport = visible_airport(session, str(airport_id), can_see_deleted=_can_see_deleted(request, session, user))
    return service.answer_set_view(session, service.current_answer_set(session, airport), users)


@router.get("/airports/{airport_id}/answer-sets", response_model=AnswerSetItems)
def airport_answer_sets(
    airport_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users
) -> AnswerSetItems:
    airport = visible_airport(session, str(airport_id), can_see_deleted=_can_see_deleted(request, session, user))
    return service.airport_answer_sets(session, airport, users)


@router.get("/airports/{airport_id}/manual-entry/replies", response_model=ManualEntryReplies)
def manual_entry_replies(airport_id: PathId, session: DbSession, user: Reviewer) -> ManualEntryReplies:
    """§21b.1 (B89): the airport's replies whose answers are still to be entered (none confirmed from them yet), and
    its cycle awaiting an answer (B90)."""
    rows = manual_entry.open_replies(session, str(airport_id))
    cycle = manual_entry.awaiting_cycle(session, str(airport_id))
    return ManualEntryReplies(
        items=reply_list_items(session, rows), awaiting_cycle=cycle_view(session, cycle) if cycle else None
    )


@router.post("/airports/{airport_id}/manual-entry", response_model=ManualEntryLink, status_code=201)
def create_manual_entry(
    airport_id: PathId, body: ManualEntryCreate, request: Request, session: DbSession, user: Reviewer
) -> ManualEntryLink:
    """§21b.1 (B89): a single-use link to the hosted form for entering the airport's answers by hand."""
    inbound_email_id = str(body.inbound_email_id) if body.inbound_email_id is not None else None
    cycle_id = str(body.cycle_id) if body.cycle_id is not None else None
    url, expires_at = manual_entry.create_link(
        session,
        str(airport_id),
        inbound_email_id,
        cycle_id,
        user.user_id,
        request.app.state.settings.public_base_url,
        clock.utcnow(),
    )
    return ManualEntryLink(url=url, expires_at=expires_at)


@router.post("/airports/{airport_id}/answer-sets", response_model=AnswerSet, status_code=201)
def admin_edit(
    airport_id: PathId,
    body: AdminEdit,
    request: Request,
    session: DbSession,
    user: Editor,
    users: Users,
    raw: Annotated[bytes, Depends(raw_body)],
) -> AnswerSet:
    _bank_reveal_if_sent(request, session, user, body)
    row = service.admin_edit(
        session,
        str(airport_id),
        body,
        raw.decode("utf-8", errors="replace"),
        request.state.actor,
        load_settings(session),
        clock.utcnow(),
    )
    return service.answer_set_view(session, row, users)
