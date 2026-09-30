from pathlib import Path
from typing import Literal

from pyservices.core.templates import render_email
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.questions import BANKING_NOTE, SECTIONS

TEMPLATE_DIR = Path(__file__).parent / "templates"

Variant = Literal["link", "form"]
VARIANTS: tuple[Variant, ...] = ("link", "form")

SUBJECT = "Partnering in India’s Aviation Boom: Showcasing Your Airport on the Simplyfly Global Portal"

_TEMPLATES: dict[Variant, str] = {
    "link": "email/onboarding_link.html.j2",
    "form": "email/onboarding_form.html.j2",
}


def render_onboarding_email(variant: Variant, context: OnboardingEmailContext) -> tuple[str, str]:
    """Return ``(subject, html)`` for the given variant."""
    if variant not in _TEMPLATES:
        raise ValueError(f"unknown variant {variant!r}; expected one of {VARIANTS}")
    if variant == "form" and context.form_action_url is None:
        raise ValueError("the 'form' variant requires form_action_url")

    html = render_email(
        _TEMPLATES[variant],
        {
            **context.model_dump(),
            "subject": SUBJECT,
            "sections": SECTIONS,
            "banking_note": BANKING_NOTE,
        },
        template_dirs=[TEMPLATE_DIR],
    )
    return SUBJECT, html
