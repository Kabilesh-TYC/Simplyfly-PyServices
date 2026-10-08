import re
from pathlib import Path
from types import ModuleType
from typing import Literal
from urllib.parse import quote

from pyservices.core.templates import render_email
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.context import OnboardingEmailContext

TEMPLATE_DIR = Path(__file__).parent / "templates"

Variant = Literal["link", "form", "reply"]
VARIANTS: tuple[Variant, ...] = ("link", "form", "reply")

SUBJECT = "Partnering in India’s Aviation Boom: Showcasing Your Airport on the Simplyfly Global Portal"

_TEMPLATES: dict[Variant, str] = {
    "link": "email/onboarding_link.html.j2",
    "form": "email/onboarding_form.html.j2",
    "reply": "email/onboarding_reply.html.j2",
}

# Longer mailto: links can be truncated (e.g. by Outlook on Windows) or rejected by some clients.
MAILTO_MAX_CHARS = 2000
ATTACHMENTS_LINE = "Attachments (e.g. slot application format): please attach to this email."


# Shortening steps for the draft, applied in order until the mailto: link fits.
DRAFT_LEVELS = ("full", "no greeting", "short labels", "bank fields on one line", "numbers only")


def _draft_label(label: str, level: int) -> str:
    if level >= 4:
        return label.split(" ", 1)[0]  # the number only: "1.2"
    if level >= 2:
        return re.sub(r"\s*\([^)]*\)", "", label)  # drop "(Yes/No, …)"
    return label


def reply_draft_body(airport_name: str, level: int = 0, questionnaire: ModuleType | None = None) -> str:
    """The pre-filled reply body at a shortening level (an index into DRAFT_LEVELS).

    Every question gets its short label, ": " and a blank line to fill in. Bank questions get one line per field
    (account holder name, bank name & branch, …), or from level 3 the fields listed on the label's line.
    ``questionnaire`` = a ``questions`` version module (default ``questions.CURRENT``).
    """
    questionnaire = questionnaire or questions.CURRENT
    lines = [] if level >= 1 else [f"Dear Simplyfly team, here are our answers for {airport_name}:", ""]
    for q in questionnaire.QUESTIONNAIRE.questions:
        label = _draft_label(q.short_label, level)
        if not q.reply_fields:
            lines += [f"{label}: ", ""]
        elif level >= 3:
            lines += [f"{label} ({', '.join(q.reply_fields)}): ", ""]
        else:
            lines += [f"{label}:", *(f"{name}: " for name in q.reply_fields), ""]
    lines.append(ATTACHMENTS_LINE)
    return "\r\n".join(lines)


def build_reply_mailto(address: str, subject: str, airport_name: str, questionnaire: ModuleType | None = None) -> str:
    """``mailto:`` link with ``Re: <subject>`` and the pre-filled draft, at most MAILTO_MAX_CHARS long.

    The draft is shortened step by step (see ``reply_draft_body``) until the link fits.
    """
    prefix = f"mailto:{quote(address, safe='@+')}?subject={quote('Re: ' + subject, safe='')}&body="
    for level in range(len(DRAFT_LEVELS)):
        url = prefix + quote(reply_draft_body(airport_name, level, questionnaire), safe="")
        if len(url) <= MAILTO_MAX_CHARS:
            return url
    raise ValueError(f"reply mailto: link is longer than {MAILTO_MAX_CHARS} characters even at its shortest")


def render_onboarding_email(
    variant: Variant,
    context: OnboardingEmailContext,
    questionnaire: ModuleType | None = None,
    *,
    template: str | None = None,
) -> tuple[str, str]:
    """Return ``(subject, html)`` for the given variant. ``questionnaire`` = the ``questions`` version module to render
    (default ``questions.CURRENT``; a stored email passes ``questions.get(render_context.questionnaireVersion)``);
    ``template`` = the file of a released template version (``services.emails.TEMPLATES``, API §24.1), default the
    variant's current file."""
    questionnaire = questionnaire or questions.CURRENT
    if variant not in _TEMPLATES:
        raise ValueError(f"unknown variant {variant!r}; expected one of {VARIANTS}")
    if variant == "form" and context.form_action_url is None:
        raise ValueError("the 'form' variant requires form_action_url")
    if variant == "reply" and context.reply_to_address is None:
        raise ValueError("the 'reply' variant requires reply_to_address")

    extra = {}
    if variant == "reply":
        extra["reply_mailto"] = build_reply_mailto(
            context.reply_to_address, SUBJECT, context.airport_name, questionnaire
        )
    html = render_email(
        template or _TEMPLATES[variant],
        {
            **context.model_dump(),
            "subject": SUBJECT,
            "sections": questionnaire.SECTIONS,
            "banking_note": questionnaire.BANKING_NOTE,
            **extra,
        },
        template_dirs=[TEMPLATE_DIR],
    )
    return SUBJECT, html
