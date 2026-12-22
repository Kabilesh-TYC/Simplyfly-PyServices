"""Models of the mail provider section of the Settings page (PRD mail settings §7, B111). A secret is accepted in a
request and never part of an answer."""

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr, StringConstraints

from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Reason, UserRef

Guid = Annotated[
    str,
    StringConstraints(pattern=r"^[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}$"),
    AfterValidator(str.lower),
]
Folder = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class MailAccountCheck(CamelModel):
    requested_at: DateTimeZ | None = None
    at: DateTimeZ | None = None
    ok: bool | None = None
    error: str | None = None


class MailAccountItem(CamelModel):
    """The defaults are those of a provider with nothing saved yet."""

    provider: Literal["gmail", "microsoft"]
    folders: list[str]
    address: str | None = None
    tenant_id: str | None = None
    client_id: str | None = None
    secret_set: bool = False
    secret_set_at: DateTimeZ | None = None
    secret_set_by: UserRef | None = None
    secret_readable: bool | None = None
    complete: bool = False
    in_use: bool = False
    check: MailAccountCheck = MailAccountCheck()
    lock_version: int | None = None
    updated_at: DateTimeZ | None = None
    updated_by: UserRef | None = None


class MailAccounts(CamelModel):
    in_use: Literal["file", "gmail", "microsoft"] | None
    not_set_up_reason: str | None
    accounts: list[MailAccountItem]


class MailAccountSave(RequestModel):
    """``secret`` absent or null keeps the saved one; ``lockVersion`` null when creating."""

    address: EmailAddress | None = None
    tenant_id: Guid | None = None
    client_id: Guid | None = None
    secret: SecretStr | None = None
    folders: Annotated[list[Folder], Field(min_length=1, max_length=10)]
    lock_version: int | None
    use: bool = False  # also put it in use when ready (§16: the page's one Save)
    reason: Reason | None = None


class MailInUse(RequestModel):
    provider: Literal["file", "gmail", "microsoft"]
    reason: Reason | None = None
