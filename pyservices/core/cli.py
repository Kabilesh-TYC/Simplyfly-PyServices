"""The ``pyservices`` command (PRD database §10.13).

    pyservices superadmins list
    pyservices superadmins confirm <userId> --reason "<text>"
    pyservices superadmins revoke  <userId> --reason "<text>"
    pyservices dev [--port 8080]      # development only: the API and the worker together (pyservices/dev.py)

Exit codes: 0 success, 2 usage error, 1 refusal (message on stderr, no secrets). Uses ``DATABASE_URL`` (the app user)
and the active admin directory: the Node lookup (``NODE_DB_NAME``) with ``AUTH_SOURCE=node``, ``accounts_admins`` with
``AUTH_SOURCE=local`` (B104). Changes are recorded in the history (``source='superadmins'``, actor
``cli``). Database errors are caught here: stderr and the log get the class, MySQL code and constraint name only,
never the error's message (MySQL repeats the duplicate value).
"""

import argparse
import logging
import sys
from collections.abc import Sequence

import pymysql
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from pyservices.core.admin_directory import AdminDirectory, build_admin_directory
from pyservices.core.clock import iso_z
from pyservices.core.config import get_settings
from pyservices.core.db import SessionLocal, get_engine
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.locking import bump
from pyservices.core.logging import db_error_summary, setup_logging
from pyservices.core.models.core import CoreSuperadmin

logger = logging.getLogger(__name__)

CLI_ACTOR = Actor(type="system", name="cli")
REASON_MAX = 500  # core_superadmins.reason VARCHAR(500)
ENTITY_TYPE = "core_superadmins"


class Refused(Exception):
    """A refusal: printed on stderr, exit code 1."""


def _reason(value: str) -> str:
    reason = value.strip()
    if not reason or len(reason) > REASON_MAX:
        raise argparse.ArgumentTypeError(f"must be 1 to {REASON_MAX} characters")
    return reason


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pyservices")
    groups = parser.add_subparsers(dest="group", required=True)
    superadmins = groups.add_parser("superadmins", help="confirm, revoke or list PyServices superadmins")
    commands = superadmins.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="list the core_superadmins rows")
    for name, help_text in (
        ("confirm", "make a live Node superadmin a PyServices superadmin"),
        ("revoke", "revoke a PyServices superadmin"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("user_id", metavar="userId")
        command.add_argument("--reason", required=True, type=_reason)
    dev = groups.add_parser("dev", help="development only: run the API (with reload) and the worker together")
    dev.add_argument("--port", type=int, default=8080)
    return parser


def _superadmin_row(session: Session, user_id: str) -> CoreSuperadmin | None:
    return session.scalar(
        select(CoreSuperadmin)
        .where(CoreSuperadmin.admin_user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _recorder(session: Session, reason: str) -> ChangeRecorder:
    return ChangeRecorder(session, module="core", actor=CLI_ACTOR, source="superadmins", reason=reason)


def confirm(session: Session, directory: AdminDirectory, user_id: str, reason: str) -> str:
    """Upserts an active row for a live superadmin of the active directory (Node's ``Admins``, or ``accounts_admins``
    with ``AUTH_SOURCE=local``, B104); records ``active`` false/None → true. The row holds the directory's spelling of
    the id (``Admins.userId`` compares case-insensitively, B22). The messages keep the word "Node" in both modes."""
    admin = directory.lookup_live(user_id)
    if admin is None or admin.role != "superadmin":
        raise Refused("not a live Node superadmin")
    user_id = admin.user_id
    row = _superadmin_row(session, user_id)
    if row is not None and row.active:
        return "already an active superadmin; nothing changed"
    recorder = _recorder(session, reason)
    if row is None:
        row = CoreSuperadmin(id=new_id(), admin_user_id=user_id, active=True, reason=reason)
        session.add(row)
        recorder.changed(ENTITY_TYPE, row.id, "superadmin", "active", None, True)
    else:
        recorder.changed(ENTITY_TYPE, row.id, "superadmin", "active", row.active, True)
        row.active = True
        row.reason = reason
        bump(row)
    session.commit()
    return "confirmed"


def revoke(session: Session, user_id: str, reason: str) -> str:
    """Sets ``active = FALSE`` on an active row; records ``active`` true → false. May revoke the last superadmin."""
    row = _superadmin_row(session, user_id)
    if row is None or not row.active:
        raise Refused("not an active superadmin")
    _recorder(session, reason).changed(ENTITY_TYPE, row.id, "superadmin", "active", True, False)
    row.active = False
    row.reason = reason
    bump(row)
    session.commit()
    return "revoked"


def list_superadmins(session: Session, directory: AdminDirectory) -> list[str]:
    """One tab-separated line per row: userId, active, reason, updated_at, live Node superadmin (no emails)."""
    lines = ["userId\tactive\treason\tupdated_at\tlive_node_superadmin"]
    for row in session.scalars(select(CoreSuperadmin).order_by(CoreSuperadmin.admin_user_id)):
        admin = directory.lookup_live(row.admin_user_id)
        live = admin is not None and admin.role == "superadmin"
        lines.append(
            "\t".join(
                [
                    row.admin_user_id,
                    "yes" if row.active else "no",
                    row.reason.replace("\t", " ").replace("\n", " "),
                    iso_z(row.updated_at),
                    "yes" if live else "no",
                ]
            )
        )
    return lines


def _run(args: argparse.Namespace, session: Session | None, directory: AdminDirectory | None) -> None:
    if directory is None:
        try:
            # The active directory (B104): Node's Admins for AUTH_SOURCE=node, accounts_admins for local.
            directory = build_admin_directory(get_settings(), get_engine())
        except ValueError as exc:  # "NODE_DB_NAME is malformed": the key name only
            raise Refused(str(exc)) from None
    own_session = session is None
    session = SessionLocal() if own_session else session
    try:
        if args.command == "list":
            print("\n".join(list_superadmins(session, directory)))
        elif args.command == "confirm":
            print(confirm(session, directory, args.user_id, args.reason))
        else:
            print(revoke(session, args.user_id, args.reason))
    except BaseException:
        session.rollback()
        raise
    finally:
        if own_session:
            session.close()


def main(
    argv: Sequence[str] | None = None,
    *,
    session: Session | None = None,
    directory: AdminDirectory | None = None,
) -> int:
    """Entry point. ``session`` / ``directory`` are given by tests (the test connection and the stand-in Node table);
    otherwise ``DATABASE_URL`` and the active admin directory (``AUTH_SOURCE``: ``NODE_DB_NAME`` or ``accounts_admins``)
    are used."""
    setup_logging()
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    if args.group == "dev":
        from pyservices import dev

        try:
            return dev.run(args.port)
        except dev.Refused as exc:
            print(f"refused: {exc}", file=sys.stderr)
            return 1
    try:
        _run(args, session, directory)
    except Refused as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 1
    except ConfigMissing as exc:
        print(f"{exc} is not set", file=sys.stderr)
        return 1
    except (SQLAlchemyError, pymysql.err.Error) as exc:
        summary = db_error_summary(exc)  # never the message: MySQL repeats the duplicate value
        logger.error("cli_database_error", extra={"error": summary})
        print(f"database error: {summary}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
