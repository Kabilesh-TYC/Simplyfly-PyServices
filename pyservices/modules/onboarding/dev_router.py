"""TEMPORARY, development-only routes for testing the onboarding emails in real inboxes.

Mounted only when ENVIRONMENT=development and DEV_API_KEY is set (see core/dev.py). The real,
admin-authenticated send and submission endpoints come later with the data model.

* ``POST /test-email`` (X-Dev-Key): render and send a [TEST] email. For the form variant it issues a
  test token, and the form posts to the capture URL below. For the reply variant it issues a hex token
  and sets Reply-To to ``<sender>+onb-<token>@<domain>`` (replies are not read yet).
* ``POST|GET /test-email/submissions/{token}`` (token only; an email form can't send headers): record
  what the email client submitted and show a confirmation page.
* ``GET /test-email/submissions`` (X-Dev-Key): list tokens and their submission counts.
"""

import secrets
import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from starlette.datastructures import UploadFile

from pyservices.core.addressing import plus_address
from pyservices.core.config import Settings
from pyservices.core.dev import app_settings, require_dev_api_key
from pyservices.core.errors import ApiError, ErrorBody, Utf8JSONResponse
from pyservices.core.mailer import (
    FILE_BACKEND_FROM,
    FileMailer,
    MailerError,
    MailerNotConfiguredError,
    OutgoingEmail,
    get_mailer,
)
from pyservices.core.module import API_PREFIX
from pyservices.core.templates import get_environment, html_size_bytes
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.context import IcaoCode, Text
from pyservices.modules.onboarding.dev_submissions import SubmissionStore
from pyservices.modules.onboarding.emails import TEMPLATE_DIR, Variant, render_onboarding_email
from pyservices.modules.onboarding.questions import QUESTIONNAIRE
from pyservices.modules.onboarding.samples import build_sample_context
from pyservices.modules.onboarding.settings import OnboardingSettings, get_onboarding_settings

MAX_TEST_RECIPIENTS = 5
TEST_SUBJECT_PREFIX = "[TEST] "
MAX_SUBMISSION_BYTES = 5 * 1024 * 1024
SUBMISSIONS_PATH = "/test-email/submissions"
# 20 lowercase hex characters: some mail systems lowercase addresses, so the reply token can't depend on case.
REPLY_TOKEN_BYTES = 10
REPLY_TAG_PREFIX = "onb-"
_FORM_TYPES = ("multipart/form-data", "application/x-www-form-urlencoded")


def onboarding_settings() -> OnboardingSettings:
    """Dependency; tests override it so the developer's .env is never read."""
    return get_onboarding_settings()


def submission_store() -> SubmissionStore:
    """Dependency; tests override it with a temp directory."""
    return SubmissionStore()


def capture_url(settings: Settings, token: str) -> str:
    return f"{settings.public_base_url.rstrip('/')}{API_PREFIX}/onboarding{SUBMISSIONS_PATH}/{token}"


def reply_address(settings: Settings, token: str) -> str:
    """The per-email Reply-To: the sender address plus-tagged with the token. From stays the plain sender."""
    base = settings.sender_address or (FILE_BACKEND_FROM if settings.mail_backend == "file" else None)
    if base is None:
        raise MailerNotConfiguredError(f"the reply variant needs {settings.sender_address_keys}")
    return plus_address(base, REPLY_TAG_PREFIX + token)


SettingsDep = Annotated[Settings, Depends(app_settings)]
StoreDep = Annotated[SubmissionStore, Depends(submission_store)]
DEV_KEY = [Depends(require_dev_api_key)]

dev_router = APIRouter(default_response_class=Utf8JSONResponse)


# --- Send ---------------------------------------------------------------------------------------


class SendTestEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant: Variant
    to: Annotated[list[EmailAddress], Field(min_length=1, max_length=MAX_TEST_RECIPIENTS)]
    airport_name: Text | None = None
    icao_code: IcaoCode | None = None
    recipient_name: Text | None = None

    @field_validator("to")
    @classmethod
    def _no_duplicates(cls, to: list[str]) -> list[str]:
        seen: set[str] = set()
        for address in to:
            if address.casefold() in seen:
                raise ValueError("duplicate recipient")  # fixed text: a 422 never echoes the address
            seen.add(address.casefold())
        return to


class SendTestEmailResponse(BaseModel):
    message_id: str
    backend: Literal["file", "smtp", "graph"]
    variant: Variant
    recipients: list[str]
    subject: str
    size_bytes: int
    eml_path: str | None
    # Form variant: the capture token and where the in-email form posts to.
    # Reply variant: the reply token and the Reply-To address it is part of.
    token: str | None
    form_action_url: str | None
    reply_to: str | None


@dev_router.post(
    "/test-email",
    dependencies=DEV_KEY,
    response_model=SendTestEmailResponse,
    summary="Send a [TEST] onboarding email (development only)",
    responses={
        403: {"model": ErrorBody, "description": "Missing or wrong X-Dev-Key"},
        502: {"model": ErrorBody, "description": "Sending failed"},
        503: {"model": ErrorBody, "description": "Mail backend not configured"},
    },
)
def send_test_email(
    body: SendTestEmailRequest,
    settings: SettingsDep,
    company: Annotated[OnboardingSettings, Depends(onboarding_settings)],
    store: StoreDep,
) -> SendTestEmailResponse:
    # Plain `def`: FastAPI runs it in the thread pool, so the blocking smtplib call doesn't stall the loop.
    context = build_sample_context(
        company, recipient_name=body.recipient_name, airport_name=body.airport_name, icao_code=body.icao_code
    )
    token = action_url = reply_to = None
    try:
        if body.variant == "form":
            token = store.issue_token(variant=body.variant, recipients=list(body.to), airport_name=context.airport_name)
            action_url = capture_url(settings, token)
            context = context.model_copy(update={"form_action_url": action_url})
        elif body.variant == "reply":
            token = secrets.token_hex(REPLY_TOKEN_BYTES)
            reply_to = reply_address(settings, token)
            store.issue_token(
                variant=body.variant,
                recipients=list(body.to),
                airport_name=context.airport_name,
                token=token,
                reply_to=reply_to,
            )
            context = context.model_copy(update={"reply_to_address": reply_to})

        subject, html = render_onboarding_email(body.variant, context)
        email = OutgoingEmail(
            to=list(body.to),
            subject=TEST_SUBJECT_PREFIX + subject,
            html=html,
            message_id=f"<{uuid.uuid4().hex}@pyservices.simplyfly>",  # as API §24.1 (B30)
            reply_to=reply_to,
        )
        mailer = get_mailer(settings)
        message_id = mailer.send(email)
    except MailerNotConfiguredError as exc:
        raise ApiError(503, f"mail backend not configured: {exc}") from exc
    except MailerError as exc:  # MailSendError: its text is the stage, code and class only (B30)
        raise ApiError(502, str(exc)) from exc

    return SendTestEmailResponse(
        message_id=message_id,
        backend=settings.mail_backend,
        variant=body.variant,
        recipients=email.to,
        subject=email.subject,
        size_bytes=html_size_bytes(html),
        eml_path=str(mailer.path_for(message_id)) if isinstance(mailer, FileMailer) else None,
        token=token,
        form_action_url=action_url,
        reply_to=reply_to,
    )


# --- Capture ------------------------------------------------------------------------------------


def _require_token(store: SubmissionStore, token: str) -> dict[str, Any]:
    try:
        record = store.get_token(token)
    except ValueError:
        record = None
    if record is None:
        raise ApiError(404, "unknown or expired test token")
    return record


async def _read_capped_body(request: Request) -> bytes:
    """The raw body, or 413 once it exceeds MAX_SUBMISSION_BYTES (checked while streaming, before parsing)."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > MAX_SUBMISSION_BYTES:
        raise ApiError(413, f"submission larger than {MAX_SUBMISSION_BYTES // (1024 * 1024)} MB")
    chunks, total = [], 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > MAX_SUBMISSION_BYTES:
            raise ApiError(413, f"submission larger than {MAX_SUBMISSION_BYTES // (1024 * 1024)} MB")
        chunks.append(chunk)
    return b"".join(chunks)


async def _parse_form(request: Request, body: bytes) -> list[tuple[str, Any]]:
    """(name, value) pairs in the order sent. Files become {filename, content_type, size}; they are not stored."""
    content_type = request.headers.get("content-type", "")
    if not content_type.lower().startswith(_FORM_TYPES):
        raise ApiError(415, f"expected {' or '.join(_FORM_TYPES)}, got {content_type or 'no Content-Type'!r}")

    async def replay() -> dict[str, Any]:
        return {"type": "http.request", "body": body, "more_body": False}

    form = await Request(request.scope, replay).form()
    try:
        pairs: list[tuple[str, Any]] = []
        for name, value in form.multi_items():
            if isinstance(value, UploadFile):
                size = value.size if value.size is not None else len(await value.read())
                value = {"filename": value.filename, "content_type": value.content_type, "size": size}
            pairs.append((name, value))
        return pairs
    finally:
        await form.close()


def _record(request: Request, store: SubmissionStore, token: str, pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for name, value in pairs:
        if name not in fields:
            fields[name] = value
        elif isinstance(fields[name], list):
            fields[name].append(value)
        else:
            fields[name] = [fields[name], value]  # repeated names are kept as a list
    expected = QUESTIONNAIRE.form_field_names
    submission = {
        "token": token,
        "received_at": store.clock().isoformat(timespec="seconds"),
        "method": request.method,
        "content_type": request.headers.get("content-type"),
        "user_agent": request.headers.get("user-agent"),
        "fields": fields,
        "missing": [name for name in expected if name not in fields],
        "unexpected": [name for name in fields if name not in set(expected)],
    }
    store.save_submission(token, submission)
    return submission


def _page(heading: str, record: dict[str, Any], submissions: list[dict[str, Any]]) -> HTMLResponse:
    html = (
        get_environment(TEMPLATE_DIR)
        .get_template("dev/test_submissions.html.j2")
        .render(
            heading=heading,
            airport_name=record.get("airport_name"),
            submissions=submissions,
            empty_message="No submission received yet for this test email.",
        )
    )
    return HTMLResponse(html)


@dev_router.post(
    SUBMISSIONS_PATH + "/{token}",
    response_class=HTMLResponse,
    summary="Capture an in-email form submission (development only; the token is the credential)",
    responses={404: {"model": ErrorBody}, 413: {"model": ErrorBody}, 415: {"model": ErrorBody}},
)
async def capture_submission(token: str, request: Request, store: StoreDep) -> HTMLResponse:
    record = _require_token(store, token)
    body = await _read_capped_body(request)
    submission = _record(request, store, token, await _parse_form(request, body))
    return _page("Submission received (development test)", record, [submission])


@dev_router.get(
    SUBMISSIONS_PATH + "/{token}",
    response_class=HTMLResponse,
    summary="Show the submissions received for a test token (development only)",
    responses={404: {"model": ErrorBody}},
)
def show_submissions(token: str, request: Request, store: StoreDep) -> HTMLResponse:
    record = _require_token(store, token)
    if request.query_params:
        # A client that turned the form into a GET sends the fields in the query string: record them too.
        _record(request, store, token, list(request.query_params.multi_items()))
    submissions = store.list_submissions(token)
    heading = "Submission received (development test)" if request.query_params else "Test email submissions"
    return _page(heading, record, submissions)


class TokenSummary(BaseModel):
    token: str
    variant: str
    recipients: list[str]
    airport_name: str | None
    created_at: str
    expires_at: str
    expired: bool
    submission_count: int
    latest_received_at: str | None


@dev_router.get(
    SUBMISSIONS_PATH,
    dependencies=DEV_KEY,
    response_model=list[TokenSummary],
    summary="List test tokens and their submission counts (development only)",
    responses={403: {"model": ErrorBody, "description": "Missing or wrong X-Dev-Key"}},
)
def list_test_tokens(store: StoreDep) -> list[dict[str, Any]]:
    return store.summary()
