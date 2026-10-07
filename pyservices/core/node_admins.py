"""Node ``Admins`` lookup (PRD database §10.10), the only access to Node's database.

Reads only the six granted columns (``userId, firstName, lastName, email, role, deletedAt``). ``node_db`` is the only
value formatted into SQL (inside backticks, after the regex check); everything else is a bound parameter. Results are
cached per user id for ``ttl_seconds`` (negative results too), so an admin deleted in Node keeps access for at most
that long (accepted, B17). Nothing logged here carries a name or an email.
"""

import logging
import threading
import time
from dataclasses import dataclass

from sqlalchemy import Engine, text

from pyservices.core.config import _DB_NAME_RE

logger = logging.getLogger(__name__)

_COLUMNS = "userId, firstName, lastName, email, role"
_MISS = object()


@dataclass(frozen=True)
class NodeAdmin:
    user_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    role: str
    deleted: bool

    @property
    def display_name(self) -> str:
        return f"{self.first_name or ''} {self.last_name or ''}".strip() or self.user_id


def _admin(row, deleted: bool) -> NodeAdmin:
    return NodeAdmin(
        user_id=row.userId,
        first_name=row.firstName,
        last_name=row.lastName,
        email=row.email,
        role=row.role,
        deleted=deleted,
    )


class NodeAdminDirectory:
    def __init__(self, engine: Engine, node_db: str, ttl_seconds: int = 60) -> None:
        if not isinstance(node_db, str) or not _DB_NAME_RE.fullmatch(node_db):
            raise ValueError("NODE_DB_NAME is malformed")
        self._engine = engine
        self._table = f"`{node_db}`.`Admins`"
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._live: dict[str, tuple[float, NodeAdmin | None]] = {}
        self._any: dict[str, tuple[float, NodeAdmin | None]] = {}

    def _cached(self, cache: dict[str, tuple[float, NodeAdmin | None]], user_id: str) -> object:
        with self._lock:
            entry = cache.get(user_id)
            if entry is None or entry[0] <= time.monotonic():
                return _MISS
            return entry[1]

    def _store(self, cache: dict[str, tuple[float, NodeAdmin | None]], user_id: str, admin: NodeAdmin | None) -> None:
        with self._lock:
            cache[user_id] = (time.monotonic() + self._ttl, admin)

    def lookup_live(self, user_id: str) -> NodeAdmin | None:
        """The live (``deletedAt IS NULL``) row of ``user_id``; None for no row or more than one (logged)."""
        cached = self._cached(self._live, user_id)
        if cached is not _MISS:
            return cached
        query = text(f"SELECT {_COLUMNS} FROM {self._table} WHERE userId = :user_id AND deletedAt IS NULL LIMIT 2")
        with self._engine.connect() as connection:
            rows = connection.execute(query, {"user_id": user_id}).all()
        admin = None
        if len(rows) > 1:
            logger.warning("node_admin_duplicate_user_id", extra={"user_id": user_id})
        elif rows:
            admin = _admin(rows[0], deleted=False)
        self._store(self._live, user_id, admin)
        return admin

    def lookup_any(self, user_id: str) -> NodeAdmin | None:
        """For display names: the live row first, else the most recently deleted one."""
        cached = self._cached(self._any, user_id)
        if cached is not _MISS:
            return cached
        query = text(
            f"SELECT {_COLUMNS}, deletedAt FROM {self._table} WHERE userId = :user_id "
            "ORDER BY deletedAt IS NULL DESC, deletedAt DESC LIMIT 1"
        )
        with self._engine.connect() as connection:
            row = connection.execute(query, {"user_id": user_id}).first()
        admin = None if row is None else _admin(row, deleted=row.deletedAt is not None)
        self._store(self._any, user_id, admin)
        return admin

    def list_live(self) -> list[NodeAdmin]:
        """Live admins and superadmins, ordered by first and last name (not cached)."""
        query = text(
            f"SELECT {_COLUMNS} FROM {self._table} "
            "WHERE role IN ('admin', 'superadmin') AND deletedAt IS NULL ORDER BY firstName, lastName"
        )
        with self._engine.connect() as connection:
            return [_admin(row, deleted=False) for row in connection.execute(query)]

    def check_schema(self) -> bool:
        """Whether the six columns can be read; False on any error (logged without details)."""
        query = text(f"SELECT {_COLUMNS}, deletedAt FROM {self._table} LIMIT 0")
        try:
            with self._engine.connect() as connection:
                connection.execute(query).all()
        except Exception as exc:
            logger.warning("node_admins_schema_check_failed", extra={"error": type(exc).__name__})
            return False
        return True

    def clear_cache(self) -> None:
        with self._lock:
            self._live.clear()
            self._any.clear()
