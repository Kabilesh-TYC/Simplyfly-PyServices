"""Recipients (PRD API §8) and the rules after every recipient change (§8.8)."""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from pyservices.core.exceptions import NotFound, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingRecipient
from pyservices.modules.onboarding.schemas.recipients import (
    Bounce,
    Recipient,
    RecipientCreate,
    RecipientUpdate,
    RecipientWarning,
)
from pyservices.modules.onboarding.services import mailing as mailing_service
from pyservices.modules.onboarding.services import status
from pyservices.modules.onboarding.services.airports import (
    RECIPIENTS,
    RecorderFor,
    default_mail_role,
    invalid,
    lock_airport,
    recipient_label,
    recipient_values,
)

NO_TO_PAUSE = {
    "pause_code": "no_to_recipient",
    "paused_until": None,
    "pause_source": "system",
    "pause_reason": "No usable To recipient",
}


def is_usable(recipient: OnboardingRecipient) -> bool:
    """DB §8.4."""
    return (
        recipient.deleted_at is None
        and not recipient.do_not_contact
        and recipient.mail_role != "none"
        and recipient.bounced_at is None
    )


def recipient_view(recipient: OnboardingRecipient) -> Recipient:
    """§4.3 ``Recipient``."""
    return Recipient(
        id=recipient.id,
        airport_id=recipient.airport_id,
        name=recipient.name,
        designation=recipient.designation,
        designation_other=recipient.designation_other,
        email=recipient.email,
        phone=recipient.phone,
        mail_role=recipient.mail_role,
        do_not_contact=recipient.do_not_contact,
        do_not_contact_reason=recipient.do_not_contact_reason,
        bounce=Bounce(bounced_at=recipient.bounced_at, reason=recipient.bounce_reason, count=recipient.bounce_count),
        usable=is_usable(recipient),
        source=recipient.source,
        source_inbound_email_id=recipient.source_inbound_email_id,
        created_at=recipient.created_at,
        updated_at=recipient.updated_at,
        lock_version=recipient.lock_version,
        deleted_at=recipient.deleted_at,
    )


def list_recipients(session: Session, airport_id: str, *, include_deleted: bool) -> list[Recipient]:
    """§8.1: ordered by ``mailRole`` to, cc, none, then ``createdAt`` (tie-breaker ``id``)."""
    query = select(OnboardingRecipient).where(OnboardingRecipient.airport_id == airport_id)
    if not include_deleted:
        query = query.where(OnboardingRecipient.deleted_at.is_(None))
    role_order = case({"to": 0, "cc": 1, "none": 2}, value=OnboardingRecipient.mail_role)
    query = query.order_by(role_order, OnboardingRecipient.created_at, OnboardingRecipient.id)
    return [recipient_view(recipient) for recipient in session.scalars(query)]


# --- §8.8 ----------------------------------------------------------------------------------------------------------


def apply_recipient_rules(
    session: Session,
    airport: OnboardingAirport,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> None:
    """§8.8, in the same transaction and change set as the recipient change (the airport row is locked):

    1. count the airport's usable ``to`` recipients;
    2. none left, and the airport live, active, contactable and not already paused: ``bounce.no_to_action =
       pause_airport`` → pause (``no_to_recipient``, no date, source ``system``, "No usable To recipient");
       ``use_cc`` → nothing;
    3. at least one and ``pause_code = 'no_to_recipient'`` → the pause is cleared (all four columns NULL); other pause
       codes are never lifted here;
    4. queued emails are not changed (the sender resolves addresses when it takes them).
    """
    session.flush()
    usable_to = status.usable_counts(session, airport.id)["to"]
    mailing = mailing_service.lock_mailing(session, airport.id)
    label = f"{airport.icao_code}: mailing"
    if usable_to == 0:
        live = airport.deleted_at is None and airport.is_active and airport.email_contactable
        if live and not status.is_paused(mailing, now) and settings["bounce.no_to_action"] == "pause_airport":
            values = NO_TO_PAUSE
        else:
            return
    elif mailing.pause_code == "no_to_recipient":
        values = dict.fromkeys(mailing_service.PAUSE_COLUMNS)
    else:
        return
    for field, value in values.items():
        recorder.changed(mailing_service.MAILING, mailing.id, label, field, getattr(mailing, field), value)
        setattr(mailing, field, value)
    session.flush()


# --- Loading -------------------------------------------------------------------------------------------------------


def lock_recipient(session: Session, recipient_id: str) -> tuple[OnboardingAirport, OnboardingRecipient]:
    """The recipient's airport ``FOR UPDATE`` first (§3.6; 404 when deleted, B26), then the recipient."""
    airport_id = session.scalar(select(OnboardingRecipient.airport_id).where(OnboardingRecipient.id == recipient_id))
    if airport_id is None:
        raise NotFound("recipient not found")
    airport = lock_airport(session, airport_id)
    recipient = session.get(OnboardingRecipient, recipient_id, with_for_update=True, populate_existing=True)
    return airport, recipient


def require_live(recipient: OnboardingRecipient) -> None:
    """§8.3-§8.6 (B27): 409 ``wrong_state`` for a deleted recipient, as §8.7; checked after the locks, before any
    change or the §8.8 rules."""
    if recipient.deleted_at is not None:
        raise WrongState("The recipient is deleted.")


def _change(
    recorder: ChangeRecorder, airport: OnboardingAirport, recipient: OnboardingRecipient, values: Mapping[str, Any]
) -> None:
    for field, value in values.items():
        recorder.changed(RECIPIENTS, recipient.id, recipient_label(airport), field, getattr(recipient, field), value)
        setattr(recipient, field, value)
    recipient.updated_by = recorder.actor.user_id


# --- §8.2-§8.7 -----------------------------------------------------------------------------------------------------


def create_recipient(
    session: Session,
    airport_id: str,
    body: RecipientCreate,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> tuple[OnboardingRecipient, list[RecipientWarning]]:
    """§8.2: insert, change set, §8.8; 409 ``recipient_exists``; the ``email_used_by_other_airport`` warning when the
    address is live on another live airport."""
    airport = lock_airport(session, airport_id)
    normalized = body.email.strip().lower()
    duplicate = session.scalar(
        select(OnboardingRecipient.id).where(
            OnboardingRecipient.airport_id == airport.id,
            OnboardingRecipient.email_normalized == normalized,
            OnboardingRecipient.deleted_at.is_(None),
        )
    )
    if duplicate is not None:
        raise HttpError(409, "recipient_exists", "The airport already has a recipient with this email.")
    user_id = recorder.actor.user_id
    recipient = OnboardingRecipient(
        id=new_id(),
        airport_id=airport.id,
        name=body.name,
        designation=body.designation,
        designation_other=body.designation_other,
        email=body.email,
        phone=body.phone,
        mail_role=body.mail_role or default_mail_role(body.designation),
        do_not_contact=False,
        source="manual",
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(recipient)
    session.flush()
    recorder.added(RECIPIENTS, recipient.id, recipient_label(airport), recipient_values(recipient))
    apply_recipient_rules(session, airport, recorder, settings, now)
    other_icaos = session.scalars(
        select(OnboardingAirport.icao_code)
        .join(OnboardingRecipient, OnboardingRecipient.airport_id == OnboardingAirport.id)
        .where(
            OnboardingRecipient.email_normalized == normalized,
            OnboardingRecipient.deleted_at.is_(None),
            OnboardingAirport.deleted_at.is_(None),
            OnboardingAirport.id != airport.id,
        )
        .distinct()
        .order_by(OnboardingAirport.icao_code)
    ).all()
    warnings = (
        [RecipientWarning(code="email_used_by_other_airport", icao_codes=list(other_icaos))] if other_icaos else []
    )
    return recipient, warnings


def update_recipient(
    session: Session,
    recipient_id: str,
    body: RecipientUpdate,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingRecipient:
    """§8.3: ``name``, ``designation``, ``designationOther``, ``phone``; a designation change keeps ``mailRole``."""
    airport, recipient = lock_recipient(session, recipient_id)
    require_live(recipient)
    recorder = recorder_for(airport.id)
    check_and_bump(recipient, body.lock_version)
    fields = ("name", "designation", "designation_other", "phone")
    values = {field: getattr(body, field) for field in fields if field in body.model_fields_set}
    if values.get("designation", recipient.designation) == "other" and (
        values.get("designation_other", recipient.designation_other) is None
    ):
        raise invalid("designationOther", "required when designation is other")
    _change(recorder, airport, recipient, values)
    apply_recipient_rules(session, airport, recorder, settings, now)
    return recipient


def set_mail_role(
    session: Session,
    recipient_id: str,
    mail_role: str,
    lock_version: int,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingRecipient:
    """§8.4."""
    airport, recipient = lock_recipient(session, recipient_id)
    require_live(recipient)
    recorder = recorder_for(airport.id)
    check_and_bump(recipient, lock_version)
    _change(recorder, airport, recipient, {"mail_role": mail_role})
    apply_recipient_rules(session, airport, recorder, settings, now)
    return recipient


def set_do_not_contact(
    session: Session,
    recipient_id: str,
    do_not_contact: bool,
    reason: str | None,
    lock_version: int,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingRecipient:
    """§8.5: turning it on stores the reason; turning it off clears ``do_not_contact_reason``."""
    airport, recipient = lock_recipient(session, recipient_id)
    require_live(recipient)
    recorder = recorder_for(airport.id)
    check_and_bump(recipient, lock_version)
    values = {"do_not_contact": do_not_contact, "do_not_contact_reason": reason if do_not_contact else None}
    _change(recorder, airport, recipient, values)
    apply_recipient_rules(session, airport, recorder, settings, now)
    return recipient


def clear_bounce(
    session: Session,
    recipient_id: str,
    lock_version: int,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingRecipient:
    """§8.6: 409 ``wrong_state`` when ``bounced_at`` is NULL; clears ``bounced_at`` and ``bounce_reason`` (keeps
    ``bounce_count``)."""
    airport, recipient = lock_recipient(session, recipient_id)
    require_live(recipient)
    recorder = recorder_for(airport.id)
    check_and_bump(recipient, lock_version)
    if recipient.bounced_at is None:
        raise WrongState("The recipient has no bounce to clear.")
    _change(recorder, airport, recipient, {"bounced_at": None, "bounce_reason": None})
    apply_recipient_rules(session, airport, recorder, settings, now)
    return recipient


def delete_recipient(
    session: Session,
    recipient_id: str,
    lock_version: int,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingRecipient:
    """§8.7: soft delete; 409 ``wrong_state`` if already deleted."""
    airport, recipient = lock_recipient(session, recipient_id)
    recorder = recorder_for(airport.id)
    check_and_bump(recipient, lock_version)
    if recipient.deleted_at is not None:
        raise WrongState("The recipient is already deleted.")
    _change(recorder, airport, recipient, {"deleted_at": now, "deleted_by": recorder.actor.user_id})
    apply_recipient_rules(session, airport, recorder, settings, now)
    return recipient
