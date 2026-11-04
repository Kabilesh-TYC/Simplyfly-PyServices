"""Models of the answers and review group (PRD API §4.5, §11)."""

import re
import uuid
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, StringConstraints, model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding import options, questions
from pyservices.modules.onboarding.schemas.bank import BankAccountMasked
from pyservices.modules.onboarding.schemas.common import AirportRef, DateTimeZ, Phone, Reason, UserRef
from pyservices.modules.onboarding.schemas.files import Attachment

# The §4.6 order. The §11.1 value rules (positions, account number / IFSC normalisation, the 800-byte limits, contact
# rules) are applied by services/answers.py, so every 422 names its field and the rules exist once (B32).
ANSWER_KEYS = tuple(
    answer.key for storage in questions.CURRENT.QUESTION_STORAGE.values() for answer in storage.answer_keys
)
AnswerKey = Literal[ANSWER_KEYS]  # type: ignore[valid-type]
ContactCategory = Literal[options.CONTACT_CATEGORIES]  # type: ignore[valid-type]
BankPurpose = Literal[options.BANK_PURPOSES]  # type: ignore[valid-type]
TEXT_ANSWER_KEY = "landing_parking_restrictions"
TEXT_ANSWER_MAX = 500
MAX_CONTACTS = questions.CURRENT.MAX_CONTACTS_PER_CATEGORY
ACK_REASON_MAX = 500  # §3.1: mismatch acknowledgement reasons at most 500 characters
BANK_VALUE_FIELDS = ("account_holder", "bank_branch", "account_number", "ifsc", "billing_email", "fee_description")

# --- Responses (§4.5) ----------------------------------------------------------------------------------------------


class AnswerItem(CamelModel):
    question_key: str
    value: bool | str | None
    source: Literal["form", "rules", "ai", "admin", "carried"] | None
    confidence: Literal["high", "low"] | None


class Contact(CamelModel):
    category: str
    position: int
    organization_name: str | None
    contact_person: str | None
    email: str | None
    phone: str | None


class FieldMeta(CamelModel):
    source: str | None
    confidence: str | None


class AnswerSetFlags(CamelModel):
    bank_warnings: int
    low_confidence_fields: int
    data_changed_since_arrival: bool
    bank_validation_pending: int
    bank_notice_awaiting_approval: bool
    ai_skipped_budget: bool
    submitted_by_unknown: bool  # B102: sent from an address that is not one of the airport's contacts


class AnswerSetListItem(CamelModel):
    id: str
    airport: AirportRef
    status: Literal["needs_review", "confirmed", "rejected"]
    channel: str
    parse_method: str
    version_number: int | None
    submitted_at: DateTimeZ | None
    submitted_by_email: str | None
    cycle_id: str | None
    reviewed_at: DateTimeZ | None
    reviewed_by: UserRef | None
    flags: AnswerSetFlags
    created_at: DateTimeZ


class AnswerSetItems(CamelModel):
    items: list[AnswerSetListItem]


class AnswerComparison(CamelModel):
    question_key: str
    current: Any
    received: Any
    changed: bool


class ContactComparison(CamelModel):
    category: str
    changed: bool
    current: list[Contact]
    received: list[Contact]


class BankComparison(CamelModel):
    purpose: str
    position: int
    same_account: bool | None
    changed_fields: list[str]  # never values


class Comparison(CamelModel):
    against: Literal["current", "previous", "answer_set"]
    against_answer_set_id: str | None
    answers: list[AnswerComparison]
    contacts: list[ContactComparison]
    bank_accounts: list[BankComparison]
    refresh_on_confirm: list[str]  # B38: question keys (§4.6 order) confirm takes from the current set


class AnswerSet(AnswerSetListItem):
    """§4.5 ``AnswerSet`` without ``comparison`` (every endpoint except ``GET /answer-sets/{id}``)."""

    questionnaire_version: str
    email_id: str | None
    inbound_email_id: str | None
    based_on_answer_set_id: str | None
    answers: list[AnswerItem]  # always the 9 answer keys, in the order of §4.6
    contacts: list[Contact]  # by category (order of §4.6), then position
    contact_meta: dict[str, FieldMeta]
    bank_accounts: list[BankAccountMasked]  # by purpose (order of §4.6), then position
    extra_answers: dict[str, Any]
    attachments: list[Attachment]
    earlier_attachments: list[Attachment]  # B78: cheques of unchanged accounts, kept on the set they came with
    review_note: str | None
    updated_at: DateTimeZ
    lock_version: int


class AnswerSetDetail(AnswerSet):
    """``GET /answer-sets/{id}``: ``AnswerSet`` with ``comparison`` (§11.3)."""

    comparison: Comparison | None


# --- Requests (§11.1) ----------------------------------------------------------------------------------------------

_EXTRA_KEY_RE = re.compile(r"^[a-z0-9_]{1,80}$")
EXTRA_MAX_KEYS = 20
EXTRA_VALUE_MAX = 500


def _extra_answers(value: dict[str, Any]) -> dict[str, Any]:
    """§3.1 ``extraAnswers``: at most 20 keys matching ``^[a-z0-9_]{1,80}$``; values string ≤ 500, bool or null."""
    if len(value) > EXTRA_MAX_KEYS:
        raise ValueError("at most 20 keys")
    for key, item in value.items():
        if not _EXTRA_KEY_RE.fullmatch(key):
            raise ValueError("keys must match ^[a-z0-9_]{1,80}$")
        if isinstance(item, str):
            if len(item) > EXTRA_VALUE_MAX:
                raise ValueError("values are at most 500 characters")
        elif item is not None and not isinstance(item, bool):
            raise ValueError("values must be a string, a boolean or null")
    return value


ExtraAnswers = Annotated[dict[str, Any], AfterValidator(_extra_answers)]


class AnswerInput(RequestModel):
    """``AnswerInput``: ``value`` a string only for ``landing_parking_restrictions`` (≤ 500), else a bool."""

    question_key: AnswerKey
    value: bool | str | None

    @model_validator(mode="after")
    def _value_type(self) -> "AnswerInput":
        if self.question_key == TEXT_ANSWER_KEY:
            if isinstance(self.value, bool):
                raise ValueError("value must be a text")
            if self.value is not None and len(self.value) > TEXT_ANSWER_MAX:
                raise ValueError("value is at most 500 characters")
        elif self.value is not None and not isinstance(self.value, bool):
            raise ValueError("value must be true, false or null")
        return self


class ContactInput(RequestModel):
    organization_name: Annotated[str, StringConstraints(max_length=200)] | None = None
    contact_person: Annotated[str, StringConstraints(max_length=150)] | None = None
    email: EmailAddress | None = None
    phone: Phone | None = None


ContactsInput = dict[ContactCategory, Annotated[list[ContactInput], Field(max_length=MAX_CONTACTS)]]


class BankInput(RequestModel):
    """``BankInput`` (§11.1); its value rules are checked by the service. Fields not sent are told apart from ``null``
    with ``model_fields_set`` (§11.4)."""

    purpose: BankPurpose
    position: int
    keep_current: bool | None = None
    account_holder: str | None = None
    bank_branch: str | None = None
    account_number: str | None = None
    ifsc: str | None = None
    billing_email: EmailAddress | None = None
    fee_description: str | None = None

    def sent_values(self) -> dict[str, str | None]:
        """The value fields the client sent (``null`` included), by column name without ``_enc``."""
        return {name: getattr(self, name) for name in BANK_VALUE_FIELDS if name in self.model_fields_set}


class MismatchAckInput(RequestModel):
    bank_account_id: uuid.UUID
    reason: Annotated[str, StringConstraints(min_length=1, max_length=ACK_REASON_MAX)]


class _ContentInput(RequestModel):
    answers: list[AnswerInput] | None = None
    contacts: ContactsInput | None = None
    bank_accounts: list[BankInput] | None = None
    remove_bank_account_ids: list[uuid.UUID] | None = None
    extra_answers: ExtraAnswers | None = None

    @model_validator(mode="after")
    def _no_repeats(self) -> "_ContentInput":
        keys = [item.question_key for item in self.answers or []]
        if len(keys) != len(set(keys)):
            raise ValueError("each questionKey at most once")
        positions = [(item.purpose, item.position) for item in self.bank_accounts or []]
        if len(positions) != len(set(positions)):
            raise ValueError("each purpose and position at most once")
        return self


class AnswerSetUpdate(_ContentInput):
    """§11.4 ``PATCH /answer-sets/{id}``."""

    lock_version: int
    reason: Reason | None = None


class AnswerSetConfirm(RequestModel):
    """§11.5."""

    lock_version: int
    bank_mismatch_acks: list[MismatchAckInput] | None = None
    acknowledge_data_changed: bool | None = None
    reason: Reason | None = None


class AnswerSetReject(RequestModel):
    """§11.6."""

    lock_version: int
    review_note: Reason


class AdminEdit(_ContentInput):
    """§11.9 ``POST /airports/{id}/answer-sets``."""

    based_on_answer_set_id: uuid.UUID | None
    reason: Reason
    close_open_cycle: bool = False
    bank_mismatch_acks: list[MismatchAckInput] | None = None
