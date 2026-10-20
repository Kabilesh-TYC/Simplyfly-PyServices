import re
from typing import Annotated, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, StringConstraints, TypeAdapter, ValidationError

from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.settings import OnboardingSettings

# Word-document placeholders such as "[Insert CIN here]" must never reach an email.
_PLACEHOLDER = re.compile(r"\[[^\]]*\]")


def _no_placeholder(value: str) -> str:
    if _PLACEHOLDER.search(value):
        raise ValueError(f"looks like an unfilled placeholder: {value!r}")
    return value


def _http_url(value: str) -> str:
    if not re.match(r"^https?://\S+$", value):
        raise ValueError("must be an absolute http(s) URL")
    return value


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1), AfterValidator(_no_placeholder)]
Url = Annotated[Text, AfterValidator(_http_url)]
# Pattern is checked before to_upper, so accept either case; stored upper-case.
IcaoCode = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r"^[A-Za-z]{4}$")]


# The company details every request, reminder and forward needs (O19): the OnboardingEmailContext field and its rule.
COMPANY_FIELDS: dict[str, TypeAdapter[str]] = {
    "cin": TypeAdapter(Text),
    "gstin": TypeAdapter(Text),
    "sender_name": TypeAdapter(Text),
    "contact_email": TypeAdapter(Text),
    "contact_phone": TypeAdapter(Text),
    "website_url": TypeAdapter(Url),
}


def missing_company_details(settings: OnboardingSettings) -> list[str]:
    """The ``ONBOARDING_*`` settings that are not set or would fail the email (blank, a placeholder, not a URL), by
    name only -- never their values."""
    missing = []
    for name, adapter in COMPANY_FIELDS.items():
        try:
            adapter.validate_python(getattr(settings, name))
        except ValidationError:
            missing.append(f"ONBOARDING_{name.upper()}")
    return missing


class OnboardingEmailContext(BaseModel):
    """Everything the onboarding email templates need. Missing/blank values fail validation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    recipient_name: Text = "Airport Director"
    airport_name: Text
    icao_code: IcaoCode | None = None
    # Hosted form link, including the per-airport token.
    form_url: Url
    # Where the in-email <form> posts to; only the "form" variant needs it.
    form_action_url: Url | None = None
    # Per-airport Reply-To (plus address, see core.addressing); only the "reply" variant needs it.
    reply_to_address: EmailAddress | None = None
    # B67: who asked us to send this request on (forward emails only); shown right after the greeting.
    forwarded_by: Text | None = None
    # B73 / B74: the Zoho Forms questionnaire with this email's reference in ?ref= (the buttons of the zoho template).
    zoho_form_url: Url | None = None
    cin: Text
    gstin: Text
    sender_name: Text
    contact_email: Text
    contact_phone: Text
    website_url: Url

    @classmethod
    def from_settings(cls, settings: OnboardingSettings, **recipient: object) -> Self:
        """Combine company details from settings with per-recipient values."""
        company = settings.model_dump(exclude_none=True)
        return cls(**{**company, **recipient})
