"""TEMPORARY, development-only: send an onboarding email as a test.

Mounted only when ENVIRONMENT=development and DEV_API_KEY is set, and every request needs
``X-Dev-Key``. It will be replaced by the admin-authenticated send endpoint once the data model exists.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator

from pyservices.core.config import Settings
from pyservices.core.dev import app_settings, require_dev_api_key
from pyservices.core.errors import ApiError, ErrorBody, Utf8JSONResponse
from pyservices.core.mailer import FileMailer, MailerError, MailerNotConfiguredError, OutgoingEmail, get_mailer
from pyservices.core.templates import html_size_bytes
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.context import IcaoCode, Text
from pyservices.modules.onboarding.emails import Variant, render_onboarding_email
from pyservices.modules.onboarding.samples import build_sample_context
from pyservices.modules.onboarding.settings import OnboardingSettings, get_onboarding_settings

MAX_TEST_RECIPIENTS = 5
TEST_SUBJECT_PREFIX = "[TEST] "


def onboarding_settings() -> OnboardingSettings:
    """Dependency; tests override it so the developer's .env is never read."""
    return get_onboarding_settings()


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
                raise ValueError(f"duplicate recipient: {address!r}")
            seen.add(address.casefold())
        return to


class SendTestEmailResponse(BaseModel):
    message_id: str
    backend: Literal["file", "smtp"]
    variant: Variant
    recipients: list[str]
    subject: str
    size_bytes: int
    eml_path: str | None


dev_router = APIRouter(dependencies=[Depends(require_dev_api_key)], default_response_class=Utf8JSONResponse)


@dev_router.post(
    "/test-email",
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
    settings: Annotated[Settings, Depends(app_settings)],
    company: Annotated[OnboardingSettings, Depends(onboarding_settings)],
) -> SendTestEmailResponse:
    # Plain `def`: FastAPI runs it in the thread pool, so the blocking smtplib call doesn't stall the loop.
    context = build_sample_context(
        company, recipient_name=body.recipient_name, airport_name=body.airport_name, icao_code=body.icao_code
    )
    subject, html = render_onboarding_email(body.variant, context)
    email = OutgoingEmail(to=list(body.to), subject=TEST_SUBJECT_PREFIX + subject, html=html)
    mailer = get_mailer(settings)
    try:
        message_id = mailer.send(email)
    except MailerNotConfiguredError as exc:
        raise ApiError(503, f"mail backend not configured: {exc}") from exc
    except MailerError as exc:
        raise ApiError(502, str(exc)) from exc

    return SendTestEmailResponse(
        message_id=message_id,
        backend=settings.mail_backend,
        variant=body.variant,
        recipients=email.to,
        subject=email.subject,
        size_bytes=html_size_bytes(html),
        eml_path=str(mailer.path_for(message_id)) if isinstance(mailer, FileMailer) else None,
    )
