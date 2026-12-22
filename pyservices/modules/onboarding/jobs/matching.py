"""Relevance, classification, matching and bounces of inbound mail (PRD API §23.4 step 4, §23.4.1-§23.4.3).

- Relevant: an address in To / Cc / Delivered-To / X-Original-To contains ``+onb-``; or In-Reply-To / References holds
  a ``message_id`` of ``onboarding_emails``; or it is a bounce. A bounce is stored only when it is ours (B110): tagged
  or referenced as above, or its bounced original carries one of our Message-IDs.
- Kind: ``bounce`` → ``auto_reply`` → ``forward_request`` (B66: sent to a ``+onb-<token>-fwd`` address) →
  ``reply`` (relevant by token or reference) → ``other``.
- Matching (non-bounce): the ``+onb-`` token (lowercased) → In-Reply-To, then References last to first → the sender
  (a live recipient of exactly one live airport). A match on a deleted airport counts as no match.
- Bounces: the original Message-ID and the failed recipients (``Action: failed``, ``Status: 5.*``) mark the email's
  recipient rows and their recipients bounced, with a ``system`` change set and §8.8 for the airport.

Nothing here logs an address, a header or a body.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage, Message
from email.parser import BytesHeaderParser
from email.policy import default as default_policy
from email.utils import parseaddr
from typing import Any

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from pyservices.core.crypto import token_hash
from pyservices.core.history import SYSTEM, ChangeRecorder
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingEmail,
    OnboardingEmailRecipient,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services.airports import RECIPIENTS, lock_airport, recipient_label
from pyservices.modules.onboarding.services.recipients import apply_recipient_rules

MODULE = "onboarding"
ADDRESS_HEADERS = ("To", "Cc", "Delivered-To", "X-Original-To")
TOKEN_RE = re.compile(r"\+onb-([0-9a-f]{20})(?:-fwd)?@", re.IGNORECASE)  # B66: also the forward address
FORWARD_RE = re.compile(r"\+onb-[0-9a-f]{20}-fwd@", re.IGNORECASE)
REPLY_TAG = "+onb-"
MESSAGE_ID_RE = re.compile(r"<[^<>\s]+>")
BOUNCE_SENDERS = ("mailer-daemon", "postmaster")
AUTO_PRECEDENCE = ("auto_reply", "bulk", "junk")
AUTO_SUBJECT_RE = re.compile(r"^(Automatic reply|Auto-Reply|Autoreply|Out of Office)", re.IGNORECASE)
BOUNCE_REASON_MAX = 500
SENT_KINDS = ("request", "reminder")


def parse_headers(data: bytes) -> EmailMessage:
    return BytesHeaderParser(policy=default_policy).parsebytes(data)


def header_values(message: Message, name: str) -> list[str]:
    """Every occurrence of the header as text."""
    return [str(value) for value in message.get_all(name) or ()]


def header_text(message: Message, name: str) -> str | None:
    values = header_values(message, name)
    return values[0] if values else None


# --- Relevance and kind (§23.4 step 4, §23.4.1) ----------------------------------------------------------------------


def has_reply_tag(message: Message) -> bool:
    """An address in To / Cc / Delivered-To / X-Original-To contains ``+onb-`` (any case)."""
    return any(REPLY_TAG in value.lower() for name in ADDRESS_HEADERS for value in header_values(message, name))


def is_forward_request(message: Message) -> bool:
    """B66: an address in To / Cc / Delivered-To / X-Original-To is a ``+onb-<token>-fwd`` address."""
    return any(FORWARD_RE.search(value) for name in ADDRESS_HEADERS for value in header_values(message, name))


def referenced_ids(message: Message) -> list[str]:
    """In-Reply-To first, then References last to first (§23.4.2 step 2)."""
    in_reply_to = MESSAGE_ID_RE.findall(" ".join(header_values(message, "In-Reply-To")))
    references = MESSAGE_ID_RE.findall(" ".join(header_values(message, "References")))
    return list(dict.fromkeys([*in_reply_to, *reversed(references)]))


def our_message_ids(session: Session, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    return set(session.scalars(select(OnboardingEmail.message_id).where(OnboardingEmail.message_id.in_(ids))))


def is_bounce(message: Message) -> bool:
    """From local part ``mailer-daemon`` / ``postmaster``, or ``multipart/report; report-type=delivery-status``."""
    address = parseaddr(header_text(message, "From") or "")[1]
    if address.split("@", 1)[0].lower() in BOUNCE_SENDERS:
        return True
    report_type = str(message.get_param("report-type", "") or "").lower()
    return message.get_content_type() == "multipart/report" and report_type == "delivery-status"


def is_auto_reply(message: Message) -> bool:
    auto_submitted = header_text(message, "Auto-Submitted")
    if auto_submitted is not None and auto_submitted.strip().lower() != "no":
        return True
    if header_text(message, "X-Autoreply") is not None or header_text(message, "X-Autorespond") is not None:
        return True
    if (header_text(message, "Precedence") or "").strip().lower() in AUTO_PRECEDENCE:
        return True
    return AUTO_SUBJECT_RE.match((header_text(message, "Subject") or "").strip()) is not None


@dataclass(frozen=True)
class Relevance:
    relevant: bool
    bounce: bool
    by_token_or_reference: bool


def relevance(session: Session, message: Message) -> Relevance:
    """§23.4 step 4."""
    bounce = is_bounce(message)
    tagged = has_reply_tag(message) or bool(our_message_ids(session, referenced_ids(message)))
    return Relevance(relevant=bounce or tagged, bounce=bounce, by_token_or_reference=tagged)


def classify(message: Message, found: Relevance) -> str:
    """§23.4.1; B66: ``forward_request`` before ``reply``."""
    if found.bounce:
        return "bounce"
    if is_auto_reply(message):
        return "auto_reply"
    if is_forward_request(message):
        return "forward_request"
    return "reply" if found.by_token_or_reference else "other"


# --- Matching (§23.4.2) ----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    status: str  # matched | unmatched | ambiguous
    matched_by: str | None = None
    airport_id: str | None = None
    email_id: str | None = None


UNMATCHED = Match("unmatched")


def _live_airport(session: Session, airport_id: str) -> bool:
    return session.scalar(select(OnboardingAirport.deleted_at.is_(None)).where(OnboardingAirport.id == airport_id))


def _email_match(session: Session, email: OnboardingEmail | None, matched_by: str) -> Match | None:
    if email is None or not _live_airport(session, email.airport_id):
        return None  # a match on a deleted airport counts as no match
    return Match("matched", matched_by, email.airport_id, email.id)


def match_reply(session: Session, message: Message, from_normalized: str) -> Match:
    """Token → In-Reply-To / References → sender."""
    for name in ADDRESS_HEADERS:
        for value in header_values(message, name):
            for token in TOKEN_RE.findall(value):
                email = session.scalar(
                    select(OnboardingEmail).where(OnboardingEmail.reply_token_hash == token_hash(token.lower()))
                )
                found = _email_match(session, email, "token")
                if found is not None:
                    return found
    for message_id in referenced_ids(message):
        email = session.scalar(select(OnboardingEmail).where(OnboardingEmail.message_id == message_id))
        found = _email_match(session, email, "in_reply_to")
        if found is not None:
            return found
    airports = session.scalars(
        select(OnboardingRecipient.airport_id)
        .join(OnboardingAirport, OnboardingAirport.id == OnboardingRecipient.airport_id)
        .where(
            OnboardingRecipient.email_normalized == from_normalized,
            OnboardingRecipient.deleted_at.is_(None),
            OnboardingAirport.deleted_at.is_(None),
        )
        .distinct()
    ).all()
    if len(airports) > 1:
        return Match("ambiguous")
    if not airports:
        return UNMATCHED
    newest = session.scalar(
        select(OnboardingEmail.id)
        .where(
            OnboardingEmail.airport_id == airports[0],
            OnboardingEmail.status == "sent",
            OnboardingEmail.kind.in_(SENT_KINDS),
        )
        .order_by(OnboardingEmail.sent_at.desc(), OnboardingEmail.id.desc())
        .limit(1)
    )
    return Match("matched", "sender", airports[0], newest)


# --- Bounces (§23.4.3) -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class FailedRecipient:
    address: str
    reason: str | None


def original_message_id(message: Message) -> str | None:
    """From the ``message/rfc822`` or ``text/rfc822-headers`` part."""
    for part in message.walk():
        content_type = part.get_content_type()
        if content_type == "message/rfc822":
            payload = part.get_payload()
            inner = payload[0] if isinstance(payload, list) and payload else None
            if isinstance(inner, Message):
                found = MESSAGE_ID_RE.findall(str(inner.get("Message-ID", "")))
                if found:
                    return found[0]
        elif content_type == "text/rfc822-headers":
            data = part.get_payload(decode=True) or b""
            found = MESSAGE_ID_RE.findall(str(parse_headers(data).get("Message-ID", "")))
            if found:
                return found[0]
    return None


def is_foreign_bounce(session: Session, found: Relevance, message: Message) -> bool:
    """B110: a bounce of someone else's email, not stored: no tag or reference of ours in its headers (``found``) and
    its bounced original (the ``message/rfc822`` or ``text/rfc822-headers`` part) is not one of our emails."""
    if not found.bounce or found.by_token_or_reference:
        return False
    original = original_message_id(message)
    return original is None or not our_message_ids(session, [original])


def failed_recipients(message: Message) -> tuple[list[FailedRecipient], bool]:
    """``message/delivery-status`` per-recipient blocks with ``Action: failed`` and ``Status: 5.*``; the second value
    says whether any recipient block was found at all."""
    failed, any_block = [], False
    for part in message.walk():
        if part.get_content_type() != "message/delivery-status":
            continue
        payload = part.get_payload()
        for block in payload if isinstance(payload, list) else ():
            recipient = block.get("Final-Recipient")
            if recipient is None:
                continue
            any_block = True
            action = str(block.get("Action", "")).strip().lower()
            code = str(block.get("Status", "")).strip()
            if action != "failed" or not code.startswith("5."):
                continue
            address = str(recipient).split(";", 1)[-1].strip()
            diagnostic = block.get("Diagnostic-Code")
            reason = " ".join(str(diagnostic if diagnostic is not None else code).split())[:BOUNCE_REASON_MAX]
            failed.append(FailedRecipient(address=address, reason=reason or None))
    return failed, any_block


def apply_bounce(
    session: Session,
    message: Message,
    *,
    inbound_id: str,
    received_at: datetime,
    settings: Mapping[str, Any],
    now: datetime,
) -> Match:
    """§23.4.3 inside the message's transaction. Ours with ``5.*`` failures → the email's matching recipient rows and
    their recipients are marked bounced (change set ``system``, timeline airport, related the inbound email), §8.8 runs
    for the airport, and the reply is ``matched`` (``in_reply_to``). Otherwise → ``unmatched``."""
    original = original_message_id(message)
    failed, _ = failed_recipients(message)
    if original is None or not failed:
        return UNMATCHED
    found = session.execute(
        select(OnboardingEmail.id, OnboardingEmail.airport_id).where(OnboardingEmail.message_id == original)
    ).first()
    if found is None:
        return UNMATCHED
    # Lock order (§3.6): the airport, then the email; recipients after.
    airport = lock_airport(session, found.airport_id, deleted_ok=True)
    email = session.get(OnboardingEmail, found.id, with_for_update=True, populate_existing=True)
    reasons = {item.address.strip().lower(): item.reason for item in failed}
    rows = session.scalars(
        select(OnboardingEmailRecipient)
        .where(OnboardingEmailRecipient.email_id == email.id)
        .order_by(case({"to": 0, "cc": 1}, value=OnboardingEmailRecipient.role), OnboardingEmailRecipient.id)
        .with_for_update()
    ).all()
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=SYSTEM,
        source="system",
        timeline=("airport", airport.id),
        related=("inbound_email", inbound_id),
    )
    marked: set[str] = set()
    for row in rows:
        key = row.email_address.strip().lower()
        if key not in reasons:
            continue
        row.bounced_at, row.bounce_reason = received_at, reasons[key]
        if row.recipient_id is None or row.recipient_id in marked:
            continue
        marked.add(row.recipient_id)
        recipient = session.get(OnboardingRecipient, row.recipient_id, with_for_update=True, populate_existing=True)
        label = recipient_label(airport)
        values = {
            "bounced_at": received_at,
            "bounce_reason": reasons[key],
            "bounce_count": recipient.bounce_count + 1,
        }
        for field, value in values.items():
            recorder.changed(RECIPIENTS, recipient.id, label, field, getattr(recipient, field), value)
            setattr(recipient, field, value)
    session.flush()
    apply_recipient_rules(session, airport, recorder, settings, now)
    return Match("matched", "in_reply_to", airport.id, email.id)
