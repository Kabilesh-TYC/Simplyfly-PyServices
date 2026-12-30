"""Answers entered by a person on the hosted form (PRD API §21b, B89).

An airport sometimes answers by an email in no format we can read. A person with ``answers.review`` then opens the
hosted form from the airport page (§21b.1): a single-use link, 2 hours, stored as its SHA-256 hash only, shown in a
frame of the airport page. The page (§21.1) is pre-filled with the airport's current answers; the person may take the
reply's own files into the answers (each under a question, or none) and preview them. On submit (§21b.4) the answers
are confirmed at once as an ``admin_edit`` / ``manual`` set recorded as that person: the link's permission is checked
again on every request (the form page has no login), the affirmation is required, and the airport's current set must
still be the one the form was opened on. Bank details change only with ``bank.reveal`` (as §11.4 / §11.9).

B90: when the airport did not answer the request at all (by email, the hosted form or Zoho), the person may enter
the answers it gave some other way for the cycle awaiting its answer; the set is linked to that cycle and closes it.
Answers from a reply close the open cycle too; answers "not from an email" leave it open.
"""

import re
import secrets
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.crypto import token_hash
from pyservices.core.exceptions import NotFound, StaleRecord, WrongState
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError, forbidden
from pyservices.core.ids import new_id
from pyservices.core.locking import bump
from pyservices.core.models.core import CoreFile
from pyservices.core.module import API_PREFIX
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingInboundEmail,
    OnboardingManualEntry,
)
from pyservices.modules.onboarding.routers.platform import build_meta
from pyservices.modules.onboarding.schemas.public_form import ManualEntrySaved, ManualSubmission
from pyservices.modules.onboarding.services import answers as answer_service
from pyservices.modules.onboarding.services import replies as reply_service
from pyservices.modules.onboarding.services.airports import invalid, lock_airport, open_cycle_of
from pyservices.modules.onboarding.services.answers import (
    ACK_FIELDS,
    ADMIN_META,
    ANSWER_SETS,
    create_answer_set,
    flatten,
    live_accounts_of,
    reject_answer_set,
    valid_bank_position,
)
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.services.public_form import (
    TOKEN_RE,
    FormContext,
    _checked_files,
    _submission,
    is_upload_of,
    link_expired,
    page_context,
    require_an_answer,
)

MODULE = "onboarding"
LINK_LIFETIME = timedelta(hours=2)
LINK_PATH = f"{API_PREFIX}/onboarding/public/manual-entries/"
REPLY_KINDS = ("reply", "other", "auto_reply")  # not a bounce or a forward request
OPEN_REPLIES_LIMIT = 100
REPLACED_NOTE = "replaced by a manual entry"
AFFIRMATION = "Entered by hand from the airport's reply; confirmed as the airport's answers"
MSG_USED = "These answers were already saved with this link."
MSG_STALE = "The airport's answers changed after this form was opened; open it again."
MSG_REQUEST_CLOSED = "The request is no longer awaiting the airport's answer; open the form again."
MSG_MISMATCH = "The account holder's name does not match; give the reason it is accepted."
INLINE_TYPES = reply_service.INLINE_TYPES
INBOUND_EMAILS = reply_service.INBOUND_EMAILS
ATTACHMENTS = reply_service.ATTACHMENTS
STORAGE_NUMBERS = {question.key: question.number for question in build_meta().questions}


@dataclass(frozen=True)
class EntryAccess:
    """What the link's person may do (checked again on every request): ``bank`` = ``bank.reveal``."""

    user: AuthUser
    actor: Actor
    bank: bool


# --- §21b.1 The link -------------------------------------------------------------------------------------------------


def _open_reply_conditions(airport_id: str) -> list[Any]:
    """B89: a reply whose answers are not taken in yet: matched to the airport, a reply (not a bounce or a forward
    request), its text still kept (the person reads it), and no answer set from it confirmed."""
    confirmed = (
        select(OnboardingAnswerSet.id)
        .where(
            OnboardingAnswerSet.inbound_email_id == OnboardingInboundEmail.id,
            OnboardingAnswerSet.status == "confirmed",
        )
        .exists()
    )
    return [
        OnboardingInboundEmail.match_status == "matched",
        OnboardingInboundEmail.matched_airport_id == airport_id,
        OnboardingInboundEmail.kind.in_(REPLY_KINDS),
        OnboardingInboundEmail.content_deleted_at.is_(None),
        ~confirmed,
    ]


def open_replies(session: Session, airport_id: str) -> list[OnboardingInboundEmail]:
    """§21b.1 the replies the answers can be copied from (``_open_reply_conditions``), newest first, at most 100;
    404 for an unknown or deleted airport."""
    airport = session.get(OnboardingAirport, airport_id)
    if airport is None or airport.deleted_at is not None:
        raise NotFound("airport not found")
    query = (
        select(OnboardingInboundEmail)
        .where(*_open_reply_conditions(airport.id))
        .order_by(OnboardingInboundEmail.received_at.desc(), OnboardingInboundEmail.id.desc())
        .limit(OPEN_REPLIES_LIMIT)
    )
    return list(session.scalars(query))


def awaiting_cycle(session: Session, airport_id: str) -> OnboardingCycle | None:
    """B90: the airport's open cycle while it is still ``awaiting_answer`` (no answer came in by any channel)."""
    cycle = open_cycle_of(session, airport_id)
    return cycle if cycle is not None and cycle.status == "awaiting_answer" else None


def _check_reply(session: Session, reply_id: str, airport_id: str, field: str) -> None:
    """422 unless the reply is one of the airport's open replies (``_open_reply_conditions``)."""
    query = select(OnboardingInboundEmail.id).where(
        OnboardingInboundEmail.id == reply_id, *_open_reply_conditions(airport_id)
    )
    if session.scalar(query) is None:
        raise invalid(field, "not a reply of this airport whose answers are still to be entered")


def create_link(
    session: Session,
    airport_id: str,
    inbound_email_id: str | None,
    cycle_id: str | None,
    user_id: str,
    public_base_url: str,
    now: datetime,
) -> tuple[str, datetime]:
    """§21b.1: 404 for an unknown or deleted airport; 422 for a reply that is not one of its open replies
    (``open_replies``: matched to it, a reply, its text kept, no answer set from it confirmed), or a cycle that is not
    its cycle awaiting an answer (``awaiting_cycle``, B90); the schema refuses both. A new link (the token only as its
    hash), valid for 2 hours; returns its URL and expiry."""
    airport = session.get(OnboardingAirport, airport_id)
    if airport is None or airport.deleted_at is not None:
        raise NotFound("airport not found")
    if inbound_email_id is not None:
        _check_reply(session, inbound_email_id, airport.id, "inboundEmailId")
    if cycle_id is not None:
        cycle = awaiting_cycle(session, airport.id)
        if cycle is None or cycle.id != cycle_id:
            raise invalid("cycleId", "not the cycle of this airport awaiting its answer")
    token = secrets.token_urlsafe(32)  # 43 characters of [A-Za-z0-9_-], as the form's tokens (TOKEN_RE)
    expires_at = now + LINK_LIFETIME
    session.add(
        OnboardingManualEntry(
            id=new_id(),
            airport_id=airport.id,
            token_hash=token_hash(token),
            user_id=user_id,
            based_on_answer_set_id=airport.current_answer_set_id,
            inbound_email_id=inbound_email_id,
            cycle_id=cycle_id,
            expires_at=expires_at,
            created_by=user_id,
            updated_by=user_id,
        )
    )
    session.flush()
    return f"{public_base_url.rstrip('/')}{LINK_PATH}{token}", expires_at


def find_entry(session: Session, token: str, now: datetime, *, for_update: bool = False) -> FormContext:
    """The link: 404 for a malformed (before hashing) or unknown token, or a deleted airport; 410 ``link_used`` once
    it was submitted, ``link_expired`` after 2 hours; 409 ``stale`` once another answer set is current, and
    ``request_closed`` once the cycle it answers is no longer awaiting an answer (B90). With ``for_update`` the
    airport is locked first (§3.6), then the link (the submit checks the cycle again under its lock)."""
    if not TOKEN_RE.fullmatch(token):
        raise NotFound("form not found")
    entry = session.scalar(select(OnboardingManualEntry).where(OnboardingManualEntry.token_hash == token_hash(token)))
    if entry is None:
        raise NotFound("form not found")
    if for_update:
        airport = lock_airport(session, entry.airport_id, deleted_ok=True)
        entry = session.get(OnboardingManualEntry, entry.id, with_for_update=True, populate_existing=True)
    else:
        airport = session.get(OnboardingAirport, entry.airport_id)
    if airport is None or airport.deleted_at is not None:
        raise NotFound("form not found")
    if entry.used_at is not None:
        raise HttpError(410, "link_used", MSG_USED)
    if entry.expires_at <= now:
        raise link_expired()
    if airport.current_answer_set_id != entry.based_on_answer_set_id:
        raise StaleRecord(MSG_STALE)
    if entry.cycle_id is not None:
        _check_cycle(entry, open_cycle_of(session, airport.id))
    return FormContext(None, airport, entry)


def _check_cycle(entry: OnboardingManualEntry, cycle: OnboardingCycle | None) -> OnboardingCycle:
    """409 ``request_closed`` unless ``cycle`` (the airport's open cycle) is the entry's and still awaits an answer."""
    if cycle is None or cycle.id != entry.cycle_id or cycle.status != "awaiting_answer":
        raise HttpError(409, "request_closed", MSG_REQUEST_CLOSED)
    return cycle


# --- The reply's files -----------------------------------------------------------------------------------------------


def reply_files(session: Session, entry: OnboardingManualEntry) -> list[tuple[OnboardingAttachment, CoreFile]]:
    """The reply's attachments the entry may take: still stored, and not part of a confirmed answer set (an
    attachment belongs to one set; one of a set waiting for review or rejected moves to the new set)."""
    if entry.inbound_email_id is None:
        return []
    rows = session.execute(
        select(OnboardingAttachment, CoreFile)
        .join(CoreFile, CoreFile.id == OnboardingAttachment.file_id)
        .outerjoin(OnboardingAnswerSet, OnboardingAnswerSet.id == OnboardingAttachment.answer_set_id)
        .where(
            OnboardingAttachment.inbound_email_id == entry.inbound_email_id,
            CoreFile.content_deleted_at.is_(None),
            (OnboardingAnswerSet.id.is_(None)) | (OnboardingAnswerSet.status != "confirmed"),
        )
        .order_by(OnboardingAttachment.created_at, OnboardingAttachment.id)
    ).all()
    return [(attachment, file) for attachment, file in rows]


def reply_file(session: Session, entry: OnboardingManualEntry, attachment_id: str) -> OnboardingAttachment:
    """One of ``reply_files`` (404 otherwise)."""
    for attachment, _ in reply_files(session, entry):
        if attachment.id == attachment_id:
            return attachment
    raise NotFound("file not found")


def upload_file(session: Session, form: FormContext, file_id: str) -> CoreFile:
    """An unused upload of this link, still stored (404 otherwise)."""
    file = session.get(CoreFile, file_id)
    used = session.scalar(select(OnboardingAttachment.id).where(OnboardingAttachment.file_id == file_id))
    if file is None or not is_upload_of(file, form.upload_id) or file.content_deleted_at is not None or used:
        raise NotFound("file not found")
    return file


def _question_options(bank: bool) -> list[dict[str, str]]:
    """The questions a reply file can be put under: ``1.1 Slot format``; with ``bank`` each bank question's accounts
    (``4.1 Cheque, account 2``)."""
    result = []
    for question in build_meta().questions:
        if not question.attachments:
            continue
        if question.bank_purpose is None:
            title = re.sub(r"\s*\([^)]*\)$", "", question.short_label)
            result.append({"value": question.key, "label": title})
        elif bank:
            for position in range(1, (question.max_accounts or 1) + 1):
                label = f"{question.number} Cheque, account {position}"
                result.append({"value": f"{question.key}:{position}", "label": label})
    return result


# --- §21b.2 The page -------------------------------------------------------------------------------------------------


def manual_page_context(
    session: Session, form: FormContext, access: EntryAccess, parent_origin: str | None
) -> dict[str, Any]:
    """§21.1's page for the person: their name, the reply, its files (a bank question's only with ``bank.reveal``),
    the request it answers (B90), whether bank details may change, and the accounts whose name mismatch still needs
    a reason."""
    entry = form.entry
    context = page_context(session, form)
    reply = session.get(OnboardingInboundEmail, entry.inbound_email_id) if entry.inbound_email_id else None
    options = _question_options(access.bank)
    labels = {option["value"]: option["label"] for option in options}
    files = []
    for attachment, file in reply_files(session, entry):
        key = attachment.question_key
        if reply_service.is_bank_question(key) and not access.bank:
            continue  # not shown; it keeps its question (§13.2: bank.reveal)
        value = f"{key}:{attachment.bank_position}" if key and attachment.bank_position is not None else key or ""
        kind = "pdf" if file.content_type == "application/pdf" else "image" if file.content_type in INLINE_TYPES else ""
        files.append(
            {
                "id": attachment.id,
                "name": file.original_filename,
                "size": file.size_bytes,
                "kind": kind,
                "value": value,
                # a bank question's file without an account (assigned in review before B78) keeps its question
                "value_label": labels.get(value) or (f"{STORAGE_NUMBERS.get(key, '')} Cheque".strip() if key else ""),
                "previewable": file.scan_status != "infected" and file.content_type in INLINE_TYPES,
            }
        )
    flagged = set()
    if entry.based_on_answer_set_id is not None:
        for account in live_accounts_of(session, entry.based_on_answer_set_id):
            if account.validation_status == "name_mismatch" and account.mismatch_ack_at is None:
                flagged.add(f"{account.purpose}:{account.position}")
    timezone = ZoneInfo(load_settings(session)["mailing.timezone"])
    cycle = session.get(OnboardingCycle, entry.cycle_id) if entry.cycle_id else None
    context["manual"] = {
        "by": access.user.display_name,
        "bank": access.bank,
        "parent_origin": parent_origin or "",
        "reply": (
            {
                "from": reply_service.mask_reply_token(reply.from_address) if reply.from_address else None,
                "subject": reply.subject,
                "received": reply.received_at.astimezone(timezone).strftime("%d %b %Y, %H:%M"),
            }
            if reply is not None
            else None
        ),
        "request": (
            {
                "revalidation": cycle.purpose == "revalidation",
                "number": cycle.cycle_number,
                "started": cycle.started_at.astimezone(timezone).strftime("%d %b %Y"),
            }
            if cycle is not None
            else None
        ),
        "files": files,
        "options": options,
        "flagged": sorted(flagged),
    }
    return context


# --- §21b.4 Submit ---------------------------------------------------------------------------------------------------


def _check_bank_unchanged(body: ManualSubmission, based_on_id: str | None, session: Session) -> None:
    """Without ``bank.reveal``: every current account sent as kept, nothing else (403 otherwise)."""
    current = {(a.purpose, a.position) for a in live_accounts_of(session, based_on_id)} if based_on_id else set()
    sent = set()
    for item in body.bank_accounts or []:
        if not item.keep_current:
            raise forbidden()
        sent.add((item.purpose, item.position))
    if sent != current:
        raise forbidden()


def _checked_reply_files(
    session: Session,
    entry: OnboardingManualEntry,
    items: Sequence[Any],
    accounts: set[tuple[str, int]],
    bank: bool,
) -> list[tuple[OnboardingAttachment, str | None, int | None]]:
    """Each ``attachmentId`` one of the reply's files (``reply_files``), each ``questionKey`` a question that takes
    attachments, ``position`` only for a bank question and of an account in this submission (422); a bank question
    needs ``bank.reveal`` (403). The files not sent keep their question (a position only while that account is
    sent). Returns every reply file with its question and position."""
    movable = {attachment.id: attachment for attachment, _ in reply_files(session, entry)}
    chosen: dict[str, tuple[str | None, int | None]] = {}
    for index, item in enumerate(items):
        path = f"replyFiles.{index}"
        attachment_id = str(item.attachment_id)
        if attachment_id not in movable:
            raise invalid(f"{path}.attachmentId", "not a file of the reply")
        key, position = item.question_key, item.position
        if key is not None and key not in reply_service.ATTACHMENT_QUESTIONS:
            raise invalid(f"{path}.questionKey", "this question takes no attachments")
        bank_question = reply_service.is_bank_question(key)
        if (bank_question or reply_service.is_bank_question(movable[attachment_id].question_key)) and not bank:
            raise forbidden()
        if position is not None:
            if not bank_question or not valid_bank_position(key, position):
                raise invalid(f"{path}.position", "only for a bank question")
            if (key, position) not in accounts:
                raise invalid(f"{path}.position", "no account at this position in the submission")
        chosen[attachment_id] = (key, position)
    result = []
    for attachment_id, attachment in movable.items():
        if attachment_id in chosen:
            key, position = chosen[attachment_id]
        else:
            key, position = attachment.question_key, attachment.bank_position
            if position is not None and (key, position) not in accounts:
                position = None
        result.append((attachment, key, position))
    return result


def _ack_errors(
    new_accounts: Mapping[tuple[str, int], OnboardingAnswerBankAccount], index_of: Mapping[tuple[str, int], int]
) -> None:
    """409 ``mismatch_ack_required``: the accounts in ``name_mismatch`` without an acknowledgement, by their path in
    the request (``bankAccounts.<index>``)."""
    missing = [
        {"field": f"bankAccounts.{index_of.get(position, 0)}", "message": MSG_MISMATCH}
        for position, account in sorted(new_accounts.items())
        if account.validation_status == "name_mismatch" and account.mismatch_ack_at is None
    ]
    if missing:
        raise HttpError(409, "mismatch_ack_required", answer_service.MSG_MISMATCH, missing)


def submit(
    session: Session,
    token: str,
    body: ManualSubmission,
    raw_payload: str,
    access: EntryAccess,
    settings: Mapping[str, Any],
    now: datetime,
) -> ManualEntrySaved:
    """§21b.4, one transaction and one ``admin_edit`` change set (the person, the affirmation as its reason). Lock
    order (§3.6): the airport, the link, the open cycle and the reply's pending sets' cycles, the reply, the sets.

    1. 422 without the affirmation or with nothing answered (B128); 409 ``wrong_state`` when the reply was moved to
       another airport, ``request_closed`` when the cycle the entry answers no longer awaits an answer (B90).
    2. The reply's answer sets waiting for review are rejected (``replaced by a manual entry``); the reply becomes
       ``answer_set_created`` (so the inbox reader does not parse it again) and ``reply`` when it was ``other`` /
       ``auto_reply``.
    3. The new set through ``create_answer_set`` (``admin_edit`` / ``manual``, the reply, its sender's address): the
       airport's whole answer as on the form (§21.4); parts sent ``admin`` / ``high``. Kept accounts keep their
       acknowledgement (as §11.9); an acknowledgement sent is stored; 409 ``mismatch_ack_required`` for one missing.
    4. The uploads as ``form_upload`` attachments; the reply's files moved to the set with their question.
    5. Confirmed (§11.5 steps 3 and 5-9), with the differences to the previous set (B5). The open cycle is closed
       when the answers are from a reply or for the cycle (B90: the set is linked to it); "not from an email" leaves
       it open.
    6. The link used."""
    form = find_entry(session, token, now, for_update=True)
    airport, entry = form.airport, form.entry
    if body.affirmed is not True:
        raise invalid("affirmed", "confirm that these are the airport's answers")
    open_cycle = open_cycle_of(session, airport.id, for_update=True)
    cycle = _check_cycle(entry, open_cycle) if entry.cycle_id is not None else None
    reply = None
    pending: list[OnboardingAnswerSet] = []
    if entry.inbound_email_id is not None:
        cycle_ids = session.scalars(
            select(OnboardingAnswerSet.cycle_id)
            .where(
                OnboardingAnswerSet.inbound_email_id == entry.inbound_email_id,
                OnboardingAnswerSet.status == "needs_review",
                OnboardingAnswerSet.cycle_id.is_not(None),
            )
            .order_by(OnboardingAnswerSet.cycle_id)
        ).all()
        for cycle_id in dict.fromkeys(cycle_ids):
            session.get(OnboardingCycle, cycle_id, with_for_update=True, populate_existing=True)
        reply = session.get(
            OnboardingInboundEmail, entry.inbound_email_id, with_for_update=True, populate_existing=True
        )
        if reply.match_status != "matched" or reply.matched_airport_id != airport.id:
            raise WrongState("The reply was moved to another airport; open the form again.")
        pending = list(
            session.scalars(
                select(OnboardingAnswerSet)
                .where(
                    OnboardingAnswerSet.inbound_email_id == reply.id,
                    OnboardingAnswerSet.status == "needs_review",
                )
                .order_by(OnboardingAnswerSet.created_at, OnboardingAnswerSet.id)
                .with_for_update()
            ).all()
        )
    based_on_id = entry.based_on_answer_set_id
    if not access.bank:
        _check_bank_unchanged(body, based_on_id, session)
        for reference in body.files or []:
            if reply_service.is_bank_question(reference.question_key):
                raise forbidden()
    submission = _submission(session, body, based_on_id, ADMIN_META)
    accounts = {(value.purpose, value.position) for value in submission.bank_accounts}
    uploads = _checked_files(session, form, body.files or [], accounts)
    moved = _checked_reply_files(session, entry, body.reply_files or [], accounts, access.bank)
    require_an_answer(submission, uploads + [item for item in moved if item[1] is not None])
    acks = {(item.purpose, item.position): item.reason for item in body.bank_mismatch_acks or []}
    for index, item in enumerate(body.bank_mismatch_acks or []):
        if (item.purpose, item.position) not in accounts:
            raise invalid(f"bankMismatchAcks.{index}.position", "no account at this position in the submission")

    answer_set_id = new_id()
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=access.actor,
        source="admin_edit",
        reason=AFFIRMATION,
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    user_id = access.user.user_id
    if reply is not None:
        for answer_set in pending:
            reject_answer_set(answer_set, REPLACED_NOTE, user_id, recorder)
            bump(answer_set)
        values: dict[str, Any] = {"processing_status": "answer_set_created"}
        if reply.kind in ("other", "auto_reply"):
            values["kind"] = "reply"
        label = f"{airport.icao_code}: reply"
        for name, value in values.items():
            recorder.changed(INBOUND_EMAILS, reply.id, label, name, getattr(reply, name), value)
            setattr(reply, name, value)
        reply.updated_by = user_id
        bump(reply)
    answer_set = create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=airport,
        submission=submission,
        channel="admin_edit",
        parse_method="manual",
        cycle=cycle,
        email_id=None,
        inbound_email=reply,
        submitted_at=now,
        submitted_by_email=reply.from_address if reply is not None else None,
        raw_payload=raw_payload,
        attachment_ids=[],
        recorder=recorder,
        settings=settings,
        now=now,
        created_by=user_id,
    )

    # Acknowledgements (as §11.9, B35): an account at a current account's position keeps its acknowledgement while
    # number, IFSC and holder name are unchanged; one sent is stored on the account at its position.
    based = {(a.purpose, a.position): a for a in live_accounts_of(session, based_on_id)} if based_on_id else {}
    new_accounts = {(row.purpose, row.position): row for row in live_accounts_of(session, answer_set.id)}
    label = f"{airport.icao_code}: answer set"
    for position, account in new_accounts.items():
        old = based.get(position)
        if old is not None and answer_service._same_identity(old, account):
            for name in ACK_FIELDS:
                setattr(account, name, getattr(old, name))
        if position in acks and account.validation_status == "name_mismatch" and account.mismatch_ack_at is None:
            answer_service._store_ack(recorder, answer_set, label, account, acks[position], now)
    session.flush()
    index_of = {(item.purpose, item.position): index for index, item in enumerate(body.bank_accounts or [])}
    _ack_errors(new_accounts, index_of)

    for file, question_key, position in uploads:
        session.add(
            OnboardingAttachment(
                id=new_id(),
                file_id=file.id,
                answer_set_id=answer_set.id,
                source="form_upload",
                question_key=question_key,
                bank_position=position,
                created_by=user_id,
                updated_by=user_id,
            )
        )
        file.delete_after = None
    file_label = f"{airport.icao_code}: attachment"
    for attachment, question_key, position in moved:
        attachment = session.get(OnboardingAttachment, attachment.id, with_for_update=True, populate_existing=True)
        for name, value in (
            ("answer_set_id", answer_set.id),
            ("question_key", question_key),
            ("bank_position", position),
        ):
            if getattr(attachment, name) != value:
                recorder.changed(ATTACHMENTS, attachment.id, file_label, name, getattr(attachment, name), value)
                setattr(attachment, name, value)
        attachment.updated_by = user_id
        bump(attachment)
    session.flush()

    bump(answer_set)
    close = cycle is not None or reply is not None
    version = answer_service._confirm(session, airport, answer_set, recorder, settings, now, close_open_cycle=close)
    differences_label = f"{airport.icao_code}: answers v{version}"
    if based_on_id is not None:
        recorder.diff(
            ANSWER_SETS,
            answer_set.id,
            differences_label,
            flatten(session, based_on_id),
            flatten(session, answer_set.id),
        )
    entry.used_at, entry.answer_set_id, entry.updated_by = now, answer_set.id, user_id
    session.flush()
    return ManualEntrySaved(answer_set_id=answer_set.id, reference=answer_set.id[:8].upper(), received_at=now)
