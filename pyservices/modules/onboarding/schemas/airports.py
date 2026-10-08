"""Models of the airports group (PRD API §4.3, §7)."""

import re
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, Field, StringConstraints, ValidationInfo, field_validator, model_validator

from pyservices.core.http import CamelModel, RequestModel, Uppercase
from pyservices.modules.onboarding import options
from pyservices.modules.onboarding.schemas.common import (
    AirportMailing,
    Cycle,
    DateTimeZ,
    Reason,
    RecipientCounts,
    ShortReason,
    UserRef,
    with_key,
)
from pyservices.modules.onboarding.schemas.recipients import RecipientCreate

OperatorType = Literal[options.OPERATOR_TYPES]
MAX_RECIPIENTS = 10


def _matches(regex: str, message: str) -> AfterValidator:
    pattern = re.compile(regex)

    def check(value: str) -> str:
        if not pattern.fullmatch(value):
            raise ValueError(message)
        return value

    return AfterValidator(check)


IcaoCode = Annotated[Uppercase, _matches(r"[A-Z]{4}", "must be 4 letters A-Z")]
IataCode = Annotated[Uppercase, _matches(r"[A-Z]{3}", "must be 3 letters A-Z")]
AirportName = Annotated[str, StringConstraints(max_length=200)]
OperatorName = Annotated[str, StringConstraints(max_length=255)]
State = Annotated[str, StringConstraints(max_length=100)]
City = Annotated[str, StringConstraints(max_length=150)]
NotContactableReason = Annotated[str, StringConstraints(max_length=255)]


# --- Responses -----------------------------------------------------------------------------------------------------


class AirportBase(CamelModel):
    id: str
    icao_code: str
    iata_code: str | None
    name: str
    city: str
    state: str
    operator_type: OperatorType
    operator_name: str
    is_active: bool
    email_contactable: bool
    answer_status: str
    last_confirmed_at: DateTimeZ | None
    recipients: RecipientCounts
    deleted_at: DateTimeZ | None


class ListMailing(CamelModel):
    state: str
    next_send_due_at: DateTimeZ | None
    next_send_kind: Literal["request", "reminder"] | None
    paused_until: DateTimeZ | None
    pause_code: str | None


class AirportListItem(AirportBase):
    mailing: ListMailing


class CurrentAnswerSet(CamelModel):
    id: str
    version_number: int
    confirmed_at: DateTimeZ  # = reviewed_at


class Airport(AirportBase):
    not_contactable_reason: str | None
    atc_satco_applicable: bool
    source: Literal["excel_import", "manual"]
    source_import_id: str | None
    mailing: AirportMailing
    current_answer_set: CurrentAnswerSet | None
    open_cycle: Cycle | None
    created_at: DateTimeZ
    created_by: UserRef | None
    updated_at: DateTimeZ
    updated_by: UserRef | None
    deleted_by: UserRef | None
    lock_version: int


class FacetValue(CamelModel):
    value: str
    count: int


class Facets(CamelModel):
    state: list[FacetValue]
    operator_type: list[FacetValue]
    answer_status: list[FacetValue]
    mailing_state: list[FacetValue]


# --- Requests ------------------------------------------------------------------------------------------------------


class MailingCreate(RequestModel):
    auto_mailing_enabled: bool


def _reason_required_when_not_contactable(value: str | None, info: ValidationInfo) -> str | None:
    if value is None and info.data.get("email_contactable") is False:
        raise ValueError("required when emailContactable is false")
    return value


class AirportCreate(RequestModel):
    """§7.4."""

    icao_code: IcaoCode
    iata_code: IataCode | None = None
    name: AirportName
    operator_name: OperatorName
    operator_type: OperatorType
    state: State
    city: City
    atc_satco_applicable: bool | None = None  # null / omitted → default from the operator type (DB §8.2)
    email_contactable: bool
    not_contactable_reason: NotContactableReason | None = None
    is_active: bool = True
    recipients: list[RecipientCreate] = Field(default_factory=list, max_length=MAX_RECIPIENTS)
    mailing: MailingCreate | None = None  # needs airport_mailing.edit

    _check_reason = field_validator("not_contactable_reason")(_reason_required_when_not_contactable)

    @model_validator(mode="before")
    @classmethod
    def _always_check_reason(cls, data: Any) -> Any:
        return with_key(data, "notContactableReason", "not_contactable_reason")

    @field_validator("recipients")
    @classmethod
    def _no_duplicate_emails(cls, recipients: list[RecipientCreate]) -> list[RecipientCreate]:
        emails = [recipient.email.lower() for recipient in recipients]
        if len(set(emails)) != len(emails):
            raise ValueError("duplicate email in recipients")
        return recipients


class AirportUpdate(RequestModel):
    """§7.5: ``lockVersion`` + any of the fields below; a field that is sent is never null unless it is nullable."""

    lock_version: int
    icao_code: Any = None
    iata_code: IataCode | None = None
    name: AirportName = None  # type: ignore[assignment]
    operator_name: OperatorName = None  # type: ignore[assignment]
    operator_type: OperatorType = None  # type: ignore[assignment]
    state: State = None  # type: ignore[assignment]
    city: City = None  # type: ignore[assignment]
    atc_satco_applicable: bool = None  # type: ignore[assignment]
    email_contactable: bool = None  # type: ignore[assignment]
    not_contactable_reason: NotContactableReason | None = None
    is_active: bool = None  # type: ignore[assignment]
    reason: Reason | None = None

    @field_validator("icao_code")
    @classmethod
    def _icao_fixed(cls, value: Any) -> Any:
        raise ValueError("ICAO cannot be changed")


class AirportDelete(RequestModel):
    lock_version: int
    reason: Reason


class AirportRestore(RequestModel):
    lock_version: int
    reason: ShortReason  # copied into pause_reason (§3.1, §7.7)
