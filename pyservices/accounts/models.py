"""The ``accounts_*`` tables (migration 0009, B104): PyServices' own login, used only when ``AUTH_SOURCE=local``.

They mirror the DDL column for column, constraint for constraint (``tests/db/test_schema.py`` compares them).
"""

from datetime import datetime

from sqlalchemy import Index, SmallInteger, String, UniqueConstraint, text
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from pyservices.core.models import Base, Check, Code, Id, UtcDateTime
from pyservices.core.models.core import SoftDeleteColumns, StandardColumns, created_at_column


class AccountsAdmin(SoftDeleteColumns, StandardColumns, Base):
    """An onboarding admin who signs in to PyServices itself. ``user_id`` keeps Node's ``Admins.userId`` for admins
    copied from Node; ``password_hash`` is bcrypt (Node's format); ``email`` is lowercased."""

    __tablename__ = "accounts_admins"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_accounts_admins_user"),
        UniqueConstraint("email", name="uq_accounts_admins_email"),
        Check("role IN ('admin','superadmin')", "ck_aa_role"),
        Check("email = LOWER(email)", "ck_aa_email_lower"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    password_hash: Mapped[str] = mapped_column(Code(255), nullable=False)
    role: Mapped[str] = mapped_column(Code(20), nullable=False)


class AccountsRefreshToken(Base):
    """The one stored refresh token of an admin (a new login replaces it), as its SHA-256 hash."""

    __tablename__ = "accounts_refresh_tokens"
    __table_args__ = (
        UniqueConstraint("user_id", name="uq_accounts_refresh_tokens_user"),
        UniqueConstraint("token_hash", name="uq_accounts_refresh_tokens_token"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    token_hash: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()


class AccountsPasswordOtp(Base):
    """The one password-reset code of an email, as an HMAC. ``verified_at`` is set by ``/user/verify``; the row is
    deleted by ``/user/update``, which needs it."""

    __tablename__ = "accounts_password_otps"
    __table_args__ = (
        UniqueConstraint("email", name="uq_accounts_password_otps_email"),
        Check("attempts >= 0", "ck_apo_attempts"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    otp_hash: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    attempts: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    verified_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class AccountsLoginFailure(Base):
    """One failed login of an email, for the lockout; pruned during login."""

    __tablename__ = "accounts_login_failures"
    __table_args__ = (Index("ix_accounts_login_failures_email", "email", "failed_at"),)

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), nullable=False)
    failed_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
