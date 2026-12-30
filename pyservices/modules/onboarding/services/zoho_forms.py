"""Zoho Forms (B73, PRD API §21a): the webhook delivery, its mapping to an answer set, and the admin list and assign.

One delivery = one ``multipart/form-data`` POST from Zoho with the form's fields under our names (the hosted form's
field names of ``questions/v3.py``, e.g. ``gha_2_email``, ``bank_aai_ans_ifsc``) and the uploaded files as file parts.
Every delivery that passes the secret check is stored first (``onboarding_zoho_submissions``: the payload encrypted,
the files encrypted under ``zoho-submissions/<id>``), so nothing an airport sent is lost; then, in a savepoint, the
hidden ``ref`` field (the email's reply token, B73) is matched and the answer set created (``zoho_form`` / ``form``)
in the same transaction. A delivery whose ``ref`` matches nothing stays ``unmatched`` until a person assigns it to an
airport; an unexpected error leaves it ``failed`` (the error class only). A delivery repeated by Zoho ("re-push",
the same fields and files) is recognised by its ``entry_hash`` and changes nothing.

Mapping (``map_fields``, pure): the Zoho form is not pre-filled, so values are taken leniently as a reply's are
(§23.5 step 6): a value that breaks a §11.1 rule is left empty and marks its part ``low`` with a warning code (never
the value); unanswered questions get the current answers (carry-over, B13). Unknown field names are listed by name
only (their values stay in the encrypted payload, never in ``extra_answers``: D1 forbids bank data there).
"""

import hashlib
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session

from pyservices.core import crypto
from pyservices.core.crypto import LIMIT_BODY, token_hash
from pyservices.core.exceptions import FileContentDeleted, InvalidBankValue, NotFound, WrongState
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import Page
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.core.models.core import CoreFile
from pyservices.core.storage import PDF_OR_IMAGE, SIZE_LIMITS, FileService, attachment_type
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.jobs.parsing import carry_over, found_questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingZohoSubmission,
)
from pyservices.modules.onboarding.schemas.common import AirportRef
from pyservices.modules.onboarding.schemas.zoho_forms import ZohoAssign, ZohoFile, ZohoSubmissionItem
from pyservices.modules.onboarding.services import answers as answer_service
from pyservices.modules.onboarding.services.airports import lock_airport, open_cycle_of
from pyservices.modules.onboarding.services.answers import BankValue, ContactValue, Submission

logger = logging.getLogger(__name__)

MODULE = "onboarding"
CHANNEL = "zoho_form"
PARSE_METHOD = "form"
ATTACHMENT_SOURCE = "zoho_upload"
SUBMISSIONS = "onboarding_zoho_submissions"
AIRPORT = Actor(type="airport")  # B3: no name, email or user id
REPLACED_NOTE = "replaced by a newer submission"  # as the hosted form (A33)

SECRET_HEADER = "X-Zoho-Secret"
MAX_BODY = 26 * 1024 * 1024  # 4 files of 5 MiB + the fields; nginx allows the same on this path
MAX_FILES = 20
MAX_FIELDS = 500
MAX_FIELD_CHARS = 5000  # one text value; longer → treated as invalid (a Zoho multi-line field holds less)
RETENTION = timedelta(days=180)  # H4: the payload and unused files of a delivery
ATTACHMENT_LIMIT = SIZE_LIMITS["attachment"]

STATUSES = ("answer_set_created", "unmatched", "no_answers", "failed")  # ck_ozs_status
DEFAULT_STATUSES = ("unmatched", "failed")
ASSIGNABLE = ("unmatched", "failed")
SORTS = ("-receivedAt", "receivedAt")

REF_FIELD = "ref"
EMAIL_FIELD = "submitted_by_email"
IGNORED_FIELDS = frozenset({REF_FIELD, EMAIL_FIELD, "zoho_added_time"})  # read separately, or kept in the payload only
REF_RE = re.compile(r"^[0-9a-f]{20}$")  # the reply token (DB F3)
MATCHABLE_KINDS = ("request", "reminder", "forward", "answers_followup")  # B75: also a follow-up
LIVE_STATUSES = ("sent", "unknown")

FORM_META = {"source": "form", "confidence": "high"}
LOW_META = {"source": "form", "confidence": "low"}

STORAGE = questions.CURRENT.QUESTION_STORAGE
_ANSWER_TYPES = {answer.key: answer for storage in STORAGE.values() for answer in storage.answer_keys}
ATTACHMENT_QUESTIONS = frozenset(key for key, storage in STORAGE.items() if storage.attachments)
# Contact field names: ``<prefix>[_<n>]_<field>[_<n>]`` (one number at most; none = 1).
_CONTACT_RE = re.compile(
    r"^(?P<prefix>slot_request|slot_followup|aocc|atc|satco|security|gha|catering|mro)(?:_(?P<a>\d{1,2}))?"
    r"_(?P<field>name|person|email|phone)(?:_(?P<b>\d{1,2}))?$"
)
_CONTACT_CATEGORY = {"security": "security_org"}
_CONTACT_FIELDS = {"name": "organization_name", "person": "contact_person", "email": "email", "phone": "phone"}
# Bank field names: ``<purpose>[_<n>]_<field>``.
_BANK_RE = re.compile(
    r"^(?P<purpose>bank_aai_ans|bank_landing_parking_housing|other_agency_fees)(?:_(?P<n>\d{1,2}))?"
    r"_(?P<field>account_name|account_holder|bank_name|bank_branch|account_number|ifsc|billing_email|fee_description)$"
)
_BANK_FIELDS = {"account_name": "account_holder", "bank_name": "bank_branch"}
# File field names: ``<question key>_file[_<n>]``.
_FILE_RE = re.compile(r"^(?P<question>[a-z0-9_]+?)_file(?:_(?P<n>\d{1,2}))?$")
_YES = frozenset({"yes", "y", "true"})
_NO = frozenset({"no", "n", "false"})


# --- What arrived --------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReceivedFile:
    field: str
    filename: str
    data: bytes


@dataclass(frozen=True)
class Delivery:
    """One webhook POST: its text fields (a repeated name joined with ``", "``) and file parts."""

    fields: dict[str, str]
    files: list[ReceivedFile]


def entry_hash(delivery: Delivery) -> bytes:
    """SHA-256 over the sorted fields and each file's field, name and content hash: a re-push gives the same value."""
    parts = {
        "fields": sorted(delivery.fields.items()),
        "files": sorted((f.field, f.filename, hashlib.sha256(f.data).hexdigest()) for f in delivery.files),
    }
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).digest()


def payload_text(delivery: Delivery) -> str:
    """The raw payload kept (encrypted): every text field as received and the files by field, name and size."""
    files = [{"field": f.field, "filename": f.filename, "sizeBytes": len(f.data)} for f in delivery.files]
    return json.dumps({"fields": delivery.fields, "files": files}, ensure_ascii=False, sort_keys=True)


def _fields_of(payload: str) -> dict[str, str]:
    return dict(json.loads(payload)["fields"])


def file_question(field_name: str) -> str | None:
    """The question an uploaded file belongs to: ``<question key>_file`` of a question that takes attachments."""
    match = _FILE_RE.fullmatch(field_name)
    if match is None or match["question"] not in ATTACHMENT_QUESTIONS:
        return None
    return match["question"]


def file_bank_position(field_name: str) -> int | None:
    """B78: the account a bank question's file belongs to — ``_<n>`` of ``<question key>_file_<n>``, 1 without it;
    None for another question or a position the question does not have."""
    question = file_question(field_name)
    if question not in answer_service.MAX_ACCOUNTS:
        return None
    match = _FILE_RE.fullmatch(field_name)
    position = int(match["n"]) if match["n"] else 1
    return position if answer_service.valid_bank_position(question, position) else None


# --- Mapping (pure) ------------------------------------------------------------------------------------------------


@dataclass
class Mapped:
    """The submission (before carry-over), warning codes (never values) and the unknown field names."""

    submission: Submission
    warnings: list[str] = field(default_factory=list)
    unknown_fields: list[str] = field(default_factory=list)

    @property
    def found(self) -> int:
        return found_questions(self.submission)


def _slot(text: str | None) -> int:
    return int(text) if text is not None else 1


def _yes_no(value: str) -> bool | None:
    word = value.strip().lower()
    return True if word in _YES else False if word in _NO else None


class _Mapper:
    def __init__(self) -> None:
        self.submission = Submission()
        self.warnings: list[str] = []
        self.low: set[str] = set()

    def warn(self, code: str, meta_key: str | None = None) -> None:
        if code not in self.warnings:
            self.warnings.append(code)
        if meta_key is not None:
            self.low.add(meta_key)

    def answer(self, key: str, value: str) -> None:
        answer = _ANSWER_TYPES[key]
        if answer.type == "yes_no":
            parsed = _yes_no(value)
            if parsed is None:
                self.warn("yes_no_unrecognised", key)
                self.submission.field_meta[key] = dict(LOW_META)
                return
            self.submission.answers[key] = parsed
        elif answer.max_length is not None and len(value) > answer.max_length:
            self.warn("text_too_long", key)
            self.submission.field_meta[key] = dict(LOW_META)
            return
        else:
            self.submission.answers[key] = value
        self.submission.field_meta[key] = dict(FORM_META)

    def contacts(self, slots: Mapping[tuple[str, int], dict[str, str]]) -> None:
        order = answer_service.CONTACT_CATEGORIES.index
        for category, slot in sorted(slots, key=lambda item: (order(item[0]), item[1])):
            values = slots[(category, slot)]
            meta_key = f"contacts.{category}"
            contact = ContactValue()
            for name, limit in (("organization_name", answer_service.ORGANIZATION_MAX), ("contact_person", 150)):
                text = values.get(name)
                if text is not None and len(text) > limit:
                    self.warn("text_too_long", meta_key)
                    text = None
                setattr(contact, name, text)
            email = values.get("email")
            if email is not None and not answer_service.is_valid_email(email):
                self.warn("email_dropped", meta_key)
                email = None
            phone = values.get("phone")
            if phone is not None and not answer_service.is_valid_phone(phone):
                self.warn("phone_dropped", meta_key)
                phone = None
            contact.email, contact.phone = email, phone
            if answer_service.contact_rule_error(category, email, phone) is not None:
                self.warn("contact_dropped", meta_key)
                continue
            kept = self.submission.contacts.setdefault(category, [])
            if len(kept) >= answer_service.MAX_CONTACTS:
                self.warn("contact_limit", meta_key)
                continue
            kept.append(contact)
        for category in {category for category, _ in slots}:
            meta_key = f"contacts.{category}"
            if self.submission.contacts.get(category) or meta_key in self.low:
                self.submission.field_meta[meta_key] = dict(LOW_META if meta_key in self.low else FORM_META)

    def accounts(self, slots: Mapping[tuple[str, int], dict[str, str]]) -> None:
        for purpose in answer_service.BANK_PURPOSES:
            numbers = sorted(slot for p, slot in slots if p == purpose)
            limit = answer_service.MAX_ACCOUNTS[purpose]
            if len(numbers) > limit:
                self.warn("account_limit")
            for position, slot in enumerate(numbers[:limit], start=1):
                meta_key = f"bank.{purpose}.{position}"
                if len(numbers) > limit:
                    self.low.add(meta_key)
                self.submission.bank_accounts.append(self._account(purpose, position, slots[(purpose, slot)]))
                self.submission.field_meta[meta_key] = dict(LOW_META if meta_key in self.low else FORM_META)

    def _account(self, purpose: str, position: int, values: Mapping[str, str]) -> BankValue:
        """§23.5 step 6 rules: an invalid value is left empty and the account is ``low``."""
        meta_key = f"bank.{purpose}.{position}"
        value = BankValue(purpose=purpose, position=position)
        for name in ("account_holder", "bank_branch", "fee_description"):
            text = values.get(name)
            if text is not None and not answer_service.within_text_limit(text):
                self.warn("text_too_long", meta_key)
                text = None
            setattr(value, name, text)
        if "account_number" in values:
            try:
                value.account_number = answer_service.clean_account_number(values["account_number"])
            except InvalidBankValue:
                self.warn("bank_value_dropped", meta_key)
        if "ifsc" in values:
            try:
                value.ifsc = answer_service.clean_ifsc(values["ifsc"])
            except InvalidBankValue:
                self.warn("bank_value_dropped", meta_key)
        billing = values.get("billing_email")
        if billing is not None:
            if answer_service.is_valid_email(billing):
                value.billing_email = billing
            else:
                self.warn("email_dropped", meta_key)
        return value


def map_fields(fields: Mapping[str, str]) -> Mapped:
    """The Zoho fields as a submission (B73). Empty values are not answers; see the module docstring for the rules."""
    mapper = _Mapper()
    unknown: list[str] = []
    contacts: dict[tuple[str, int], dict[str, str]] = {}
    accounts: dict[tuple[str, int], dict[str, str]] = {}
    for name, raw in fields.items():
        value = raw.strip()
        if name in IGNORED_FIELDS or not value:
            continue
        if len(value) > MAX_FIELD_CHARS:
            mapper.warn("text_too_long")
            continue
        if name in _ANSWER_TYPES:
            mapper.answer(name, value)
        elif (contact := _CONTACT_RE.fullmatch(name)) is not None and not (contact["a"] and contact["b"]):
            category = _CONTACT_CATEGORY.get(contact["prefix"], contact["prefix"])
            slot = _slot(contact["a"] or contact["b"])
            contacts.setdefault((category, slot), {})[_CONTACT_FIELDS[contact["field"]]] = value
        elif (bank := _BANK_RE.fullmatch(name)) is not None and (
            bank["field"] != "fee_description" or bank["purpose"] == answer_service.FEE_DESCRIPTION_PURPOSE
        ):
            accounts.setdefault((bank["purpose"], _slot(bank["n"])), {})[
                _BANK_FIELDS.get(bank["field"], bank["field"])
            ] = value
        elif _FILE_RE.fullmatch(name) is None:  # an empty file input may arrive as text; it is not an answer
            unknown.append(name)
    mapper.contacts(contacts)
    mapper.accounts(accounts)
    if unknown:
        mapper.warn("unknown_fields")
    for key in mapper.low:
        if key in mapper.submission.field_meta:
            mapper.submission.field_meta[key] = dict(LOW_META)
    return Mapped(mapper.submission, mapper.warnings, sorted(unknown))


def submitted_by(fields: Mapping[str, str]) -> str | None:
    """``submitted_by_email`` when it is a valid address (§3.1 rule), else None."""
    value = fields.get(EMAIL_FIELD, "").strip()
    return value if value and answer_service.is_valid_email(value) else None


# --- Receiving -----------------------------------------------------------------------------------------------------


def _store_files(
    session: Session, files: FileService, submission_id: str, delivery: Delivery, now: datetime
) -> tuple[list[dict[str, Any]], list[str]]:
    """PDF, Word, Excel, PNG or JPEG by content (a cheque: no Word or Excel, B129), at most 5 MiB each (others are
    refused with a warning, never stored); stored encrypted under ``zoho-submissions/<id>`` and deleted after 180 days
    unless an answer set takes them."""
    stored: list[dict[str, Any]] = []
    warnings: list[str] = []
    for received in delivery.files:
        if not received.data:
            continue
        if len(received.data) > ATTACHMENT_LIMIT:
            warnings.append("file_too_large")
            continue
        question = file_question(received.field)
        content_type = attachment_type(received.data, received.filename)
        if content_type is None or (question in answer_service.BANK_PURPOSES and content_type not in PDF_OR_IMAGE):
            warnings.append("file_type_refused")
            continue
        row = files.save(
            module=MODULE,
            purpose="attachment",
            filename=received.filename or f"{received.field}.bin",
            data=received.data,
            key_folder=f"zoho-submissions/{submission_id}",
            delete_after=now + RETENTION,
        )
        if question is None:
            warnings.append("file_question_unknown")
        stored.append({"fileId": row.id, "questionKey": question, "bankPosition": file_bank_position(received.field)})
    return stored, sorted(set(warnings))


def _matched_email(session: Session, fields: Mapping[str, str]) -> tuple[OnboardingEmail | None, str | None]:
    """The email of the ``ref`` field (its reply token), or None and why: ``ref_missing``, ``ref_unknown`` or
    ``airport_deleted``. A malformed ``ref`` is refused before hashing."""
    ref = fields.get(REF_FIELD, "").strip().lower()
    if not ref:
        return None, "ref_missing"
    if not REF_RE.fullmatch(ref):
        return None, "ref_unknown"
    email = session.scalar(
        select(OnboardingEmail).where(
            OnboardingEmail.reply_token_hash == token_hash(ref),
            OnboardingEmail.kind.in_(MATCHABLE_KINDS),
            OnboardingEmail.status.in_(LIVE_STATUSES),
        )
    )
    if email is None:
        return None, "ref_unknown"
    airport = session.get(OnboardingAirport, email.airport_id)
    if airport is None or airport.deleted_at is not None:
        return None, "airport_deleted"
    return email, None


def _encrypt_payload(row: OnboardingZohoSubmission, payload: str) -> None:
    cipher = crypto.get_crypto()
    row.payload_enc = cipher.encrypt_text(payload, LIMIT_BODY)
    row.enc_key_id = cipher.current_key_id


def receive(
    session: Session, delivery: Delivery, files: FileService, settings: Mapping[str, Any], now: datetime
) -> str:
    """§21a.1: ``duplicate`` (a re-push: nothing written) or the stored delivery's status. The caller commits."""
    digest = entry_hash(delivery)
    if session.scalar(select(OnboardingZohoSubmission.id).where(OnboardingZohoSubmission.entry_hash == digest)):
        logger.info("zoho_submission_duplicate")
        return "duplicate"
    submission_id = new_id()
    payload = payload_text(delivery)
    mapped = map_fields(delivery.fields)
    stored, file_warnings = _store_files(session, files, submission_id, delivery, now)
    row = OnboardingZohoSubmission(
        id=submission_id,
        received_at=now,
        entry_hash=digest,
        status="unmatched",
        submitted_by_email=submitted_by(delivery.fields),
        files=stored or None,
        unknown_fields=mapped.unknown_fields or None,
        warnings=sorted(set(mapped.warnings + file_warnings)) or None,
        payload_delete_after=now + RETENTION,
    )
    _encrypt_payload(row, payload)
    session.add(row)
    session.flush()

    email, why = _matched_email(session, delivery.fields)
    if email is None:
        row.error = why
    else:
        try:
            with session.begin_nested():
                _create_from_ref(session, row, email, mapped, payload, settings, now)
        except Exception as exc:  # the delivery is kept; a person assigns it (§21a.4). The class only, never values.
            session.refresh(row)
            row.status = "failed"
            row.error = type(exc).__name__
            logger.exception("zoho_submission_failed", extra={"zoho_submission_id": row.id})
    session.flush()
    logger.info(
        "zoho_submission_received",
        extra={
            "zoho_submission_id": row.id,
            "status": row.status,
            "error": row.error,
            "files": len(stored),
            "unknown_fields": len(mapped.unknown_fields),
        },
    )
    return row.status


def _create_from_ref(
    session: Session,
    row: OnboardingZohoSubmission,
    email: OnboardingEmail,
    mapped: Mapped,
    payload: str,
    settings: Mapping[str, Any],
    now: datetime,
) -> None:
    """Lock order (§3.6): the airport, the email's cycle, the email; then ``_create`` locks the answer sets."""
    airport = lock_airport(session, email.airport_id)
    cycle = (
        session.get(OnboardingCycle, email.cycle_id, with_for_update=True, populate_existing=True)
        if email.cycle_id is not None
        else open_cycle_of(session, airport.id, for_update=True)
    )
    session.get(OnboardingEmail, email.id, with_for_update=True, populate_existing=True)
    answer_set_id = new_id()  # before the recorder (related)
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=AIRPORT,
        source="airport_submission",
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    row.matched_by = "ref"
    row.airport_id = airport.id
    row.email_id = email.id
    _create(session, row, airport, cycle, email.id, mapped, payload, answer_set_id, recorder, settings, now)


def _create(
    session: Session,
    row: OnboardingZohoSubmission,
    airport: OnboardingAirport,
    cycle: OnboardingCycle | None,
    email_id: str | None,
    mapped: Mapped,
    payload: str,
    answer_set_id: str,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
    user_id: str | None = None,
) -> None:
    """The answer set of a matched delivery, in the caller's transaction (it holds the airport, cycle and email
    locks): nothing found and no file → ``no_answers``; else earlier ``needs_review`` ``zoho_form`` sets of the airport
    rejected (``replaced by a newer submission``, as the hosted form, A33), carry-over (B13), ``create_answer_set``
    (``zoho_form`` / ``form``), the files as ``zoho_upload`` attachments; the payload then lives on the answer set
    only (the row's copy is removed)."""
    file_refs = row.files or []
    if mapped.found == 0 and not file_refs:
        row.status = "no_answers"
        return
    earlier = session.scalars(
        select(OnboardingAnswerSet)
        .where(
            OnboardingAnswerSet.airport_id == airport.id,
            OnboardingAnswerSet.status == "needs_review",
            OnboardingAnswerSet.channel == CHANNEL,
        )
        .order_by(OnboardingAnswerSet.created_at, OnboardingAnswerSet.id)
        .with_for_update()
    ).all()
    for answer_set in earlier:
        answer_service.reject_answer_set(answer_set, REPLACED_NOTE, user_id, recorder)
    current = answer_service.current_content(session, airport.current_answer_set_id)
    submission = carry_over(mapped.submission, current)
    answer_service.create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=airport,
        submission=submission,
        channel=CHANNEL,
        parse_method=PARSE_METHOD,
        cycle=cycle,
        email_id=email_id,
        inbound_email=None,
        submitted_at=row.received_at,
        submitted_by_email=row.submitted_by_email,
        raw_payload=payload,
        attachment_ids=[],
        recorder=recorder,
        settings=settings,
        now=now,
        created_by=user_id,
    )
    for ref in file_refs:
        file = session.get(CoreFile, ref["fileId"], with_for_update=True)
        if file is None or file.content_deleted_at is not None:
            continue
        session.add(
            OnboardingAttachment(
                id=new_id(),
                file_id=file.id,
                answer_set_id=answer_set_id,
                source=ATTACHMENT_SOURCE,
                question_key=ref["questionKey"],
                bank_position=ref.get("bankPosition"),  # B78; rows stored before 0006 have none
                created_by=user_id,
                updated_by=user_id,
            )
        )
        file.delete_after = None  # in review (DB §8.15)
    row.status = "answer_set_created"
    row.answer_set_id = answer_set_id
    row.error = None
    row.payload_enc = None  # kept on the answer set (raw_payload_enc) from here on
    row.enc_key_id = None
    row.payload_deleted_at = now
    session.flush()


# --- §21a.2 / §21a.3: list and detail ------------------------------------------------------------------------------


@dataclass(frozen=True)
class SubmissionFilters:
    status: tuple[str, ...] = DEFAULT_STATUSES
    airport_id: str | None = None


def _visible(can_see_deleted: bool) -> ColumnElement[bool]:
    """Rows of deleted airports only with ``records.delete`` (as replies, §7.3)."""
    if can_see_deleted:
        return OnboardingZohoSubmission.id.is_not(None)
    deleted = select(OnboardingAirport.id).where(
        OnboardingAirport.id == OnboardingZohoSubmission.airport_id, OnboardingAirport.deleted_at.is_not(None)
    )
    return or_(OnboardingZohoSubmission.airport_id.is_(None), ~deleted.exists())


def submission_items(
    session: Session, rows: Sequence[OnboardingZohoSubmission], users: Any
) -> list[ZohoSubmissionItem]:
    airport_ids = {row.airport_id for row in rows if row.airport_id is not None}
    airports = {
        airport.id: AirportRef(id=airport.id, icao_code=airport.icao_code, name=airport.name)
        for airport in session.scalars(select(OnboardingAirport).where(OnboardingAirport.id.in_(airport_ids)))
    }
    return [
        ZohoSubmissionItem(
            id=row.id,
            received_at=row.received_at,
            status=row.status,
            error=row.error,
            matched_by=row.matched_by,
            matched_by_user=users(row.matched_by_user_id),
            airport=airports.get(row.airport_id) if row.airport_id is not None else None,
            email_id=row.email_id,
            answer_set_id=row.answer_set_id,
            submitted_by_email=row.submitted_by_email,
            files=[
                ZohoFile(file_id=ref["fileId"], question_key=ref["questionKey"], bank_position=ref.get("bankPosition"))
                for ref in row.files or []
            ],
            unknown_fields=list(row.unknown_fields or []),
            warnings=list(row.warnings or []),
            payload_deleted=row.payload_enc is None,
            lock_version=row.lock_version,
        )
        for row in rows
    ]


def list_submissions(
    session: Session,
    filters: SubmissionFilters,
    sort: str,
    page: int,
    limit: int,
    *,
    can_see_deleted: bool,
    users: Any,
) -> Page[ZohoSubmissionItem]:
    """§21a.2: newest first by default; tie-breaker ``id``."""
    conditions = [OnboardingZohoSubmission.status.in_(filters.status), _visible(can_see_deleted)]
    if filters.airport_id is not None:
        conditions.append(OnboardingZohoSubmission.airport_id == filters.airport_id)
    total = session.scalar(select(func.count()).select_from(OnboardingZohoSubmission).where(*conditions))
    order = (
        (OnboardingZohoSubmission.received_at.desc(), OnboardingZohoSubmission.id)
        if sort == "-receivedAt"
        else (OnboardingZohoSubmission.received_at, OnboardingZohoSubmission.id)
    )
    rows = session.scalars(
        select(OnboardingZohoSubmission).where(*conditions).order_by(*order).offset((page - 1) * limit).limit(limit)
    ).all()
    return Page[ZohoSubmissionItem].of(submission_items(session, rows, users), total=total, page=page, limit=limit)


def visible_submission(session: Session, submission_id: str, *, can_see_deleted: bool) -> OnboardingZohoSubmission:
    row = session.scalar(
        select(OnboardingZohoSubmission).where(OnboardingZohoSubmission.id == submission_id, _visible(can_see_deleted))
    )
    if row is None:
        raise NotFound("Zoho submission not found")
    return row


# --- §21a.4: assign ------------------------------------------------------------------------------------------------


def assign(
    session: Session,
    submission_id: str,
    body: ZohoAssign,
    actor: Actor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingZohoSubmission:
    """§21a.4 (one transaction, one ``admin_edit`` change set with the reason): an ``unmatched`` or ``failed``
    delivery (409 ``wrong_state`` otherwise; 410 ``content_deleted`` once its payload is gone) becomes the airport's
    answer set exactly as a matched delivery does (§21a.1), with the airport's open cycle (if any) and no email. Lock
    order (§3.6): the airport, its open cycle, then the delivery."""
    airport_id = str(body.airport_id)
    if session.get(OnboardingAirport, airport_id) is None:
        raise NotFound("airport not found")
    if session.get(OnboardingZohoSubmission, submission_id) is None:
        raise NotFound("Zoho submission not found")
    airport = lock_airport(session, airport_id)
    cycle = open_cycle_of(session, airport.id, for_update=True)
    row = session.get(OnboardingZohoSubmission, submission_id, with_for_update=True, populate_existing=True)
    check_and_bump(row, body.lock_version)
    if row.status not in ASSIGNABLE:
        raise WrongState("Only an unmatched or failed Zoho submission can be assigned.")
    if row.payload_enc is None:
        raise FileContentDeleted("the submission's content was deleted")
    payload = crypto.get_crypto().decrypt_text(row.payload_enc)
    mapped = map_fields(_fields_of(payload))
    if mapped.found == 0 and not row.files:
        raise WrongState("The Zoho submission has no answers to assign.")
    answer_set_id = new_id()
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=actor,
        source="admin_edit",
        reason=body.reason,
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    before = {name: getattr(row, name) for name in ("status", "matched_by", "airport_id", "answer_set_id", "error")}
    row.matched_by = "admin"
    row.matched_by_user_id = actor.user_id
    row.airport_id = airport.id
    row.email_id = None
    _create(
        session,
        row,
        airport,
        cycle,
        None,
        mapped,
        payload,
        answer_set_id,
        recorder,
        settings,
        now,
        user_id=actor.user_id,
    )
    label = f"{airport.icao_code}: Zoho submission"
    for name, old in before.items():
        recorder.changed(SUBMISSIONS, row.id, label, name, old, getattr(row, name))
    row.updated_by = actor.user_id
    session.flush()
    return row
