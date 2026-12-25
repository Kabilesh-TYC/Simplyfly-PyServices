"""Builds the ``.eml`` messages the inbox reader tests serve through ``FakeImap``. Only example.com / example.org
addresses and fake values; never a real reply."""

from email.message import EmailMessage
from email.policy import SMTP
from email.utils import format_datetime

from api.factory import Data

from pyservices.core import crypto
from pyservices.core.crypto import token_hash
from pyservices.core.ids import new_id
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle, OnboardingEmail

from .conftest import NOW, SENDER_ADDRESS

SENDER_LOCAL, SENDER_DOMAIN = SENDER_ADDRESS.split("@")
PDF = b"%PDF-1.4\n% test file\n"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16


def reply_token(email: OnboardingEmail) -> str:
    return crypto.get_hmac().email_token(email.id, "reply")


def reply_address(token: str) -> str:
    return f"{SENDER_LOCAL}+onb-{token}@{SENDER_DOMAIN}"


def sent_email(
    data: Data, airport: OnboardingAirport, cycle: OnboardingCycle | None = None, **values
) -> OnboardingEmail:
    """A sent request whose reply-token hash is the real one of the test HMAC key (so its ``+onb-`` address matches)."""
    email_id = new_id()
    hmac = crypto.get_hmac()
    defaults = {
        "id": email_id,
        "status": "sent",
        "sent_at": NOW,
        "reply_token_hash": token_hash(hmac.email_token(email_id, "reply")),
        "form_token_hash": token_hash(hmac.email_token(email_id, "form")),
        "message_id": f"<{new_id().replace('-', '')}@pyservices.simplyfly>",
    }
    return data.email(airport, cycle, **(defaults | values))


def message(
    *,
    body: str | None = "1.4 PPR mandatory: Yes\n",
    html: str | None = None,
    to: str = "desk@example.com",
    cc: str | None = None,
    sender: str | None = "Ms Director <director@example.org>",
    subject: str | None = "Re: Partnering in India's Aviation Boom",
    message_id: str | None = None,
    in_reply_to: str | None = None,
    references: str | None = None,
    headers: dict[str, str] | None = None,
    attachments: list[tuple[str, bytes, str]] = (),
    date=NOW,
) -> bytes:
    """A reply as bytes; ``attachments`` = ``[(filename, data, mime type)]``."""
    msg = EmailMessage()
    if sender is not None:
        msg["From"] = sender
    msg["To"] = to
    if cc is not None:
        msg["Cc"] = cc
    if subject is not None:
        msg["Subject"] = subject
    msg["Date"] = format_datetime(date)
    msg["Message-ID"] = message_id or f"<{new_id().replace('-', '')}@mail.example.org>"
    if in_reply_to is not None:
        msg["In-Reply-To"] = in_reply_to
    if references is not None:
        msg["References"] = references
    for name, value in (headers or {}).items():
        msg[name] = value
    if body is not None:
        msg.set_content(body)
        if html is not None:
            msg.add_alternative(html, subtype="html")
    elif html is not None:
        msg.set_content(html, subtype="html")
    for filename, data, mime in attachments:
        maintype, subtype = mime.split("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return msg.as_bytes(policy=SMTP)


def bounce(
    original_message_id: str,
    failed: list[tuple[str, str, str | None]],
    *,
    to: str = SENDER_ADDRESS,
    microsoft: bool = False,
) -> bytes:
    """A delivery status notification (``multipart/report; report-type=delivery-status``) for
    ``original_message_id``: a text part, the ``message/delivery-status`` part with one per-recipient block per
    ``(address, status, diagnostic code)``, and the original's headers (``text/rfc822-headers``).
    ``microsoft``: with the sender and the headers of Exchange Online's own bounces."""
    blocks = [EmailMessage()]
    blocks[0]["Reporting-MTA"] = "dns; mx.example.net"
    for address, code, diagnostic in failed:
        block = EmailMessage()
        block["Final-Recipient"] = f"rfc822; {address}"
        block["Action"] = "failed" if code.startswith("5.") else "delayed"
        block["Status"] = code
        if diagnostic is not None:
            block["Diagnostic-Code"] = diagnostic
        blocks.append(block)
    status = EmailMessage()
    status.set_type("message/delivery-status")
    status.set_payload(blocks)
    original = EmailMessage()
    original.set_type("text/rfc822-headers")
    original.set_payload(f"Message-ID: {original_message_id}\r\nSubject: Partnering\r\n")
    text = EmailMessage()
    text.set_content("Your message could not be delivered.")
    outer = EmailMessage()
    if microsoft:
        outer["From"] = "Microsoft Outlook <MicrosoftExchange329e71ec88ae4615bbc36ab6ce41109e@example.net>"
        outer["In-Reply-To"] = outer["References"] = original_message_id
        outer["Auto-Submitted"] = "auto-replied"
    else:
        outer["From"] = "Mail Delivery Subsystem <mailer-daemon@example.net>"
    outer["To"] = to
    outer["Subject"] = "Delivery Status Notification (Failure)"
    outer["Date"] = format_datetime(NOW)
    outer["Message-ID"] = f"<{new_id().replace('-', '')}@example.net>"
    outer.set_type("multipart/report")
    outer.set_param("report-type", "delivery-status")
    for part in (text, status, original):
        outer.attach(part)
    return outer.as_bytes(policy=SMTP)
