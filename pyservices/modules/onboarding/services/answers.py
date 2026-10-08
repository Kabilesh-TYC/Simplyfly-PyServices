"""Answer sets (PRD API §11, §23.5).

- ``reject_answer_set`` (§11.6, B17, B26), built in MS2.
- MS5 (B32): the §11.1 value rules as plain functions (used by the reply parser now, by the §11 endpoints and the form
  later), the submission shapes, ``current_content`` (an airport's current set, for carry-over), and
  ``create_answer_set`` (§23.5 steps 1-5) shared by replies, the form and admin edits.

The §11 endpoints are MS6.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, object_session

from pyservices.core import clock, crypto
from pyservices.core.crypto import LIMIT_BODY, LIMIT_EMAIL, LIMIT_NAME, LIMIT_SHORT, normalize_account_number
from pyservices.core.crypto import normalize_ifsc as _normalize_ifsc
from pyservices.core.exceptions import PlaintextTooLong, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreFile
from pyservices.core.validators import validate_email_address
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingInboundEmail,
)
from pyservices.modules.onboarding.services.bank import validate_on_arrival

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
MAX_CONTACTS = questions.CURRENT.MAX_CONTACTS_PER_CATEGORY  # 10 per category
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
    source = {"email_reply": "rules", "hosted_form": "form", "admin_edit": "admin"}.get(channel, "rules")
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
