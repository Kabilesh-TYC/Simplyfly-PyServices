"""Creates the first PyServices superadmin for ``AUTH_SOURCE=local`` (B104). Run once per environment; every other
admin is meant to be created later from the Access page.

    uv run python scripts/create_superadmin.py <email> [--first-name <name>] [--last-name <name>]

Without names, the app shows the account by its email (B106).

The password is asked twice at a hidden prompt, never taken as an argument, so it stays out of the shell history.
In one transaction the script inserts the ``accounts_admins`` row (bcrypt, Node's format) and confirms the
``core_superadmins`` row through the same code as ``pyservices superadmins confirm`` (recorded in the history), so
the account is a superadmin as soon as it signs in. Nothing is half-created: on any refusal or error both are rolled
back. Writes to ``DATABASE_URL``; prints the user ID only, never the password or its hash.
"""

import argparse
import getpass
import sys

import pymysql
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from pyservices.accounts.directory import LocalAdminDirectory
from pyservices.accounts.models import AccountsAdmin
from pyservices.accounts.service import normalise_email
from pyservices.accounts.tokens import hash_password
from pyservices.core.cli import Refused, confirm
from pyservices.core.config import get_settings
from pyservices.core.db import SessionLocal, get_engine
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.ids import new_id
from pyservices.core.logging import db_error_summary

PASSWORD_MIN = 12
PASSWORD_MAX_BYTES = 72  # bcrypt ignores anything after 72 bytes
EMAIL_MAX = 254  # accounts_admins.email VARCHAR(254)
NAME_MAX = 255  # accounts_admins.first_name / last_name VARCHAR(255)
CREATED_BY = "script:create_superadmin"
REASON = "first superadmin, created by scripts/create_superadmin.py"


def _email(value: str) -> str:
    email = normalise_email(value)
    local, at, domain = email.partition("@")
    if not at or not local or "." not in domain or " " in email or len(email) > EMAIL_MAX:
        raise argparse.ArgumentTypeError("not a valid email address")
    return email


def _name(value: str) -> str | None:
    """Trimmed; blank means no name."""
    name = value.strip()
    if len(name) > NAME_MAX:
        raise argparse.ArgumentTypeError(f"must be at most {NAME_MAX} characters")
    return name or None


def _password() -> str:
    password = getpass.getpass("Password: ")
    if len(password) < PASSWORD_MIN:
        raise Refused(f"the password must be at least {PASSWORD_MIN} characters")
    if len(password.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise Refused(f"the password must be at most {PASSWORD_MAX_BYTES} bytes")
    if getpass.getpass("Password again: ") != password:
        raise Refused("the passwords don't match")
    return password


def create(email: str, first_name: str | None = None, last_name: str | None = None) -> str:
    """Creates the superadmin; returns its user ID."""
    if get_settings().auth_source != "local":
        raise Refused("accounts are used only with AUTH_SOURCE=local")
    engine = get_engine()
    print(f"Database: {engine.url.database} on {engine.url.host}")
    with SessionLocal() as session:
        taken = session.scalar(select(func.count()).select_from(AccountsAdmin).where(AccountsAdmin.email == email))
        if taken:
            raise Refused("an account with this email already exists")
        password_hash = hash_password(_password())
        user_id = new_id()
        session.add(
            AccountsAdmin(
                id=new_id(),
                user_id=user_id,
                first_name=first_name,
                last_name=last_name,
                email=email,
                password_hash=password_hash,
                role="superadmin",
                created_by=CREATED_BY,
                updated_by=CREATED_BY,
            )
        )
        session.flush()
        try:
            # The directory runs on this session, so it sees the uncommitted row; confirm() commits both.
            confirm(session, LocalAdminDirectory(engine).bound(session), user_id, REASON)
        except BaseException:
            session.rollback()
            raise
    return user_id


def main() -> int:
    parser = argparse.ArgumentParser(description="Create the first PyServices superadmin (AUTH_SOURCE=local).")
    parser.add_argument("email", type=_email)
    parser.add_argument("--first-name", type=_name)
    parser.add_argument("--last-name", type=_name)
    args = parser.parse_args()
    try:
        user_id = create(args.email, args.first_name, args.last_name)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    except ConfigMissing as exc:
        print(f"{exc} is not set", file=sys.stderr)
        return 1
    except (SQLAlchemyError, pymysql.err.Error) as exc:
        print(f"database error: {db_error_summary(exc)}", file=sys.stderr)  # never the message: it repeats values
        return 1
    except KeyboardInterrupt:
        print("cancelled; nothing was created", file=sys.stderr)
        return 1
    print(f"Superadmin created: {args.email} (userId {user_id}). Sign in with this email and password.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
