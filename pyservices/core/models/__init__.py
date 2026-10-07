"""SQLAlchemy base, naming convention and the column types shared by all models (PRD database §6).

The DDL in the migration is authoritative; the models mirror it exactly and ``tests/db/test_schema.py`` compares them.
"""

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import CheckConstraint, MetaData
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.sql.elements import conv
from sqlalchemy.types import TypeDecorator

from pyservices.core import clock

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class UtcDateTime(TypeDecorator[datetime]):
    """``DATETIME(6)`` holding UTC: timezone-aware UTC in Python, naive UTC in MySQL; naive input raises."""

    impl = mysql.DATETIME(fsp=6)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        clock._require_aware(value)
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        return None if value is None else value.replace(tzinfo=UTC)


def Check(sql: str, name: str) -> CheckConstraint:
    """A CHECK with its explicit DDL name. ``conv()`` keeps the "ck" convention from prefixing the name again."""
    return CheckConstraint(sql, name=conv(name))


def CodeChar(length: int) -> mysql.CHAR:
    """``CHAR(n) CHARACTER SET ascii COLLATE ascii_bin`` (fixed-length codes such as ICAO / IATA)."""
    return mysql.CHAR(length, charset="ascii", collation="ascii_bin")


def Id() -> mysql.CHAR:
    """``CHAR(36) CHARACTER SET ascii COLLATE ascii_bin`` (ids and every reference to one)."""
    return CodeChar(36)


def Code(length: int) -> mysql.VARCHAR:
    """``VARCHAR(n) CHARACTER SET ascii COLLATE ascii_bin`` (codes)."""
    return mysql.VARCHAR(length, charset="ascii", collation="ascii_bin")


def Ascii(length: int) -> mysql.VARCHAR:
    """``VARCHAR(n) CHARACTER SET ascii`` (server default collation)."""
    return mysql.VARCHAR(length, charset="ascii")


def utcnow() -> datetime:
    """``created_at`` / ``updated_at`` from the application clock, looked up at call time so tests can patch it."""
    return clock.utcnow()
