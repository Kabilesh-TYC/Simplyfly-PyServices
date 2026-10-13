"""Models of the recipients group (PRD API §4.3, §8)."""

from typing import Annotated, Any, Literal

from pydantic import StringConstraints, ValidationInfo, field_validator, model_serializer, model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding import options
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Phone, Reason, ShortReason, with_key

RecipientName = Annotated[str, StringConstraints(max_length=150)]
DesignationOther = Annotated[str, StringConstraints(max_length=100)]
Designation = Literal[options.DESIGNATIONS]
MailRole = Literal[options.MAIL_ROLES]


# --- Responses -----------------------------------------------------------------------------------------------------


class Bounce(CamelModel):
    bounced_at: DateTimeZ | None
    reason: str | None
    count: int


class Recipient(CamelModel):
    id: str
    airport_id: str
    name: str | None
    designation: Designation
    designation_other: str | None
    email: str
    phone: str | None
    mail_role: MailRole
    do_not_contact: bool
    do_not_contact_reason: str | None
    bounce: Bounce
    usable: bool
    source: Literal["excel_import", "manual", "forwarded"]
    source_inbound_email_id: str | None  # B66: the forward request that added it
    created_at: DateTimeZ
    updated_at: DateTimeZ
    lock_version: int
    deleted_at: DateTimeZ | None


class RecipientWarning(CamelModel):
    code: Literal["email_used_by_other_airport"]
    icao_codes: list[str]


class RecipientCreated(Recipient):
    """§8.2: ``Recipient`` + ``warnings``, the key present only when there is a warning."""

    warnings: list[RecipientWarning] | None = None

    @model_serializer(mode="wrap")
    def _omit_empty_warnings(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        if not self.warnings:
            data.pop("warnings", None)
        return data


class RecipientList(CamelModel):
    items: list[Recipient]


# --- Requests ------------------------------------------------------------------------------------------------------


def _designation_other_required(value: str | None, info: ValidationInfo) -> str | None:
    if value is None and info.data.get("designation") == "other":
        raise ValueError("required when designation is other")
    return value


class RecipientCreate(RequestModel):
    """``RecipientCreate`` (§8.2; also the items of ``recipients`` in §7.4)."""

    name: RecipientName | None = None
    designation: Designation
    designation_other: DesignationOther | None = None
    email: EmailAddress
    phone: Phone | None = None
    mail_role: MailRole | None = None  # default: "to" for apd, else "cc"

    _check_other = field_validator("designation_other")(_designation_other_required)

    @model_validator(mode="before")
    @classmethod
    def _always_check_other(cls, data: Any) -> Any:
        return with_key(data, "designationOther", "designation_other")


class RecipientUpdate(RequestModel):
    """§8.3: ``lockVersion`` + any of ``name``, ``designation``, ``designationOther``, ``phone``; ``email`` → 422."""

    lock_version: int
    name: RecipientName | None = None
    designation: Designation = None  # type: ignore[assignment]  # optional, but never null when sent
    designation_other: DesignationOther | None = None
    phone: Phone | None = None
    email: Any = None
    reason: Reason | None = None

    @field_validator("email")
    @classmethod
    def _email_fixed(cls, value: Any) -> Any:
        raise ValueError("email cannot be changed")


class MailRoleChange(RequestModel):
    mail_role: MailRole
    lock_version: int
    reason: Reason | None = None


def _reason_required_when_on(value: str | None, info: ValidationInfo) -> str | None:
    if value is None and info.data.get("do_not_contact") is True:
        raise ValueError("required when doNotContact is true")
    return value


class DoNotContactChange(RequestModel):
    do_not_contact: bool
    reason: ShortReason | None = None  # stored in do_not_contact_reason
    lock_version: int

    _check_reason = field_validator("reason")(_reason_required_when_on)

    @model_validator(mode="before")
    @classmethod
    def _always_check_reason(cls, data: Any) -> Any:
        return with_key(data, "reason", "reason")


class ReasonAndVersion(RequestModel):
    """``{ reason: string, lockVersion: int }`` (§8.6 clear-bounce, §8.7 delete)."""

    reason: Reason
    lock_version: int
