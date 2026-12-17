"""Models of the permissions and superadmins group (PRD API §16). Permission keys are without the ``onboarding.``
prefix in every body and response (stored with it)."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Reason, UserRef

SUPERADMIN_REASON_MAX = 500  # §3.1; core_superadmins.reason VARCHAR(500)
PermissionKey = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class CatalogItem(CamelModel):
    key: str
    label: str
    description: str
    admin_default: bool
    always_on: bool
    group: str


class Catalog(CamelModel):
    items: list[CatalogItem]


class DefaultItem(CamelModel):
    key: str
    allowed: bool
    source: Literal["database", "code"]
    lock_version: int | None


class Defaults(CamelModel):
    items: list[DefaultItem]


class PermissionRowChange(RequestModel):
    """``allowed: null`` deletes the row; ``lockVersion`` = the row's version, ``null`` = no row yet."""

    key: PermissionKey
    allowed: bool | None
    lock_version: int | None


class PermissionsPatch(RequestModel):
    """``PATCH /permissions/defaults`` and ``PATCH /admins/{userId}/permissions``; all-or-nothing."""

    changes: Annotated[list[PermissionRowChange], Field(min_length=1)]
    reason: Reason


class AdminItem(CamelModel):
    user_id: str
    name: str
    email: str | None
    node_role: str
    role: Literal["admin", "superadmin"]
    superadmin_confirmed: bool
    override_count: int
    last_activity_at: DateTimeZ | None


class Admins(CamelModel):
    items: list[AdminItem]
    # B105: true only with AUTH_SOURCE=local, where admins are created from the Access page (POST /accounts/admins)
    can_create_admins: bool = False


class AdminPermissionItem(CamelModel):
    key: str
    allowed: bool
    source: Literal["superadmin", "always_on", "admin", "default", "code"]
    lock_version: int | None  # of the override row; null when there is none


class AdminPermissions(CamelModel):
    user_id: str
    role: Literal["admin", "superadmin"]
    items: list[AdminPermissionItem]


class SuperadminItem(CamelModel):
    user_id: str
    name: str | None
    active: bool
    reason: str
    node_role: str | None  # null when not a live Node admin
    flagged: bool  # active and nodeRole is not superadmin
    updated_at: DateTimeZ
    updated_by: UserRef | None
    lock_version: int


class Superadmins(CamelModel):
    items: list[SuperadminItem]


SuperadminReason = Annotated[str, StringConstraints(min_length=1, max_length=SUPERADMIN_REASON_MAX)]


class SuperadminConfirm(RequestModel):
    """``lockVersion`` is required when a row exists (409 ``stale`` otherwise)."""

    reason: SuperadminReason
    lock_version: int | None = None


class SuperadminRevoke(RequestModel):
    reason: SuperadminReason
    lock_version: int
