"""Group 15 — Excel import (PRD API §19). Every endpoint needs ``import.upload``."""

from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile

from pyservices.core import clock
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, Page
from pyservices.core.permissions import AuthUser
from pyservices.core.storage import SIZE_LIMITS, FileService, get_file_service
from pyservices.modules.onboarding.routers.airports import Limit, Page_, PathId, Users, comma_list
from pyservices.modules.onboarding.schemas.imports import (
    DecideAll,
    Import,
    ImportApply,
    ImportCancel,
    ImportRow,
    RowDecisions,
)
from pyservices.modules.onboarding.services import imports as service

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

Uploader = Annotated[AuthUser, Depends(require("import.upload"))]
Files = Annotated[FileService, Depends(get_file_service)]


def _view(session: DbSession, import_id: str, users: Users) -> Import:
    return service.import_view(session, service.get_import(session, import_id), users)


@router.post("/imports", response_model=Import, status_code=201)
def upload_import(
    request: Request,
    session: DbSession,
    user: Uploader,
    files: Files,
    users: Users,
    file: Annotated[UploadFile, File()],
) -> Import:
    data = file.file.read(SIZE_LIMITS["excel_import"] + 1)  # one byte over the limit is enough for the 413
    record = service.upload(session, files, file.filename or "", data, request.state.actor.user_id)
    return service.import_view(session, record, users)


@router.get("/imports", response_model=Page[Import])
def list_imports(session: DbSession, user: Uploader, users: Users, page: Page_ = 1, limit: Limit = 50) -> Page[Import]:
    return service.list_imports(session, page, limit, users)


@router.get("/imports/{import_id}", response_model=Import)
def get_import(import_id: PathId, session: DbSession, user: Uploader, users: Users) -> Import:
    return _view(session, str(import_id), users)


@router.get("/imports/{import_id}/rows", response_model=Page[ImportRow])
def list_rows(
    import_id: PathId,
    session: DbSession,
    user: Uploader,
    sheet: Literal["airports", "changes"] | None = None,
    action: str | None = None,
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[ImportRow]:
    actions = comma_list("action", action, service.ACTIONS)
    return service.list_rows(session, str(import_id), sheet, actions, page, limit)


@router.patch("/imports/{import_id}/rows/{row_id}", response_model=ImportRow)
def decide_row(import_id: PathId, row_id: PathId, body: RowDecisions, session: DbSession, user: Uploader) -> ImportRow:
    row = service.decide_row(
        session, str(import_id), str(row_id), body.decisions, body.operator_type, user_id=user.user_id
    )
    return service.row_view(row)


@router.post("/imports/{import_id}/decide-all", response_model=Import)
def decide_all(import_id: PathId, body: DecideAll, session: DbSession, user: Uploader, users: Users) -> Import:
    record = service.decide_all(session, str(import_id), body.decision, user_id=user.user_id)
    return service.import_view(session, record, users)


@router.post("/imports/{import_id}/preview", response_model=Import)
def rebuild_preview(
    import_id: PathId, request: Request, session: DbSession, user: Uploader, files: Files, users: Users
) -> Import:
    record = service.rebuild_preview(session, files, str(import_id), request.state.actor.user_id)
    return service.import_view(session, record, users)


@router.post("/imports/{import_id}/apply", response_model=Import)
def apply_import(
    import_id: PathId, body: ImportApply, request: Request, session: DbSession, user: Uploader, users: Users
) -> Import:
    record = service.apply_import(
        session,
        str(import_id),
        reason=body.reason,
        start_mailing=body.start_mailing,
        lock_version=body.lock_version,
        actor=request.state.actor,
        now=clock.utcnow(),
    )
    return service.import_view(session, record, users)


@router.post("/imports/{import_id}/cancel", response_model=Import)
def cancel_import(
    import_id: PathId, body: ImportCancel, request: Request, session: DbSession, user: Uploader, users: Users
) -> Import:
    record = service.cancel_import(session, str(import_id), body.reason, request.state.actor, clock.utcnow())
    return service.import_view(session, record, users)


def content_disposition(filename: str) -> str:
    """``attachment`` with an ASCII fallback name and the UTF-8 name (RFC 6266 / 5987)."""
    fallback = "".join(c if c.isascii() and c.isprintable() and c not in '"\\' else "_" for c in filename)
    return f"attachment; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


@router.get("/imports/{import_id}/file")
def download_file(import_id: PathId, request: Request, session: DbSession, user: Uploader, files: Files) -> Response:
    stored, data = service.read_file(session, files, str(import_id), request.state.actor)
    return Response(
        content=data,
        media_type=stored.content_type,
        headers={
            "Content-Disposition": content_disposition(stored.original_filename),
            "X-Content-Type-Options": "nosniff",
        },
    )
