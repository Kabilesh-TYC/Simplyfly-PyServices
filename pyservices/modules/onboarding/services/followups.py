"""Follow-ups on answers (PRD API §11.10-§11.13, §23.3 step 4c, B75).

A reviewer asks the airport about questions of its current confirmed answer set that were wrong, unclear or missing.
The follow-up is an ``answers_followup`` email of that set (no cycle) drafted in ``awaiting_approval``, then approved
(queued) or discarded by a person with ``answers.review``. It goes to the person who answered (the set's
``submitted_by_email``) with the airport's To recipients in CC; the answer comes back as a new set through the usual
channels (D14, B13). Its ``render_context`` holds question labels and problems only, never an answer value.
"""

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.exceptions import NotFound, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.locking import check_and_bump
from pyservices.core.validators import validate_email_address
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingEmail,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.common import UserRef
from pyservices.modules.onboarding.schemas.followups import FollowupCreate, FollowupListItem, PlannedAddresses
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.settings import OnboardingSettings

EMAILS = "onboarding_emails"
KIND = email_service.FOLLOWUP_KIND
SUBMITTER_NAME = "Sir/Madam"  # the greeting when the recipient who answered has no name
MSG_NOT_CURRENT = "Only the airport's current confirmed answers can be followed up."
MSG_PENDING = "A follow-up on these answers is waiting for approval."
MSG_STATE = "Only a follow-up awaiting approval can be approved or discarded."
MSG_REPLACED = "Newer answers of the airport were confirmed after this follow-up was drafted: discard it."
MSG_RECIPIENTS_CHANGED = (
    "The person who answered can no longer be emailed (or now can): discard this follow-up and draft it again."
)
WITHDRAWN_REPLACED = "withdrawn: answers replaced"  # §23.3 step 4a
WITHDRAWN_RECIPIENTS = "withdrawn: recipients changed"  # §23.3 step 4a
MSG_NOT_MAILABLE = (
    "The airport cannot be emailed: it is deleted, inactive or not contactable, or there is no usable address."
)

RecorderFor = Callable[[str, str], ChangeRecorder]
Address = tuple[str | None, str, str]  # (recipient id, address, role), as the sender's addresses


# --- Addresses (§23.3 step 4c) ---------------------------------------------------------------------------------------


def _live_recipient(session: Session, airport_id: str, address: str) -> OnboardingRecipient | None:
    return session.scalar(
        select(OnboardingRecipient).where(
            OnboardingRecipient.airport_id == airport_id,
            OnboardingRecipient.email_normalized == address.strip().lower(),
            OnboardingRecipient.deleted_at.is_(None),
        )
    )


def submitter(session: Session, answer_set: OnboardingAnswerSet) -> OnboardingRecipient | None:
    """The person who answered as their live recipient row: the set's ``submitted_by_email`` when it is a valid
    address of a live recipient of the airport that is not do-not-contact or bounced (the mail role does not matter: a
    forwarded colleague may have none). An address that is no recipient is never used: it is unverified, and a typo
    would send the airport's addresses (and, by link, its current answers) to a stranger. Else None."""
    value = answer_set.submitted_by_email
    if not value:
        return None
    try:
        address = validate_email_address(value)
    except ValueError:
        return None
    recipient = _live_recipient(session, answer_set.airport_id, address)
    if recipient is None or recipient.do_not_contact or recipient.bounced_at is not None:
        return None
    return recipient


def addresses(
    session: Session, email: OnboardingEmail, settings: Mapping[str, Any]
) -> tuple[list[Address], list[Address]]:
    """``(to, cc)`` of a follow-up: To = the submitter, CC = the airport's usable To recipients without that address;
    without a usable submitter the addresses of a request (``resolve_addresses``)."""
    from pyservices.modules.onboarding.jobs.sender import resolve_addresses

    answer_set = session.get(OnboardingAnswerSet, email.answer_set_id)
    found = submitter(session, answer_set)
    if found is None:
        return resolve_addresses(session, email.airport_id, settings)
    address = found.email.strip()
    key = address.lower()
    cc = [
        (row.id, row.email.strip(), "cc")
        for row in email_service.usable_recipients(session, email.airport_id, "to")
        if row.email.strip().lower() != key  # live addresses are unique per airport (DB §8.4)
    ]
    return [(found.id, address, "to")], cc


def is_current(airport: OnboardingAirport, email: OnboardingEmail) -> bool:
    """Whether the follow-up's answer set is still the airport's current answers (else it asks about old ones)."""
    return airport.current_answer_set_id == email.answer_set_id


def recipients_unchanged(session: Session, email: OnboardingEmail) -> bool:
    """Whether the person who answered is usable as when the follow-up was drafted (``render_context.toSubmitter``):
    the greeting was written for them, so it must not go to the airport's addresses instead (or the reverse)."""
    answer_set = session.get(OnboardingAnswerSet, email.answer_set_id)
    return (submitter(session, answer_set) is not None) == bool(email.render_context.get("toSubmitter"))


def _has_address(session: Session, email: OnboardingEmail, settings: Mapping[str, Any]) -> bool:
    to, _ = addresses(session, email, settings)
    return bool(to)


# --- §11.10 draft ----------------------------------------------------------------------------------------------------


def _invalid(field_path: str, message: str) -> Exception:
    from pyservices.modules.onboarding.services.airports import invalid

    return invalid(field_path, message)


def checked_items(body: FollowupCreate, questionnaire_version: str) -> list[dict[str, Any]]:
    """§11.10 rules (422, the field named, the input never echoed): a question of the set's questionnaire, a position
    only for a bank question and within its ``max_accounts``, no item twice. Returns the ``render_context`` items."""
    questionnaire = questions.get(questionnaire_version)
    labels = {question.key: question.short_label for question in questionnaire.QUESTIONNAIRE.questions}
    seen: set[tuple[str, int | None]] = set()
    items = []
    for index, item in enumerate(body.items):
        path = f"items.{index}"
        storage = questionnaire.QUESTION_STORAGE.get(item.question_key)
        if storage is None or item.question_key not in labels:
            raise _invalid(f"{path}.questionKey", "not a question of this questionnaire")
        if item.position is not None:
            if storage.bank_purpose is None:
                raise _invalid(f"{path}.position", "only for a bank question")
            if item.position > storage.max_accounts:
                raise _invalid(f"{path}.position", f"at most {storage.max_accounts} for this question")
        if (item.question_key, item.position) in seen:
            raise _invalid(path, "this question is listed twice")
        seen.add((item.question_key, item.position))
        items.append(
            {
                "questionKey": item.question_key,
                "label": labels[item.question_key],
                "position": item.position,
                "problem": item.problem,
            }
        )
    return items


def build_context(
    session: Session,
    airport: OnboardingAirport,
    answer_set: OnboardingAnswerSet,
    items: list[dict[str, Any]],
    note: str | None,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
) -> dict[str, Any]:
    """§24.2 for a follow-up: never tokens, URLs with tokens, the ``+onb-`` address or an answer value."""
    base = email_service.build_render_context(session, airport, company)
    found = submitter(session, answer_set)
    name = base["recipientName"] if found is None else found.name or SUBMITTER_NAME
    answer_by = settings["template.active"]
    context = {
        "questionnaireVersion": answer_set.questionnaire_version,
        "airportName": base["airportName"],
        "icaoCode": base["icaoCode"],
        "recipientName": name,
        "toSubmitter": found is not None,
        "senderName": base["senderName"],
        "contactEmail": base["contactEmail"],
        "contactPhone": base["contactPhone"],
        "answerBy": answer_by,
        "items": items,
        "note": note,
    }
    if answer_by == email_service.ZOHO_TEMPLATE:
        context["zohoFormUrl"] = email_service.zoho_form_base(settings)  # checked by require_template_ready
    return context


def draft(
    session: Session,
    answer_set_id: str,
    body: FollowupCreate,
    *,
    user_id: str,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
    now: datetime,
) -> OnboardingEmail:
    """§11.10: errors in the order 404 · 409 ``wrong_state`` · 409 ``followup_pending`` · 409
    ``company_details_missing`` · 409 ``zoho_form_url_missing``; the items are checked (422) before them. Locks the
    airport (404 for a deleted one), then the set (§3.6)."""
    from pyservices.modules.onboarding.services.answers import _lock_answer_set

    airport, answer_set = _lock_answer_set(session, answer_set_id)
    items = checked_items(body, answer_set.questionnaire_version)
    if answer_set.status != "confirmed" or airport.current_answer_set_id != answer_set.id:
        raise WrongState(MSG_NOT_CURRENT)
    pending = session.scalar(
        select(OnboardingEmail.id).where(
            OnboardingEmail.answer_set_id == answer_set.id,
            OnboardingEmail.kind == KIND,
            OnboardingEmail.status == "awaiting_approval",
        )
    )
    if pending is not None:
        raise HttpError(409, "followup_pending", MSG_PENDING)
    email_service.require_company_details(company)
    email_service.require_template_ready(settings)
    email = email_service.queue_email(
        session,
        kind=KIND,
        airport=airport,
        answer_set=answer_set,
        followup=build_context(session, airport, answer_set, items, body.note, settings, company),
        triggered_by="admin",
        user_id=user_id,
        ignore_window=False,
        settings=settings,
        company=company,
        now=now,
    )
    recorder = recorder_for(airport.id, email.id)
    recorder.added_record(
        EMAILS,
        email.id,
        f"{airport.icao_code}: {KIND} email",
        {"answerSetId": answer_set.id, "questions": list(dict.fromkeys(item["questionKey"] for item in items))},
    )
    session.flush()
    return email


# --- §11.11 list -----------------------------------------------------------------------------------------------------


PLANNED_STATUSES = ("awaiting_approval", "queued")  # not written to onboarding_email_recipients yet


def list_followups(
    session: Session,
    answer_set: OnboardingAnswerSet,
    users: Callable[[str | None], UserRef | None],
    settings: Mapping[str, Any],
) -> list[FollowupListItem]:
    """§11.11: the set's follow-ups, newest first; one not sent yet with the addresses it would go to now."""
    from pyservices.modules.onboarding.services import mailing as mailing_service

    emails = list(
        session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.answer_set_id == answer_set.id, OnboardingEmail.kind == KIND)
            .order_by(OnboardingEmail.created_at.desc(), OnboardingEmail.id)
        )
    )
    items = []
    for item, email in zip(mailing_service.email_list_items(session, emails, users), emails, strict=True):
        planned = None
        if email.status in PLANNED_STATUSES:
            to, cc = addresses(session, email, settings)
            planned = PlannedAddresses(to=[address for _, address, _ in to], cc=[address for _, address, _ in cc])
        items.append(FollowupListItem(**item.model_dump(), planned_addresses=planned))
    return items


# --- §11.12 approve, §11.13 discard ---------------------------------------------------------------------------------


def _lock(session: Session, email_id: str, *, deleted_ok: bool) -> tuple[OnboardingAirport, OnboardingEmail]:
    """Lock order (§3.6): the airport, then the email ``FOR UPDATE`` (a follow-up has no cycle); 404 unless it is a
    follow-up."""
    from pyservices.modules.onboarding.services.airports import lock_airport

    row = session.execute(
        select(OnboardingEmail.airport_id, OnboardingEmail.kind).where(OnboardingEmail.id == email_id)
    ).first()
    if row is None or row.kind != KIND:
        raise NotFound("follow-up not found")
    airport = lock_airport(session, row.airport_id, deleted_ok=deleted_ok)
    return airport, session.get(OnboardingEmail, email_id, with_for_update=True, populate_existing=True)


def _record(
    recorder: ChangeRecorder, airport: OnboardingAirport, email: OnboardingEmail, field: str, value: Any
) -> None:
    recorder.changed(EMAILS, email.id, f"{airport.icao_code}: {email.kind} email", field, getattr(email, field), value)
    setattr(email, field, value)


def approve(
    session: Session,
    email_id: str,
    lock_version: int,
    recorder_for: Callable[[str], ChangeRecorder],
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingEmail:
    """§11.12: only ``awaiting_approval``; 409 ``not_mailable`` when the airport is deleted, inactive or not
    contactable, or the follow-up has no usable address (step 4c); 409 ``wrong_state`` when its answer set is no
    longer the airport's current answers. ``queued``, ``queued_at``, approver; ``ignoreWindow`` true (B122)."""
    airport, email = _lock(session, email_id, deleted_ok=True)
    check_and_bump(email, lock_version)
    if email.status != "awaiting_approval":
        raise WrongState(MSG_STATE)
    if not is_current(airport, email):
        raise WrongState(MSG_REPLACED)
    if not recipients_unchanged(session, email):
        raise WrongState(MSG_RECIPIENTS_CHANGED)
    if airport.deleted_at is not None or not airport.is_active or not airport.email_contactable:
        raise HttpError(409, "not_mailable", MSG_NOT_MAILABLE)
    if not _has_address(session, email, settings):
        raise HttpError(409, "not_mailable", MSG_NOT_MAILABLE)
    recorder = recorder_for(airport.id)
    user_id = recorder.actor.user_id
    _record(recorder, airport, email, "status", "queued")
    _record(recorder, airport, email, "queued_at", now)
    _record(recorder, airport, email, "approved_by_user_id", user_id)
    _record(recorder, airport, email, "approved_at", now)
    email.settings_snapshot = {**email.settings_snapshot, "ignoreWindow": True}
    email.updated_by = user_id
    session.flush()
    return email


def discard(
    session: Session,
    email_id: str,
    lock_version: int,
    reason: str,
    recorder_for: Callable[[str], ChangeRecorder],
    now: datetime,
) -> OnboardingEmail:
    """§11.13: only ``awaiting_approval``; ``discarded`` with who, when and why."""
    airport, email = _lock(session, email_id, deleted_ok=False)
    check_and_bump(email, lock_version)
    if email.status != "awaiting_approval":
        raise WrongState(MSG_STATE)
    recorder = recorder_for(airport.id)
    user_id = recorder.actor.user_id
    _record(recorder, airport, email, "status", "discarded")
    _record(recorder, airport, email, "discarded_by_user_id", user_id)
    _record(recorder, airport, email, "discarded_at", now)
    _record(recorder, airport, email, "discard_reason", reason)
    email.updated_by = user_id
    session.flush()
    return email
