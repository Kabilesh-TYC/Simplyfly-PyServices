"""Third-party vendors of an airport (B107) and their bank details (B118)."""

from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, StringConstraints, model_validator

from pyservices.core.crypto import normalize_account_number, normalize_ifsc
from pyservices.core.exceptions import InvalidBankValue
from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Phone

VENDOR_CATEGORIES = ("gha", "catering", "mro")  # ck_ove_category, in display order (not a /meta list)
VendorCategory = Literal["gha", "catering", "mro"]
OrganizationName = Annotated[str, StringConstraints(max_length=200)]
ContactPerson = Annotated[str, StringConstraints(max_length=150)]
VendorEmail = Annotated[EmailAddress, StringConstraints(max_length=254)]


def _bank_value(clean: Callable[[str], str]) -> AfterValidator:
    """``clean`` as a field check: its fixed message, never the value."""

    def check(value: str) -> str:
        try:
            return clean(value)
        except InvalidBankValue as exc:
            raise ValueError(str(exc)) from None

    return AfterValidator(check)


BankText = Annotated[str, StringConstraints(max_length=200)]
AccountNumber = Annotated[str, _bank_value(normalize_account_number)]
Ifsc = Annotated[str, _bank_value(normalize_ifsc)]

MAX_PER_CATEGORY = 10  # as the form's organisation lists (``data-max``)


class VendorBank(CamelModel):
    """Masked, except bank and branch (as §4.7 ``BankAccountMasked``)."""

    account_holder: str
    bank_branch: str | None
    account_number: str
    ifsc: str


class Vendor(CamelModel):
    id: str
    airport_id: str
    category: VendorCategory
    organization_name: str
    contact_person: str | None
    email: str | None
    phone: str | None
    bank: VendorBank | None
    created_at: DateTimeZ
    updated_at: DateTimeZ
    lock_version: int


class VendorList(CamelModel):
    items: list[Vendor]


class VendorBankInput(RequestModel):
    """The whole account, in full: it is added or replaced, never changed one field at a time."""

    account_holder: BankText
    bank_branch: BankText | None = None
    account_number: AccountNumber
    ifsc: Ifsc


class VendorRow(RequestModel):
    """A row of the save: without ``id`` a new vendor; with ``id`` and ``lockVersion`` an existing one, changed when
    its values differ. ``bank``: an account to add or replace, null to remove it; left out = unchanged (B118)."""

    id: str | None = None
    lock_version: int | None = None
    category: VendorCategory
    organization_name: OrganizationName
    contact_person: ContactPerson | None = None
    email: VendorEmail | None = None
    phone: Phone | None = None
    bank: VendorBankInput | None = None

    @model_validator(mode="after")
    def _check(self) -> "VendorRow":
        if (self.id is None) != (self.lock_version is None):
            raise ValueError("id and lockVersion go together")
        if self.email is None and self.phone is None:
            raise ValueError("an email or a phone number is required")
        return self


class VendorRemoval(RequestModel):
    id: str
    lock_version: int


class VendorsSave(RequestModel):
    """``PATCH /airports/{id}/vendors``: the changes, not a replacement. Rows not named are left as they are."""

    rows: list[VendorRow] = Field(default_factory=list, max_length=3 * MAX_PER_CATEGORY)
    removed: list[VendorRemoval] = Field(default_factory=list, max_length=3 * MAX_PER_CATEGORY)


class VendorReveal(RequestModel):
    field: Literal["accountNumber", "ifsc", "accountHolder"]
