"""Parsing replies (PRD API §23.5): the rules parser, carry-over (B13) and the outcome of one reply.

The rules parser is pure functions (``parse_reply_text`` = steps 1-8):

1. text = the text body, its lines broken by the sender's mail app joined again (B120), or the HTML converted to text
   (``core.templates.html_to_text``, B30);
2. the quoted part is cut (``On … wrote:``, also broken over up to 3 lines, ``--Original Message--``, a ``_____``
   line, or ``From:`` followed within 4 lines by ``Sent:`` / ``Date:``) and lines starting with ``>`` dropped;
3. question lines (``1.1`` … ``4.3`` followed by ``…:``) start a question's value, which runs to the next question
   line or the ``Attachments`` line;
4. bank questions: sub-field lines and five-part lines give accounts (B20: two accounts' fields are never mixed);
5. values: yes / no, emails, phones, contacts per line (B20: several values on one line give several contacts),
   ``not applicable`` and ``none available`` flags;
6. bank values and contact emails validated with the §11.1 rules (invalid → empty + ``low``);
7. ``field_meta``: ``rules`` / ``high``, ``low`` for blocks of more than 5 lines and unrecognised yes / no;
8. ``found`` = the questions (of 14) with any value; ``ratio = found × 100 / 14``.

Parser warnings are codes only (never a value).

AI fallback (MS9, §23.5 with B42): when ``ai.fallback_enabled`` and ``ratio < ai.trigger_threshold_pct``, the reply is
parsed in two transactions around one AI call (``core.ai.call_ai``): (a) the rules run and the transaction ends
without a set (``AiDue``); (b) the call and its ``core_ai_calls`` row are committed together with the reply's
``ai_call_id`` (also for ``skipped_budget``); (c) the reply is locked and checked again, the AI fills the questions
the rules left empty (the unit is the question, B33 / B42), carry-over fills the rest, and the set is created. A
reply found ``received`` with a ``success`` / ``error`` call already ends ``failed`` (``AiCallInterrupted``) and is
never called again.
"""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import ai, crypto
from pyservices.core.config import Settings
from pyservices.core.exceptions import InvalidBankValue
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreAiCall
from pyservices.core.templates import html_to_text
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.models import (
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
)
from pyservices.modules.onboarding.schemas.answers import AnswerInput, BankInput, ContactInput
from pyservices.modules.onboarding.services import answers as answer_service
from pyservices.modules.onboarding.services.airports import lock_airport, open_cycle_of
from pyservices.modules.onboarding.services.answers import (
    BankValue,
    ContactValue,
    CurrentContent,
    Submission,
)

logger = logging.getLogger(__name__)

MODULE = "onboarding"
AIRPORT = Actor(type="airport")  # B3: no name, email or user id
NO_ANSWERS = "no answers found"
QUESTION_COUNT = 14

# --- Patterns (§23.5) ------------------------------------------------------------------------------------------------

_ON_WROTE = re.compile(r"^On .+ wrote:\s*$")
_ON_WROTE_LINES = 3  # mail apps break the line too
_QUOTE_STARTS = (
    re.compile(r"^-{2,}\s*Original Message\s*-{2,}"),
    re.compile(r"^_{5,}\s*$"),
)
_FROM_LINE = re.compile(r"^From: ")
_SENT_LINE = re.compile(r"^(Sent|Date): ")
_QUESTION_LINE = re.compile(r"^\s*\**\s*(\d)\.(\d)\b[^:\n]*:\s*(.*)$")
_ATTACHMENTS_LINE = re.compile(r"^\s*\**\s*Attachments\b", re.IGNORECASE)
_BANK_FIELD = re.compile(
    r"^\s*(account holder name|bank name\s*(?:&|and)\s*branch|account number|ifsc(?: code)?|billing email(?: id)?)"
    r"\s*:\s*(.*)$",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"\+?\d[\d\s()\-]{5,17}\d")
_NOT_APPLICABLE = re.compile(r"\b(not applicable|n/?a)\b", re.IGNORECASE)
_NONE_AVAILABLE = re.compile(r"^(none|nil|no|not available|n/?a)\b", re.IGNORECASE)
_ORGANIZATION_STRIP = " \t,;:-–|"
_WORD_STRIP = ".,;:!?-–()[]*\"'"
_YES = frozenset({"yes", "y", "true"})
_NO = frozenset({"no", "n", "false"})
# A word that contains "@": the email pattern is searched inside it, and one with non-ASCII characters is a non-ASCII
# address (rule 6: dropped, never cut down to its ASCII part).
_ADDRESS_WORD = re.compile(r"[^\s,;:<>()\[\]\"']+@[^\s,;:<>()\[\]\"']+")
PHONE_DIGITS = (7, 15)
JOINED_LINES = 500  # B120: only the first lines of the text are joined (a reply's answers are at its top)
_CELL_END = re.compile(r"</(?:li|td|th|h[1-6])\s*>", re.IGNORECASE)  # line ends that html_to_text does not know
MULTI_LINE = 5  # step 7: a block of more than 5 lines is low confidence

# Question number ("1.1") → question key, in questionnaire order.
QUESTION_NUMBERS: dict[str, str] = {
    question.short_label.split(" ", 1)[0]: question.key for question in questions.CURRENT.QUESTIONNAIRE.questions
}
STORAGE = questions.CURRENT.QUESTION_STORAGE
YES_NO_ONLY = ("slot_format", "ppr_mandatory")  # questions answered by yes / no alone (their answer key = question key)
NONE_FLAGS = {
    "gha_contacts": "gha_none_available",
    "catering_contacts": "catering_none_available",
    "mro_contacts": "mro_none_available",
}
_BANK_KEYS = {
    "account holder name": "account_holder",
    "bank name": "bank_branch",
    "account number": "account_number",
    "ifsc": "ifsc",
    "billing email": "billing_email",
}


@dataclass
class ParsedReply:
    """The rules result: the submission (before carry-over), what was found, and warning codes (never values)."""

    submission: Submission
    found: int
    warnings: list[str] = field(default_factory=list)

    @property
    def ratio(self) -> float:
        return self.found * 100 / QUESTION_COUNT


# --- Steps 1-3 -------------------------------------------------------------------------------------------------------


def reply_text(text_body: str | None, html_body: str | None) -> str:
    """Step 1."""
    if text_body is None:
        return html_to_text(html_body) if html_body is not None else ""
    return join_broken_lines(text_body, html_body) if html_body is not None else text_body


def _plain(line: str) -> str:
    """The line without the ``*`` of bold text, whitespace runs as one space."""
    return " ".join(line.replace("*", "").split())


def join_broken_lines(text: str, html: str) -> str:
    """B120: Gmail breaks the text body's lines at about 77 characters, its HTML does not. A line is joined to the one
    before it only when the HTML has the two as one line, so lines the sender wrote apart stay apart."""
    html_lines = "\n".join(_plain(line) for line in html_to_text(_CELL_END.sub("<br>", html)).splitlines())
    lines = text.splitlines(keepends=True)
    joined: list[str] = []
    for line in lines[:JOINED_LINES]:
        if joined and line.strip() and joined[-1].strip():
            whole = f"{joined[-1].rstrip()} {line.lstrip()}"
            if _plain(whole) in html_lines:
                joined[-1] = whole
                continue
        joined.append(line)
    return "".join(joined + lines[JOINED_LINES:])


def cut_quoted(text: str) -> list[str]:
    """Step 2: the lines before the quoted part, without lines starting with ``>``."""
    lines = text.splitlines()
    end = len(lines)
    for index, line in enumerate(lines):
        if (
            any(pattern.match(line) for pattern in _QUOTE_STARTS)
            or any(_ON_WROTE.match(" ".join(lines[index : index + n])) for n in range(1, _ON_WROTE_LINES + 1))
            or _FROM_LINE.match(line)
            and any(_SENT_LINE.match(after) for after in lines[index + 1 : index + 5])
        ):
            end = index
            break
    return [line for line in lines[:end] if not line.startswith(">")]


def question_blocks(lines: list[str]) -> dict[str, list[str]]:
    """Step 3: question key → its value lines (the rest of the question line first). Lines before the first question
    line and after the ``Attachments`` line belong to no question; a number outside the questionnaire is no question
    line."""
    blocks: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in lines:
        match = _QUESTION_LINE.match(line)
        key = QUESTION_NUMBERS.get(f"{match.group(1)}.{match.group(2)}") if match else None
        if key is not None:
            current = blocks.setdefault(key, [])
            current.append(match.group(3))
        elif _ATTACHMENTS_LINE.match(line):
            current = None
        elif current is not None:
            current.append(line)
    return blocks


def _value_lines(block: list[str]) -> list[str]:
    return [line.strip() for line in block if line.strip()]


# --- Step 5: values ------------------------------------------------------------------------------------------------


def yes_no(text: str) -> bool | None:
    """The first word: ``yes|y|true`` → True, ``no|n|false`` → False, else None."""
    words = text.split()
    if not words:
        return None
    word = words[0].strip(_WORD_STRIP).lower()
    return True if word in _YES else False if word in _NO else None


@dataclass
class _Found:
    """Emails and phones of one line, in order, with the text before the first of them."""

    emails: list[str]
    phones: list[str]
    organization: str | None
    dropped: bool  # an address was dropped (non-ASCII, or not valid by the §3.1 rule)


def _emails(line: str) -> tuple[list[tuple[int, int, str]], bool]:
    """Address matches as ``(start, end, address)``, and whether a non-ASCII address was dropped (rule 6)."""
    found, non_ascii = [], False
    for word in _ADDRESS_WORD.finditer(line):
        if not word.group().isascii():
            non_ascii = True
            continue
        match = EMAIL_RE.search(word.group())
        if match is not None:
            found.append((word.start() + match.start(), word.start() + match.end(), match.group()))
    return found, non_ascii


def _phones(line: str) -> list[tuple[int, int, str]]:
    """Phones: ``\\+?\\d[\\d\\s()\\-]{5,17}\\d`` with 7-15 digits, whitespace runs as one space, at most 20 characters
    (the §3.1 phone rule)."""
    found = []
    for match in PHONE_RE.finditer(line):
        phone = " ".join(match.group().split())
        digits = sum(ch.isdigit() for ch in phone)
        if PHONE_DIGITS[0] <= digits <= PHONE_DIGITS[1] and answer_service.is_valid_phone(phone):
            found.append((match.start(), match.end(), phone))
    return found


def find_values(line: str) -> _Found:
    emails, non_ascii = _emails(line)
    masked = _ADDRESS_WORD.sub(lambda word: " " * len(word.group()), line)  # no phones inside addresses
    phones = _phones(masked)
    starts = [start for start, _, _ in emails] + [start for start, _, _ in phones]
    organization = line[: min(starts)].strip(_ORGANIZATION_STRIP) if starts else None
    valid_emails = [address for _, _, address in emails if answer_service.is_valid_email(address)]
    dropped = non_ascii or len(valid_emails) < len(emails)
    return _Found(valid_emails, [phone for _, _, phone in phones], organization or None, dropped)


class _Builder:
    """Collects one reply's values, field_meta and warnings."""

    def __init__(self) -> None:
        self.submission = Submission()
        self.warnings: list[str] = []
        self.low: set[str] = set()

    def meta(self, key: str, low: bool = False) -> None:
        if low:
            self.low.add(key)
        self.submission.field_meta[key] = {"source": "rules", "confidence": "low" if key in self.low else "high"}

    def answer(self, key: str, value: bool | str | None, text: str, low: bool) -> None:
        self.submission.answers[key] = value
        if value is not None:
            self.meta(key, low)
        elif text.strip():  # unrecognised yes / no
            self.meta(key, True)

    def contact(self, category: str, contact: ContactValue) -> None:
        error = answer_service.contact_rule_error(category, contact.email, contact.phone)
        if error is not None:
            self.warnings.append("contact_dropped")
            return
        contacts = self.submission.contacts.setdefault(category, [])
        if len(contacts) >= answer_service.MAX_CONTACTS:
            self.warnings.append("contact_limit")
            self.low.add(f"contacts.{category}")
            return
        contacts.append(contact)

    def contact_lines(self, category_of: Any, lines: list[str], low: bool) -> None:
        """B20: a line with n emails and m phones gives max(n, m) contacts with the line's organisation."""
        for line in lines:
            category = category_of(line)
            found = find_values(line)
            count = max(len(found.emails), len(found.phones))
            organization = found.organization
            if organization is not None and len(organization) > answer_service.ORGANIZATION_MAX:
                organization = None
                self.low.add(f"contacts.{category}")
            if found.dropped:
                self.warnings.append("email_dropped")
                self.low.add(f"contacts.{category}")
            if count > 1:
                self.low.add(f"contacts.{category}")
            for k in range(count):
                email = found.emails[k] if k < len(found.emails) else None
                phone = found.phones[k] if k < len(found.phones) else None
                self.contact(category, ContactValue(organization_name=organization, email=email, phone=phone))
            if low:
                self.low.add(f"contacts.{category}")

    def single_values(self, category: str, lines: list[str], low: bool, contacts_of: Any) -> None:
        """1.2 / 1.3: one contact per email / phone; a line with more than one makes the category low (B20)."""
        for line in lines:
            found = find_values(line)
            contacts = contacts_of(found)
            if found.dropped:
                self.warnings.append("email_dropped")
            if found.dropped or len(contacts) > 1 or low:
                self.low.add(f"contacts.{category}")
            for contact in contacts:
                self.contact(category, contact)

    def finish(self) -> Submission:
        for category in self.submission.contacts:
            self.meta(f"contacts.{category}")
        for key in list(self.submission.field_meta):
            self.meta(key)
        return self.submission


# --- Step 4 and 6: bank accounts -----------------------------------------------------------------------------------


@dataclass
class _Account:
    values: dict[str, list[str]] = field(default_factory=dict)  # field -> the values given (billing: all)
    lines: int = 0


def _bank_key(label: str) -> str:
    label = " ".join(label.lower().split())
    for prefix, key in _BANK_KEYS.items():
        if label.startswith(prefix):
            return key
    raise ValueError("unknown bank field")


def _five_parts(line: str) -> list[str] | None:
    """A line of five or more comma-separated parts whose parts from the fifth on are all email addresses."""
    parts = [part.strip() for part in line.split(",")]
    if len(parts) < 5 or not all(EMAIL_RE.fullmatch(part) for part in parts[4:]):
        return None
    return parts


def bank_accounts(lines: list[str]) -> tuple[list[_Account], list[str]]:
    """Step 4: the accounts of one bank question, in the order given, and warning codes."""
    accounts: list[_Account] = []
    current = _Account()
    warnings: list[str] = []

    def close() -> None:
        nonlocal current
        if current.values:
            accounts.append(current)
        current = _Account()

    for line in lines:
        match = _BANK_FIELD.match(line)
        if match is not None:
            key, value = _bank_key(match.group(1)), match.group(2).strip()
            if not value:
                continue
            if key != "billing_email" and key in current.values:  # B20: a repeated field starts the next account
                close()
            current.values.setdefault(key, []).append(value)
            current.lines += 1
            continue
        parts = _five_parts(line)
        if parts is not None:  # one account in draft order; the fifth and later parts are billing emails
            close()
            names = ("account_holder", "bank_branch", "account_number", "ifsc")
            current.values = {name: [part] for name, part in zip(names, parts, strict=False) if part}
            current.values["billing_email"] = parts[4:]
            current.lines = 1
            close()
    close()
    kept = []
    for account in accounts:
        if "account_holder" not in account.values and "account_number" not in account.values:
            warnings.append("account_dropped")
        else:
            kept.append(account)
    return kept, warnings


def _bank_value(purpose: str, position: int, account: _Account) -> tuple[BankValue, bool]:
    """Step 6: §11.1 checks; an invalid value is left empty. Returns the value and whether it is low confidence."""
    value = BankValue(purpose=purpose, position=position)
    low = account.lines > MULTI_LINE
    for name in ("account_holder", "bank_branch"):
        text = account.values.get(name, [None])[0]
        if text is not None and not answer_service.within_text_limit(text):
            text, low = None, True
        setattr(value, name, text)
    if "account_number" in account.values:
        try:
            value.account_number = answer_service.clean_account_number(account.values["account_number"][0])
        except InvalidBankValue:
            low = True
    if "ifsc" in account.values:
        try:
            value.ifsc = answer_service.clean_ifsc(account.values["ifsc"][0])
        except InvalidBankValue:
            low = True
    if "billing_email" in account.values:
        addresses = [address for text in account.values["billing_email"] for address in EMAIL_RE.findall(text)]
        valid = [address for address in addresses if answer_service.is_valid_email(address)]
        value.billing_email = valid[0] if valid else None
        if len(addresses) != 1 or not valid:  # B20: one billing email per account; the reviewer sees the reply
            low = True
    return value, low


# --- Steps 1-8 -----------------------------------------------------------------------------------------------------


def parse_reply_text(text: str) -> ParsedReply:
    """Steps 2-8 on the text of step 1."""
    builder = _Builder()
    blocks = question_blocks(cut_quoted(text))
    for key, block in blocks.items():
        lines = _value_lines(block)
        if not lines:
            continue
        joined = "\n".join(lines)
        low = len(lines) > MULTI_LINE
        storage = STORAGE[key]
        if storage.bank_purpose is not None:
            _parse_bank(builder, storage.bank_purpose, lines)
        elif key == "slot_request_emails":  # one slot_request contact per email
            builder.single_values("slot_request", lines, low, lambda f: [ContactValue(email=e) for e in f.emails])
        elif key == "slot_followup":  # yes / no + one slot_followup contact per phone
            builder.answer("slot_followup", yes_no(joined), joined, low)
            builder.single_values("slot_followup", lines, low, lambda f: [ContactValue(phone=p) for p in f.phones])
        elif key == "aocc_contacts":
            builder.contact_lines(lambda line: "aocc", lines, low)
        elif key == "landing_parking_restrictions":
            text_value = joined[: answer_service.TEXT_ANSWER_MAX]
            builder.answer("landing_parking_restrictions", text_value, text_value, low)
        elif key == "atc_satco_contacts":
            if _NOT_APPLICABLE.search(joined):
                builder.answer("atc_satco_not_applicable", True, joined, low)
            builder.contact_lines(lambda line: "satco" if "satco" in line.lower() else "atc", lines, low)
        elif key == "security_team_required":
            answer = yes_no(joined)
            builder.answer("security_team_required", answer, joined, low)
            contact_lines = lines
            if answer is not None:  # the contacts follow the yes / no word
                first = lines[0].split(None, 1)
                contact_lines = first[1:] + lines[1:]
            builder.contact_lines(lambda line: "security_org", contact_lines, low)
        elif key in NONE_FLAGS:
            category = storage.contact_categories[0]
            if _NONE_AVAILABLE.match(joined):
                builder.answer(NONE_FLAGS[key], True, joined, low)
            builder.contact_lines(lambda line, category=category: category, lines, low)
        else:  # YES_NO_ONLY
            builder.answer(key, yes_no(joined), joined, low)
    submission = builder.finish()
    return ParsedReply(submission=submission, found=found_questions(submission), warnings=builder.warnings)


def _parse_bank(builder: _Builder, purpose: str, lines: list[str]) -> None:
    accounts, warnings = bank_accounts(lines)
    builder.warnings += warnings
    limit = answer_service.MAX_ACCOUNTS[purpose]
    over = len(accounts) > limit
    if over:  # further accounts dropped; the kept ones are low confidence
        builder.warnings.append("account_limit")
        accounts = accounts[:limit]
    for position, account in enumerate(accounts, start=1):
        value, low = _bank_value(purpose, position, account)
        builder.submission.bank_accounts.append(value)
        builder.meta(f"bank.{purpose}.{position}", low or over)


def has_value(submission: Submission, storage: Any) -> bool:
    """A question (§4.6 row) has a value: its answer key, a contact in any of its categories, or an account of its
    purpose."""
    return (
        any(submission.answers.get(answer.key) is not None for answer in storage.answer_keys)
        or any(submission.contacts.get(category) for category in storage.contact_categories)
        or any(account.purpose == storage.bank_purpose for account in submission.bank_accounts)
    )


def found_questions(submission: Submission) -> int:
    """Step 8: the questions (of 14) with any value in the reply."""
    return sum(has_value(submission, storage) for storage in STORAGE.values())


# --- Carry-over (B13) ----------------------------------------------------------------------------------------------

CARRIED = {"source": "carried", "confidence": "high"}


def carry_over(submission: Submission, current: CurrentContent | None) -> Submission:
    """B13 / B33, email replies only. The unit is the question (§4.6 row): a question with no value in the reply
    (exactly what ``found`` counts) gets the current set's answer keys, the contacts of all its categories and its live
    accounts (same positions, encrypted values and HMAC copied), each ``carried`` / ``high``; a question with any value
    in the reply copies nothing, so a reply is never mixed with current values."""
    if current is None:
        return submission
    for storage in STORAGE.values():
        if has_value(submission, storage):
            continue
        for answer in storage.answer_keys:
            value = current.answers.get(answer.key)
            if value is not None:
                submission.answers[answer.key] = value
                submission.field_meta[answer.key] = dict(CARRIED)
        for category in storage.contact_categories:
            contacts = current.contacts.get(category)
            if contacts:
                submission.contacts[category] = [ContactValue(**vars(contact)) for contact in contacts]
                submission.field_meta[f"contacts.{category}"] = dict(CARRIED)
        for account in current.bank_accounts:
            if storage.bank_purpose is not None and account.purpose == storage.bank_purpose:
                submission.bank_accounts.append(
                    BankValue(purpose=account.purpose, position=account.position, copy_of=account)
                )
                submission.field_meta[f"bank.{account.purpose}.{account.position}"] = dict(CARRIED)
    submission.bank_accounts.sort(key=lambda value: (answer_service.BANK_PURPOSES.index(value.purpose), value.position))
    return submission


# --- AI values (§23.5, §23.6, B42) ---------------------------------------------------------------------------------

AI_META = {"source": "ai", "confidence": "low"}
AI_PURPOSE = "reply_parse"
AI_INTERRUPTED = "AiCallInterrupted"
_LABELS = {question.key: question.label for question in questions.CURRENT.QUESTIONNAIRE.questions}
# The prompt's questions and output keys (core.ai.base.system_prompt), from questions.CURRENT.
AI_SCHEMA: dict[str, Any] = {
    "questions": [{"number": number, "key": key, "label": _LABELS[key]} for number, key in QUESTION_NUMBERS.items()],
    "answerKeys": {answer.key: answer.type for storage in STORAGE.values() for answer in storage.answer_keys},
    "contactCategories": list(answer_service.CONTACT_CATEGORIES),
    "bankPurposes": dict(answer_service.MAX_ACCOUNTS),
}


def ai_due(parsed: ParsedReply, settings: Mapping[str, Any]) -> bool:
    """§23.5: ``ai.fallback_enabled`` and ``ratio < ai.trigger_threshold_pct``."""
    return bool(settings["ai.fallback_enabled"]) and parsed.ratio < settings["ai.trigger_threshold_pct"]


def _valid_part(model: Any, value: Any) -> Any | None:
    """The part validated with its §11.1 input model, or None: an invalid part is dropped, and so is a part that still
    holds a ``[[…]]`` placeholder after unmasking (B42)."""
    if not isinstance(value, dict) or ai.has_placeholder(value):
        return None
    try:
        return model.model_validate(value)
    except ValidationError:
        return None


def ai_submission(data: Mapping[str, Any]) -> Submission:
    """The AI's unmasked data as a submission, every part checked with the §11.1 input models and rules (invalid parts
    dropped). Each kept part is ``ai`` / ``low``."""
    result = Submission()
    answers = data.get("answers")
    for key, value in answers.items() if isinstance(answers, dict) else ():
        item = _valid_part(AnswerInput, {"questionKey": key, "value": value})
        if item is not None and item.value is not None:
            result.answers[item.question_key] = item.value
            result.field_meta[item.question_key] = dict(AI_META)
    contacts = data.get("contacts")
    for category, items in contacts.items() if isinstance(contacts, dict) else ():
        if category not in answer_service.CONTACT_CATEGORIES or not isinstance(items, list):
            continue
        for item in items:
            contact = _valid_part(ContactInput, item)
            if contact is None or answer_service.contact_rule_error(category, contact.email, contact.phone):
                continue
            kept = result.contacts.setdefault(category, [])
            if len(kept) < answer_service.MAX_CONTACTS:
                kept.append(
                    ContactValue(contact.organization_name, contact.contact_person, contact.email, contact.phone)
                )
                result.field_meta[f"contacts.{category}"] = dict(AI_META)
    accounts = data.get("bankAccounts")
    taken: set[tuple[str, int]] = set()
    for item in accounts if isinstance(accounts, list) else ():
        account = _valid_part(BankInput, item)
        if account is None or account.keep_current:
            continue
        try:
            [entry] = answer_service.checked_bank([account])
        except HttpError:
            continue
        if (entry.purpose, entry.position) in taken:
            continue
        taken.add((entry.purpose, entry.position))
        result.bank_accounts.append(BankValue(entry.purpose, entry.position, **entry.sent))
        result.field_meta[f"bank.{entry.purpose}.{entry.position}"] = dict(AI_META)
    return result


def fill_from_ai(submission: Submission, values: Submission) -> bool:
    """B42: the unit is the question. A question with any rules value takes nothing from the AI; an empty question
    takes the AI's values for all its answer keys, contact categories and bank accounts. Returns whether anything was
    taken."""
    taken = False
    for storage in STORAGE.values():
        if has_value(submission, storage) or not has_value(values, storage):
            continue
        taken = True
        for answer in storage.answer_keys:
            if values.answers.get(answer.key) is not None:
                submission.answers[answer.key] = values.answers[answer.key]
                submission.field_meta[answer.key] = dict(AI_META)
        for category in storage.contact_categories:
            if values.contacts.get(category):
                submission.contacts[category] = list(values.contacts[category])
                submission.field_meta[f"contacts.{category}"] = dict(AI_META)
        for account in values.bank_accounts:
            if account.purpose == storage.bank_purpose:
                submission.bank_accounts.append(account)
                submission.field_meta[f"bank.{account.purpose}.{account.position}"] = dict(AI_META)
    submission.bank_accounts.sort(key=lambda value: (answer_service.BANK_PURPOSES.index(value.purpose), value.position))
    return taken


# --- The outcome of one reply (§23.5) ------------------------------------------------------------------------------


@dataclass(frozen=True)
class AiDue:
    """Transaction (a) ended without a set: the AI is due for this reply. ``text`` = the reply's text without its
    quoted part (memory only)."""

    inbound_id: str
    text: str


@dataclass(frozen=True)
class AiStep:
    """The committed AI call of a reply (b): its id and, when it succeeded, the AI's data (unmasked)."""

    call_id: str
    data: dict[str, Any] | None


def _decrypt(token: bytes | None) -> str | None:
    return None if token is None else crypto.get_crypto().decrypt_text(token)


def process_reply(
    session: Session, inbound_id: str, settings: Mapping[str, Any], now: datetime, ai_step: AiStep | None = None
) -> str | AiDue:
    """One matched reply in ``received``, in one transaction (the caller commits or rolls back): transaction (a)
    without ``ai_step``, (c) with it. Returns ``answer_set_created``, ``parsed`` (nothing found), ``failed`` (an
    interrupted AI call, B42), ``skipped`` (no longer waiting), or ``AiDue`` ((a) only: the AI step comes next)."""
    airport_id, email_id = session.execute(
        select(OnboardingInboundEmail.matched_airport_id, OnboardingInboundEmail.matched_email_id).where(
            OnboardingInboundEmail.id == inbound_id
        )
    ).one()
    # Lock order (§3.6): the airport, the cycle, the email, then the reply.
    airport = lock_airport(session, airport_id)
    email = session.get(OnboardingEmail, email_id) if email_id is not None else None
    cycle = None
    if email is not None and email.kind in ("request", "reminder", "forward") and email.cycle_id is not None:
        cycle = session.get(OnboardingCycle, email.cycle_id, with_for_update=True, populate_existing=True)
    else:
        cycle = open_cycle_of(session, airport.id, for_update=True)
    if email is not None:
        session.get(OnboardingEmail, email.id, with_for_update=True, populate_existing=True)
    inbound = session.get(OnboardingInboundEmail, inbound_id, with_for_update=True, populate_existing=True)
    if (inbound.kind, inbound.match_status, inbound.processing_status) != ("reply", "matched", "received"):
        return "skipped"
    if inbound.matched_airport_id != airport.id:
        return "skipped"  # moved by a person in between; the next run takes it
    if ai_step is not None:
        if inbound.ai_call_id != ai_step.call_id:
            return "skipped"  # (c): changed in between; the next run finds the call and ends it failed
    elif inbound.ai_call_id is not None:
        call = session.get(CoreAiCall, inbound.ai_call_id)
        if call is None or call.status != "skipped_budget":  # B42: a paid call is never repeated automatically
            inbound.processing_status = "failed"
            inbound.processing_error = AI_INTERRUPTED
            session.flush()
            return "failed"
        ai_step = AiStep(call.id, None)  # the budget skip is recorded already: go on with the rules values

    text = reply_text(_decrypt(inbound.text_body_enc), _decrypt(inbound.html_body_enc))
    parsed = parse_reply_text(text)
    if parsed.warnings and ai_step is None:
        logger.info("reply_parse_warnings", extra={"inbound_email_id": inbound.id, "warnings": parsed.warnings})
    if ai_step is None and ai_due(parsed, settings):
        return AiDue(inbound.id, "\n".join(cut_quoted(text)))  # (a) ends here; nothing written

    submission = parsed.submission
    succeeded = ai_step is not None and ai_step.data is not None
    ai_values = fill_from_ai(submission, ai_submission(ai_step.data)) if succeeded else False
    parse_method = "rules_ai" if succeeded else "rules"
    inbound.parse_method = parse_method
    inbound.rules_fields_found = parsed.found  # the rules only (B42)
    inbound.ai_call_id = ai_step.call_id if ai_step is not None else None
    if parsed.found == 0 and not ai_values:
        inbound.processing_status = "parsed"
        inbound.processing_error = NO_ANSWERS
        session.flush()
        return "parsed"

    current = answer_service.current_content(session, airport.current_answer_set_id)
    submission = carry_over(submission, current)
    answer_set_id = new_id()  # before the recorder (related)
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=AIRPORT,
        source="airport_submission",
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    attachment_ids = list(
        session.scalars(select(OnboardingAttachment.id).where(OnboardingAttachment.inbound_email_id == inbound.id))
    )
    answer_service.create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=airport,
        submission=submission,
        channel="email_reply",
        parse_method=parse_method,
        cycle=cycle,
        email_id=email.id if email is not None else None,
        inbound_email=inbound,
        submitted_at=inbound.received_at,
        submitted_by_email=inbound.from_address,
        raw_payload=text,
        attachment_ids=attachment_ids,
        recorder=recorder,
        settings=settings,
        now=now,
    )
    inbound.processing_status = "answer_set_created"
    session.flush()
    return "answer_set_created"


def request_ai(
    session: Session,
    due: AiDue,
    settings: Mapping[str, Any],
    app_settings: Settings,
    provider_factory: ai.ProviderFactory,
    now: datetime,
) -> AiStep:
    """(b): the budget check and the call (``core.ai.call_ai``); its row and the reply's ``ai_call_id`` are written
    together for the caller to commit at once (also for ``skipped_budget`` and errors)."""
    outcome = ai.call_ai(
        session,
        module=MODULE,
        purpose=AI_PURPOSE,
        related=("inbound_email", due.inbound_id),
        text=due.text,
        schema=AI_SCHEMA,
        settings=settings,
        app_settings=app_settings,
        provider_factory=provider_factory,
        now=now,
    )
    inbound = session.get(OnboardingInboundEmail, due.inbound_id, with_for_update=True, populate_existing=True)
    inbound.ai_call_id = outcome.call.id
    session.flush()
    return AiStep(outcome.call.id, outcome.data)
