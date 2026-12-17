"""Login, lockout and refresh tokens of PyServices' own login (plan-pyservices-login §2, B104).

All on the request's session; the caller commits. Emails are compared trimmed and lowercased, as Node normalises them;
passwords are used exactly as sent. Nothing here logs an email, a password, a token or a hash.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from pyservices.accounts.models import AccountsAdmin, AccountsLoginFailure, AccountsRefreshToken
from pyservices.accounts.tokens import REFRESH_TTL, check_password, token_hash
from pyservices.core import clock
from pyservices.core.ids import new_id

# The lockout (§2.2): this many failed logins of one email within the window lock it for the window.
MAX_FAILURES = 10
LOCKOUT_WINDOW = timedelta(minutes=15)
KEEP_FAILURES = timedelta(days=1)  # older failures of an email are deleted at its next failed login


def normalise_email(email: str) -> str:
    return email.strip().lower()


def live_admin_by_email(session: Session, email: str) -> AccountsAdmin | None:
    return session.scalar(
        select(AccountsAdmin).where(AccountsAdmin.email == normalise_email(email), AccountsAdmin.deleted_at.is_(None))
    )


def live_admin_by_user_id(session: Session, user_id: str) -> AccountsAdmin | None:
    return session.scalar(
        select(AccountsAdmin).where(AccountsAdmin.user_id == user_id, AccountsAdmin.deleted_at.is_(None))
    )


def _locked(session: Session, email: str, now: datetime) -> bool:
    recent = session.scalar(
        select(func.count())
        .select_from(AccountsLoginFailure)
        .where(AccountsLoginFailure.email == email, AccountsLoginFailure.failed_at > now - LOCKOUT_WINDOW)
    )
    return (recent or 0) >= MAX_FAILURES


def _record_failure(session: Session, email: str, now: datetime) -> None:
    session.execute(
        delete(AccountsLoginFailure).where(
            AccountsLoginFailure.email == email, AccountsLoginFailure.failed_at < now - KEEP_FAILURES
        )
    )
    session.add(AccountsLoginFailure(id=new_id(), email=email, failed_at=now))


def authenticate(session: Session, email: str, password: str) -> AccountsAdmin | None:
    """The live admin whose email and password match, or None. A locked email (§2.2) never matches; a failure is
    recorded; a success clears the email's failures. The password check runs in every case, so the time taken
    doesn't tell whether the email has an account or is locked."""
    email = normalise_email(email)
    now = clock.utcnow()
    admin = live_admin_by_email(session, email)
    matched = check_password(password, admin.password_hash if admin else None)
    if _locked(session, email, now) or not matched or admin is None:
        _record_failure(session, email, now)
        return None
    session.execute(delete(AccountsLoginFailure).where(AccountsLoginFailure.email == email))
    return admin


def store_refresh_token(session: Session, user_id: str, token: str) -> None:
    """Keeps ``token`` as the admin's one refresh token; a previous one stops working (as in Node)."""
    session.execute(delete(AccountsRefreshToken).where(AccountsRefreshToken.user_id == user_id))
    session.flush()  # the unique user_id is free before the new row goes in
    session.add(
        AccountsRefreshToken(
            id=new_id(), user_id=user_id, token_hash=token_hash(token), expires_at=clock.utcnow() + REFRESH_TTL
        )
    )


@dataclass(frozen=True)
class StoredToken:
    found: bool
    expired: bool


def stored_refresh_token(session: Session, user_id: str, token: str) -> StoredToken:
    """Whether ``token`` is the admin's stored refresh token (locked for update), and whether it has expired."""
    row = session.scalar(
        select(AccountsRefreshToken)
        .where(AccountsRefreshToken.user_id == user_id, AccountsRefreshToken.token_hash == token_hash(token))
        .with_for_update()
    )
    if row is None:
        return StoredToken(found=False, expired=False)
    return StoredToken(found=True, expired=row.expires_at <= clock.utcnow())


def forget_refresh_token(session: Session, token: str) -> None:
    """Logout: the token stops working (whoever it belonged to)."""
    session.execute(delete(AccountsRefreshToken).where(AccountsRefreshToken.token_hash == token_hash(token)))


def forget_user_tokens(session: Session, user_id: str) -> None:
    session.execute(delete(AccountsRefreshToken).where(AccountsRefreshToken.user_id == user_id))
