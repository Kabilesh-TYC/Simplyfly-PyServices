"""Group 17 — Public form (PRD API §21, ``link`` template) and the same form for a person entering an airport's
answers (§21b, B89).

Mounted without login: the token in the path is the key, and no route here reads the ``Authorization`` header. The
page is server-rendered (``templates/public/form.html.j2``, autoescape) with a strict Content-Security-Policy; its
script and style are served from ``/public/static/``. The access log shows the route template, never the token
(§3.7). An airport's form may not be framed; a person's entry may be framed only by the admin app (``FRONTEND_URL``),
and its link's person is checked again on every request (they must still have ``answers.review``).
"""

from importlib import resources
from typing import Annotated, Any
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, File, Request, Response, UploadFile
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.auth import NodeAdmins, admin_actor, admin_user, permission_service
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound, StaleRecord
from pyservices.core.http import ApiRoute, HttpError, forbidden
from pyservices.core.models.core import CoreFile
from pyservices.core.storage import SIZE_LIMITS, FileService, get_file_service
from pyservices.core.templates import get_environment
from pyservices.modules.onboarding.emails import TEMPLATE_DIR
from pyservices.modules.onboarding.routers.answers import raw_body
from pyservices.modules.onboarding.schemas.public_form import (
    FileUploaded,
    FormReceived,
    FormSubmission,
    ManualEntrySaved,
    ManualSubmission,
    PublicFormData,
)
from pyservices.modules.onboarding.services import manual_entry
from pyservices.modules.onboarding.services import public_form as service
from pyservices.modules.onboarding.services import replies as reply_service
from pyservices.modules.onboarding.services.emails import SHORT_FORM_PREFIX
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)
# The airport's form, at two addresses (B115): /f/<token>, the link in the emails, and /public/forms/<token> under the
# API, the link in emails sent before. The page's script posts to the address the page was opened at.
form_router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

PAGE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    ),
    "Referrer-Policy": "no-referrer",
}
STATIC = {
    "form.js": "text/javascript; charset=utf-8",
    "form.css": "text/css; charset=utf-8",
    "logo.png": "image/png",
}
Files = Annotated[FileService, Depends(get_file_service)]


EMPTY_PAGE = {
    "airport": None,
    "sections": [],
    "limits": {},
    "max_files": 0,
    "expires_at": None,
    "manual": None,
}
# B89: a person's entry is shown in a frame of the admin app; its own pages say what to do there.
MANUAL_STATES = {
    "not_found": ("manual_not_found", 404),
    "link_expired": ("manual_expired", 410),
    "link_used": ("manual_used", 410),
    "stale": ("manual_stale", 409),
    "request_closed": ("manual_request_closed", 409),
    "forbidden": ("manual_forbidden", 403),
}


def _page(
    state: str, status_code: int, context: dict[str, Any] | None = None, headers: dict[str, str] | None = None
) -> HTMLResponse:
    """The form (``state="form"``), or the page of an unknown (404) or expired (410) link (B89: of a person's entry,
    ``MANUAL_STATES``)."""
    template = get_environment(TEMPLATE_DIR).get_template("public/form.html.j2")
    html = template.render(state=state, **(context or EMPTY_PAGE))
    return HTMLResponse(html, status_code=status_code, headers=headers or PAGE_HEADERS)


def frontend_origin(request: Request) -> str | None:
    """The admin app's origin (``FRONTEND_URL``), or None when it is not set."""
    url = request.app.state.settings.frontend_url
    if not url:
        return None
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def manual_headers(request: Request) -> dict[str, str]:
    """``PAGE_HEADERS`` with ``frame-ancestors`` the admin app only (B89)."""
    origin = frontend_origin(request)
    policy = PAGE_HEADERS["Content-Security-Policy"]
    if origin:
        policy = policy.replace("frame-ancestors 'none'", f"frame-ancestors {origin}")
    return {**PAGE_HEADERS, "Content-Security-Policy": policy}


def entry_access(request: Request, session: Session, node_admins: Any, user_id: str) -> manual_entry.EntryAccess:
    """The link's person, checked again: a live Node admin with ``view`` and ``answers.review`` (403 otherwise);
    ``bank`` = ``bank.reveal``. Sets ``request.state.user`` for the access log."""
    user = admin_user(session, node_admins, user_id)
    permissions = permission_service(request, session)
    if user is None or not (permissions.has(user, "view") and permissions.has(user, "answers.review")):
        raise forbidden()
    request.state.user = user
    return manual_entry.EntryAccess(user, admin_actor(request, user), permissions.has(user, "bank.reveal"))


def _entry(
    request: Request, session: Session, node_admins: Any, token: str
) -> tuple[service.FormContext, manual_entry.EntryAccess]:
    form = manual_entry.find_entry(session, token, clock.utcnow())
    return form, entry_access(request, session, node_admins, form.entry.user_id)


@form_router.get("/{token}", response_class=HTMLResponse)
def form_page(token: str, session: DbSession) -> HTMLResponse:
    """§21.1: the page; an unknown link gets the generic 404 page, an expired one the 410 page."""
    try:
        form = service.find_form(session, token, clock.utcnow())
    except NotFound:
        return _page("not_found", 404)
    except HttpError as exc:
        if exc.code != "link_expired":
            raise
        return _page("expired", 410)
    return _page("form", 200, service.page_context(session, form))


@form_router.get("/{token}/data", response_model=PublicFormData)
def form_data(token: str, session: DbSession) -> PublicFormData:
    return service.form_data(session, service.find_form(session, token, clock.utcnow()))


@form_router.post("/{token}/files", response_model=FileUploaded, status_code=201)
def upload_file(token: str, session: DbSession, files: Files, file: Annotated[UploadFile, File()]) -> FileUploaded:
    """§21.3: PDF / PNG / JPEG by content, at most 5 MiB, at most 20 per email."""
    now = clock.utcnow()
    form = service.find_form(session, token, now)
    data = file.file.read(SIZE_LIMITS["attachment"] + 1)  # one byte over the limit is enough for the 413
    return FileUploaded(file_id=service.save_upload(session, form, files, file.filename or "", data, now))


@form_router.post("/{token}", response_model=FormReceived, status_code=201)
def submit_form(
    token: str, body: FormSubmission, session: DbSession, raw: Annotated[bytes, Depends(raw_body)]
) -> FormReceived:
    """§21.4: one transaction, one ``airport_submission`` change set."""
    return service.submit(
        session, token, body, raw.decode("utf-8", errors="replace"), load_settings(session), clock.utcnow()
    )


router.include_router(form_router, prefix="/public/forms")
short_router = APIRouter()  # mounted at the root of the host (Module.root_router)
short_router.include_router(form_router, prefix=SHORT_FORM_PREFIX)


# --- §21b (B89): a person's entry ------------------------------------------------------------------------------------


@router.get("/public/manual-entries/{token}", response_class=HTMLResponse)
def manual_page(token: str, request: Request, session: DbSession, node_admins: NodeAdmins) -> HTMLResponse:
    """§21b.2: the form for the link's person; an unknown, used, expired or stale link, or a person without access,
    gets a page that says so (framed by the admin app too)."""
    headers = manual_headers(request)
    try:
        form, access = _entry(request, session, node_admins, token)
    except NotFound:
        return _page(*MANUAL_STATES["not_found"], headers=headers)
    except StaleRecord:
        return _page(*MANUAL_STATES["stale"], headers=headers)
    except HttpError as exc:
        if exc.code not in MANUAL_STATES:
            raise
        return _page(*MANUAL_STATES[exc.code], headers=headers)
    context = manual_entry.manual_page_context(session, form, access, frontend_origin(request))
    return _page("form", 200, context, headers=headers)


@router.post("/public/manual-entries/{token}/files", response_model=FileUploaded, status_code=201)
def manual_upload(
    token: str,
    request: Request,
    session: DbSession,
    node_admins: NodeAdmins,
    files: Files,
    file: Annotated[UploadFile, File()],
) -> FileUploaded:
    """§21b.3: as §21.3, under the link."""
    form, _ = _entry(request, session, node_admins, token)
    data = file.file.read(SIZE_LIMITS["attachment"] + 1)
    return FileUploaded(file_id=service.save_upload(session, form, files, file.filename or "", data, clock.utcnow()))


def _file_response(data: bytes, content_type: str, filename: str) -> Response:
    """A file to look at: PDF / PNG / JPEG inline in a sandbox, anything else as a download."""
    inline = content_type in manual_entry.INLINE_TYPES
    headers = {
        "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(filename, safe='')}",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "sandbox",
        "Referrer-Policy": "no-referrer",
    }
    return Response(content=data, media_type=content_type if inline else "application/octet-stream", headers=headers)


@router.get("/public/manual-entries/{token}/files/{file_id}")
def manual_upload_preview(
    token: str, file_id: str, request: Request, session: DbSession, node_admins: NodeAdmins, files: Files
) -> Response:
    """§21b.3: one of the link's own uploads, to look at before submitting."""
    form, _ = _entry(request, session, node_admins, token)
    file = manual_entry.upload_file(session, form, file_id)
    return _file_response(files.read(file), file.content_type, file.original_filename)


@router.get("/public/manual-entries/{token}/reply-files/{attachment_id}")
def manual_reply_file(
    token: str, attachment_id: str, request: Request, session: DbSession, node_admins: NodeAdmins, files: Files
) -> Response:
    """§21b.3: a file of the reply (§13.2: ``bank.reveal`` for one of a bank question; the view is recorded)."""
    form, access = _entry(request, session, node_admins, token)
    attachment = manual_entry.reply_file(session, form.entry, attachment_id)
    if reply_service.is_bank_question(attachment.question_key) and not access.bank:
        raise forbidden()
    inline = session.get(CoreFile, attachment.file_id).content_type in manual_entry.INLINE_TYPES
    file, data = reply_service.download_attachment(session, files, attachment, inline=inline, actor=access.actor)
    return _file_response(data, file.content_type, file.original_filename)


@router.post("/public/manual-entries/{token}", response_model=ManualEntrySaved, status_code=201)
def manual_submit(
    token: str,
    body: ManualSubmission,
    request: Request,
    session: DbSession,
    node_admins: NodeAdmins,
    raw: Annotated[bytes, Depends(raw_body)],
) -> ManualEntrySaved:
    """§21b.4: one transaction, one ``admin_edit`` change set; the answers confirmed."""
    _, access = _entry(request, session, node_admins, token)
    return manual_entry.submit(
        session, token, body, raw.decode("utf-8", errors="replace"), access, load_settings(session), clock.utcnow()
    )


@router.get("/public/static/{name}")
def static_file(name: str) -> Response:
    """``form.js``, ``form.css`` and ``logo.png`` of ``static/public/``; anything else 404."""
    media_type = STATIC.get(name)
    if media_type is None:
        raise NotFound("not found")
    content = resources.files("pyservices.modules.onboarding").joinpath("static", "public", name).read_bytes()
    return Response(content=content, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})
