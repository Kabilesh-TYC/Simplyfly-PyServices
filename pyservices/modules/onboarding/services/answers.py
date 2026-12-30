"""Answer sets (PRD API §11, §23.5).

- ``reject_answer_set`` (§11.6, B17, B26), built in MS2.
- MS5 (B32): the §11.1 value rules as plain functions (used by the reply parser now, by the §11 endpoints and the form
  later), the submission shapes, ``current_content`` (an airport's current set, for carry-over), and
  ``create_answer_set`` (§23.5 steps 1-5) shared by replies, the form and admin edits.
- MS6: the §11 endpoints -- the ``AnswerSet`` view and comparison (§4.5), the review queue, corrections (§11.4, B34),
  confirm (§11.5, B5), reject (§11.6) and admin edit (§11.9, B34).
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from pydantic.alias_generators import to_camel
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session, aliased, object_session

from pyservices.core import clock, crypto
from pyservices.core.crypto import LIMIT_BODY, LIMIT_EMAIL, LIMIT_NAME, LIMIT_SHORT, normalize_account_number
from pyservices.core.crypto import normalize_ifsc as _normalize_ifsc
from pyservices.core.exceptions import InvalidBankValue, NotFound, PlaintextTooLong, StaleRecord, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError, Page
from pyservices.core.ids import new_id
from pyservices.core.locking import bump, check_and_bump
from pyservices.core.models.core import CoreAiCall, CoreFile
from pyservices.core.validators import validate_email_address
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingBankValidation,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.answers import (
    AnswerComparison,
    AnswerItem,
    AnswerSet,
    AnswerSetDetail,
    AnswerSetFlags,
    AnswerSetItems,
    AnswerSetListItem,
    BankComparison,
    Comparison,
    Contact,
    ContactComparison,
    FieldMeta,
)
from pyservices.modules.onboarding.schemas.common import AirportRef
from pyservices.modules.onboarding.services.bank import bank_account_view, validate_on_arrival

ANSWER_SETS = "onboarding_answer_sets"
CYCLES = "onboarding_cycles"
REJECTED_FILE_RETENTION = timedelta(days=180)  # DB §8.15: +180 days again when the set is rejected
RAW_PAYLOAD_RETENTION = timedelta(days=180)  # DB §8.10: raw_payload_delete_after = submitted_at + 180 days

# --- §11.1 value rules (plain functions, B32) ------------------------------------------------------------------------

ANSWER_KEYS: tuple[str, ...] = tuple(
    answer.key for storage in questions.CURRENT.QUESTION_STORAGE.values() for answer in storage.answer_keys
)
TEXT_ANSWER_MAX = 500  # landing_parking_restrictions
CONTACT_CATEGORIES: tuple[str, ...] = tuple(
    category for storage in questions.CURRENT.QUESTION_STORAGE.values() for category in storage.contact_categories
)
MAX_CONTACTS = questions.CURRENT.MAX_CONTACTS_PER_CATEGORY  # 160 per category (B129)
ORGANIZATION_MAX = 200
CONTACT_PERSON_MAX = 150
BANK_PURPOSES: tuple[str, ...] = tuple(
    storage.bank_purpose for storage in questions.CURRENT.QUESTION_STORAGE.values() if storage.bank_purpose
)
MAX_ACCOUNTS: dict[str, int] = {
    storage.bank_purpose: storage.max_accounts
    for storage in questions.CURRENT.QUESTION_STORAGE.values()
    if storage.bank_purpose
}  # positions 1-3 for 4.1 / 4.2, 1-10 for 4.3 (B20)
FEE_DESCRIPTION_PURPOSE = "other_agency_fees"
TEXT_LIMIT_BYTES = 800  # names, bank & branch, fee description (UTF-8 bytes)
BANK_FIELDS = ("account_holder", "bank_branch", "account_number", "ifsc", "billing_email", "fee_description")
_PHONE_RE = re.compile(r"^\+?[0-9 ()\-]{6,19}$")
PHONE_MAX = 20


def is_valid_email(value: str) -> bool:
    """The email rule of §3.1 (B16): ASCII, at most 254 characters, one address."""
    try:
        validate_email_address(value)
    except ValueError:
        return False
    return True


def is_valid_phone(value: str) -> bool:
    """The phone rule of §3.1: ``^\\+?[0-9 ()\\-]{6,19}$``, at most 20 characters."""
    return len(value) <= PHONE_MAX and _PHONE_RE.fullmatch(value) is not None


def contact_rule_error(category: str, email: str | None, phone: str | None) -> str | None:
    """§11.1 contact rules: email or phone required; ``slot_request`` requires an email, ``slot_followup`` a phone.
    The fixed message, or None when the contact is valid."""
    if email is None and phone is None:
        return "email or phone required"
    if category == "slot_request" and email is None:
        return "email required"
    if category == "slot_followup" and phone is None:
        return "phone required"
    return None


def valid_bank_position(purpose: str, position: int) -> bool:
    """§11.1: 1-3 for ``bank_aai_ans`` / ``bank_landing_parking_housing``, 1-10 for ``other_agency_fees`` (B20)."""
    return purpose in MAX_ACCOUNTS and 1 <= position <= MAX_ACCOUNTS[purpose]


def within_text_limit(value: str) -> bool:
    """§11.1: names, bank & branch and fee descriptions are at most 800 UTF-8 bytes."""
    return len(value.encode("utf-8")) <= TEXT_LIMIT_BYTES


def clean_account_number(value: str) -> str:
    """§11.1 / DB §10.4: normalised, 1-20 characters; ``InvalidBankValue`` otherwise."""
    return normalize_account_number(value)


def clean_ifsc(value: str) -> str:
    """§11.1 / DB §10.4: normalised and valid; ``InvalidBankValue`` otherwise."""
    return _normalize_ifsc(value)


# --- Submission shapes ----------------------------------------------------------------------------------------------


@dataclass
class ContactValue:
    organization_name: str | None = None
    contact_person: str | None = None
    email: str | None = None
    phone: str | None = None


@dataclass
class BankValue:
    """One account: plaintext values (already normalised and checked), or ``copy_of`` = an existing account whose
    encrypted values and HMAC are copied (carry-over B13, ``keepCurrent``)."""

    purpose: str
    position: int
    account_holder: str | None = None
    bank_branch: str | None = None
    account_number: str | None = None
    ifsc: str | None = None
    billing_email: str | None = None
    fee_description: str | None = None
    copy_of: OnboardingAnswerBankAccount | None = None


@dataclass
class Submission:
    """The content of a new answer set: the 9 answer keys, contacts per category (positions = list order), bank
    accounts, ``field_meta`` (DB §8.10) and ``extra_answers``."""

    answers: dict[str, bool | str | None] = field(default_factory=lambda: dict.fromkeys(ANSWER_KEYS))
    contacts: dict[str, list[ContactValue]] = field(default_factory=dict)
    bank_accounts: list[BankValue] = field(default_factory=list)
    field_meta: dict[str, dict[str, str]] = field(default_factory=dict)
    extra_answers: dict[str, Any] | None = None


@dataclass(frozen=True)
class CurrentContent:
    """An airport's current answer set, for carry-over (B13): answers, contacts and its live bank accounts."""

    answer_set_id: str
    answers: dict[str, bool | str | None]
    contacts: dict[str, list[ContactValue]]
    bank_accounts: list[OnboardingAnswerBankAccount]


def current_content(session: Session, answer_set_id: str | None) -> CurrentContent | None:
    """The content of ``answer_set_id`` (the airport's current set), or None."""
    if answer_set_id is None:
        return None
    row = session.get(OnboardingAnswer, answer_set_id)
    answers = {key: getattr(row, key) if row is not None else None for key in ANSWER_KEYS}
    contacts: dict[str, list[ContactValue]] = {}
    for contact in session.scalars(
        select(OnboardingAnswerContact)
        .where(OnboardingAnswerContact.answer_set_id == answer_set_id)
        .order_by(OnboardingAnswerContact.category, OnboardingAnswerContact.position)
    ):
        contacts.setdefault(contact.category, []).append(
            ContactValue(contact.organization_name, contact.contact_person, contact.email, contact.phone)
        )
    accounts = list(
        session.scalars(
            select(OnboardingAnswerBankAccount)
            .where(
                OnboardingAnswerBankAccount.answer_set_id == answer_set_id,
                OnboardingAnswerBankAccount.removed_at.is_(None),
            )
            .order_by(OnboardingAnswerBankAccount.purpose, OnboardingAnswerBankAccount.position)
        )
    )
    return CurrentContent(answer_set_id, answers, contacts, accounts)


# --- create_answer_set (§23.5) ---------------------------------------------------------------------------------------


def _low(field_meta: dict[str, dict[str, str]], key: str, source: str) -> None:
    field_meta[key] = {"source": field_meta.get(key, {}).get("source", source), "confidence": "low"}


def _encrypt(value: str | None, limit: int) -> bytes | None:
    """None for a missing value; ``PlaintextTooLong`` over the limit (the caller leaves the field empty)."""
    return None if value is None else crypto.get_crypto().encrypt_text(value, limit)


_LIMITS = {
    "account_holder": LIMIT_NAME,
    "bank_branch": LIMIT_NAME,
    "account_number": LIMIT_SHORT,
    "ifsc": LIMIT_SHORT,
    "billing_email": LIMIT_EMAIL,
    "fee_description": LIMIT_NAME,
}


def _bank_row(
    answer_set_id: str, value: BankValue, field_meta: dict[str, dict[str, str]], source: str
) -> tuple[OnboardingAnswerBankAccount, dict[str, str]]:
    """The account row and its plaintext values (for the history and the validation chain)."""
    cipher = crypto.get_crypto()
    row = OnboardingAnswerBankAccount(
        id=new_id(), answer_set_id=answer_set_id, purpose=value.purpose, position=value.position
    )
    plain: dict[str, str] = {}
    if value.copy_of is not None:  # encrypted values, key ids and HMAC copied as they are
        source_row = value.copy_of
        for name in BANK_FIELDS:
            token = getattr(source_row, f"{name}_enc")
            setattr(row, f"{name}_enc", token)
            if token is not None:
                plain[name] = cipher.decrypt_text(token)
        row.account_hmac, row.hmac_key_id = source_row.account_hmac, source_row.hmac_key_id
        row.enc_key_id = source_row.enc_key_id
        return row, plain
    meta_key = f"bank.{value.purpose}.{value.position}"
    for name in BANK_FIELDS:
        text = getattr(value, name)
        try:
            token = _encrypt(text, _LIMITS[name])
        except PlaintextTooLong:  # §23.5 step 1: over-limit → empty + low
            token = None
            _low(field_meta, meta_key, source)
        setattr(row, f"{name}_enc", token)
        if token is not None:
            plain[name] = text
    if "account_number" in plain and "ifsc" in plain:
        hmac = crypto.get_hmac()
        row.account_hmac = hmac.account(plain["ifsc"], plain["account_number"])
        row.hmac_key_id = hmac.current_key_id
    row.enc_key_id = cipher.current_key_id
    return row, plain


def _history_values(submission: Submission, plain_accounts: Sequence[tuple[BankValue, dict[str, str]]]) -> dict:
    """DB §10.6 rule 7 paths of the new set's content (``added`` writes the values that are not None)."""
    values: dict[str, Any] = {f"answers.{key}": value for key, value in submission.answers.items()}
    for category, contacts in submission.contacts.items():
        for position, contact in enumerate(contacts, start=1):
            for name in ("organization_name", "contact_person", "email", "phone"):
                values[f"contacts.{category}.{position}.{name}"] = getattr(contact, name)
    for value, plain in plain_accounts:
        for name, text in plain.items():
            values[f"bank.{value.purpose}.{value.position}.{name}"] = text
    for key, item in (submission.extra_answers or {}).items():
        values[f"extra_answers.{key}"] = item
    return values


def create_answer_set(
    session: Session,
    *,
    answer_set_id: str,
    airport: OnboardingAirport,
    submission: Submission,
    channel: str,
    parse_method: str,
    cycle: OnboardingCycle | None,
    email_id: str | None,
    inbound_email: OnboardingInboundEmail | None,
    submitted_at: datetime,
    submitted_by_email: str | None,
    raw_payload: str | None,
    attachment_ids: Sequence[str],
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
    created_by: str | None = None,
) -> OnboardingAnswerSet:
    """§23.5 ``create_answer_set``, shared by replies, the form and admin edits. The caller holds the locks in the §3.6
    order (airport, cycle, emails, answer sets), generated ``answer_set_id`` before building ``recorder`` (related
    ``("answer_set", id)``), and commits.

    1. The set (``needs_review``, ``questionnaire_version`` = CURRENT, ``based_on_answer_set_id`` = the airport's
       current set, raw payload encrypted, deleted after ``submitted_at`` + 180 d), its ``onboarding_answers`` row,
       contacts and bank accounts (each field encrypted; over-limit → empty + ``low``; HMAC when number and IFSC
       are present). For a reply, the reply's ``matched_airport_id`` must be the airport (``ValueError``, B17).
    2. The cycle, when open and ``awaiting_answer`` → ``answer_received``.
    3. The linked attachments: ``answer_set_id`` set, ``core_files.delete_after = NULL``.
    4. The bank validation chain (§23.7 step 1).
    5. ``added`` rows (rule 7 paths) into ``recorder``; the cycle change and carry-overs go into it too.
    """
    if inbound_email is not None and inbound_email.matched_airport_id != airport.id:
        raise ValueError("the reply is matched to another airport")
    cipher = crypto.get_crypto()
    field_meta = {key: dict(meta) for key, meta in submission.field_meta.items()}
    source = {"email_reply": "rules", "hosted_form": "form", "admin_edit": "admin", "zoho_form": "form"}.get(
        channel, "rules"
    )
    based_on = airport.current_answer_set_id
    answer_set = OnboardingAnswerSet(
        id=answer_set_id,
        airport_id=airport.id,
        cycle_id=cycle.id if cycle is not None else None,
        email_id=email_id,
        inbound_email_id=inbound_email.id if inbound_email is not None else None,
        based_on_answer_set_id=based_on,
        questionnaire_version=questions.CURRENT.QUESTIONNAIRE_VERSION,
        channel=channel,
        parse_method=parse_method,
        status="needs_review",
        submitted_at=submitted_at,
        submitted_by_email=submitted_by_email,
        extra_answers=submission.extra_answers,
        created_by=created_by,
        updated_by=created_by,
    )
    if raw_payload is not None:
        answer_set.raw_payload_enc = cipher.encrypt_text(raw_payload, LIMIT_BODY)
        answer_set.raw_payload_delete_after = submitted_at + RAW_PAYLOAD_RETENTION
        answer_set.enc_key_id = cipher.current_key_id
    session.add(answer_set)
    session.flush()
    session.add(OnboardingAnswer(answer_set_id=answer_set.id, **submission.answers))
    for category, contacts in submission.contacts.items():
        for position, contact in enumerate(contacts, start=1):
            session.add(
                OnboardingAnswerContact(
                    id=new_id(),
                    answer_set_id=answer_set.id,
                    category=category,
                    position=position,
                    organization_name=contact.organization_name,
                    contact_person=contact.contact_person,
                    email=contact.email,
                    phone=contact.phone,
                )
            )
    accounts: list[tuple[BankValue, OnboardingAnswerBankAccount, dict[str, str]]] = []
    for value in submission.bank_accounts:
        row, plain = _bank_row(answer_set.id, value, field_meta, source)
        session.add(row)
        accounts.append((value, row, plain))
    answer_set.field_meta = field_meta or None
    session.flush()

    label = f"{airport.icao_code}: answer set"
    recorder.added(ANSWER_SETS, answer_set.id, label, _history_values(submission, [(v, p) for v, _, p in accounts]))

    # 2. The cycle.
    if cycle is not None and cycle.status == "awaiting_answer":
        cycle_label = f"{airport.icao_code}: cycle {cycle.cycle_number}"
        recorder.changed(CYCLES, cycle.id, cycle_label, "status", cycle.status, "answer_received")
        cycle.status = "answer_received"
        cycle.updated_by = created_by

    # 3. Attachments.
    if attachment_ids:
        linked = select(OnboardingAttachment).where(OnboardingAttachment.id.in_(attachment_ids))
        for attachment in session.scalars(linked):
            attachment.answer_set_id = answer_set.id
            attachment.updated_by = created_by
        files = select(OnboardingAttachment.file_id).where(OnboardingAttachment.id.in_(attachment_ids))
        for file in session.scalars(select(CoreFile).where(CoreFile.id.in_(files))):
            file.delete_after = None
    session.flush()

    # 4. Bank validation chain.
    for _, row, plain in accounts:
        validate_on_arrival(
            session,
            row,
            holder=plain.get("account_holder"),
            airport_id=airport.id,
            based_on_id=based_on,
            settings=settings,
            crypto=cipher,
            recorder=recorder,
            label=label,
            now=now,
        )
    session.flush()
    return answer_set


# --- §11.6 ---------------------------------------------------------------------------------------------------------


def reject_answer_set(
    answer_set: OnboardingAnswerSet,
    note: str,
    reviewer_user_id: str | None,
    recorder: ChangeRecorder,
) -> None:
    """§11.6: the one rejection helper (the reject endpoint, airport delete §7.6, reply reassignment §14.5, a newer
    form submission §21.4).

    - status ``rejected``, ``review_note = note``, reviewer (``reviewed_by_user_id``, ``reviewed_at = now``);
    - the set's cycle goes back to ``awaiting_answer`` when it was ``answer_received`` **and no other ``needs_review``
      set of that cycle remains** (B17);
    - the set's attachments: ``core_files.delete_after = now + 180 days``.

    Each change is recorded in ``recorder`` (the caller's change set). Only a ``needs_review`` set can be rejected
    (``WrongState`` otherwise). The caller holds the locks in the §3.6 order (airport, cycle, emails, answer sets),
    checks and bumps the set's ``lock_version`` when a person sent one, and commits.
    """
    if answer_set.status != "needs_review":
        raise WrongState("Only an answer set that needs review can be rejected.")
    session = object_session(answer_set)
    now = clock.utcnow()
    icao = session.scalar(select(OnboardingAirport.icao_code).where(OnboardingAirport.id == answer_set.airport_id))
    label = f"{icao}: answer set"
    for field_name, value in (
        ("status", "rejected"),
        ("review_note", note),
        ("reviewed_by_user_id", reviewer_user_id),
    ):
        recorder.changed(ANSWER_SETS, answer_set.id, label, field_name, getattr(answer_set, field_name), value)
        setattr(answer_set, field_name, value)
    answer_set.reviewed_at = now
    answer_set.updated_by = reviewer_user_id
    session.flush()

    if answer_set.cycle_id is not None:
        cycle = session.get(OnboardingCycle, answer_set.cycle_id)
        others_waiting = session.scalar(
            select(func.count()).where(
                OnboardingAnswerSet.cycle_id == cycle.id,
                OnboardingAnswerSet.status == "needs_review",
                OnboardingAnswerSet.id != answer_set.id,
            )
        )
        if cycle.status == "answer_received" and others_waiting == 0:
            recorder.changed(
                CYCLES, cycle.id, f"{icao}: cycle {cycle.cycle_number}", "status", cycle.status, "awaiting_answer"
            )
            cycle.status = "awaiting_answer"
            cycle.updated_by = reviewer_user_id

    file_ids = select(OnboardingAttachment.file_id).where(OnboardingAttachment.answer_set_id == answer_set.id)
    for file in session.scalars(select(CoreFile).where(CoreFile.id.in_(file_ids))):
        file.delete_after = now + REJECTED_FILE_RETENTION
    session.flush()


# --- §11 Answers and review (MS6) ------------------------------------------------------------------------------------
#
# services/airports.py and services/replies.py import this module (reject_answer_set), so their helpers are imported
# inside the functions below.

AIRPORTS = "onboarding_airports"
STATUSES = ("needs_review", "confirmed", "rejected")  # ck_oas_status
CHANNELS = ("hosted_form", "email_reply", "admin_edit", "zoho_form")  # ck_oas_channel (zoho_form: B73)
PARSE_METHODS = ("form", "rules", "rules_ai", "manual")  # ck_oas_parse_method
SORTS = ("submittedAt", "-submittedAt", "createdAt", "-createdAt")
WARNING_STATUSES = ("invalid", "name_mismatch", "error")  # §4.5 bankWarnings
PENDING_STATUSES = ("queued", "pending")  # §4.5 bankValidationPending
CONTACT_FIELDS = ("organization_name", "contact_person", "email", "phone")
COMPARED_BANK_FIELDS = dict(
    zip(
        BANK_FIELDS,
        ("accountHolder", "bankBranch", "accountNumber", "ifsc", "billingEmail", "feeDescription"),
        strict=True,
    )
)
STEP_ONE_FIELDS = ("account_number", "ifsc", "account_holder")  # B14 / B34: a change re-runs §23.7 step 1
ACK_FIELDS = ("mismatch_ack_by_user_id", "mismatch_ack_at", "mismatch_ack_reason")
ADMIN_META = {"source": "admin", "confidence": "high"}
_CATEGORY_ORDER = {category: index for index, category in enumerate(CONTACT_CATEGORIES)}
_PURPOSE_ORDER = {purpose: index for index, purpose in enumerate(BANK_PURPOSES)}
MSG_MISMATCH = "A bank account with a name mismatch needs an acknowledgement."
MSG_DATA_CHANGED = "The airport's answers changed since this set arrived; acknowledge it to confirm."
MSG_NO_CURRENT = "The airport has no confirmed answers."


def _invalid(field_path: str, message: str) -> Exception:
    from pyservices.modules.onboarding.services.airports import invalid

    return invalid(field_path, message)


# --- Reading a set's content --------------------------------------------------------------------------------------


def contacts_of(session: Session, answer_set_id: str) -> list[OnboardingAnswerContact]:
    """The set's contacts by category (order of §4.6), then position."""
    rows = session.scalars(
        select(OnboardingAnswerContact).where(OnboardingAnswerContact.answer_set_id == answer_set_id)
    ).all()
    return sorted(rows, key=lambda row: (_CATEGORY_ORDER.get(row.category, 99), row.position))


def live_accounts_of(session: Session, answer_set_id: str) -> list[OnboardingAnswerBankAccount]:
    """The set's live bank accounts (DB §8.13: "accounts of a set" = live accounts) by purpose (order of §4.6), then
    position."""
    rows = session.scalars(
        select(OnboardingAnswerBankAccount).where(
            OnboardingAnswerBankAccount.answer_set_id == answer_set_id,
            OnboardingAnswerBankAccount.removed_at.is_(None),
        )
    ).all()
    return sorted(rows, key=lambda row: (_PURPOSE_ORDER.get(row.purpose, 99), row.position))


EARLIER_DEPTH = 50  # B78, B121: how many sets back an unchanged account's cheque or a kept document is looked for
# B121: the questions whose files are the airport's documents (no account), with the yes / no answer they belong to.
DOCUMENT_ANSWERS = {
    key: storage.answer_keys[0].key
    for key, storage in questions.CURRENT.QUESTION_STORAGE.items()
    if storage.attachments and storage.bank_purpose is None
}


def question_files(session: Session, answer_set_id: str, question_key: str) -> list[OnboardingAttachment]:
    """The set's own files of a question, oldest first."""
    return list(
        session.scalars(
            select(OnboardingAttachment)
            .where(
                OnboardingAttachment.answer_set_id == answer_set_id,
                OnboardingAttachment.question_key == question_key,
            )
            .order_by(OnboardingAttachment.created_at, OnboardingAttachment.id)
        )
    )


def kept_documents(session: Session, answer_set: OnboardingAnswerSet) -> list[OnboardingAttachment]:
    """B121: the documents (slot format) kept from an earlier confirmed version. For each document question answered
    Yes without a file of the set's own: the confirmed versions before it, newest first; the first one with files gives
    them, and one without files whose answer is not Yes ends the search (the document was given up there)."""
    if answer_set.status == "confirmed":
        last = answer_set.version_number - 1
    else:  # in review: up to the current version; rejected: up to the one it was based on
        last_id = answer_set.based_on_answer_set_id
        if answer_set.status == "needs_review":
            last_id = session.scalar(
                select(OnboardingAirport.current_answer_set_id).where(OnboardingAirport.id == answer_set.airport_id)
            )
        last = session.scalar(select(OnboardingAnswerSet.version_number).where(OnboardingAnswerSet.id == last_id)) or 0
    own_answers = session.get(OnboardingAnswer, answer_set.id)
    found: list[OnboardingAttachment] = []
    for question_key, answer_key in DOCUMENT_ANSWERS.items():
        if getattr(own_answers, answer_key, None) is not True or question_files(session, answer_set.id, question_key):
            continue
        versions = session.execute(
            select(OnboardingAnswerSet.id, getattr(OnboardingAnswer, answer_key))
            .join(OnboardingAnswer, OnboardingAnswer.answer_set_id == OnboardingAnswerSet.id)
            .where(OnboardingAnswerSet.airport_id == answer_set.airport_id, OnboardingAnswerSet.version_number <= last)
            .order_by(OnboardingAnswerSet.version_number.desc())
            .limit(EARLIER_DEPTH)
        ).all()
        for set_id, value in versions:
            files = question_files(session, set_id, question_key)
            found.extend(files)
            if files or value is not True:
                break
    return found


def earlier_attachments(session: Session, answer_set: OnboardingAnswerSet) -> list[OnboardingAttachment]:
    """B78: the cheques of the set's unchanged accounts. A file belongs to one set only (``uq_..._file``), so an account
    kept or carried over (``keepCurrent``, B13: its values and HMAC copied) has its cheque on the set it came with. For
    each live account with an HMAC and no attachment of its own at that position: the based-on sets, newest first,
    while the account there (same purpose and position, live) has the same HMAC; the first such set's attachments of
    that question and position. B121: and the documents kept from an earlier version."""
    own = set(
        session.execute(
            select(OnboardingAttachment.question_key, OnboardingAttachment.bank_position).where(
                OnboardingAttachment.answer_set_id == answer_set.id,
                OnboardingAttachment.bank_position.is_not(None),
            )
        ).all()
    )
    found: list[OnboardingAttachment] = []
    for account in live_accounts_of(session, answer_set.id):
        if account.account_hmac is None or (account.purpose, account.position) in own:
            continue
        set_id = answer_set.based_on_answer_set_id
        for _ in range(EARLIER_DEPTH):
            if set_id is None:
                break
            earlier = session.scalar(
                select(OnboardingAnswerBankAccount).where(
                    OnboardingAnswerBankAccount.answer_set_id == set_id,
                    OnboardingAnswerBankAccount.purpose == account.purpose,
                    OnboardingAnswerBankAccount.position == account.position,
                    OnboardingAnswerBankAccount.removed_at.is_(None),
                )
            )
            if earlier is None or earlier.account_hmac != account.account_hmac:
                break
            files = session.scalars(
                select(OnboardingAttachment)
                .where(
                    OnboardingAttachment.answer_set_id == set_id,
                    OnboardingAttachment.question_key == account.purpose,
                    OnboardingAttachment.bank_position == account.position,
                )
                .order_by(OnboardingAttachment.created_at, OnboardingAttachment.id)
            ).all()
            if files:
                found.extend(files)
                break
            set_id = session.scalar(
                select(OnboardingAnswerSet.based_on_answer_set_id).where(OnboardingAnswerSet.id == set_id)
            )
    return found + kept_documents(session, answer_set)


def plain_values(account: OnboardingAnswerBankAccount) -> dict[str, str | None]:
    """The account's six values decrypted (in memory only; never logged or returned unmasked)."""
    cipher = crypto.get_crypto()
    values: dict[str, str | None] = {}
    for name in BANK_FIELDS:
        token = getattr(account, f"{name}_enc")
        values[name] = None if token is None else cipher.decrypt_text(token)
    return values


def flatten(session: Session, answer_set_id: str) -> dict[str, Any]:
    """§11.5 step 11: the set's content as ``{field path: value}`` with the DB §10.6 rule 7 paths -- ``answers.<key>``,
    ``contacts.<category>.<position>.<field>``, ``bank.<purpose>.<position>.<field>`` (decrypted), and
    ``extra_answers.<key>``."""
    session.flush()
    values: dict[str, Any] = {}
    row = session.get(OnboardingAnswer, answer_set_id)
    for key in ANSWER_KEYS:
        values[f"answers.{key}"] = getattr(row, key) if row is not None else None
    for contact in contacts_of(session, answer_set_id):
        for name in CONTACT_FIELDS:
            values[f"contacts.{contact.category}.{contact.position}.{name}"] = getattr(contact, name)
    for account in live_accounts_of(session, answer_set_id):
        for name, value in plain_values(account).items():
            values[f"bank.{account.purpose}.{account.position}.{name}"] = value
    answer_set = session.get(OnboardingAnswerSet, answer_set_id)
    for key, item in (answer_set.extra_answers or {}).items():
        values[f"extra_answers.{key}"] = item
    return values


# --- Views (§4.5) --------------------------------------------------------------------------------------------------


def _ai_skipped_budget() -> Any:
    """§4.5 ``aiSkippedBudget``, correlated to ``OnboardingAnswerSet``."""
    return exists().where(
        OnboardingInboundEmail.id == OnboardingAnswerSet.inbound_email_id,
        CoreAiCall.id == OnboardingInboundEmail.ai_call_id,
        CoreAiCall.status == "skipped_budget",
    )


def _has_accounts(statuses: Sequence[str]) -> Any:
    account = aliased(OnboardingAnswerBankAccount)
    return exists().where(
        account.answer_set_id == OnboardingAnswerSet.id,
        account.removed_at.is_(None),
        account.validation_status.in_(statuses),
    )


def _has_low_confidence() -> Any:
    """A ``field_meta`` entry with ``confidence = 'low'``."""
    return func.json_search(OnboardingAnswerSet.field_meta, "one", "low", None, "$.*.confidence").is_not(None)


def submitted_by_unknown(session: Session, answer_set: OnboardingAnswerSet) -> bool:
    """B102: the set was sent from an address (the reply's sender, the email typed on the hosted form, Zoho's
    submitter) that is not a live contact of its airport, e.g. a colleague the email was forwarded to with the mail
    app's own Forward. False without an address. Read live: adding the address as a contact clears it."""
    address = (answer_set.submitted_by_email or "").strip().lower()
    if not address:
        return False
    known = session.scalar(
        select(OnboardingRecipient.id).where(
            OnboardingRecipient.airport_id == answer_set.airport_id,
            OnboardingRecipient.email_normalized == address,
            OnboardingRecipient.deleted_at.is_(None),
        )
    )
    return known is None


def flags_of(session: Session, answer_set: OnboardingAnswerSet, current_answer_set_id: str | None) -> AnswerSetFlags:
    """§4.5 ``AnswerSetFlags``."""
    statuses = session.scalars(
        select(OnboardingAnswerBankAccount.validation_status).where(
            OnboardingAnswerBankAccount.answer_set_id == answer_set.id,
            OnboardingAnswerBankAccount.removed_at.is_(None),
        )
    ).all()
    notice = session.scalar(
        select(OnboardingEmail.id)
        .where(
            OnboardingEmail.answer_set_id == answer_set.id,
            OnboardingEmail.kind == "bank_validation_notice",
            OnboardingEmail.status == "awaiting_approval",
        )
        .limit(1)
    )
    skipped = None
    if answer_set.inbound_email_id is not None:
        skipped = session.scalar(
            select(CoreAiCall.status)
            .join(OnboardingInboundEmail, OnboardingInboundEmail.ai_call_id == CoreAiCall.id)
            .where(OnboardingInboundEmail.id == answer_set.inbound_email_id)
        )
    field_meta = answer_set.field_meta or {}
    return AnswerSetFlags(
        submitted_by_unknown=submitted_by_unknown(session, answer_set),
        bank_warnings=sum(status in WARNING_STATUSES for status in statuses),
        low_confidence_fields=sum(_meta(field_meta, key).get("confidence") == "low" for key in field_meta),
        data_changed_since_arrival=answer_set.status == "needs_review"
        and answer_set.based_on_answer_set_id != current_answer_set_id,
        bank_validation_pending=sum(status in PENDING_STATUSES for status in statuses),
        bank_notice_awaiting_approval=notice is not None,
        ai_skipped_budget=skipped == "skipped_budget",
    )


def list_item(
    session: Session, answer_set: OnboardingAnswerSet, airport: OnboardingAirport, users: Any
) -> AnswerSetListItem:
    """§4.5 ``AnswerSetListItem``; ``users`` builds the §3.8 ``UserRef``."""
    return AnswerSetListItem(
        id=answer_set.id,
        airport=AirportRef(id=airport.id, icao_code=airport.icao_code, name=airport.name),
        status=answer_set.status,
        channel=answer_set.channel,
        parse_method=answer_set.parse_method,
        version_number=answer_set.version_number,
        submitted_at=answer_set.submitted_at,
        submitted_by_email=answer_set.submitted_by_email,
        cycle_id=answer_set.cycle_id,
        reviewed_at=answer_set.reviewed_at,
        reviewed_by=users(answer_set.reviewed_by_user_id),
        flags=flags_of(session, answer_set, airport.current_answer_set_id),
        created_at=answer_set.created_at,
    )


def _meta(field_meta: Mapping[str, Any], key: str) -> dict[str, Any]:
    meta = field_meta.get(key)
    return meta if isinstance(meta, dict) else {}


def _contact(row: OnboardingAnswerContact) -> Contact:
    return Contact(
        category=row.category,
        position=row.position,
        organization_name=row.organization_name,
        contact_person=row.contact_person,
        email=row.email,
        phone=row.phone,
    )


def answer_set_view(
    session: Session,
    answer_set: OnboardingAnswerSet,
    users: Any,
    *,
    compare_to: str | None = None,
) -> AnswerSet:
    """§4.5 ``AnswerSet`` (``compare_to`` given: ``AnswerSetDetail`` with ``comparison``, §11.3). Never the raw
    payload; bank values masked."""
    from pyservices.modules.onboarding.services.replies import attachment_view

    session.flush()
    session.refresh(answer_set)  # created_at / updated_at as stored
    airport = session.get(OnboardingAirport, answer_set.airport_id)
    field_meta = answer_set.field_meta or {}
    row = session.get(OnboardingAnswer, answer_set.id)
    answers = []
    for key in ANSWER_KEYS:
        meta = _meta(field_meta, key)
        answers.append(
            AnswerItem(
                question_key=key,
                value=getattr(row, key) if row is not None else None,
                source=meta.get("source"),
                confidence=meta.get("confidence"),
            )
        )
    contact_meta = {
        category: FieldMeta(source=meta.get("source"), confidence=meta.get("confidence"))
        for category in CONTACT_CATEGORIES
        if (meta := _meta(field_meta, f"contacts.{category}"))
    }
    attachments = session.scalars(
        select(OnboardingAttachment)
        .where(OnboardingAttachment.answer_set_id == answer_set.id)
        .order_by(OnboardingAttachment.created_at, OnboardingAttachment.id)
    ).all()
    values = dict(list_item(session, answer_set, airport, users)) | {
        "questionnaire_version": answer_set.questionnaire_version,
        "email_id": answer_set.email_id,
        "inbound_email_id": answer_set.inbound_email_id,
        "based_on_answer_set_id": answer_set.based_on_answer_set_id,
        "answers": answers,
        "contacts": [_contact(contact) for contact in contacts_of(session, answer_set.id)],
        "contact_meta": contact_meta,
        "bank_accounts": [
            bank_account_view(
                session, account, users, meta=_meta(field_meta, f"bank.{account.purpose}.{account.position}") or None
            )
            for account in live_accounts_of(session, answer_set.id)
        ],
        "extra_answers": answer_set.extra_answers or {},
        "attachments": [attachment_view(session, attachment) for attachment in attachments],
        "earlier_attachments": [attachment_view(session, item) for item in earlier_attachments(session, answer_set)],
        "review_note": answer_set.review_note,
        "updated_at": answer_set.updated_at,
        "lock_version": answer_set.lock_version,
    }
    if compare_to is None:
        return AnswerSet(**values)
    return AnswerSetDetail(**values, comparison=comparison(session, answer_set, airport, compare_to))


# --- Comparison (§4.5, §11.3) ------------------------------------------------------------------------------------


def _normal(value: Any) -> Any:
    return value.strip() if isinstance(value, str) else value


def _normal_contact(contact: OnboardingAnswerContact) -> tuple[Any, ...]:
    """Trimmed strings, lowercased emails, digits-only phones."""
    email = contact.email.strip().lower() if contact.email is not None else None
    phone = "".join(ch for ch in contact.phone if ch.isdigit()) if contact.phone is not None else None
    return (_normal(contact.organization_name), _normal(contact.contact_person), email, phone)


def comparison_target(
    session: Session, answer_set: OnboardingAnswerSet, airport: OnboardingAirport, compare_to: str
) -> tuple[str, str | None]:
    """``(against, againstAnswerSetId)``: ``current`` = the airport's current set; ``previous`` = for a confirmed set
    version N the confirmed set N - 1, otherwise ``based_on_answer_set_id``; an id = that set of the same airport
    (404 otherwise)."""
    if compare_to == "current":
        return "current", airport.current_answer_set_id
    if compare_to == "previous":
        if answer_set.status == "confirmed":
            previous = session.scalar(
                select(OnboardingAnswerSet.id).where(
                    OnboardingAnswerSet.airport_id == airport.id,
                    OnboardingAnswerSet.version_number == answer_set.version_number - 1,
                )
            )
            return "previous", previous
        return "previous", answer_set.based_on_answer_set_id
    other = session.get(OnboardingAnswerSet, compare_to)
    if other is None or other.airport_id != airport.id:
        raise NotFound("answer set not found")
    return "answer_set", other.id


def comparison(
    session: Session, answer_set: OnboardingAnswerSet, airport: OnboardingAirport, compare_to: str
) -> Comparison:
    """§4.5 ``Comparison``. No comparable set → ``againstAnswerSetId`` null and every ``current`` null / empty.
    Bank accounts are compared server-side (``sameAccount`` = equal ``account_hmac``, ``changedFields`` = names whose
    decrypted values differ); no bank value is returned."""
    against, other_id = comparison_target(session, answer_set, airport, compare_to)
    received_row = session.get(OnboardingAnswer, answer_set.id)
    current_row = session.get(OnboardingAnswer, other_id) if other_id is not None else None
    answers = []
    for key in ANSWER_KEYS:
        received = getattr(received_row, key) if received_row is not None else None
        current = getattr(current_row, key) if current_row is not None else None
        changed = _normal(current) != _normal(received)
        answers.append(AnswerComparison(question_key=key, current=current, received=received, changed=changed))
    received_contacts = contacts_of(session, answer_set.id)
    current_contacts = contacts_of(session, other_id) if other_id is not None else []
    contacts = []
    for category in CONTACT_CATEGORIES:
        mine = [row for row in received_contacts if row.category == category]
        theirs = [row for row in current_contacts if row.category == category]
        contacts.append(
            ContactComparison(
                category=category,
                changed=[_normal_contact(row) for row in mine] != [_normal_contact(row) for row in theirs],
                current=[_contact(row) for row in theirs],
                received=[_contact(row) for row in mine],
            )
        )
    received_accounts = {(row.purpose, row.position): row for row in live_accounts_of(session, answer_set.id)}
    current_accounts = {}
    if other_id is not None:
        current_accounts = {(row.purpose, row.position): row for row in live_accounts_of(session, other_id)}
    banks = []
    positions = sorted(
        received_accounts.keys() | current_accounts.keys(), key=lambda item: (_PURPOSE_ORDER[item[0]], item[1])
    )
    for purpose, position in positions:
        mine, theirs = received_accounts.get((purpose, position)), current_accounts.get((purpose, position))
        same = None
        if mine is not None and theirs is not None and None not in (mine.account_hmac, theirs.account_hmac):
            same = mine.account_hmac == theirs.account_hmac
        mine_plain = plain_values(mine) if mine is not None else {}
        theirs_plain = plain_values(theirs) if theirs is not None else {}
        changed_fields = [
            label for name, label in COMPARED_BANK_FIELDS.items() if mine_plain.get(name) != theirs_plain.get(name)
        ]
        banks.append(
            BankComparison(purpose=purpose, position=position, same_account=same, changed_fields=changed_fields)
        )
    return Comparison(
        against=against,
        against_answer_set_id=other_id,
        answers=answers,
        contacts=contacts,
        bank_accounts=banks,
        refresh_on_confirm=refresh_on_confirm(answer_set, airport.current_answer_set_id),
    )


# --- Reads (§11.2, §11.3, §11.7, §11.8) ----------------------------------------------------------------------------


@dataclass(frozen=True)
class AnswerSetFilters:
    status: tuple[str, ...] = ("needs_review",)
    airport_id: str | None = None
    channel: tuple[str, ...] | None = None
    parse_method: tuple[str, ...] | None = None
    has_bank_warnings: bool | None = None
    has_low_confidence: bool | None = None
    ai_skipped_budget: bool | None = None
    submitted_from: date | None = None
    submitted_to: date | None = None


def list_answer_sets(
    session: Session, filters: AnswerSetFilters, sort: str, page: int, limit: int, timezone: str, users: Any
) -> Page[AnswerSetListItem]:
    """§11.2: sets of deleted airports excluded; NULLs last; tie-breaker ``id`` ascending."""
    table = OnboardingAnswerSet
    conditions: list[Any] = [OnboardingAirport.deleted_at.is_(None), table.status.in_(filters.status)]
    if filters.airport_id is not None:
        conditions.append(table.airport_id == filters.airport_id)
    if filters.channel:
        conditions.append(table.channel.in_(filters.channel))
    if filters.parse_method:
        conditions.append(table.parse_method.in_(filters.parse_method))
    for flag, expression in (
        (filters.has_bank_warnings, _has_accounts(WARNING_STATUSES)),
        (filters.has_low_confidence, _has_low_confidence()),
        (filters.ai_skipped_budget, _ai_skipped_budget()),
    ):
        if flag is not None:
            conditions.append(expression if flag else ~expression)
    if filters.submitted_from is not None:
        conditions.append(table.submitted_at >= clock.day_bounds_utc(filters.submitted_from, timezone)[0])
    if filters.submitted_to is not None:
        conditions.append(table.submitted_at < clock.day_bounds_utc(filters.submitted_to, timezone)[1])
    joined = select(func.count()).select_from(table).join(OnboardingAirport, OnboardingAirport.id == table.airport_id)
    total = session.scalar(joined.where(*conditions))
    column = table.submitted_at if sort.removeprefix("-") == "submittedAt" else table.created_at
    order = column.desc() if sort.startswith("-") else column.asc()
    rows = session.execute(
        select(table, OnboardingAirport)
        .join(OnboardingAirport, OnboardingAirport.id == table.airport_id)
        .where(*conditions)
        .order_by(column.is_(None), order, table.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    items = [list_item(session, answer_set, airport, users) for answer_set, airport in rows]
    return Page[AnswerSetListItem].of(items, total=total, page=page, limit=limit)


def visible_answer_set(session: Session, answer_set_id: str, *, can_see_deleted: bool) -> OnboardingAnswerSet:
    """Reads: 404 for an unknown set, and for a set of a deleted airport unless the user has ``records.delete``."""
    answer_set = session.get(OnboardingAnswerSet, answer_set_id)
    if answer_set is None:
        raise NotFound("answer set not found")
    deleted = session.scalar(select(OnboardingAirport.deleted_at).where(OnboardingAirport.id == answer_set.airport_id))
    if deleted is not None and not can_see_deleted:
        raise NotFound("answer set not found")
    return answer_set


def current_answer_set(session: Session, airport: OnboardingAirport) -> OnboardingAnswerSet:
    """§11.7: the airport's current set, or 404 ``no_current_answers``."""
    if airport.current_answer_set_id is None:
        raise HttpError(404, "no_current_answers", MSG_NO_CURRENT)
    return session.get(OnboardingAnswerSet, airport.current_answer_set_id)


def airport_answer_sets(session: Session, airport: OnboardingAirport, users: Any) -> AnswerSetItems:
    """§11.8: every set of the airport, newest first."""
    rows = session.scalars(
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.airport_id == airport.id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id)
    ).all()
    return AnswerSetItems(items=[list_item(session, answer_set, airport, users) for answer_set in rows])


# --- Input rules (§11.1) -------------------------------------------------------------------------------------------


def checked_contacts(contacts: Mapping[str, Sequence[Any]] | None) -> dict[str, list[ContactValue]]:
    """§11.1 contact rules per contact (422 with the contact's path)."""
    result: dict[str, list[ContactValue]] = {}
    for category, items in (contacts or {}).items():
        values = []
        for index, item in enumerate(items):
            error = contact_rule_error(category, item.email, item.phone)
            if error is not None:
                raise _invalid(f"contacts.{category}.{index}", error)
            values.append(ContactValue(item.organization_name, item.contact_person, item.email, item.phone))
        result[category] = values
    return result


@dataclass
class BankEntry:
    """One checked ``BankInput``: its index, purpose / position, ``keepCurrent`` and the values sent (normalised;
    ``None`` = sent as null). Fields not sent are not in ``sent``."""

    index: int
    purpose: str
    position: int
    keep_current: bool
    sent: dict[str, str | None]


def checked_bank(bank_accounts: Sequence[Any] | None) -> list[BankEntry]:
    """§11.1 bank rules (422 with the field's path): positions, ``keepCurrent`` alone, ``feeDescription`` only for
    ``other_agency_fees``, names / branch / fee description at most 800 UTF-8 bytes, the account number and IFSC
    normalised and valid."""
    entries = []
    for index, item in enumerate(bank_accounts or []):
        path = f"bankAccounts.{index}"
        if not valid_bank_position(item.purpose, item.position):
            raise _invalid(f"{path}.position", "position is 1-3 for this purpose (1-10 for other_agency_fees)")
        sent = item.sent_values()
        if item.keep_current and sent:
            raise _invalid(f"{path}.keepCurrent", "keepCurrent cannot be combined with values")
        if sent.get("fee_description") is not None and item.purpose != FEE_DESCRIPTION_PURPOSE:
            raise _invalid(f"{path}.feeDescription", "only for other_agency_fees")
        for name in ("account_holder", "bank_branch", "fee_description"):
            if sent.get(name) is not None and not within_text_limit(sent[name]):
                raise _invalid(f"{path}.{to_camel(name)}", "at most 800 bytes")
        for name, clean, message in (
            ("account_number", clean_account_number, "invalid account number"),
            ("ifsc", clean_ifsc, "invalid IFSC"),
        ):
            if sent.get(name) is not None:
                try:
                    sent[name] = clean(sent[name])
                except InvalidBankValue:
                    raise _invalid(f"{path}.{to_camel(name)}", message) from None
        entries.append(BankEntry(index, item.purpose, item.position, bool(item.keep_current), sent))
    return entries


def _keep_current_source(session: Session, entry: BankEntry, answer_set_id: str | None) -> OnboardingAnswerBankAccount:
    """§11.1 ``keepCurrent``: the live account of that set (the current one, or the form shown: B126) with the same
    purpose / position (422 if none)."""
    account = None
    if answer_set_id is not None:
        account = session.scalar(
            select(OnboardingAnswerBankAccount).where(
                OnboardingAnswerBankAccount.answer_set_id == answer_set_id,
                OnboardingAnswerBankAccount.purpose == entry.purpose,
                OnboardingAnswerBankAccount.position == entry.position,
                OnboardingAnswerBankAccount.removed_at.is_(None),
            )
        )
    if account is None:
        raise _invalid(f"bankAccounts.{entry.index}.keepCurrent", "the current answer set has no account there")
    return account


# --- §11.4 Corrections during review ----------------------------------------------------------------------------


def _lock_answer_set(session: Session, answer_set_id: str) -> tuple[OnboardingAirport, OnboardingAnswerSet]:
    """Lock order (§3.6): the airport (404 for a deleted one, B26), then the set ``FOR UPDATE``."""
    from pyservices.modules.onboarding.services.airports import lock_airport

    airport_id = session.scalar(select(OnboardingAnswerSet.airport_id).where(OnboardingAnswerSet.id == answer_set_id))
    if airport_id is None:
        raise NotFound("answer set not found")
    airport = lock_airport(session, airport_id)
    answer_set = session.get(OnboardingAnswerSet, answer_set_id, with_for_update=True, populate_existing=True)
    return airport, answer_set


def _paths(prefix: str, values: Mapping[str, Any]) -> dict[str, Any]:
    return {f"{prefix}.{name}": value for name, value in values.items()}


def _contact_paths(category: str, contacts: Sequence[Any]) -> dict[str, Any]:
    return {
        f"contacts.{category}.{position}.{name}": getattr(contact, name)
        for position, contact in enumerate(contacts, start=1)
        for name in CONTACT_FIELDS
    }


def _supersede(session: Session, account: OnboardingAnswerBankAccount, now: datetime) -> None:
    """B34: the account's validations still ``queued``, or ``manual`` and ``pending``, end ``error`` ``superseded``
    (routine, not recorded, B7); a ``provider`` call in flight is left. The account stops pointing at its earlier
    validation, so a late result stays on that validation (it is no longer the latest)."""
    for validation in session.scalars(
        select(OnboardingBankValidation).where(
            OnboardingBankValidation.bank_account_id == account.id,
            or_(
                OnboardingBankValidation.status == "queued",
                and_(OnboardingBankValidation.method == "manual", OnboardingBankValidation.status == "pending"),
            ),
        )
    ):
        validation.status, validation.error_code, validation.completed_at = "error", "superseded", now
    account.validation_status, account.latest_validation_id, account.validated_at = "not_validated", None, None
    session.flush()


def _write_values(account: OnboardingAnswerBankAccount, values: Mapping[str, str | None]) -> None:
    """Every field encrypted with the current key (one ``enc_key_id`` per row); HMAC when number and IFSC are
    present."""
    cipher = crypto.get_crypto()
    for name in BANK_FIELDS:
        value = values.get(name)
        setattr(account, f"{name}_enc", None if value is None else cipher.encrypt_text(value, _LIMITS[name]))
    account.enc_key_id = cipher.current_key_id
    if values.get("account_number") is not None and values.get("ifsc") is not None:
        hmac = crypto.get_hmac()
        account.account_hmac = hmac.account(values["ifsc"], values["account_number"])
        account.hmac_key_id = hmac.current_key_id
    else:
        account.account_hmac, account.hmac_key_id = None, None


def _copy_tokens(account: OnboardingAnswerBankAccount, source: OnboardingAnswerBankAccount) -> None:
    for name in BANK_FIELDS:
        setattr(account, f"{name}_enc", getattr(source, f"{name}_enc"))
    account.account_hmac, account.hmac_key_id = source.account_hmac, source.hmac_key_id
    account.enc_key_id = source.enc_key_id


def _live_account_at(session: Session, answer_set_id: str, purpose: str, position: int) -> Any:
    return session.scalar(
        select(OnboardingAnswerBankAccount).where(
            OnboardingAnswerBankAccount.answer_set_id == answer_set_id,
            OnboardingAnswerBankAccount.purpose == purpose,
            OnboardingAnswerBankAccount.position == position,
            OnboardingAnswerBankAccount.removed_at.is_(None),
        )
    )


def update_answer_set(
    session: Session,
    answer_set_id: str,
    body: Any,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAnswerSet:
    """§11.4 (one transaction, one ``admin_edit`` change set; 409 ``wrong_state`` unless ``needs_review``, then
    ``stale``): answers per key; each category sent replaced entirely; ``removeBankAccountIds`` marked removed first,
    then each ``bankAccounts`` entry changes the live account at its purpose / position in place (fields sent replace,
    ``null`` clears, fields not sent stay; B34) or creates one (fields not sent empty); §23.7 step 1 again for a new
    account or a changed number, IFSC or holder name; ``field_meta`` admin / high for every changed key."""
    contacts = checked_contacts(body.contacts)
    entries = checked_bank(body.bank_accounts)
    airport, answer_set = _lock_answer_set(session, answer_set_id)
    if answer_set.status != "needs_review":
        raise WrongState("Only an answer set that needs review can be corrected.")
    check_and_bump(answer_set, body.lock_version)
    live = {account.id: account for account in live_accounts_of(session, answer_set.id)}
    removals = list(dict.fromkeys(str(item) for item in body.remove_bank_account_ids or []))
    for index, account_id in enumerate(removals):
        if account_id not in live:
            raise _invalid(f"removeBankAccountIds.{index}", "not a live bank account of this answer set")
    sources = {
        entry.index: _keep_current_source(session, entry, airport.current_answer_set_id)
        for entry in entries
        if entry.keep_current
    }
    user_id = recorder.actor.user_id
    label = f"{airport.icao_code}: answer set"
    field_meta = {key: dict(meta) for key, meta in (answer_set.field_meta or {}).items()}

    # Answers, per key.
    if body.answers:
        row = session.get(OnboardingAnswer, answer_set.id)
        for item in body.answers:
            old = getattr(row, item.question_key)
            if type(old) is type(item.value) and old == item.value:
                continue
            recorder.changed(ANSWER_SETS, answer_set.id, label, f"answers.{item.question_key}", old, item.value)
            setattr(row, item.question_key, item.value)
            field_meta[item.question_key] = dict(ADMIN_META)

    # Contacts: each category sent is replaced entirely (rows deleted and inserted again, allowed while needs_review).
    for category, values in contacts.items():
        old_rows = [row for row in contacts_of(session, answer_set.id) if row.category == category]
        before = _contact_paths(category, old_rows)
        for row in old_rows:
            session.delete(row)
        session.flush()
        for position, value in enumerate(values, start=1):
            session.add(
                OnboardingAnswerContact(
                    id=new_id(),
                    answer_set_id=answer_set.id,
                    category=category,
                    position=position,
                    organization_name=value.organization_name,
                    contact_person=value.contact_person,
                    email=value.email,
                    phone=value.phone,
                )
            )
        if recorder.diff(ANSWER_SETS, answer_set.id, label, before, _contact_paths(category, values)):
            field_meta[f"contacts.{category}"] = dict(ADMIN_META)
    session.flush()

    # Bank: the removals first, so one call can remove an account and fill its position again.
    for account_id in removals:
        account = live[account_id]
        prefix = f"bank.{account.purpose}.{account.position}"
        old = {name: value for name, value in plain_values(account).items() if value is not None}
        recorder.removed(ANSWER_SETS, answer_set.id, label, _paths(prefix, old))
        account.removed_at, account.removed_by_user_id = now, user_id
        field_meta[prefix] = dict(ADMIN_META)
    session.flush()
    cipher = crypto.get_crypto()
    for entry in entries:
        prefix = f"bank.{entry.purpose}.{entry.position}"
        account = _live_account_at(session, answer_set.id, entry.purpose, entry.position)
        source = sources.get(entry.index)
        if account is None:  # a new row; fields not sent stay empty
            before: dict[str, str | None] = {}
            value = BankValue(entry.purpose, entry.position, **({"copy_of": source} if source else entry.sent))
            account, plain = _bank_row(answer_set.id, value, field_meta, "admin")
            session.add(account)
            after: dict[str, str | None] = dict(plain)
            rerun = True
        else:  # in place: its validations stay with it
            before = plain_values(account)
            if source is not None:
                _copy_tokens(account, source)
                after = plain_values(source)
            else:
                after = before | entry.sent
                _write_values(account, after)
            rerun = any(before.get(name) != after.get(name) for name in STEP_ONE_FIELDS)
        session.flush()
        old = {name: value for name, value in before.items() if value is not None}
        new = {name: value for name, value in after.items() if value is not None}
        if recorder.diff(ANSWER_SETS, answer_set.id, label, _paths(prefix, old), _paths(prefix, new)):
            field_meta[prefix] = dict(ADMIN_META)
        if rerun:  # §23.7 step 1 again (a against the set's based-on set; a carry-over goes into this change set)
            _supersede(session, account, now)
            validate_on_arrival(
                session,
                account,
                holder=after.get("account_holder"),
                airport_id=airport.id,
                based_on_id=answer_set.based_on_answer_set_id,
                settings=settings,
                crypto=cipher,
                recorder=recorder,
                label=label,
                now=now,
            )

    # Extra answers: replaced as sent.
    if "extra_answers" in body.model_fields_set:
        before_extra = _paths("extra_answers", answer_set.extra_answers or {})
        after_extra = _paths("extra_answers", body.extra_answers or {})
        recorder.diff(ANSWER_SETS, answer_set.id, label, before_extra, after_extra)
        answer_set.extra_answers = body.extra_answers or None

    answer_set.field_meta = field_meta or None
    answer_set.updated_by = user_id
    session.flush()
    return answer_set


# --- §11.5 Confirm (also §11.9 steps 1-9) ---------------------------------------------------------------------------


def _mismatch_required(accounts: Sequence[tuple[str, OnboardingAnswerBankAccount]]) -> None:
    """409 ``mismatch_ack_required``, ``details`` = the accounts with status ``name_mismatch`` and no acknowledgement
    (``accounts`` = ``(id to report, account)``)."""
    missing = [
        {"bankAccountId": report_id}
        for report_id, account in accounts
        if account.validation_status == "name_mismatch" and account.mismatch_ack_at is None
    ]
    if missing:
        raise HttpError(409, "mismatch_ack_required", MSG_MISMATCH, missing)


def _same_identity(old: OnboardingAnswerBankAccount, new: OnboardingAnswerBankAccount) -> bool:
    """Same account number, IFSC and holder name (what ``name_mismatch`` depends on, B14 / B35)."""
    before, after = plain_values(old), plain_values(new)
    return all(before[name] == after[name] for name in STEP_ONE_FIELDS)


def _store_ack(
    recorder: ChangeRecorder,
    answer_set: OnboardingAnswerSet,
    label: str,
    account: OnboardingAnswerBankAccount,
    reason: str,
    now: datetime,
) -> None:
    """§11.5 step 4: ``mismatch_ack_by_user_id / at / reason``, recorded on the set's ``bank.<purpose>.<position>``
    paths (DB §10.6 rule 7: answer-set content is recorded on the answer set; the values go to the secrets)."""
    prefix = f"bank.{account.purpose}.{account.position}"
    for name, value in zip(ACK_FIELDS, (recorder.actor.user_id, now, reason), strict=True):
        recorder.changed(ANSWER_SETS, answer_set.id, label, f"{prefix}.{name}", getattr(account, name), value)
        setattr(account, name, value)


def _confirm(
    session: Session,
    airport: OnboardingAirport,
    answer_set: OnboardingAnswerSet,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
    *,
    close_open_cycle: bool,
) -> int:
    """§11.5 steps 3 and 5-9 (the caller holds the airport and set locks and stored the acknowledgements, step 4).
    Returns the new version number."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
    from pyservices.modules.onboarding.services.airports import open_cycle_of
    from pyservices.modules.onboarding.services.mailing import MAILING, PAUSE_COLUMNS, lock_mailing

    session.flush()
    # 3. The airport's highest version, locked.
    highest = session.scalar(
        select(func.max(OnboardingAnswerSet.version_number))
        .where(OnboardingAnswerSet.airport_id == airport.id)
        .with_for_update()
    )
    version = (highest or 0) + 1
    user_id = recorder.actor.user_id
    label = f"{airport.icao_code}: answer set"
    # 5. The set (its lock_version was bumped by the caller).
    for name, value in (("status", "confirmed"), ("version_number", version)):
        recorder.changed(ANSWER_SETS, answer_set.id, label, name, getattr(answer_set, name), value)
        setattr(answer_set, name, value)
    answer_set.reviewed_by_user_id, answer_set.reviewed_at, answer_set.updated_by = user_id, now, user_id
    session.flush()
    # 6. The airport.
    recorder.changed(
        AIRPORTS, airport.id, airport.icao_code, "current_answer_set_id", airport.current_answer_set_id, answer_set.id
    )
    airport.current_answer_set_id, airport.last_confirmed_at = answer_set.id, now
    # 7. The open cycle is closed (late answers close it too).
    cycle = open_cycle_of(session, airport.id, for_update=True)
    if cycle is not None and close_open_cycle:
        cycle_label = f"{airport.icao_code}: cycle {cycle.cycle_number}"
        for name, value in (("status", "closed"), ("closing_answer_set_id", answer_set.id)):
            recorder.changed(CYCLES, cycle.id, cycle_label, name, getattr(cycle, name), value)
            setattr(cycle, name, value)
        cycle.closed_at, cycle.updated_by = now, user_id
    session.flush()
    # B36: the airport answered, so the system's "no response" pause ends (manual pauses and other codes stay).
    mailing = lock_mailing(session, airport.id)
    if mailing.pause_code == "no_response" and mailing.pause_source == "system":
        for name in PAUSE_COLUMNS:
            recorder.changed(MAILING, mailing.id, f"{airport.icao_code}: mailing", name, getattr(mailing, name), None)
            setattr(mailing, name, None)
        session.flush()
    # 8. Mailing.
    recalculate_airport(session, airport.id, now=now, settings=settings)
    # 9. The set's attachments are kept.
    file_ids = select(OnboardingAttachment.file_id).where(OnboardingAttachment.answer_set_id == answer_set.id)
    for file in session.scalars(select(CoreFile).where(CoreFile.id.in_(file_ids))):
        file.delete_after = None
    session.flush()
    return version


def confirm_answer_set(
    session: Session,
    answer_set_id: str,
    body: Any,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAnswerSet:
    """§11.5: errors in this order -- 409 ``wrong_state``, ``stale``, ``mismatch_ack_required`` (details: accounts in
    ``name_mismatch`` acknowledged neither now nor earlier), ``data_changed``; then steps 1-11 in one transaction and
    one ``review_confirmed`` change set, with the answer differences to the previous current set (B5)."""
    airport, answer_set = _lock_answer_set(session, answer_set_id)  # steps 1 and 2
    if answer_set.status != "needs_review":
        raise WrongState("Only an answer set that needs review can be confirmed.")
    check_and_bump(answer_set, body.lock_version)
    previous_id = airport.current_answer_set_id  # read in step 1, before step 6
    # B36: carried questions are refreshed from the current set when the set is based on an older one; the accounts of
    # a refreshed bank question are replaced, so they need no acknowledgement here.
    refresh = [questions.CURRENT.QUESTION_STORAGE[key] for key in refresh_on_confirm(answer_set, previous_id)]
    refreshed = {storage.bank_purpose for storage in refresh if storage.bank_purpose is not None}
    accounts = {account.id: account for account in live_accounts_of(session, answer_set.id)}
    acks: dict[str, str] = {}
    for index, ack in enumerate(body.bank_mismatch_acks or []):
        if str(ack.bank_account_id) not in accounts:
            raise _invalid(f"bankMismatchAcks.{index}.bankAccountId", "not a live bank account of this answer set")
        acks[str(ack.bank_account_id)] = ack.reason
    _mismatch_required(
        [
            (account_id, account)
            for account_id, account in accounts.items()
            if account_id not in acks and account.purpose not in refreshed
        ]
    )
    if answer_set.based_on_answer_set_id != previous_id and body.acknowledge_data_changed is not True:
        raise HttpError(409, "data_changed", MSG_DATA_CHANGED)
    label = f"{airport.icao_code}: answer set"
    if refresh:
        _refresh_carried(session, recorder, answer_set, refresh, previous_id, label, settings, now)
    for account_id, reason in acks.items():  # 4. (an account replaced by the refresh is no longer live)
        if accounts[account_id].removed_at is None:
            _store_ack(recorder, answer_set, label, accounts[account_id], reason, now)
    version = _confirm(session, airport, answer_set, recorder, settings, now, close_open_cycle=True)
    # 10-11. The answer differences (B5): changed rows against the previous current set, or added rows without one.
    differences_label = f"{airport.icao_code}: answers v{version}"
    after = flatten(session, answer_set.id)
    if previous_id is None:
        recorder.added(ANSWER_SETS, answer_set.id, differences_label, after)
    else:
        recorder.diff(ANSWER_SETS, answer_set.id, differences_label, flatten(session, previous_id), after)
    return answer_set


# --- B36 Carried parts refreshed on confirm --------------------------------------------------------------------------

CARRIED_META = {"source": "carried", "confidence": "high"}
NOT_PREFILLED_CHANNELS = ("email_reply", "zoho_form")  # carry-over applies (B13, B73)


def _question_meta_keys(storage: Any, field_meta: Mapping[str, Any]) -> list[str]:
    keys = [answer.key for answer in storage.answer_keys] + [f"contacts.{c}" for c in storage.contact_categories]
    keys = [key for key in keys if key in field_meta]
    if storage.bank_purpose is not None:
        keys += [key for key in field_meta if key.startswith(f"bank.{storage.bank_purpose}.")]
    return keys


def carried_questions(field_meta: Mapping[str, Any] | None, channel: str) -> list[str]:
    """The questions (§4.6 rows, the B33 unit) the airport did not answer: every ``field_meta`` entry ``carried``, or,
    for ``channel='email_reply'`` or ``'zoho_form'`` (not pre-filled either, B73), no entry at all (B37: empty in the
    reply and in the old set; a reviewer's correction or clearing leaves an ``admin`` entry). A hosted form set's
    empty question is the airport's answer (B36)."""
    meta = field_meta or {}
    found = []
    for question_key, storage in questions.CURRENT.QUESTION_STORAGE.items():
        keys = _question_meta_keys(storage, meta)
        unanswered = (
            all(_meta(meta, key).get("source") == "carried" for key in keys)
            if keys
            else channel in NOT_PREFILLED_CHANNELS
        )
        if unanswered:
            found.append(question_key)
    return found


def refresh_on_confirm(answer_set: OnboardingAnswerSet, current_answer_set_id: str | None) -> list[str]:
    """B36-B38: the question keys (§4.6 order) confirm takes from the airport's current set -- the carried questions
    of a ``needs_review`` set based on an older set; otherwise none. Used by the confirm and by the comparison, so the
    preview and the confirm never disagree."""
    if answer_set.status != "needs_review" or answer_set.based_on_answer_set_id == current_answer_set_id:
        return []
    return carried_questions(answer_set.field_meta, answer_set.channel)


def _refresh_carried(
    session: Session,
    recorder: ChangeRecorder,
    answer_set: OnboardingAnswerSet,
    storages: Sequence[Any],
    current_id: str | None,
    label: str,
    settings: Mapping[str, Any],
    now: datetime,
) -> None:
    """B36: each carried question takes the current set's values (answer keys, contacts of all its categories, live
    accounts copied with encrypted values, HMAC and acknowledgement, validated via §23.7 step 1 against the current
    set; none there → empty), still ``carried`` / ``high``; recorded as changed / removed / added rows on the set."""
    current = current_content(session, current_id)
    meta = {key: dict(value) for key, value in (answer_set.field_meta or {}).items()}
    row = session.get(OnboardingAnswer, answer_set.id)
    cipher = crypto.get_crypto()
    for storage in storages:
        for answer in storage.answer_keys:
            value = current.answers[answer.key] if current is not None else None
            old = getattr(row, answer.key)
            recorder.changed(ANSWER_SETS, answer_set.id, label, f"answers.{answer.key}", old, value)
            setattr(row, answer.key, value)
            meta.pop(answer.key, None)
            if value is not None:
                meta[answer.key] = dict(CARRIED_META)
        for category in storage.contact_categories:
            old_rows = [contact for contact in contacts_of(session, answer_set.id) if contact.category == category]
            values = list(current.contacts.get(category, [])) if current is not None else []
            before = _contact_paths(category, old_rows)
            for contact in old_rows:
                session.delete(contact)
            session.flush()
            for position, value in enumerate(values, start=1):
                session.add(
                    OnboardingAnswerContact(
                        id=new_id(),
                        answer_set_id=answer_set.id,
                        category=category,
                        position=position,
                        organization_name=value.organization_name,
                        contact_person=value.contact_person,
                        email=value.email,
                        phone=value.phone,
                    )
                )
            recorder.diff(ANSWER_SETS, answer_set.id, label, before, _contact_paths(category, values))
            meta.pop(f"contacts.{category}", None)
            if values:
                meta[f"contacts.{category}"] = dict(CARRIED_META)
        session.flush()
        purpose = storage.bank_purpose
        if purpose is None:
            continue
        for account in live_accounts_of(session, answer_set.id):
            if account.purpose != purpose:
                continue
            prefix = f"bank.{purpose}.{account.position}"
            old_values = {name: value for name, value in plain_values(account).items() if value is not None}
            recorder.removed(ANSWER_SETS, answer_set.id, label, _paths(prefix, old_values))
            account.removed_at, account.removed_by_user_id = now, recorder.actor.user_id
            meta.pop(prefix, None)
        session.flush()
        sources = [a for a in (current.bank_accounts if current is not None else []) if a.purpose == purpose]
        for source in sources:
            prefix = f"bank.{purpose}.{source.position}"
            value = BankValue(purpose, source.position, copy_of=source)
            copy, plain = _bank_row(answer_set.id, value, meta, "carried")
            for name in ACK_FIELDS:
                setattr(copy, name, getattr(source, name))
            session.add(copy)
            session.flush()
            recorder.added(ANSWER_SETS, answer_set.id, label, _paths(prefix, plain))
            meta[prefix] = dict(CARRIED_META)
            validate_on_arrival(
                session,
                copy,
                holder=plain.get("account_holder"),
                airport_id=answer_set.airport_id,
                based_on_id=current_id,
                settings=settings,
                crypto=cipher,
                recorder=recorder,
                label=label,
                now=now,
            )
    answer_set.field_meta = meta or None
    session.flush()


# --- §11.6 Reject --------------------------------------------------------------------------------------------------


def reject_for_review(
    session: Session,
    answer_set_id: str,
    body: Any,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAnswerSet:
    """§11.6: lock order airport, the set's cycle, the set; 409 ``wrong_state``, then ``stale``; the one rejection
    helper ``reject_answer_set`` in the ``review_rejected`` change set; then ``recalculate_airport`` (B34)."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
    from pyservices.modules.onboarding.services.airports import lock_airport

    found = session.execute(
        select(OnboardingAnswerSet.airport_id, OnboardingAnswerSet.cycle_id).where(
            OnboardingAnswerSet.id == answer_set_id
        )
    ).first()
    if found is None:
        raise NotFound("answer set not found")
    airport = lock_airport(session, found.airport_id)
    if found.cycle_id is not None:
        session.get(OnboardingCycle, found.cycle_id, with_for_update=True, populate_existing=True)
    answer_set = session.get(OnboardingAnswerSet, answer_set_id, with_for_update=True, populate_existing=True)
    if answer_set.status != "needs_review":
        raise WrongState("Only an answer set that needs review can be rejected.")
    check_and_bump(answer_set, body.lock_version)
    reject_answer_set(answer_set, body.review_note, recorder.actor.user_id, recorder)
    recalculate_airport(session, airport.id, now=now, settings=settings)
    return answer_set


# --- §11.9 Admin edit ------------------------------------------------------------------------------------------------


def admin_edit(
    session: Session,
    airport_id: str,
    body: Any,
    raw_payload: str,
    actor: Any,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAnswerSet:
    """§11.9 with the B34 build notes: 404 for a deleted airport; 409 ``stale`` when ``basedOnAnswerSetId`` is not the
    airport's current set. A new ``admin_edit`` set (no cycle) through ``create_answer_set``: everything not sent is
    copied from the based-on set (answers per key, contacts per category, live accounts not removed or sent, with
    their encrypted values and HMAC; copied parts keep their ``field_meta`` and acks); sent parts get ``admin`` /
    ``high``. Then confirmed as §11.5 steps 1-9 (step 7 only with ``closeOpenCycle``). One ``admin_edit`` change set:
    the set's ``added`` rows, the confirmation rows and the differences to the based-on set."""
    from pyservices.modules.onboarding.services.airports import lock_airport, open_cycle_of

    contacts = checked_contacts(body.contacts)
    entries = checked_bank(body.bank_accounts)
    airport = lock_airport(session, airport_id)
    based_on_id = str(body.based_on_answer_set_id) if body.based_on_answer_set_id is not None else None
    if based_on_id != airport.current_answer_set_id:
        raise StaleRecord("the airport's current answers changed; reload them and try again")
    open_cycle_of(session, airport.id, for_update=True)  # lock order: airport, cycle, answer sets
    based = current_content(session, based_on_id)
    based_set = session.get(OnboardingAnswerSet, based_on_id) if based_on_id is not None else None
    based_meta: dict[str, Any] = dict(based_set.field_meta or {}) if based_set is not None else {}
    based_accounts = {account.id: account for account in (based.bank_accounts if based is not None else [])}
    removals = {str(item) for item in body.remove_bank_account_ids or []}
    for index, item in enumerate(body.remove_bank_account_ids or []):
        if str(item) not in based_accounts:
            raise _invalid(f"removeBankAccountIds.{index}", "not a live bank account of the based-on answer set")
    sent_positions = {(entry.purpose, entry.position) for entry in entries}
    kept = {account_id: account for account_id, account in based_accounts.items() if account_id not in removals}
    copied = {
        account_id: account
        for account_id, account in kept.items()
        if (account.purpose, account.position) not in sent_positions
    }
    acks: dict[str, str] = {}
    for index, ack in enumerate(body.bank_mismatch_acks or []):  # B35: any kept based-on account
        if str(ack.bank_account_id) not in kept:
            raise _invalid(f"bankMismatchAcks.{index}.bankAccountId", "not a kept bank account of the based-on set")
        acks[str(ack.bank_account_id)] = ack.reason
    sources = {
        entry.index: _keep_current_source(session, entry, based_on_id) for entry in entries if entry.keep_current
    }

    submission = Submission()
    meta: dict[str, dict[str, str]] = {}

    def copy_meta(key: str) -> None:
        if isinstance(based_meta.get(key), dict):
            meta[key] = dict(based_meta[key])

    sent_answers = {item.question_key: item.value for item in body.answers or []}
    for key in ANSWER_KEYS:
        if key in sent_answers:
            submission.answers[key] = sent_answers[key]
            meta[key] = dict(ADMIN_META)
        elif based is not None:
            submission.answers[key] = based.answers[key]
            copy_meta(key)
    for category in CONTACT_CATEGORIES:
        if category in contacts:
            submission.contacts[category] = contacts[category]
            meta[f"contacts.{category}"] = dict(ADMIN_META)
        elif based is not None and based.contacts.get(category):
            submission.contacts[category] = list(based.contacts[category])
            copy_meta(f"contacts.{category}")
    for account in copied.values():
        submission.bank_accounts.append(BankValue(account.purpose, account.position, copy_of=account))
        copy_meta(f"bank.{account.purpose}.{account.position}")
    by_position = {(account.purpose, account.position): account for account in kept.values()}
    for entry in entries:
        source = sources.get(entry.index)
        if source is not None:
            submission.bank_accounts.append(BankValue(entry.purpose, entry.position, copy_of=source))
        else:  # fields not sent are copied from the based-on account at that position (none: empty)
            base = by_position.get((entry.purpose, entry.position))
            values = (plain_values(base) if base is not None else {}) | entry.sent
            submission.bank_accounts.append(BankValue(entry.purpose, entry.position, **values))
        meta[f"bank.{entry.purpose}.{entry.position}"] = dict(ADMIN_META)
    submission.bank_accounts.sort(key=lambda value: (_PURPOSE_ORDER[value.purpose], value.position))
    if "extra_answers" in body.model_fields_set:
        submission.extra_answers = body.extra_answers or None
    elif based_set is not None:
        submission.extra_answers = based_set.extra_answers
    submission.field_meta = meta

    answer_set_id = new_id()
    recorder = ChangeRecorder(
        session,
        module="onboarding",
        actor=actor,
        source="admin_edit",
        reason=body.reason,
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    answer_set = create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=airport,
        submission=submission,
        channel="admin_edit",
        parse_method="manual",
        cycle=None,
        email_id=None,
        inbound_email=None,
        submitted_at=now,
        submitted_by_email=None,
        raw_payload=raw_payload,
        attachment_ids=[],
        recorder=recorder,
        settings=settings,
        now=now,
        created_by=actor.user_id,
    )
    # Acks (B35): the new account at a kept based-on account's position keeps its acknowledgement while number, IFSC
    # and holder name are unchanged (copied or sent); an ack in the request is stored on that new account.
    new_accounts = {(row.purpose, row.position): row for row in live_accounts_of(session, answer_set.id)}
    label = f"{airport.icao_code}: answer set"
    for account_id, account in kept.items():
        new = new_accounts.get((account.purpose, account.position))
        if new is None:
            continue
        if _same_identity(account, new):
            for name in ACK_FIELDS:
                setattr(new, name, getattr(account, name))
        if account_id in acks:
            _store_ack(recorder, answer_set, label, new, acks[account_id], now)
    session.flush()
    report_ids = {(account.purpose, account.position): account_id for account_id, account in kept.items()}
    _mismatch_required([(report_ids.get(position, account.id), account) for position, account in new_accounts.items()])
    bump(answer_set)
    version = _confirm(session, airport, answer_set, recorder, settings, now, close_open_cycle=body.close_open_cycle)
    if based_on_id is not None:  # with no based-on set, the set's added rows already hold every path
        recorder.diff(
            ANSWER_SETS,
            answer_set.id,
            f"{airport.icao_code}: answers v{version}",
            flatten(session, based_on_id),
            flatten(session, answer_set.id),
        )
    return answer_set
