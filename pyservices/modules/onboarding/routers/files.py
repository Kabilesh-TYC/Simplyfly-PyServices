"""Group 9 — Files (PRD API §13): attachment detail, download, assign."""

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, forbidden
from pyservices.core.permissions import AuthUser
from pyservices.core.storage import FileService, get_file_service
from pyservices.modules.onboarding.routers.airports import PathId, has_permission
from pyservices.modules.onboarding.schemas.files import Attachment, AttachmentAssign
from pyservices.modules.onboarding.services import replies as service

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Viewer = Annotated[AuthUser, Depends(require("view"))]
Reviewer = Annotated[AuthUser, Depends(require("answers.review"))]
Files = Annotated[FileService, Depends(get_file_service)]


def _can_see_deleted(request: Request, session: Session, user: AuthUser) -> bool:
    return has_permission(request, session, user, "records.delete")


def disposition(kind: str, filename: str) -> str:
    """``attachment; filename*=UTF-8''<pct-encoded name>`` (or ``inline``), §13.2."""
    return f"{kind}; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/attachments/{attachment_id}", response_model=Attachment)
def get_attachment(attachment_id: PathId, request: Request, session: DbSession, user: Viewer) -> Attachment:
    attachment = service.visible_attachment(
        session, str(attachment_id), can_see_deleted=_can_see_deleted(request, session, user)
    )
    return service.attachment_view(session, attachment)


@router.get("/attachments/{attachment_id}/download")
def download_attachment(
    attachment_id: PathId, request: Request, session: DbSession, user: Viewer, files: Files, inline: bool = False
) -> Response:
    """§13.2: ``bank.reveal`` too for an attachment of a bank question (§4.6)."""
    attachment = service.visible_attachment(
        session, str(attachment_id), can_see_deleted=_can_see_deleted(request, session, user)
    )
    if service.is_bank_question(attachment.question_key) and not has_permission(request, session, user, "bank.reveal"):
        raise forbidden()
    file, data = service.download_attachment(session, files, attachment, inline=inline, actor=request.state.actor)
    headers = {
        "Content-Disposition": disposition("inline" if inline else "attachment", file.original_filename),
        "X-Content-Type-Options": "nosniff",
    }
    if inline:
        headers["Content-Security-Policy"] = "sandbox"
    return Response(content=data, media_type=file.content_type, headers=headers)


@router.post("/attachments/{attachment_id}/assign", response_model=Attachment)
def assign_attachment(
    attachment_id: PathId, body: AttachmentAssign, request: Request, session: DbSession, user: Reviewer
) -> Attachment:
    attachment = service.assign_attachment(session, str(attachment_id), body, request.state.actor)
    return service.attachment_view(session, attachment)
