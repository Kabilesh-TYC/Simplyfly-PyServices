"""Group 17 — Public form (PRD API §21, ``link`` template).

Mounted without login: the token in the path is the key, and no route here reads the ``Authorization`` header. The
page is server-rendered (``templates/public/form.html.j2``, autoescape) with a strict Content-Security-Policy; its
script and style are served from ``/public/static/``. The access log shows the route template, never the token
(§3.7).
"""

from importlib import resources
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Response, UploadFile
from fastapi.responses import HTMLResponse

from pyservices.core import clock
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound
from pyservices.core.http import ApiRoute, HttpError
from pyservices.core.storage import SIZE_LIMITS, FileService, get_file_service
from pyservices.core.templates import get_environment
from pyservices.modules.onboarding.emails import TEMPLATE_DIR
from pyservices.modules.onboarding.routers.answers import raw_body
from pyservices.modules.onboarding.schemas.public_form import (
    FileUploaded,
    FormReceived,
    FormSubmission,
    PublicFormData,
)
from pyservices.modules.onboarding.services import public_form as service
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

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


def _page(state: str, status_code: int, context: dict[str, Any] | None = None) -> HTMLResponse:
    """The form (``state="form"``), or the generic page of an unknown (404) or expired (410) link."""
    html = (
        get_environment(TEMPLATE_DIR)
        .get_template("public/form.html.j2")
        .render(
            state=state,
            **(context or {"airport": None, "sections": [], "max_contacts": 0, "max_files": 0, "expires_at": None}),
        )
    )
    return HTMLResponse(html, status_code=status_code, headers=PAGE_HEADERS)


@router.get("/public/forms/{token}", response_class=HTMLResponse)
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


@router.get("/public/forms/{token}/data", response_model=PublicFormData)
def form_data(token: str, session: DbSession) -> PublicFormData:
    return service.form_data(session, service.find_form(session, token, clock.utcnow()))


@router.post("/public/forms/{token}/files", response_model=FileUploaded, status_code=201)
def upload_file(token: str, session: DbSession, files: Files, file: Annotated[UploadFile, File()]) -> FileUploaded:
    """§21.3: PDF / PNG / JPEG by content, at most 5 MiB, at most 20 per email."""
    now = clock.utcnow()
    form = service.find_form(session, token, now)
    data = file.file.read(SIZE_LIMITS["attachment"] + 1)  # one byte over the limit is enough for the 413
    return FileUploaded(file_id=service.save_upload(session, form, files, file.filename or "", data, now))


@router.post("/public/forms/{token}", response_model=FormReceived, status_code=201)
def submit_form(
    token: str, body: FormSubmission, session: DbSession, raw: Annotated[bytes, Depends(raw_body)]
) -> FormReceived:
    """§21.4: one transaction, one ``airport_submission`` change set."""
    return service.submit(
        session, token, body, raw.decode("utf-8", errors="replace"), load_settings(session), clock.utcnow()
    )


@router.get("/public/static/{name}")
def static_file(name: str) -> Response:
    """``form.js``, ``form.css`` and ``logo.png`` of ``static/public/``; anything else 404."""
    media_type = STATIC.get(name)
    if media_type is None:
        raise NotFound("not found")
    content = resources.files("pyservices.modules.onboarding").joinpath("static", "public", name).read_bytes()
    return Response(content=content, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"})
