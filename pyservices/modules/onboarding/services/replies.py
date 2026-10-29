"""Files (PRD API §13) and replies (§14): attachments, inbound emails, the inbox state.

Downloads and body views write an ``access`` change set with one ``viewed`` row (§13.2, §14.3, §14.4); the actions
(§13.3, §14.5-§14.7) write one ``admin_edit`` change set each. Reads of records on a deleted airport need
``records.delete`` (404 otherwise), as everywhere else.
"""

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

import nh3
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.exceptions import FileContentDeleted, NotFound, WrongState
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError, Page
from pyservices.core.locking import bump, check_and_bump
from pyservices.core.models.core import CoreAiCall, CoreChangeSet, CoreFieldChange, CoreFile
from pyservices.core.storage import FileService
from pyservices.core.templates import html_to_text
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
    OnboardingInboxState,
)
from pyservices.modules.onboarding.schemas.common import AirportRef
from pyservices.modules.onboarding.schemas.files import Attachment, AttachmentAssign
from pyservices.modules.onboarding.schemas.replies import (
    AiCall,
    ForwardResult,
    InboxFolder,
    InboxList,
    ReplyAnswerSet,
    ReplyAssign,
    ReplyDetail,
    ReplyIgnored,
    ReplyListItem,
    ReplyWarning,
    SkippedAttachment,
)
from pyservices.modules.onboarding.services.airports import UserRefs, invalid, lock_airport
from pyservices.modules.onboarding.services.answers import reject_answer_set, valid_bank_position

MODULE = "onboarding"
ATTACHMENTS = "onboarding_attachments"
INBOUND_EMAILS = "onboarding_inbound_emails"
STORAGE = questions.CURRENT.QUESTION_STORAGE
BANK_QUESTIONS = frozenset(key for key, storage in STORAGE.items() if storage.bank_purpose is not None)
ATTACHMENT_QUESTIONS = frozenset(key for key, storage in STORAGE.items() if storage.attachments)
INLINE_TYPES = ("application/pdf", "image/png", "image/jpeg")
MATCH_STATUSES = ("matched", "unmatched", "ambiguous", "ignored")
PROCESSING_STATUSES = ("received", "parsed", "answer_set_created", "failed", "ignored")
KINDS = ("reply", "auto_reply", "bounce", "other")
DEFAULT_MATCH_STATUSES = ("unmatched", "ambiguous")
SORTS = ("-receivedAt", "receivedAt")
_REPLY_TOKEN_RE = re.compile(r"(\+onb-)[^@]*@", re.IGNORECASE)
MASKED_TOKEN = r"\1••••@"
# §14.3: no scripts, no event handlers (nh3 keeps only its safe attributes), no remote images; links get
# rel="noopener noreferrer".
SAFE_TAGS = frozenset(nh3.ALLOWED_TAGS) - {"img"}
LINK_REL = "noopener noreferrer"


# --- Shared loading --------------------------------------------------------------------------------------------------


def _label(icao: str | None, what: str) -> str:
    return f"{icao}: {what}" if icao else what


def _icao(session: Session, airport_id: str | None) -> str | None:
    if airport_id is None:
        return None
    return session.scalar(select(OnboardingAirport.icao_code).where(OnboardingAirport.id == airport_id))


def _hidden(session: Session, airport_id: str | None, can_see_deleted: bool) -> bool:
    """A record of a deleted airport is hidden from users without ``records.delete``."""
    if airport_id is None or can_see_deleted:
        return False
    return session.scalar(select(OnboardingAirport.deleted_at).where(OnboardingAirport.id == airport_id)) is not None


def newest_answer_set(session: Session, inbound_id: str, *, for_update: bool = False) -> OnboardingAnswerSet | None:
    """F15: the newest answer set created from the reply."""
    query = (
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.inbound_email_id == inbound_id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
        .limit(1)
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    return session.scalar(query)


# --- §13 Files -------------------------------------------------------------------------------------------------------


def attachment_view(session: Session, attachment: OnboardingAttachment) -> Attachment:
    """§4.8 ``Attachment``."""
    session.flush()
    file = session.get(CoreFile, attachment.file_id)
    return Attachment(
        id=attachment.id,
        original_filename=file.original_filename,
        content_type=file.content_type,
        size_bytes=file.size_bytes,
        scan_status=file.scan_status,
        source=attachment.source,
        question_key=attachment.question_key,
        bank_position=attachment.bank_position,
        answer_set_id=attachment.answer_set_id,
        inbound_email_id=attachment.inbound_email_id,
        delete_after=file.delete_after,
        content_deleted=file.content_deleted_at is not None,
        created_at=attachment.created_at,
        lock_version=attachment.lock_version,
    )


def attachment_airport_id(session: Session, attachment: OnboardingAttachment) -> str | None:
    """The airport of the attachment's answer set, else of its reply (when matched)."""
    if attachment.answer_set_id is not None:
        return session.scalar(
            select(OnboardingAnswerSet.airport_id).where(OnboardingAnswerSet.id == attachment.answer_set_id)
        )
    return session.scalar(
        select(OnboardingInboundEmail.matched_airport_id).where(
            OnboardingInboundEmail.id == attachment.inbound_email_id
        )
    )


def visible_attachment(session: Session, attachment_id: str, *, can_see_deleted: bool) -> OnboardingAttachment:
    attachment = session.get(OnboardingAttachment, attachment_id)
    if attachment is None or _hidden(session, attachment_airport_id(session, attachment), can_see_deleted):
        raise NotFound("attachment not found")
    return attachment


def is_bank_question(question_key: str | None) -> bool:
    """§4.6: the bank questions (4.1-4.3) — their attachments need ``bank.reveal`` to download (§13)."""
    return question_key in BANK_QUESTIONS


def download_attachment(
    session: Session, files: FileService, attachment: OnboardingAttachment, *, inline: bool, actor: Actor
) -> tuple[CoreFile, bytes]:
    """§13.2: 422 ``inline`` for a type other than PDF / PNG / JPEG; 409 ``infected``; 410 ``content_deleted``. The
    decrypted bytes; an ``access`` change set (timeline the airport when known) with ``viewed`` field ``download``."""
    file = session.get(CoreFile, attachment.file_id)
    if inline and file.content_type not in INLINE_TYPES:
        raise invalid("inline", "inline is allowed only for PDF, PNG and JPEG files")
    if file.scan_status == "infected":
        raise HttpError(409, "infected", "The file is infected.")
    data = files.read(file)  # FileContentDeleted → 410
    airport_id = attachment_airport_id(session, attachment)
    ChangeRecorder(
        session,
        module=MODULE,
        actor=actor,
        source="access",
        timeline=("airport", airport_id) if airport_id is not None else None,
    ).viewed(ATTACHMENTS, attachment.id, _label(_icao(session, airport_id), "attachment"), "download")
    session.flush()
    return file, data


def assign_attachment(
    session: Session, attachment_id: str, body: AttachmentAssign, actor: Actor
) -> OnboardingAttachment:
    """§13.3: the answer set must be ``needs_review`` (409 ``wrong_state``) and from the attachment's own reply (form
    uploads: the same set), else 422; ``questionKey`` a question key with attachments, or null; ``bankPosition``
    (B78) only with a bank question and a valid position for it. Sets the three columns,
    ``core_files.delete_after = NULL``; one change set."""
    attachment = session.get(OnboardingAttachment, attachment_id)
    if attachment is None:
        raise NotFound("attachment not found")
    if body.question_key is not None and body.question_key not in ATTACHMENT_QUESTIONS:
        raise invalid("questionKey", "not a question that takes attachments")
    if body.bank_position is not None and not (
        is_bank_question(body.question_key) and valid_bank_position(body.question_key, body.bank_position)
    ):
        raise invalid("bankPosition", "only for a bank question: 1-3 (1-10 for other_agency_fees)")
    answer_set_id = str(body.answer_set_id)
    airport_id = session.scalar(select(OnboardingAnswerSet.airport_id).where(OnboardingAnswerSet.id == answer_set_id))
    if airport_id is None:
        raise NotFound("answer set not found")
    # Lock order (§3.6): the airport, the answer set; then the attachment.
    airport = lock_airport(session, airport_id)
    answer_set = session.get(OnboardingAnswerSet, answer_set_id, with_for_update=True, populate_existing=True)
    attachment = session.get(OnboardingAttachment, attachment_id, with_for_update=True, populate_existing=True)
    check_and_bump(attachment, body.lock_version)
    if answer_set.status != "needs_review":
        raise WrongState("The answer set is not waiting for review.")
    same_owner = (
        answer_set.inbound_email_id == attachment.inbound_email_id
        if attachment.source == "email_attachment"
        else attachment.answer_set_id == answer_set.id
    )
    if not same_owner:
        raise invalid("answerSetId", "the answer set was not created from this attachment's reply or form")
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=actor,
        source="admin_edit",
        reason=body.reason,
        timeline=("airport", airport.id),
    )
    label = _label(airport.icao_code, "attachment")
    changes = (
        ("answer_set_id", answer_set.id),
        ("question_key", body.question_key),
        ("bank_position", body.bank_position),
    )
    for field, value in changes:
        recorder.changed(ATTACHMENTS, attachment.id, label, field, getattr(attachment, field), value)
        setattr(attachment, field, value)
    attachment.updated_by = actor.user_id
    session.get(CoreFile, attachment.file_id).delete_after = None  # in review (DB §8.15)
    session.flush()
    return attachment


# --- §14 Replies: views ----------------------------------------------------------------------------------------------


def mask_reply_token(address: str) -> str:
    """``desk+onb-<token>@…`` → ``desk+onb-••••@…`` (§4.8)."""
    return _REPLY_TOKEN_RE.sub(MASKED_TOKEN, address)


def reply_list_items(session: Session, rows: Sequence[OnboardingInboundEmail]) -> list[ReplyListItem]:
    session.flush()
    ids = [row.id for row in rows]
    airport_ids = {row.matched_airport_id for row in rows if row.matched_airport_id is not None}
    airports = {
        airport.id: AirportRef(id=airport.id, icao_code=airport.icao_code, name=airport.name)
        for airport in session.scalars(select(OnboardingAirport).where(OnboardingAirport.id.in_(airport_ids)))
    }
    counts = dict(
        session.execute(
            select(OnboardingAttachment.inbound_email_id, func.count())
            .where(OnboardingAttachment.inbound_email_id.in_(ids))
            .group_by(OnboardingAttachment.inbound_email_id)
        ).all()
    )
    newest: dict[str, str] = {}
    for inbound_id, set_id in session.execute(
        select(OnboardingAnswerSet.inbound_email_id, OnboardingAnswerSet.id)
        .where(OnboardingAnswerSet.inbound_email_id.in_(ids))
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
    ):
        newest.setdefault(inbound_id, set_id)
    return [
        ReplyListItem(
            id=row.id,
            received_at=row.received_at,
            kind=row.kind,
            from_address=row.from_address,
            from_name=row.from_name,
            subject=row.subject,
            match_status=row.match_status,
            matched_by=row.matched_by,
            airport=airports.get(row.matched_airport_id),
            matched_email_id=row.matched_email_id,
            processing_status=row.processing_status,
            answer_set_id=newest.get(row.id),
            attachment_count=counts.get(row.id, 0),
            content_deleted=row.content_deleted_at is not None,
        )
        for row in rows
    ]


def _ai_call(session: Session, ai_call_id: str | None) -> AiCall | None:
    call = session.get(CoreAiCall, ai_call_id) if ai_call_id is not None else None
    if call is None:
        return None
    cost = call.estimated_cost_usd
    return AiCall(
        provider=call.provider,
        model=call.model,
        status=call.status,
        input_tokens=call.input_tokens,
        output_tokens=call.output_tokens,
        estimated_cost_usd=round(float(cost), 6) if cost is not None else None,
    )


def _ignored(session: Session, row: OnboardingInboundEmail, users: UserRefs) -> ReplyIgnored | None:
    """B84: while the reply is ignored, the change set that ignored it (§14.6): the newest change of its
    ``match_status`` to ``ignored``. None when it is not ignored (assign undoes it) or no such change exists."""
    if row.match_status != "ignored":
        return None
    changes = session.execute(
        select(CoreFieldChange.new_value, CoreChangeSet)
        .join(CoreChangeSet, CoreChangeSet.id == CoreFieldChange.change_set_id)
        .where(
            CoreFieldChange.entity_type == INBOUND_EMAILS,
            CoreFieldChange.entity_id == row.id,
            CoreFieldChange.field == "match_status",
        )
        .order_by(CoreChangeSet.occurred_at.desc(), CoreFieldChange.id.desc())
    ).all()
    change_set = next((change_set for value, change_set in changes if value == "ignored"), None)
    if change_set is None:
        return None
    return ReplyIgnored(reason=change_set.reason, at=change_set.occurred_at, by=users(change_set.actor_user_id))


def reply_detail(session: Session, row: OnboardingInboundEmail, users: UserRefs) -> ReplyDetail:
    """§4.8 ``ReplyDetail``."""
    [item] = reply_list_items(session, [row])
    attachments = session.scalars(
        select(OnboardingAttachment)
        .where(OnboardingAttachment.inbound_email_id == row.id)
        .order_by(OnboardingAttachment.created_at, OnboardingAttachment.id)
    ).all()
    answer_sets = session.scalars(
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.inbound_email_id == row.id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
    ).all()
    return ReplyDetail(
        **item.model_dump(),
        to_addresses=[mask_reply_token(address) for address in row.to_addresses or []],
        cc_addresses=[mask_reply_token(address) for address in row.cc_addresses or []],
        message_id=row.message_id,
        in_reply_to=row.in_reply_to,
        folder=row.folder,
        matched_by_user=users(row.matched_by_user_id),
        processing_error=row.processing_error,
        parse_method=row.parse_method,
        rules_fields_found=row.rules_fields_found,
        ai_call=_ai_call(session, row.ai_call_id),
        attachments=[attachment_view(session, attachment) for attachment in attachments],
        skipped_attachments=[
            SkippedAttachment(filename=entry["filename"], size_bytes=entry["sizeBytes"], reason=entry["reason"])
            for entry in row.skipped_attachments or []
        ],
        answer_sets=[
            ReplyAnswerSet(id=answer_set.id, status=answer_set.status, created_at=answer_set.created_at)
            for answer_set in answer_sets
        ],
        forward_result=ForwardResult.model_validate(row.forward_result) if row.forward_result else None,
        ignored=_ignored(session, row, users),
        lock_version=row.lock_version,
    )


@dataclass(frozen=True)
class ReplyFilters:
    match_status: tuple[str, ...] = DEFAULT_MATCH_STATUSES
    processing_status: tuple[str, ...] | None = None
    kind: tuple[str, ...] | None = None
    airport_id: str | None = None
    from_address: str | None = None
    received_from: date | None = None
    received_to: date | None = None


def list_replies(
    session: Session,
    filters: ReplyFilters,
    sort: str,
    page: int,
    limit: int,
    *,
    can_see_deleted: bool,
    timezone: str,
) -> Page[ReplyListItem]:
    """§14.1; replies matched to a deleted airport only for users with ``records.delete``; tie-breaker ``id``."""
    table = OnboardingInboundEmail
    conditions: list[Any] = [table.match_status.in_(filters.match_status)]
    if filters.processing_status:
        conditions.append(table.processing_status.in_(filters.processing_status))
    if filters.kind:
        conditions.append(table.kind.in_(filters.kind))
    if filters.airport_id is not None:
        conditions.append(table.matched_airport_id == filters.airport_id)
    if filters.from_address is not None:
        conditions.append(table.from_normalized == filters.from_address.strip().lower())
    if filters.received_from is not None:
        conditions.append(table.received_at >= clock.day_bounds_utc(filters.received_from, timezone)[0])
    if filters.received_to is not None:
        conditions.append(table.received_at < clock.day_bounds_utc(filters.received_to, timezone)[1])
    if not can_see_deleted:
        deleted = select(OnboardingAirport.id).where(OnboardingAirport.deleted_at.is_not(None))
        conditions.append(table.matched_airport_id.is_(None) | table.matched_airport_id.not_in(deleted))
    total = session.scalar(select(func.count()).select_from(table).where(*conditions))
    order = table.received_at.desc() if sort.startswith("-") else table.received_at.asc()
    rows = session.scalars(
        select(table).where(*conditions).order_by(order, table.id).offset((page - 1) * limit).limit(limit)
    ).all()
    return Page[ReplyListItem].of(reply_list_items(session, rows), total=total, page=page, limit=limit)


def visible_reply(session: Session, reply_id: str, *, can_see_deleted: bool) -> OnboardingInboundEmail:
    row = session.get(OnboardingInboundEmail, reply_id)
    if row is None or _hidden(session, row.matched_airport_id, can_see_deleted):
        raise NotFound("reply not found")
    return row


def _decrypt(token: bytes | None) -> str | None:
    return None if token is None else crypto.get_crypto().decrypt_text(token)


def _record_access(session: Session, row: OnboardingInboundEmail, actor: Actor, field: str) -> None:
    airport_id = row.matched_airport_id
    ChangeRecorder(
        session,
        module=MODULE,
        actor=actor,
        source="access",
        timeline=("airport", airport_id) if airport_id is not None else None,
    ).viewed(INBOUND_EMAILS, row.id, _label(_icao(session, airport_id), "reply"), field)
    session.flush()


def sanitise_html(value: str) -> str:
    """§14.3: nh3 with no ``img`` (no remote images), no scripts or event handlers, links ``noopener noreferrer``."""
    return nh3.clean(value, tags=set(SAFE_TAGS), link_rel=LINK_REL)


def reply_body(session: Session, row: OnboardingInboundEmail, fmt: str, actor: Actor) -> str:
    """§14.3: the text body (else text from the HTML), or the sanitised HTML (a reply without HTML: its text in a
    ``<pre>`` block). 410 after retention. Logged as ``viewed`` field ``body``."""
    if row.content_deleted_at is not None:
        raise FileContentDeleted("the reply's content was deleted")
    text, html_body = _decrypt(row.text_body_enc), _decrypt(row.html_body_enc)
    if fmt == "html":
        content = sanitise_html(html_body) if html_body is not None else f"<pre>{html.escape(text or '')}</pre>"
    else:
        content = text if text is not None else html_to_text(html_body) if html_body is not None else ""
    _record_access(session, row, actor, "body")
    return content


def reply_raw(session: Session, files: FileService, row: OnboardingInboundEmail, actor: Actor) -> bytes:
    """§14.4: the decrypted ``.eml``; 410 after retention; logged as ``viewed`` field ``raw``."""
    if row.content_deleted_at is not None:
        raise FileContentDeleted("the reply's content was deleted")
    if row.raw_file_id is None:  # stored without its raw file (over 25 MiB)
        raise NotFound("the reply has no raw file")
    data = files.read(session.get(CoreFile, row.raw_file_id))
    _record_access(session, row, actor, "raw")
    return data


def inbox_folders(session: Session) -> InboxList:
    """§14.8."""
    rows = session.scalars(
        select(OnboardingInboxState).order_by(OnboardingInboxState.mailbox, OnboardingInboxState.folder)
    )
    return InboxList(
        items=[
            InboxFolder(
                mailbox=row.mailbox,
                folder=row.folder,
                last_checked_at=row.last_checked_at,
                last_success_at=row.last_success_at,
                consecutive_failures=row.consecutive_failures,
                last_error=row.last_error,
            )
            for row in rows
        ]
    )


# --- §14.5-§14.7 Actions ---------------------------------------------------------------------------------------------


def _lock_reply(
    session: Session, reply_id: str, extra_airport_id: str | None = None
) -> tuple[OnboardingInboundEmail, dict[str, OnboardingAirport]]:
    """Lock order (§3.6): the airports (the reply's and ``extra_airport_id``, by id), the newest answer set's cycle,
    then the reply ``FOR UPDATE``. The newest answer set is locked by the caller."""
    found = session.execute(
        select(OnboardingInboundEmail.matched_airport_id).where(OnboardingInboundEmail.id == reply_id)
    ).first()
    if found is None:
        raise NotFound("reply not found")
    current = found.matched_airport_id
    airports: dict[str, OnboardingAirport] = {}
    for airport_id in sorted({airport_id for airport_id in (current, extra_airport_id) if airport_id is not None}):
        airports[airport_id] = lock_airport(session, airport_id, deleted_ok=airport_id != extra_airport_id)
    newest = newest_answer_set(session, reply_id)
    if newest is not None and newest.cycle_id is not None:
        session.get(OnboardingCycle, newest.cycle_id, with_for_update=True, populate_existing=True)
    row = session.get(OnboardingInboundEmail, reply_id, with_for_update=True, populate_existing=True)
    return row, airports


def _change(recorder: ChangeRecorder, row: OnboardingInboundEmail, label: str, values: dict[str, Any]) -> None:
    for field, value in values.items():
        recorder.changed(INBOUND_EMAILS, row.id, label, field, getattr(row, field), value)
        setattr(row, field, value)


def _recorder(session: Session, actor: Actor, reason: str, airport_id: str | None, row_id: str) -> ChangeRecorder:
    return ChangeRecorder(
        session,
        module=MODULE,
        actor=actor,
        source="admin_edit",
        reason=reason,
        timeline=("airport", airport_id) if airport_id is not None else None,
        related=("inbound_email", row_id),
    )


def assign_reply(
    session: Session, reply_id: str, body: ReplyAssign, actor: Actor
) -> tuple[OnboardingInboundEmail, list[ReplyWarning]]:
    """§14.5 (one transaction): 404 unless the airport is live; 422 for an ``emailId`` of another airport; 409
    ``wrong_state`` for a bounce. The newest answer set from the reply: ``needs_review`` → rejected (``reply moved to
    <ICAO>``), ``confirmed`` → kept with a warning. The reply is matched by ``admin`` and ``received`` again with
    ``ai_call_id = NULL`` (B62, as reprocess: the new airport's parse records its own call); the inbox reader processes
    it on its next run."""
    airport_id = str(body.airport_id)
    if session.get(OnboardingAirport, airport_id) is None:
        raise NotFound("airport not found")
    row, airports = _lock_reply(session, reply_id, airport_id)
    airport = airports[airport_id]
    email_id = str(body.email_id) if body.email_id is not None else None
    if email_id is not None:
        email_airport = session.scalar(select(OnboardingEmail.airport_id).where(OnboardingEmail.id == email_id))
        if email_airport != airport.id:
            raise invalid("emailId", "the email does not belong to the airport")
    newest = newest_answer_set(session, row.id, for_update=True)
    check_and_bump(row, body.lock_version)
    if row.kind == "bounce":
        raise WrongState("A bounce cannot be assigned to an airport.")
    if row.kind == "forward_request":  # B66: it names colleagues, not answers
        raise WrongState("A forward request cannot be assigned to an airport.")
    recorder = _recorder(session, actor, body.reason, airport.id, row.id)
    warnings: list[ReplyWarning] = []
    if newest is not None and newest.status == "needs_review":
        reject_answer_set(newest, f"reply moved to {airport.icao_code}", actor.user_id, recorder)
        bump(newest)
    elif newest is not None and newest.status == "confirmed":
        warnings.append(
            ReplyWarning(code="confirmed_answer_set_stays", airport_id=newest.airport_id, answer_set_id=newest.id)
        )
    values: dict[str, Any] = {
        "match_status": "matched",
        "matched_by": "admin",
        "matched_by_user_id": actor.user_id,
        "matched_airport_id": airport.id,
        "matched_email_id": email_id,
    }
    if row.kind in ("other", "auto_reply"):
        values["kind"] = "reply"
    values |= {"processing_status": "received", "processing_error": None, "ai_call_id": None}
    _change(recorder, row, _label(airport.icao_code, "reply"), values)
    row.updated_by = actor.user_id
    session.flush()
    return row, warnings


def _answer_set_waits(newest: OnboardingAnswerSet | None) -> None:
    if newest is not None and newest.status == "needs_review":
        raise HttpError(409, "answer_set_exists", "An answer set from this reply is waiting for review.")


def ignore_reply(
    session: Session, reply_id: str, reason: str, lock_version: int, actor: Actor
) -> OnboardingInboundEmail:
    """§14.6: 409 ``answer_set_exists`` while the newest answer set is ``needs_review``; ``match_status`` and
    ``processing_status`` ``ignored``; one change set. Undone by assign."""
    row, _ = _lock_reply(session, reply_id)
    newest = newest_answer_set(session, row.id, for_update=True)
    check_and_bump(row, lock_version)
    _answer_set_waits(newest)
    recorder = _recorder(session, actor, reason, row.matched_airport_id, row.id)
    label = _label(_icao(session, row.matched_airport_id), "reply")
    _change(recorder, row, label, {"match_status": "ignored", "processing_status": "ignored"})
    row.updated_by = actor.user_id
    session.flush()
    return row


def reprocess_reply(
    session: Session, reply_id: str, kind: str | None, reason: str, lock_version: int, actor: Actor
) -> OnboardingInboundEmail:
    """§14.7: 409 ``answer_set_exists`` while the newest set is ``needs_review``; 410 ``content_deleted``; 409
    ``wrong_state`` when not matched. Sets ``kind`` (if given), ``processing_status='received'`` and ``ai_call_id =
    NULL`` (B42: the new parse records its own call; the old ``core_ai_calls`` row keeps its ``related`` reply)."""
    row, _ = _lock_reply(session, reply_id)
    newest = newest_answer_set(session, row.id, for_update=True)
    check_and_bump(row, lock_version)
    _answer_set_waits(newest)
    if row.content_deleted_at is not None:
        raise FileContentDeleted("the reply's content was deleted")
    if row.match_status != "matched":
        raise WrongState("Only a matched reply can be processed again.")
    recorder = _recorder(session, actor, reason, row.matched_airport_id, row.id)
    values: dict[str, Any] = {"kind": kind} if kind is not None else {}
    values["processing_status"] = "received"
    values["ai_call_id"] = None
    _change(recorder, row, _label(_icao(session, row.matched_airport_id), "reply"), values)
    row.updated_by = actor.user_id
    session.flush()
    return row
