"""Admin accounts from the Access page (B105): ``POST /api/v1/accounts/admins``, confirmed superadmins only, mounted
only when ``AUTH_SOURCE=local`` (with Node's login, admins are created in Node).

Unlike the login routes, these follow PyServices' own API conventions (plain JSON, the app's error format, Bearer
auth). The superadmin sets the first password in the form; the API only receives it, stores a bcrypt hash and never
sends a password back. A new ``superadmin`` is created with that role but is not confirmed: like any other, it waits on
the Superadmins card until a superadmin confirms it (N6, B43). The change set (module ``core``, source ``admin_edit``)
holds names, email and role, never the password or its hash; nothing here logs them either.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.accounts.models import AccountsAdmin
from pyservices.accounts.service import normalise_email
from pyservices.accounts.tokens import hash_password
from pyservices.core.auth import require_superadmin
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute, CamelModel, HttpError, RequestModel
from pyservices.core.http import _normalise as normalise_request
from pyservices.core.ids import new_id
from pyservices.core.permissions import AuthUser

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

ENTITY_TYPE = "accounts_admins"
LABEL = "admin account"  # never a name: the label is stored in plain text
NAME_MAX = 255  # accounts_admins.first_name / last_name VARCHAR(255)
EMAIL_MAX = 254  # accounts_admins.email VARCHAR(254)
PASSWORD_MIN = 12
PASSWORD_MAX_BYTES = 72  # bcrypt ignores anything after 72 bytes
MSG_EMAIL_TAKEN = "An account with this email already exists."

Superadmin = Annotated[AuthUser, Depends(require_superadmin())]


class AdminCreate(RequestModel):
    """Every field but ``password`` is trimmed (``""`` → null → 422). The password is kept exactly as typed: trimming
    it would store a different password from the one the superadmin hands over, so spaces at either end are refused
    instead."""

    first_name: Annotated[str, Field(min_length=1, max_length=NAME_MAX)]
    last_name: Annotated[str, Field(min_length=1, max_length=NAME_MAX)]
    email: Annotated[str, Field(min_length=3, max_length=EMAIL_MAX, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")]
    role: Literal["admin", "superadmin"]
    password: str

    @model_validator(mode="before")
    @classmethod
    def _normalise_input(cls, data: Any) -> Any:
        # Same name as RequestModel's validator, so it replaces it (pydantic overrides validators by name).
        if not isinstance(data, dict):
            return data
        normalised = normalise_request({key: value for key, value in data.items() if key != "password"})
        if "password" in data:
            normalised["password"] = data["password"]
        return normalised

    @field_validator("email")
    @classmethod
    def _lowercase(cls, value: str) -> str:
        return normalise_email(value)

    @field_validator("password")
    @classmethod
    def _password(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("must not start or end with a space")
        if len(value) < PASSWORD_MIN:
            raise ValueError(f"must be at least {PASSWORD_MIN} characters")
        if len(value.encode("utf-8")) > PASSWORD_MAX_BYTES:
            raise ValueError(f"must be at most {PASSWORD_MAX_BYTES} bytes")
        return value


class AdminCreated(CamelModel):
    user_id: str
    name: str
    email: str
    role: Literal["admin", "superadmin"]


def _email_taken(session: Session, email: str) -> bool:
    """Deleted accounts count: the email is unique across all rows."""
    return bool(session.scalar(select(func.count()).select_from(AccountsAdmin).where(AccountsAdmin.email == email)))


@router.post("/admins", status_code=201, response_model=AdminCreated)
def create_admin(body: AdminCreate, request: Request, session: DbSession, user: Superadmin) -> AdminCreated:
    """201 with the new account; 409 ``email_taken`` when any account (deleted ones too) has the email."""
    if _email_taken(session, body.email):
        raise HttpError(409, "email_taken", MSG_EMAIL_TAKEN)
    actor = request.state.actor
    row = AccountsAdmin(
        id=new_id(),
        user_id=new_id(),
        first_name=body.first_name,
        last_name=body.last_name,
        email=body.email,
        password_hash=hash_password(body.password),
        role=body.role,
        created_by=actor.user_id,
        updated_by=actor.user_id,
    )
    session.add(row)
    ChangeRecorder(session, module="core", actor=actor, source="admin_edit").added(
        ENTITY_TYPE,
        row.id,
        LABEL,
        {"first_name": row.first_name, "last_name": row.last_name, "email": row.email, "role": row.role},
    )
    session.flush()
    return AdminCreated(user_id=row.user_id, name=f"{row.first_name} {row.last_name}", email=row.email, role=row.role)
