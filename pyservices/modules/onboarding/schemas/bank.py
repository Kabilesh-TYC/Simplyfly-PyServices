"""Models of the bank group (PRD API §4.7, §12). MS6 built ``BankAccountMasked`` for the ``AnswerSet`` response
(B34); MS7 adds the §12 endpoints, which reuse it."""

from typing import Annotated, Literal

from pydantic import StringConstraints

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, EmailListItem, Reason, UserRef

NOTICE_REASON_MAX = 500  # §3.1: notice discard reasons at most 500 characters


class MismatchAck(CamelModel):
    by: UserRef
    at: DateTimeZ
    reason: str


class AccountValidation(CamelModel):
    status: str
    method: str | None
    name_match_score: int | None
    ifsc_bank: str | None
    ifsc_branch: str | None
    validated_at: DateTimeZ | None
    carried_over: bool
    mismatch_ack: MismatchAck | None


class AccountMeta(CamelModel):
    source: str | None
    confidence: str | None


class AlsoUsedBy(CamelModel):
    airport_id: str
    icao_code: str
    answer_set_id: str


class BankAccountMasked(CamelModel):
    """Values masked as DB §10.5: account number ``••••4321``, IFSC ``SBIN0••••••``, holder ``R•••• K••••``, billing
    email ``a•••@example.org``; bank / branch and fee description in full."""

    id: str
    purpose: str
    position: int
    account_holder: str | None
    bank_branch: str | None
    account_number: str | None
    ifsc: str | None
    billing_email: str | None
    fee_description: str | None
    validation: AccountValidation
    also_used_by: list[AlsoUsedBy]
    meta: AccountMeta | None  # B38: the set's field_meta entry bank.<purpose>.<position>


class ValidationTrigger(CamelModel):
    type: str
    user: UserRef | None


class BankValidation(CamelModel):
    """§4.7: ``nameAtBank`` masked like a holder name; ``providerReference`` ``••••`` when present; ``costInr``
    rounded to 2 decimals."""

    id: str
    method: str
    provider: str | None
    status: str
    name_at_bank: str | None
    name_match_score: int | None
    ifsc_bank: str | None
    ifsc_branch: str | None
    provider_reference: str | None
    error_code: str | None
    cost_inr: float | None
    triggered_by: ValidationTrigger
    requested_at: DateTimeZ
    completed_at: DateTimeZ | None


class BankValidationItems(CamelModel):
    items: list[BankValidation]


class Revealed(CamelModel):
    """§12.2 / §12.4: the value in full (null when there is none), shown for 30 seconds."""

    field: str
    value: str | None
    hide_after_seconds: int = 30


class AccountReveal(RequestModel):
    field: Literal["accountNumber", "ifsc", "accountHolder", "billingEmail"]


class ValidationReveal(RequestModel):
    field: Literal["nameAtBank", "providerReference"]


class ValidateRequest(RequestModel):
    """§12.5."""

    method: Literal["ifsc_lookup", "provider"]
    reason: Reason


class ValidationQueued(CamelModel):
    validation_id: str


class ManualValidation(RequestModel):
    """§12.6."""

    status: Literal["valid", "invalid", "name_mismatch"]
    reason: Reason


class BankNoticeItem(EmailListItem):
    """§12.7: ``EmailListItem`` + ``purposes`` (from ``render_context.accounts``, in their order, each once)."""

    answer_set_id: str
    purposes: list[str]


class NoticeApprove(RequestModel):
    lock_version: int


class NoticeDiscard(RequestModel):
    """§12.9: the discard reason at most 500 characters (§3.1)."""

    reason: Annotated[str, StringConstraints(min_length=1, max_length=NOTICE_REASON_MAX)]
    lock_version: int


class WebhookOutcome(CamelModel):
    status: Literal["ok", "ignored"]
