"""Email composition (PRD API §24) and the emails group (§10).

- ``queue_email`` (§24.1, §24.2): inserts a ``queued`` request / reminder, or (MS7, B40) a bank notice or (B75) an
  answers follow-up in ``awaiting_approval``, with its ``render_context``, settings snapshot, token hashes (derived
  from the email id, DB F3, B9) and its one ``message_id``.
- ``render_stored`` (§24.3): the one render function of the sender and the preview. A stored email is rendered from
  ``TEMPLATES[template_key][template_version]``, its ``render_context`` and the questionnaire it recorded
  (``questions.get``, never ``CURRENT``); the text part is the ``.txt.j2`` beside the template where it exists
  (``bank_notice``, ``answers_followup``), the HTML laid out for reading for the templates in
  ``TEXT_LAYOUT_TEMPLATES`` (B103), else ``html_to_text`` of the HTML (B30).
- §10.1-§10.5: list, detail, preview, mark-sent, requeue.

``template_key`` / ``template_version`` are recorded only (E3): nothing here branches on them except the choice of the
file to render.
"""

import logging
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from sqlalchemy import case, exists, func, select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto, masking
from pyservices.core.addressing import plus_address
from pyservices.core.config import Settings
from pyservices.core.crypto import Hmac, token_hash
from pyservices.core.exceptions import NotFound, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError, Page
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.core.mailer import FILE_BACKEND_FROM, MailerNotConfiguredError
from pyservices.core.module import API_PREFIX
from pyservices.core.templates import html_to_text, render_email
from pyservices.modules.onboarding import emails as onboarding_emails
from pyservices.modules.onboarding import options, questions, samples
from pyservices.modules.onboarding.context import OnboardingEmailContext, missing_company_details
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingEmailRecipient,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.common import EmailListItem, UserRef
from pyservices.modules.onboarding.schemas.emails import EmailAddress, EmailDetail, EmailForward
from pyservices.modules.onboarding.services import mailing as mailing_service
from pyservices.modules.onboarding.services import status
from pyservices.modules.onboarding.settings import OnboardingSettings

logger = logging.getLogger(__name__)

EMAILS = "onboarding_emails"

# §24.1: template key -> version -> file. A released version's file is never edited (copy to a new file and add a
# version).
TEMPLATES: dict[str, dict[str, str]] = {
    "reply": {  # 2: B66; 3: B73 (the Zoho Forms link); 4: B96 (no question list)
        "1": "email/onboarding_reply.html.j2",
        "2": "email/onboarding_reply_2.html.j2",
        "3": "email/onboarding_reply_3.html.j2",
        "4": "email/onboarding_reply_4.html.j2",
    },
    "forward": {  # B67; 2: B73; 3: B96 (no question list)
        "1": "email/onboarding_forward.html.j2",
        "2": "email/onboarding_forward_2.html.j2",
        "3": "email/onboarding_forward_3.html.j2",
    },
    "link": {  # 2: B73; 3: B93 (no question list)
        "1": "email/onboarding_link.html.j2",
        "2": "email/onboarding_link_2.html.j2",
        "3": "email/onboarding_link_3.html.j2",
    },
    "zoho": {"1": "email/onboarding_zoho.html.j2", "2": "email/onboarding_zoho_2.html.j2"},  # B74; 2: B93
    "forward_link": {"1": "email/onboarding_forward_link.html.j2"},  # B101
    "forward_zoho": {"1": "email/onboarding_forward_zoho.html.j2"},  # B101
    "bank_notice": {"1": "email/bank_notice.html.j2", "2": "email/bank_notice_2.html.j2"},  # 2: B98 (centred)
    "answers_followup": {  # B75; 2: B98 (centred)
        "1": "email/answers_followup.html.j2",
        "2": "email/answers_followup_2.html.j2",
    },
}

# B103: the template files whose text part is laid out for reading (``onboarding_emails.render_onboarding_text``)
# and whose HTML is tidied; the older versions keep ``html_to_text`` of their HTML (B30), as sent.
TEXT_LAYOUT_TEMPLATES = onboarding_emails.LAYOUT_TEMPLATES

EMAIL_KINDS = ("request", "reminder", "bank_validation_notice", "forward", "answers_followup")
EMAIL_STATUSES = ("awaiting_approval", "queued", "sending", "sent", "failed", "unknown", "discarded")
TRIGGERS = ("system", "admin")
CYCLE_EMAIL_KINDS = ("request", "reminder")
FORWARD_KIND = "forward"  # B66: the request sent to a colleague named in a forward request
CYCLE_BOUND_KINDS = (*CYCLE_EMAIL_KINDS, FORWARD_KIND)  # withdrawn when their cycle closes
FORWARD_TEMPLATE = "forward"  # B67: the forward email of the reply email (B101: and of anything else)
FORWARD_LINK_TEMPLATE = "forward_link"  # B101: the forward email of the web form email
FORWARD_ZOHO_TEMPLATE = "forward_zoho"  # B101: the forward email of the Zoho Forms email
FORWARD_TEMPLATES = (FORWARD_TEMPLATE, FORWARD_LINK_TEMPLATE, FORWARD_ZOHO_TEMPLATE)
FORWARD_RECIPIENT_NAME = "Sir/Madam"  # B66: the greeting of a forward email whose recipient has no name
NOTICE_KIND = "bank_validation_notice"
NOTICE_TEMPLATE = "bank_notice"
NOTICE_SUBJECT = "Please check your bank account details – {airportName}"  # §24.3
# §24.4 problemText.
NOTICE_PROBLEM_TEXT = {
    "invalid": "the account could not be verified with the bank",
    "name_mismatch": "the account holder name registered with the bank does not match the name you provided",
    "error": "the check could not be completed",
}
FOLLOWUP_KIND = "answers_followup"  # B75: a reviewer's follow-up on an airport's current confirmed answers
FOLLOWUP_TEMPLATE = "answers_followup"
FOLLOWUP_SUBJECT = "Some of your answers need attention – {airportName}"  # §24.3
# §24.5 problemText.
FOLLOWUP_PROBLEM_TEXT = {
    "not_answered": "we did not receive an answer",
    "invalid_format": "the answer is not in the expected format",
    "unclear": "the answer was unclear, please confirm it",
    "file_missing": "the file was missing or not in an accepted format (PDF, PNG or JPEG)",
}
APPROVAL_KINDS = (NOTICE_KIND, FOLLOWUP_KIND)  # drafted in awaiting_approval, no cycle, an answer set (ck_oe_*)
OPEN_CYCLE_STATUSES = status.OPEN_CYCLE_STATUSES
REMINDER_PREFIX = "Reminder: "
DEFAULT_RECIPIENT_NAME = "Airport Director"
MESSAGE_ID_DOMAIN = "pyservices.simplyfly"
PUBLIC_FORM_PATH = f"{API_PREFIX}/onboarding/public/forms/"
REPLY_TAG_PREFIX = "onb-"

# §10.3 / B30: placeholders, and the valid stand-ins the context is validated with before they are put in.
PREVIEW_FORM_URL = "https://••••"
PREVIEW_REPLY_TO = "••••@••••"
STAND_IN_FORM_URL = "https://example.invalid/f"
STAND_IN_REPLY_TO = "r@example.invalid"
STAND_IN_ZOHO_URL = "https://example.invalid/z"

ZOHO_FORM_URL_SETTING = "zoho_forms.form_url"  # B73
ZOHO_TEMPLATE = "zoho"  # B74
ZOHO_REF_PARAM = "ref"  # the Zoho field alias of the hidden "Reference" field
_ZOHO_URL_RE = re.compile(r"^https://\S+$")

SORT_COLUMNS = {"createdAt": OnboardingEmail.created_at, "sentAt": OnboardingEmail.sent_at}
SORTS = ("-createdAt", "createdAt", "sentAt", "-sentAt")

UserRefs = Callable[[str | None], UserRef | None]


# --- Queueing (§24.1, §24.2) ---------------------------------------------------------------------------------------


def newest_version(template_key: str) -> str:
    """The newest version in ``TEMPLATES[template_key]`` (versions are numbers as text)."""
    return max(TEMPLATES[template_key], key=int)


LATEST_VERSION = "latest"


def chosen_version(template_key: str, settings: Mapping[str, Any]) -> str:
    """B94: the version new emails of ``template_key`` use: the setting ``template.version.<key>`` (a released
    version, to roll back) or the newest for ``latest`` and for the templates without such a setting."""
    chosen = settings.get(f"template.version.{template_key}", LATEST_VERSION)
    return newest_version(template_key) if chosen == LATEST_VERSION else chosen


def forward_template_for(original_key: str | None, settings: Mapping[str, Any]) -> str:
    """B101: the template of a forward email, the same kind as the email whose "Forward to a Colleague" button was
    used: a web form email (or its forward) → ``forward_link``; a Zoho Forms email (or its forward) →
    ``forward_zoho`` while ``zoho_forms.form_url`` is usable, else ``forward``; anything else (the reply email, its
    forward, an unknown email) → ``forward``."""
    if original_key in ("link", FORWARD_LINK_TEMPLATE):
        return FORWARD_LINK_TEMPLATE
    if original_key in (ZOHO_TEMPLATE, FORWARD_ZOHO_TEMPLATE) and zoho_form_base(settings) is not None:
        return FORWARD_ZOHO_TEMPLATE
    return FORWARD_TEMPLATE


def new_message_id() -> str:
    """``<{uuid4 hex}@pyservices.simplyfly>`` — generated once per email and never changed (B9)."""
    return f"<{uuid.uuid4().hex}@{MESSAGE_ID_DOMAIN}>"


def settings_snapshot(settings: Mapping[str, Any], ignore_window: bool) -> dict[str, Any]:
    """All ``mailing.*``, ``reminders.*`` and ``template.active`` values + ``ignoreWindow`` (DB F4)."""
    values = {
        key: value
        for key, value in settings.items()
        if key.startswith(("mailing.", "reminders.", "template."))  # B94: template.active and template.version.*
    }
    return {**values, "ignoreWindow": ignore_window}


def usable_recipients(session: Session, airport_id: str, role: str) -> list[OnboardingRecipient]:
    """The airport's usable recipients (DB §8.4) of ``mail_role = role``, oldest first."""
    return list(
        session.scalars(
            select(OnboardingRecipient)
            .where(OnboardingRecipient.airport_id == airport_id, status.usable(), OnboardingRecipient.mail_role == role)
            .order_by(OnboardingRecipient.created_at, OnboardingRecipient.id)
        )
    )


def require_company_details(company: OnboardingSettings) -> None:
    """O19: a request or reminder is refused before anything is created when a company detail its email needs is
    missing (else the cycle starts and the sender fails the email with ``render_failed``) → 409
    ``company_details_missing``, naming the settings (never their values)."""
    missing = missing_company_details(company)
    if missing:
        raise HttpError(
            409,
            "company_details_missing",
            f"Emails cannot be sent until the server's company details are set: {', '.join(missing)}.",
        )


def require_template_ready(settings: Mapping[str, Any]) -> None:
    """B74: with ``template.active = zoho`` a request or reminder is refused before anything is created while
    ``zoho_forms.form_url`` is not a usable ``https://`` link → 409 ``zoho_form_url_missing`` (no value shown)."""
    if settings.get("template.active") == ZOHO_TEMPLATE and zoho_form_base(settings) is None:
        raise HttpError(
            409,
            "zoho_form_url_missing",
            "Emails cannot be sent with the Zoho Forms template until zoho_forms.form_url is set to an https:// link.",
        )


def build_render_context(session: Session, airport: OnboardingAirport, company: OnboardingSettings) -> dict[str, Any]:
    """§24.2 for a request / reminder: never tokens, URLs with tokens or the ``+onb-`` address."""
    to = usable_recipients(session, airport.id, "to")
    name = to[0].name if to and to[0].name else DEFAULT_RECIPIENT_NAME
    return {
        "questionnaireVersion": questions.CURRENT.QUESTIONNAIRE_VERSION,
        "airportName": airport.name,
        "icaoCode": airport.icao_code,
        "recipientName": name,
        "cin": company.cin,
        "gstin": company.gstin,
        "senderName": company.sender_name,
        "contactEmail": company.contact_email,
        "contactPhone": company.contact_phone,
        "websiteUrl": company.website_url,
    }


def zoho_form_base(settings: Mapping[str, Any]) -> str | None:
    """B73: ``zoho_forms.form_url`` when it is an ``https://`` URL without spaces, else None (a malformed value is
    logged by key only, never its value)."""
    value = settings.get(ZOHO_FORM_URL_SETTING)
    if value is None:
        return None
    if not isinstance(value, str) or not _ZOHO_URL_RE.fullmatch(value):
        logger.warning("zoho_form_url_invalid", extra={"setting": ZOHO_FORM_URL_SETTING})
        return None
    return value


def zoho_form_link(base: str, ref: str) -> str:
    """``base`` with ``ref=<the email's reply token>`` added to its query (B73); an existing ``ref`` is replaced."""
    parts = urlsplit(base)
    query = [(key, value) for key, value in parse_qsl(parts.query, keep_blank_values=True) if key != ZOHO_REF_PARAM]
    query.append((ZOHO_REF_PARAM, ref))
    return urlunsplit(parts._replace(query=urlencode(query)))


def subject_for(kind: str) -> str:
    """§24.3: request = ``emails.SUBJECT``; reminder = ``"Reminder: " + emails.SUBJECT``."""
    return REMINDER_PREFIX + onboarding_emails.SUBJECT if kind == "reminder" else onboarding_emails.SUBJECT


def notice_account(
    account_id: str, purpose: str, position: int, problem: str, account_number: str, ifsc: str
) -> dict[str, Any]:
    """One entry of a notice's ``render_context.accounts`` (§24.2), masked values only: the account number's last four
    characters as ``mask_account_number`` shows them (``••••`` when it shows none) and ``mask_ifsc``."""
    return {
        "bankAccountId": account_id,
        "purpose": purpose,
        "purposeLabel": options.label("bankPurposes", purpose),
        "position": position,
        "problem": problem,
        "accountEnding": masking.mask_account_number(account_number).removeprefix("••••") or "••••",
        "ifscMasked": masking.mask_ifsc(ifsc),
    }


def build_notice_context(
    session: Session, airport: OnboardingAirport, company: OnboardingSettings, accounts: list[dict[str, Any]]
) -> dict[str, Any]:
    """§24.2 for a bank notice: never tokens, URLs with tokens, the ``+onb-`` address or a full bank value."""
    context = build_render_context(session, airport, company)
    keys = ("questionnaireVersion", "airportName", "icaoCode", "recipientName", "senderName", "contactEmail")
    return {key: context[key] for key in keys} | {"contactPhone": context["contactPhone"], "accounts": accounts}


def cycle_email_count(session: Session, cycle_id: str) -> int:
    """The cycle's request / reminder emails."""
    return session.scalar(
        select(func.count()).where(OnboardingEmail.cycle_id == cycle_id, OnboardingEmail.kind.in_(CYCLE_EMAIL_KINDS))
    )


def queue_email(
    session: Session,
    *,
    kind: Literal["request", "reminder", "bank_validation_notice", "forward", "answers_followup"],
    airport: OnboardingAirport,
    cycle: OnboardingCycle | None = None,
    answer_set: OnboardingAnswerSet | None = None,
    accounts: list[dict[str, Any]] | None = None,
    followup: Mapping[str, Any] | None = None,
    forward_recipient: OnboardingRecipient | None = None,
    forward_inbound_email_id: str | None = None,
    forwarded_by: str | None = None,
    forward_template: str = FORWARD_TEMPLATE,
    triggered_by: Literal["system", "admin"],
    user_id: str | None,
    ignore_window: bool,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
    now: datetime,
) -> OnboardingEmail:
    """§24.1: a ``queued`` request or reminder of ``cycle`` (``sequence_in_cycle`` = the cycle's request / reminder
    emails + 1); or (B40) a bank notice of ``answer_set`` in ``awaiting_approval`` (no cycle, template ``bank_notice``,
    ``render_context.accounts`` = ``accounts``); or (B66) a ``queued`` forward of ``cycle`` to ``forward_recipient``
    only (the request's template and subject, no ``sequence_in_cycle``); or (B75) an answers follow-up of
    ``answer_set`` in ``awaiting_approval`` (no cycle, template ``answers_followup``, ``render_context`` = ``followup``
    built by ``services.followups``). The caller holds the locks and records the change set."""
    notice = kind in APPROVAL_KINDS
    if kind == FOLLOWUP_KIND:
        if answer_set is None or not followup:
            raise ValueError("an answers follow-up belongs to an answer set and has its render context")
        template_key = FOLLOWUP_TEMPLATE
        render_context = dict(followup)
        subject = FOLLOWUP_SUBJECT.format(airportName=airport.name)
    elif notice:
        if answer_set is None or not accounts:
            raise ValueError("a bank notice belongs to an answer set and names its accounts")
        template_key = NOTICE_TEMPLATE
        render_context = build_notice_context(session, airport, company, accounts)
        subject = NOTICE_SUBJECT.format(airportName=airport.name)
    elif kind in CYCLE_EMAIL_KINDS and cycle is not None:
        template_key = settings["template.active"]
        render_context = build_render_context(session, airport, company)
        subject = subject_for(kind)
    elif kind == FORWARD_KIND and cycle is not None and forward_recipient is not None and forward_inbound_email_id:
        if forward_template not in FORWARD_TEMPLATES:
            raise ValueError("a forward uses one of the forward templates (forward_template_for)")
        template_key = forward_template  # B101
        name = forward_recipient.name or FORWARD_RECIPIENT_NAME
        render_context = {
            **build_render_context(session, airport, company),
            "recipientName": name,
            "forwardedBy": forwarded_by,
        }
        subject = subject_for("request")
    else:
        raise ValueError("a request, reminder or forward belongs to a cycle (a forward also to a recipient)")
    if template_key in (ZOHO_TEMPLATE, FORWARD_ZOHO_TEMPLATE):  # B74: only the Zoho Forms emails link to Zoho
        zoho = zoho_form_base(settings)
        if zoho is None:
            raise ValueError("the zoho template needs zoho_forms.form_url (checked by require_template_ready)")
        render_context["zohoFormUrl"] = zoho  # the link without the reference (no token in render_context)
    hmac = crypto.get_hmac()
    email_id = new_id()  # first: the tokens are derived from it (DB F3)
    email = OnboardingEmail(
        id=email_id,
        airport_id=airport.id,
        cycle_id=None if notice else cycle.id,
        answer_set_id=answer_set.id if notice else None,
        kind=kind,
        sequence_in_cycle=cycle_email_count(session, cycle.id) + 1 if kind in CYCLE_EMAIL_KINDS else None,
        triggered_by=triggered_by,
        triggered_by_user_id=user_id,
        template_key=template_key,
        template_version=chosen_version(template_key, settings),  # B94
        render_context=render_context,
        subject=subject,
        form_token_hash=token_hash(hmac.email_token(email_id, "form")),
        reply_token_hash=token_hash(hmac.email_token(email_id, "reply")),
        link_expires_at=now + timedelta(days=settings["mailing.link_validity_days"]),  # provisional
        message_id=new_message_id(),
        status="awaiting_approval" if notice else "queued",
        queued_at=None if notice else now,
        settings_snapshot=settings_snapshot(settings, ignore_window),
        forward_recipient_id=forward_recipient.id if forward_recipient is not None else None,
        forward_inbound_email_id=forward_inbound_email_id,
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(email)
    session.flush()
    return email


# --- Tokens (DB F3, B9) --------------------------------------------------------------------------------------------


def _token_for(hmac: Hmac, email_id: str, purpose: Literal["form", "reply"], stored: bytes) -> str | None:
    """The token of the configured key that reproduces ``stored``, else None."""
    for key_id in hmac.key_ids:
        token = hmac.email_token(email_id, purpose, key_id)
        if token_hash(token) == stored:
            return token
    return None


def email_tokens(email: OnboardingEmail, hmac: Hmac) -> tuple[str, str]:
    """``(form_token, reply_token)`` re-derived from the email id: each configured key is tried until ``token_hash``
    equals the stored hash (a key rotation keeps the links); when no key matches, a new token of the current key is
    derived and its hash stored."""
    form = _token_for(hmac, email.id, "form", email.form_token_hash)
    if form is None:
        form = hmac.email_token(email.id, "form")
        email.form_token_hash = token_hash(form)
    reply = _token_for(hmac, email.id, "reply", email.reply_token_hash)
    if reply is None:
        reply = hmac.email_token(email.id, "reply")
        email.reply_token_hash = token_hash(reply)
    return form, reply


def form_url(settings: Settings, form_token: str) -> str:
    """``{PUBLIC_BASE_URL}/api/v1/onboarding/public/forms/{form_token}`` (§24.3)."""
    return f"{settings.public_base_url.rstrip('/')}{PUBLIC_FORM_PATH}{form_token}"


def reply_address(settings: Settings, reply_token: str) -> str:
    """``plus_address(MAIL_FROM_ADDRESS or SMTP_USERNAME, "onb-<token>")`` (§24.3); the file mailer's sender stands in
    when neither is set and mail is written to files."""
    base = settings.sender_address or (FILE_BACKEND_FROM if settings.mail_backend == "file" else None)
    if base is None:
        raise MailerNotConfiguredError("the reply address needs MAIL_FROM_ADDRESS or SMTP_USERNAME")
    return plus_address(base, REPLY_TAG_PREFIX + reply_token)


# --- Rendering (§24.3) ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RenderedEmail:
    subject: str
    html: str
    text: str


def _context(
    render_context: Mapping[str, Any], url: str, reply_to: str, zoho_url: str | None = None
) -> OnboardingEmailContext:
    """A missing key is a missing value (O19): the model's validation error names it, never a KeyError."""
    return OnboardingEmailContext(
        zoho_form_url=zoho_url,
        recipient_name=render_context.get("recipientName"),
        airport_name=render_context.get("airportName"),
        icao_code=render_context.get("icaoCode"),
        form_url=url,
        reply_to_address=reply_to,
        forwarded_by=render_context.get("forwardedBy"),
        cin=render_context.get("cin"),
        gstin=render_context.get("gstin"),
        sender_name=render_context.get("senderName"),
        contact_email=render_context.get("contactEmail"),
        contact_phone=render_context.get("contactPhone"),
        website_url=render_context.get("websiteUrl"),
    )


@lru_cache
def _text_environment() -> Environment:
    """The ``.txt.j2`` parts: as the HTML templates (``StrictUndefined``) but without HTML escaping."""
    return Environment(
        loader=FileSystemLoader(onboarding_emails.TEMPLATE_DIR),
        autoescape=False,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )


def _render_notice(email: OnboardingEmail, template: str) -> RenderedEmail:
    """A bank notice (§24.3, §24.4): ``bank_notice.html.j2`` and its ``.txt.j2`` with the stored ``render_context``
    (masked values only) and ``BANKING_NOTE`` of the recorded questionnaire. Nothing is decrypted."""
    context = email.render_context
    questionnaire = questions.get(context["questionnaireVersion"])
    values = {
        "subject": email.subject,
        "recipient_name": context["recipientName"],
        "airport_name": context["airportName"],
        "icao_code": context["icaoCode"],
        "sender_name": context["senderName"],
        "contact_email": context["contactEmail"],
        "contact_phone": context["contactPhone"],
        "accounts": [
            {
                "purpose_label": account["purposeLabel"],
                "account_ending": account["accountEnding"],
                "ifsc_masked": account["ifscMasked"],
                "problem_text": NOTICE_PROBLEM_TEXT[account["problem"]],
            }
            for account in context["accounts"]
        ],
        "banking_note": questionnaire.BANKING_NOTE,
    }
    html = render_email(template, values, template_dirs=[onboarding_emails.TEMPLATE_DIR])
    text = _text_environment().get_template(template.removesuffix(".html.j2") + ".txt.j2").render(**values)
    return RenderedEmail(subject=email.subject, html=html, text=text)


def _render_followup(
    email: OnboardingEmail, template: str, form_url: str | None, zoho_ref: str | None, preview: bool
) -> RenderedEmail:
    """An answers follow-up (B75, §24.5): ``answers_followup.html.j2`` and its ``.txt.j2`` with the stored
    ``render_context`` (question labels and problems, never a value). ``answerBy`` picks the button: ``link`` →
    ``form_url``, ``zoho`` → the Zoho link with ``?ref=`` + ``zoho_ref``, ``reply`` → none; ``https://••••`` in a
    preview."""
    context = email.render_context
    answer_by = context["answerBy"]
    action_url = None
    if answer_by in ("link", ZOHO_TEMPLATE):
        if preview:
            action_url = PREVIEW_FORM_URL
        elif answer_by == "link":
            if form_url is None:
                raise ValueError("a follow-up answered by the form needs its form link")
            action_url = form_url
        else:
            if zoho_ref is None:
                raise ValueError("an email with a Zoho Forms link needs its reference")
            action_url = zoho_form_link(context["zohoFormUrl"], zoho_ref)
    values = {
        "subject": email.subject,
        "recipient_name": context["recipientName"],
        "airport_name": context["airportName"],
        "icao_code": context["icaoCode"],
        "sender_name": context["senderName"],
        "contact_email": context["contactEmail"],
        "contact_phone": context["contactPhone"],
        "answer_by": answer_by,
        "action_url": action_url,
        "note": context.get("note"),
        "items": [
            {
                "label": item["label"],
                "position": item.get("position"),
                "problem_text": FOLLOWUP_PROBLEM_TEXT[item["problem"]],
            }
            for item in context["items"]
        ],
    }
    html = render_email(template, values, template_dirs=[onboarding_emails.TEMPLATE_DIR])
    text = _text_environment().get_template(template.removesuffix(".html.j2") + ".txt.j2").render(**values)
    return RenderedEmail(subject=email.subject, html=html, text=text)


def render_stored(
    email: OnboardingEmail,
    *,
    form_url: str | None = None,
    reply_to: str | None = None,
    zoho_ref: str | None = None,
    preview: bool = False,
) -> RenderedEmail:
    """Renders a stored email: ``TEMPLATES[template_key][template_version]`` with ``render_context`` and
    ``questions.get(render_context.questionnaireVersion)``. Request / reminder / forward: the text part is the HTML
    laid out for reading for the templates in ``TEXT_LAYOUT_TEMPLATES`` (B103), else the converted HTML (B30). Bank
    notice: its ``.txt.j2``; it has no form link or reply address in its text and its ``render_context`` holds masked
    values only, so the preview renders it the same way.

    ``preview=True`` (§10.3, B30): the context is validated with valid stand-ins, then the placeholders
    ``https://••••`` / ``••••@••••`` are put in with ``model_copy`` — no real token or address is computed.

    B73: an email whose ``render_context`` has ``zohoFormUrl`` gets ``zoho_form_url`` = that link with ``?ref=`` +
    ``zoho_ref`` (the reply token; the sender passes it), ``https://••••`` in a preview."""
    template = TEMPLATES[email.template_key][email.template_version]
    if email.kind == NOTICE_KIND:
        return _render_notice(email, template)
    if email.kind == FOLLOWUP_KIND:
        return _render_followup(email, template, form_url, zoho_ref, preview)
    questionnaire = questions.get(email.render_context["questionnaireVersion"])
    zoho_base = email.render_context.get("zohoFormUrl")
    if preview:
        update = {"form_url": PREVIEW_FORM_URL, "reply_to_address": PREVIEW_REPLY_TO}
        if zoho_base:
            update["zoho_form_url"] = PREVIEW_FORM_URL
        stand_in_zoho = STAND_IN_ZOHO_URL if zoho_base else None
        context = _context(email.render_context, STAND_IN_FORM_URL, STAND_IN_REPLY_TO, stand_in_zoho).model_copy(
            update=update
        )
    else:
        if zoho_base and zoho_ref is None:
            raise ValueError("an email with a Zoho Forms link needs its reference")
        zoho_url = zoho_form_link(zoho_base, zoho_ref) if zoho_base else None
        context = _context(email.render_context, form_url, reply_to, zoho_url)
    _, html = onboarding_emails.render_onboarding_email(email.template_key, context, questionnaire, template=template)
    if template in TEXT_LAYOUT_TEMPLATES:
        text = onboarding_emails.render_onboarding_text(email.template_key, html, context.airport_name, questionnaire)
    else:
        text = html_to_text(html)
    return RenderedEmail(subject=email.subject, html=html, text=text)


# --- B95: a template version previewed with sample values ----------------------------------------------------------

VERSIONED_TEMPLATES = ("reply", "link", "zoho", "forward")  # the templates with a ``template.version.*`` setting
SAMPLE_AIRPORT_NAME = "Sample Airport"
SAMPLE_ICAO_CODE = "XXXX"


def preview_template(template_key: str, version: str, company: OnboardingSettings) -> RenderedEmail:
    """B95: ``TEMPLATES[template_key][version]`` (``latest`` = the newest) rendered as a §10.3 preview for a sample
    airport, with the company details (samples for those not set) and the current questionnaire. Nothing is stored;
    an unknown template or version → ``NotFound``."""
    if template_key not in VERSIONED_TEMPLATES:
        raise NotFound("template not found")
    resolved = newest_version(template_key) if version == LATEST_VERSION else version
    if resolved not in TEMPLATES[template_key]:
        raise NotFound("template version not found")
    details = {key: value or samples.SAMPLE[key] for key, value in company.model_dump().items()}
    render_context: dict[str, Any] = {
        "questionnaireVersion": questions.CURRENT.QUESTIONNAIRE_VERSION,
        "airportName": SAMPLE_AIRPORT_NAME,
        "icaoCode": SAMPLE_ICAO_CODE,
        "recipientName": DEFAULT_RECIPIENT_NAME,
        "cin": details["cin"],
        "gstin": details["gstin"],
        "senderName": details["sender_name"],
        "contactEmail": details["contact_email"],
        "contactPhone": details["contact_phone"],
        "websiteUrl": details["website_url"],
    }
    if template_key == FORWARD_TEMPLATE:
        render_context |= {"recipientName": FORWARD_RECIPIENT_NAME, "forwardedBy": DEFAULT_RECIPIENT_NAME}
    if template_key == ZOHO_TEMPLATE:
        render_context["zohoFormUrl"] = STAND_IN_ZOHO_URL  # replaced by the placeholder
    email = OnboardingEmail(
        kind=FORWARD_KIND if template_key == FORWARD_TEMPLATE else "request",
        template_key=template_key,
        template_version=resolved,
        render_context=render_context,
        subject=subject_for("request"),
    )
    return render_stored(email, preview=True)


# --- §10.1 list, §10.2 detail ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class EmailFilters:
    airport_id: str | None = None
    cycle_id: str | None = None
    kind: tuple[str, ...] | None = None
    status: tuple[str, ...] | None = None
    triggered_by: tuple[str, ...] | None = None
    has_bounces: bool | None = None
    sent_from: date | None = None
    sent_to: date | None = None


def _bounced() -> Any:
    return exists().where(
        OnboardingEmailRecipient.email_id == OnboardingEmail.id, OnboardingEmailRecipient.bounced_at.is_not(None)
    )


def list_emails(
    session: Session,
    filters: EmailFilters,
    sort: str,
    page: int,
    limit: int,
    *,
    can_see_deleted: bool,
    timezone: str,
    users: UserRefs,
) -> Page[EmailListItem]:
    """§10.1: emails of deleted airports only for users with ``records.delete``; tie-breaker ``id`` ascending."""
    conditions: list[Any] = []
    if not can_see_deleted:
        conditions.append(OnboardingAirport.deleted_at.is_(None))
    if filters.airport_id is not None:
        conditions.append(OnboardingEmail.airport_id == filters.airport_id)
    if filters.cycle_id is not None:
        conditions.append(OnboardingEmail.cycle_id == filters.cycle_id)
    if filters.kind:
        conditions.append(OnboardingEmail.kind.in_(filters.kind))
    if filters.status:
        conditions.append(OnboardingEmail.status.in_(filters.status))
    if filters.triggered_by:
        conditions.append(OnboardingEmail.triggered_by.in_(filters.triggered_by))
    if filters.has_bounces is not None:
        conditions.append(_bounced() if filters.has_bounces else ~_bounced())
    if filters.sent_from is not None:
        conditions.append(OnboardingEmail.sent_at >= clock.day_bounds_utc(filters.sent_from, timezone)[0])
    if filters.sent_to is not None:
        conditions.append(OnboardingEmail.sent_at < clock.day_bounds_utc(filters.sent_to, timezone)[1])

    def joined(query: Any) -> Any:
        return query.join(OnboardingAirport, OnboardingAirport.id == OnboardingEmail.airport_id).where(*conditions)

    total = session.scalar(joined(select(func.count()).select_from(OnboardingEmail)))
    column = SORT_COLUMNS[sort.lstrip("-")]
    order = column.desc() if sort.startswith("-") else column.asc()
    emails = list(
        session.scalars(
            joined(select(OnboardingEmail)).order_by(order, OnboardingEmail.id).offset((page - 1) * limit).limit(limit)
        )
    )
    items = mailing_service.email_list_items(session, emails, users)
    return Page[EmailListItem].of(items, total=total, page=page, limit=limit)


def visible_email(session: Session, email_id: str, *, can_see_deleted: bool) -> OnboardingEmail:
    """Reads: 404 for an unknown email, and for one of a deleted airport unless the user has ``records.delete``."""
    email = session.get(OnboardingEmail, email_id)
    if email is None:
        raise NotFound("email not found")
    airport = session.get(OnboardingAirport, email.airport_id)
    if airport.deleted_at is not None and not can_see_deleted:
        raise NotFound("email not found")
    return email


def email_detail(session: Session, email: OnboardingEmail, users: UserRefs) -> EmailDetail:
    """§4.4 ``EmailDetail``: addresses To first, then CC, each in the order written."""
    session.flush()
    [item] = mailing_service.email_list_items(session, [email], users)
    rows = session.scalars(
        select(OnboardingEmailRecipient)
        .where(OnboardingEmailRecipient.email_id == email.id)
        .order_by(
            case({"to": 0, "cc": 1}, value=OnboardingEmailRecipient.role),
            OnboardingEmailRecipient.created_at,
            OnboardingEmailRecipient.id,
        )
    ).all()
    return EmailDetail(
        **item.model_dump(),
        addresses=[
            EmailAddress(
                id=row.id,
                role=row.role,
                email_address=row.email_address,
                recipient_id=row.recipient_id,
                bounced_at=row.bounced_at,
                bounce_reason=row.bounce_reason,
            )
            for row in rows
        ],
        approved_by=users(email.approved_by_user_id),
        approved_at=email.approved_at,
        discarded_by=users(email.discarded_by_user_id),
        discarded_at=email.discarded_at,
        discard_reason=email.discard_reason,
        message_id=email.message_id,
        link_expires_at=email.link_expires_at,
        sending_started_at=email.sending_started_at,
        last_error=email.last_error,
        html_size_bytes=email.html_size_bytes,
        settings_snapshot=email.settings_snapshot,
        forward=(
            EmailForward(recipient_id=email.forward_recipient_id, inbound_email_id=email.forward_inbound_email_id)
            if email.forward_recipient_id is not None and email.forward_inbound_email_id is not None
            else None
        ),
        lock_version=email.lock_version,
    )


# --- §10.4 mark-sent, §10.5 requeue ----------------------------------------------------------------------------------


def _email_label(airport: OnboardingAirport, email: OnboardingEmail) -> str:
    return f"{airport.icao_code}: {email.kind} email"


def _lock_email(session: Session, email_id: str, *, deleted_ok: bool) -> tuple[OnboardingAirport, OnboardingEmail]:
    """Lock order (§3.6): the airport, the email's cycle, then the email ``FOR UPDATE``."""
    from pyservices.modules.onboarding.services.airports import lock_airport

    row = session.execute(
        select(OnboardingEmail.airport_id, OnboardingEmail.cycle_id).where(OnboardingEmail.id == email_id)
    ).first()
    if row is None:
        raise NotFound("email not found")
    airport = lock_airport(session, row.airport_id, deleted_ok=deleted_ok)
    if row.cycle_id is not None:
        session.get(OnboardingCycle, row.cycle_id, with_for_update=True, populate_existing=True)
    email = session.get(OnboardingEmail, email_id, with_for_update=True, populate_existing=True)
    return airport, email


def _record(
    recorder: ChangeRecorder, airport: OnboardingAirport, email: OnboardingEmail, field: str, value: Any
) -> None:
    recorder.changed(EMAILS, email.id, _email_label(airport, email), field, getattr(email, field), value)
    setattr(email, field, value)


def mark_sent(
    session: Session,
    email_id: str,
    lock_version: int,
    recorder_for: Callable[[str], ChangeRecorder],
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingEmail:
    """§10.4: only ``unknown`` (else 409 ``wrong_state``); ``sent``, ``sent_at = sending_started_at``; the mailing's
    ``last_sent_at`` when later (not recorded, DB §10.6); recalculate. A deleted airport → 404 (B26)."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport

    airport, email = _lock_email(session, email_id, deleted_ok=False)
    check_and_bump(email, lock_version)
    if email.status != "unknown":
        raise WrongState("Only an email whose outcome is unknown can be marked as sent.")
    recorder = recorder_for(airport.id)
    _record(recorder, airport, email, "status", "sent")
    _record(recorder, airport, email, "sent_at", email.sending_started_at)
    email.updated_by = recorder.actor.user_id
    mailing = mailing_service.lock_mailing(session, airport.id)
    if email.sent_at is not None and (mailing.last_sent_at is None or email.sent_at > mailing.last_sent_at):
        mailing.last_sent_at = email.sent_at
    session.flush()
    recalculate_airport(session, airport.id, now=now, settings=settings)
    return email


def requeue(
    session: Session,
    email_id: str,
    lock_version: int,
    recorder_for: Callable[[str], ChangeRecorder],
    now: datetime,
) -> OnboardingEmail:
    """§10.5: only ``unknown`` or ``failed`` (else 409 ``wrong_state``); 409 ``not_mailable`` when the airport is
    deleted or (B58) the request / reminder's cycle is not ``awaiting_answer``; 409 ``already_queued`` (the §9.8
    message) when another request / reminder of the cycle is ``queued`` or ``sending``; (B66) a forward needs its cycle
    ``awaiting_answer`` too, without the ``already_queued`` check. The airport, the cycle and the
    email are locked in the §3.6 order (``_lock_email``). ``queued`` again with ``queued_at = now``, ``last_error``
    cleared and ``ignoreWindow`` false; the tokens and ``message_id`` are kept (DB F3, B9)."""
    airport, email = _lock_email(session, email_id, deleted_ok=True)
    check_and_bump(email, lock_version)
    if email.status not in ("unknown", "failed"):
        raise WrongState("Only an email that failed or whose outcome is unknown can be queued again.")
    if airport.deleted_at is not None:
        raise HttpError(409, "not_mailable", "The airport is deleted.")
    if email.kind in CYCLE_EMAIL_KINDS:
        cycle = session.get(OnboardingCycle, email.cycle_id)  # locked by _lock_email
        if cycle.status != "awaiting_answer":
            raise HttpError(409, "not_mailable", "The email's cycle is not awaiting an answer.")
        waiting = session.scalar(
            select(func.count()).where(
                OnboardingEmail.cycle_id == cycle.id,
                OnboardingEmail.kind.in_(CYCLE_EMAIL_KINDS),
                OnboardingEmail.status.in_(("queued", "sending")),
                OnboardingEmail.id != email.id,
            )
        )
        if waiting:
            raise HttpError(409, "already_queued", mailing_service.MSG_ALREADY_QUEUED)
    elif email.kind == FORWARD_KIND:
        cycle = session.get(OnboardingCycle, email.cycle_id)  # locked by _lock_email
        if cycle.status != "awaiting_answer":
            raise HttpError(409, "not_mailable", "The email's cycle is not awaiting an answer.")
    recorder = recorder_for(airport.id)
    _record(recorder, airport, email, "status", "queued")
    _record(recorder, airport, email, "queued_at", now)
    _record(recorder, airport, email, "last_error", None)
    email.settings_snapshot = {**email.settings_snapshot, "ignoreWindow": False}
    email.updated_by = recorder.actor.user_id
    session.flush()
    return email
