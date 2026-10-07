"""Engine, sessions and the job connection (PRD database §10.1).

Every connection runs in UTC (``SET time_zone = '+00:00'``, both as the PyMySQL init command and in a connect
listener) with ``READ COMMITTED``. It stays in UTC because nothing changes it: no code runs ``SET time_zone``, and
returned connections are reset by rollback only (the default ``reset_on_return``). URLs are never logged.

B21: the init command also sets a strict ``sql_mode`` (a value too long for its column is refused, never cut), and
``hide_parameters=True`` keeps query values out of database error messages.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends
from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from pyservices.core.config import get_settings
from pyservices.core.exceptions import ConfigMissing

_SET_UTC = "SET time_zone = '+00:00'"
SQL_MODE = (
    "STRICT_ALL_TABLES,NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION,"
    "ONLY_FULL_GROUP_BY"
)
_INIT_COMMAND = f"{_SET_UTC}, sql_mode = '{SQL_MODE}'"
VERSION_TABLE = "alembic_version_pyservices"  # Alembic's version table (§4)


def make_engine(url: str) -> Engine:
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
        # At most 20 connections per process; a caller that waits 10 s gets sqlalchemy.exc.TimeoutError (B19).
        pool_size=10,
        max_overflow=10,
        pool_timeout=10,
        isolation_level="READ COMMITTED",
        echo=False,
        hide_parameters=True,
        connect_args={"charset": "utf8mb4", "init_command": _INIT_COMMAND},
    )

    @event.listens_for(engine, "connect")
    def _set_utc(dbapi_connection: Any, connection_record: Any) -> None:
        # Defence in depth next to init_command: every new connection runs in UTC.
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute(_SET_UTC)
        finally:
            cursor.close()

    return engine


@lru_cache
def get_engine() -> Engine:
    """The application engine, built once from ``DATABASE_URL``; ``ConfigMissing`` when the key is not set."""
    database_url = get_settings().database_url
    if database_url is None:
        raise ConfigMissing("DATABASE_URL")
    return make_engine(database_url.get_secret_value())


class _LazyEngineSession(Session):
    """A Session bound to ``get_engine()`` unless a bind is given, so importing this module needs no database."""

    def __init__(self, bind: Any = None, **kwargs: Any) -> None:
        super().__init__(bind=bind if bind is not None else get_engine(), **kwargs)


SessionLocal: sessionmaker[Session] = sessionmaker(class_=_LazyEngineSession, expire_on_commit=False)


def get_session() -> Iterator[Session]:
    """FastAPI dependency: yields a session, commits on success, rolls back on exception, always closes."""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


# How every route takes its session (B19). scope="function" runs the commit when the route function returns, before
# the response is sent, so a failed commit reaches the error handlers and is never answered with 200.
DbSession = Annotated[Session, Depends(get_session, scope="function")]


@contextmanager
def job_connection(engine: Engine | None = None) -> Iterator[Connection]:
    """One dedicated connection for a whole job run (§10.12); ``engine`` None = ``get_engine()``.

    The connection is detached from the pool, so it is really closed when the run ends: MySQL then frees every lock
    the session holds (``GET_LOCK``) even if ``RELEASE_LOCK`` never ran. Each run therefore opens a new connection.
    """
    with (engine or get_engine()).connect() as connection:
        connection.detach()
        yield connection
