"""PyServices' own admin directory (plan-pyservices-login §3.1, B104): ``accounts_admins``, used when
``AUTH_SOURCE=local``.

It has the same methods as ``NodeAdminDirectory`` and returns the same ``NodeAdmin`` records, so ``current_user``, the
permissions, the superadmins, the Access page and the history work unchanged whichever directory is active. The
password hash is never read here. Nothing logged here carries a name or an email.
"""

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, select
from sqlalchemy.orm import Session

from pyservices.accounts.models import AccountsAdmin
from pyservices.core.node_admins import NodeAdmin

logger = logging.getLogger(__name__)

_ADMIN_ROLES = ("admin", "superadmin")
_COLUMNS = (
    AccountsAdmin.user_id,
    AccountsAdmin.first_name,
    AccountsAdmin.last_name,
    AccountsAdmin.email,
    AccountsAdmin.role,
    AccountsAdmin.deleted_at,
)


def _admin(row) -> NodeAdmin:
    return NodeAdmin(
        user_id=row.user_id,
        first_name=row.first_name,
        last_name=row.last_name,
        email=row.email,
        role=row.role,
        deleted=row.deleted_at is not None,
    )


class LocalAdminDirectory:
    """``accounts_admins`` as an admin directory. Not cached: the rows are in PyServices' own database."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._session: Session | None = None

    def bound(self, session: Session) -> "LocalAdminDirectory":
        """The same directory whose lookups run on ``session.connection()`` (B54), so a request uses one connection
        and sees its own uncommitted changes."""
        directory = LocalAdminDirectory(self._engine)
        directory._session = session
        return directory

    @contextmanager
    def _connection(self) -> Iterator[Connection]:
        if self._session is not None:
            yield self._session.connection()  # the request's connection; closed by its session, never here
        else:
            with self._engine.connect() as connection:
                yield connection

    def lookup_live(self, user_id: str) -> NodeAdmin | None:
        """The live (not soft-deleted) admin of ``user_id``; None when there is none."""
        query = select(*_COLUMNS).where(AccountsAdmin.user_id == user_id, AccountsAdmin.deleted_at.is_(None))
        with self._connection() as connection:
            row = connection.execute(query).first()
        return None if row is None else _admin(row)

    def lookup_any(self, user_id: str) -> NodeAdmin | None:
        """For display names: the admin of ``user_id``, live or soft-deleted (``user_id`` is unique)."""
        with self._connection() as connection:
            row = connection.execute(select(*_COLUMNS).where(AccountsAdmin.user_id == user_id)).first()
        return None if row is None else _admin(row)

    def list_live(self) -> list[NodeAdmin]:
        """Live admins and superadmins, ordered by first and last name."""
        query = (
            select(*_COLUMNS)
            .where(AccountsAdmin.role.in_(_ADMIN_ROLES), AccountsAdmin.deleted_at.is_(None))
            .order_by(AccountsAdmin.first_name, AccountsAdmin.last_name)
        )
        with self._connection() as connection:
            return [_admin(row) for row in connection.execute(query)]

    def check_schema(self) -> bool:
        """Whether ``accounts_admins`` can be read; False on any error (logged without details). Always on the
        engine."""
        try:
            with self._engine.connect() as connection:
                connection.execute(select(*_COLUMNS).limit(0)).all()
        except Exception as exc:
            logger.warning("accounts_admins_schema_check_failed", extra={"error": type(exc).__name__})
            return False
        return True

    def clear_cache(self) -> None:
        """Nothing is cached; kept so both directories have the same methods."""
