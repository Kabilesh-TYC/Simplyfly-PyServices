"""Forward requests (B66): the airport asks for the request to be sent to a colleague.

The reply template's "Forward to a Colleague" button opens a draft to the reply address with ``-fwd`` on its tag
(``desk+onb-<token>-fwd@…``). The inbox reader stores such a message as ``kind='forward_request'``, matched by the
token, and hands it here in its processing phase, one transaction per request:

- refused (nothing done) when ``mailing.max_forwards_per_cycle`` is 0, the airport is deleted / inactive / not
  contactable, the airport has no cycle ``awaiting_answer``, or no address was typed;
- otherwise each address typed in the new text (the quoted part cut as for replies; our own addresses and the sender
  left out) is ``invalid``, ``already_recipient`` (a live recipient of the airport), ``limit_reached`` (the cycle has
  had its forwards) or ``forwarded``: a new CC recipient (designation other, source ``forwarded``) and a ``forward``
  email to that recipient only, sent at once, also outside the sending hours (B122).

The outcome is stored in ``forward_result`` and the request ends ``parsed``. Lock order (§3.6): the airport, the
cycle, then the request. Nothing here logs an address or a body.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import crypto
from pyservices.core.history import SYSTEM, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.validators import validate_email_address
from pyservices.modules.onboarding.jobs.parsing import EMAIL_RE, cut_quoted, reply_text
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services.airports import (
    RECIPIENTS,
    lock_airport,
    open_cycle_of,
    recipient_label,
    recipient_values,
)
from pyservices.modules.onboarding.services.emails import FORWARD_KIND, forward_template_for, queue_email
from pyservices.modules.onboarding.services.recipients import apply_recipient_rules
from pyservices.modules.onboarding.settings import OnboardingSettings

MODULE = "onboarding"
REQUEST_KIND = "forward_request"
REPLY_TAG = "+onb-"
DESIGNATION_OTHER = "Forwarded contact"
MAX_ADDRESSES = 20  # addresses looked at per request; the rest are ignored
FORWARDED_BY_MAX = 300


def typed_addresses(text: str, excluded: set[str]) -> list[str]:
    """The addresses in the new text (``cut_quoted``), in order, each once (compared lowercased), leaving out
    ``excluded`` (lowercased) and every ``+onb-`` address; at most ``MAX_ADDRESSES``."""
    seen = set(excluded)
    found: list[str] = []
    for line in cut_quoted(text):
        for address in EMAIL_RE.findall(line):
            key = address.lower()
            if REPLY_TAG in key or key in seen:
                continue
            seen.add(key)
            found.append(address)
    return found[:MAX_ADDRESSES]


def forwarded_by(inbound: OnboardingInboundEmail) -> str | None:
    """B67: who asked us to write to the colleague, for the note of the forward email: ``Name (address)``, or the
    address alone; None when the sender is missing."""
    address = inbound.from_address.strip()
    if not address or address == "(missing)":
        return None
    name = " ".join((inbound.from_name or "").split())
    return (f"{name} ({address})" if name and name.lower() != address.lower() else address)[:FORWARDED_BY_MAX]


def forwards_used(session: Session, cycle_id: str) -> int:
    """The cycle's ``forward`` emails, any status."""
    return session.scalar(
        select(func.count()).where(OnboardingEmail.cycle_id == cycle_id, OnboardingEmail.kind == FORWARD_KIND)
    )


def _decrypt(token: bytes | None) -> str | None:
    return None if token is None else crypto.get_crypto().decrypt_text(token)


def _refusal(airport: OnboardingAirport, cycle: OnboardingCycle | None, settings: Mapping[str, Any]) -> str | None:
    if settings["mailing.max_forwards_per_cycle"] == 0:
        return "forwarding_off"
    if airport.deleted_at is not None or not airport.is_active or not airport.email_contactable:
        return "airport_not_mailable"
    if cycle is None or cycle.status != "awaiting_answer":
        return "no_open_cycle"
    return None


def _live_recipient(session: Session, airport_id: str, normalized: str) -> str | None:
    return session.scalar(
        select(OnboardingRecipient.id).where(
            OnboardingRecipient.airport_id == airport_id,
            OnboardingRecipient.email_normalized == normalized,
            OnboardingRecipient.deleted_at.is_(None),
        )
    )


def _add_recipient(
    session: Session, airport: OnboardingAirport, address: str, inbound_id: str, recorder: ChangeRecorder
) -> OnboardingRecipient:
    recipient = OnboardingRecipient(
        id=new_id(),
        airport_id=airport.id,
        name=None,
        designation="other",
        designation_other=DESIGNATION_OTHER,
        email=address,
        phone=None,
        mail_role="cc",
        do_not_contact=False,
        source="forwarded",
        source_inbound_email_id=inbound_id,
    )
    session.add(recipient)
    session.flush()
    recorder.added(RECIPIENTS, recipient.id, recipient_label(airport), recipient_values(recipient))
    return recipient


def process_forward_request(
    session: Session,
    inbound_id: str,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
    own_address: str | None,
    now: datetime,
) -> str:
    """One matched forward request in ``received``, in one transaction (the caller commits or rolls back). Returns
    ``forwarded`` (at least one address forwarded), ``not_forwarded`` (refused, or no address forwarded) or
    ``skipped`` (no longer waiting)."""
    airport_id = session.scalar(
        select(OnboardingInboundEmail.matched_airport_id).where(OnboardingInboundEmail.id == inbound_id)
    )
    if airport_id is None:
        return "skipped"
    airport = lock_airport(session, airport_id, deleted_ok=True)
    cycle = open_cycle_of(session, airport.id, for_update=True)
    inbound = session.get(OnboardingInboundEmail, inbound_id, with_for_update=True, populate_existing=True)
    if (inbound.kind, inbound.match_status, inbound.processing_status) != (REQUEST_KIND, "matched", "received"):
        return "skipped"
    if inbound.matched_airport_id != airport.id:
        return "skipped"  # moved by a person in between; the next run takes it

    excluded = {inbound.from_address.strip().lower()}
    if own_address:
        excluded.add(own_address.strip().lower())
    text = reply_text(_decrypt(inbound.text_body_enc), _decrypt(inbound.html_body_enc))
    addresses = typed_addresses(text, excluded)
    refused = _refusal(airport, cycle, settings)
    if refused is None and not addresses:
        refused = "no_address"
    results: list[dict[str, Any]] = []
    if refused is None:
        assert cycle is not None  # _refusal
        limit = settings["mailing.max_forwards_per_cycle"]
        used = forwards_used(session, cycle.id)
        recorder = ChangeRecorder(
            session,
            module=MODULE,
            actor=SYSTEM,
            source="system",
            timeline=("airport", airport.id),
            related=("inbound_email", inbound.id),
        )
        added = False
        for typed in addresses:
            result: dict[str, Any] = {"address": typed, "outcome": "", "recipientId": None, "emailId": None}
            results.append(result)
            try:
                address = validate_email_address(typed)
            except ValueError:
                result["outcome"] = "invalid"
                continue
            existing = _live_recipient(session, airport.id, address.lower())
            if existing is not None:
                result["outcome"], result["recipientId"] = "already_recipient", existing
                continue
            if used >= limit:
                result["outcome"] = "limit_reached"
                continue
            recipient = _add_recipient(session, airport, address, inbound.id, recorder)
            original = session.get(OnboardingEmail, inbound.matched_email_id) if inbound.matched_email_id else None
            email = queue_email(
                session,
                kind=FORWARD_KIND,
                airport=airport,
                cycle=cycle,
                forward_recipient=recipient,
                forward_inbound_email_id=inbound.id,
                forwarded_by=forwarded_by(inbound),
                forward_template=forward_template_for(original.template_key if original else None, settings),  # B101
                triggered_by="system",
                user_id=None,
                ignore_window=True,  # B122: a person at the airport just asked for it
                settings=settings,
                company=company,
                now=now,
            )
            used += 1
            added = True
            result.update(outcome="forwarded", recipientId=recipient.id, emailId=email.id)
        if added:
            apply_recipient_rules(session, airport, recorder, settings, now)  # §8.8, as after any recipient added
    inbound.forward_result = {"refused": refused, "addresses": results}
    inbound.processing_status = "parsed"
    inbound.processing_error = None
    session.flush()
    return "forwarded" if any(item["outcome"] == "forwarded" for item in results) else "not_forwarded"
