"""Sample values for previews and test sends (CLI ``render`` and the dev ``test-email`` endpoint).

Company details come from ``OnboardingSettings`` when set, otherwise from these obvious samples.
The hosted-form link always points to the sample URL, because the hosted form does not exist yet. The
dev ``test-email`` endpoint replaces ``form_action_url`` with its capture URL for the form variant, and
``reply_to_address`` with a real plus address for the reply variant.
"""

from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.settings import OnboardingSettings

SAMPLE = {
    "recipient_name": "Airport Director",
    "airport_name": "Chennai International Airport",
    "icao_code": "VOMM",
    "form_url": "https://simplyfly.example/onboarding/form?token=SAMPLE-TOKEN",
    "form_action_url": "https://api.simplyfly.example/api/v1/onboarding/email-form/SAMPLE-TOKEN",
    "reply_to_address": "sample+onb-0123456789abcdef0123@example.com",
    "cin": "SAMPLE-CIN-0000",
    "gstin": "SAMPLE-GSTIN-0000",
    "sender_name": "Sample Sender",
    "contact_email": "onboarding@simplyfly.example",
    "contact_phone": "+91 00000 00000",
    "website_url": "https://simplyfly.example",
}


def build_sample_context(
    settings: OnboardingSettings,
    *,
    recipient_name: str | None = None,
    airport_name: str | None = None,
    icao_code: str | None = None,
    form_action_url: str | None = None,
) -> OnboardingEmailContext:
    """Samples, overridden by company details from ``settings``, then by the given values."""
    given = {
        **settings.model_dump(),
        "recipient_name": recipient_name,
        "airport_name": airport_name,
        "icao_code": icao_code,
        "form_action_url": form_action_url,
    }
    return OnboardingEmailContext(**{**SAMPLE, **{k: v for k, v in given.items() if v is not None}})
