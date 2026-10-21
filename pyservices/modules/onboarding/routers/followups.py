"""Follow-ups on answers (PRD API §11.10-§11.13, B75): draft one on an airport's current confirmed answer set, list
a set's follow-ups, approve or discard a draft."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.routers.airports import PathId, Users, has_permission, recorder_for
from pyservices.modules.onboarding.routers.mailing import email_recorder_for
from pyservices.modules.onboarding.schemas.bank import NoticeApprove, NoticeDiscard
from pyservices.modules.onboarding.schemas.emails import EmailDetail, EmailQueued
from pyservices.modules.onboarding.schemas.followups import FollowupCreate, FollowupItems
from pyservices.modules.onboarding.services import followups as service
from pyservices.modules.onboarding.services.answers import visible_answer_set
from pyservices.modules.onboarding.services.emails import email_detail
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
Reviewer = Annotated[AuthUser, Depends(require("answers.review"))]
Company = Annotated[OnboardingSettings, Depends(company_settings)]


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


@router.post("/answer-sets/{answer_set_id}/followups", response_model=EmailDetail, status_code=201)
def draft_followup(
    answer_set_id: PathId,
    body: FollowupCreate,
    request: Request,
    session: DbSession,
    user: Reviewer,
    users: Users,
    company: Company,
) -> EmailDetail:
    """§11.10: the follow-up waits for approval; nothing is sent from a request."""
    email = service.draft(
        session,
        str(answer_set_id),
        body,
        user_id=request.state.actor.user_id,
        recorder_for=email_recorder_for(request, session, body.reason),
        settings=load_settings(session),
        company=company,
        now=clock.utcnow(),
    )
    return email_detail(session, email, users)


@router.get("/answer-sets/{answer_set_id}/followups", response_model=FollowupItems)
def list_followups(
    answer_set_id: PathId, request: Request, session: DbSession, user: Viewer, users: Users
) -> FollowupItems:
    answer_set = visible_answer_set(
        session, str(answer_set_id), can_see_deleted=_can_see_deleted(request, session, user)
    )
    return FollowupItems(items=service.list_followups(session, answer_set, users, load_settings(session)))


@router.post("/followups/{email_id}/approve", response_model=EmailQueued, status_code=202)
def approve_followup(
    email_id: PathId, body: NoticeApprove, request: Request, session: DbSession, user: Reviewer
) -> EmailQueued:
    email = service.approve(
        session,
        str(email_id),
        body.lock_version,
        recorder_for(request, session),
        load_settings(session),
        clock.utcnow(),
    )
    return EmailQueued(email_id=email.id)


@router.post("/followups/{email_id}/discard", response_model=EmailDetail)
def discard_followup(
    email_id: PathId, body: NoticeDiscard, request: Request, session: DbSession, user: Reviewer, users: Users
) -> EmailDetail:
    email = service.discard(
        session,
        str(email_id),
        body.lock_version,
        body.reason,
        recorder_for(request, session, reason=body.reason),
        clock.utcnow(),
    )
    return email_detail(session, email, users)
