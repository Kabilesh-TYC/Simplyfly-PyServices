"""Models of the bank group (PRD API §4.7). MS6 builds ``BankAccountMasked`` for the ``AnswerSet`` response (B34);
MS7 adds the §12 endpoints and reuses it."""

from pyservices.core.http import CamelModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, UserRef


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
