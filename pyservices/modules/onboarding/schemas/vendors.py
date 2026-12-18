"""Third-party vendors of an airport (B107)."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Phone

VENDOR_CATEGORIES = ("gha", "catering", "mro")  # ck_ove_category, in display order (not a /meta list)
VendorCategory = Literal["gha", "catering", "mro"]
OrganizationName = Annotated[str, StringConstraints(max_length=200)]
ContactPerson = Annotated[str, StringConstraints(max_length=150)]
VendorEmail = Annotated[EmailAddress, StringConstraints(max_length=254)]

MAX_PER_CATEGORY = 10  # as the form's organisation lists (``data-max``)


class Vendor(CamelModel):
    id: str
    airport_id: str
    category: VendorCategory
    organization_name: str
    contact_person: str | None
    email: str | None
    phone: str | None
    created_at: DateTimeZ
    updated_at: DateTimeZ
    lock_version: int


class VendorList(CamelModel):
    items: list[Vendor]


class VendorRow(RequestModel):
    """A row of the save: without ``id`` a new vendor; with ``id`` and ``lockVersion`` an existing one, changed when
    its values differ."""

    id: str | None = None
    lock_version: int | None = None
    category: VendorCategory
    organization_name: OrganizationName
    contact_person: ContactPerson | None = None
    email: VendorEmail | None = None
    phone: Phone | None = None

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
