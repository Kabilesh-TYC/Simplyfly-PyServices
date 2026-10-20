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
TemplateKind = Literal["link", "form", "reply", "forward", "zoho"]  # B67: "forward" for forward emails; B74: "zoho"
VARIANTS: tuple[Variant, ...] = ("link", "form", "reply")

SUBJECT = "Partnering in India’s Aviation Boom: Showcasing Your Airport on the Simplyfly Global Portal"

_TEMPLATES: dict[TemplateKind, str] = {
    "link": "email/onboarding_link_2.html.j2",  # B73: the newest versions (services.emails.TEMPLATES)
    "form": "email/onboarding_form.html.j2",
    "reply": "email/onboarding_reply_3.html.j2",  # B73 (version 2: B66)
    "forward": "email/onboarding_forward_2.html.j2",  # B73 (version 1: B67)
    "zoho": "email/onboarding_zoho.html.j2",  # B74: buttons open the Zoho Forms questionnaire
}

# Longer mailto: links can be truncated (e.g. by Outlook on Windows) or rejected by some clients.
MAILTO_MAX_CHARS = 2000
ATTACHMENTS_LINE = "Attachments (e.g. slot application format): please attach to this email."

# B66: the "Forward to a Colleague" draft goes to the reply address with this suffix on its tag.
FORWARD_SUFFIX = "-fwd"
FORWARD_SUBJECT_PREFIX = "Please forward: "
FORWARD_DRAFT = (
    "Please send this request to:\r\n"
    "\r\n"
    "\r\n"
    "\r\n"
    "Type the email address of each person who should answer, one per line, then send this email. "
    "We will email each of them this request."
)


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


def forward_address(reply_address: str) -> str:
    """``desk+onb-<token>@example.com`` → ``desk+onb-<token>-fwd@example.com`` (B66)."""
    local, domain = reply_address.rsplit("@", 1)
    return f"{local}{FORWARD_SUFFIX}@{domain}"


def build_forward_mailto(reply_address: str, subject: str) -> str:
    """``mailto:`` link of the "Forward to a Colleague" button: a draft to ``forward_address(reply_address)``
    asking for the colleagues' addresses (B66)."""
    address = quote(forward_address(reply_address), safe="@+")
    subject_part = quote(FORWARD_SUBJECT_PREFIX + subject, safe="")
    return f"mailto:{address}?subject={subject_part}&body={quote(FORWARD_DRAFT, safe='')}"


def render_onboarding_email(
    variant: TemplateKind,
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
    if variant in ("reply", "forward") and context.reply_to_address is None:
        raise ValueError(f"the {variant!r} variant requires reply_to_address")
    if variant == "zoho" and context.zoho_form_url is None:
        raise ValueError("the 'zoho' variant requires zoho_form_url")

    extra = {}
    if variant in ("reply", "forward"):
        extra["reply_mailto"] = build_reply_mailto(
            context.reply_to_address, SUBJECT, context.airport_name, questionnaire
        )
        extra["forward_mailto"] = build_forward_mailto(context.reply_to_address, SUBJECT)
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
