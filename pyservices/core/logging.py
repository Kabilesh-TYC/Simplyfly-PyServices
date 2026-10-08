"""Basic structured (JSON lines) logging.

Database errors are never logged with their message (B21): MySQL repeats the offending value (e.g. ``Duplicate entry
'<email>'``), so an exception chain that holds one is written with the class, the MySQL error code and the constraint
name only.
"""

import json
import logging
import re
import traceback
from datetime import UTC, datetime
from types import TracebackType

import pymysql
from sqlalchemy.exc import StatementError

# Attributes every LogRecord has; anything else was passed via ``extra=`` and is emitted as a field.
_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}

# Names only, never values: "for key 'table.uq_x'" (1062), "CONSTRAINT `fk_x`" (1451/1452), "constraint 'ck_x'"
# (3819), "column 'x'" (1048, 1406, ...).
_NAME_RES = (
    re.compile(r"for key '(?:[^'.]*\.)?([A-Za-z0-9_]+)'"),
    re.compile(r"CONSTRAINT `([A-Za-z0-9_]+)`"),
    re.compile(r"[Cc]onstraint '([A-Za-z0-9_]+)'"),
    re.compile(r"[Cc]olumn '([A-Za-z0-9_]+)'"),
)

_ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None] | tuple[None, None, None]


def _is_db_error(exc: BaseException) -> bool:
    return isinstance(exc, StatementError | pymysql.err.Error)


def db_error_summary(exc: BaseException) -> str:
    """``"IntegrityError (MySQL 1062, uq_core_settings_module_key)"``: class, code and constraint or column name."""
    driver_error = exc.orig if isinstance(exc, StatementError) else exc
    parts: list[str] = []
    args = getattr(driver_error, "args", ())
    if len(args) >= 2 and isinstance(args[0], int):
        parts.append(f"MySQL {args[0]}")
        message = str(args[1])
        for name_re in _NAME_RES:
            names = name_re.findall(message)
            if names:
                parts.append(names[-1])  # the last match: MySQL puts the name after the value
                break
    return f"{type(exc).__name__} ({', '.join(parts)})" if parts else type(exc).__name__


def _chain(exc: BaseException) -> list[BaseException]:
    """The exception and its causes / contexts, outermost last (the order Python prints them)."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        chain.append(current)
        current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    return chain[::-1]


def contains_db_error(exc: BaseException) -> bool:
    """Whether a database error is anywhere in the exception's cause / context chain. Code that logs such an exception
    passes ``db_error_summary`` instead of ``exc_info``, so no formatter (pytest's included) can print the message."""
    return any(_is_db_error(link) for link in _chain(exc))


def format_exception_safely(exc: BaseException) -> str:
    """Like ``traceback.format_exception``, but a database error in the chain shows ``db_error_summary`` only."""
    lines: list[str] = []
    for link in _chain(exc):
        if lines:
            lines.append("\nThe above exception was the cause of / led to the following exception:\n\n")
        if link.__traceback__ is not None:
            lines.append("Traceback (most recent call last):\n")
            lines.extend(traceback.format_tb(link.__traceback__))
        if _is_db_error(link):
            lines.append(db_error_summary(link) + "\n")
        else:
            lines.extend(traceback.format_exception_only(type(link), link))
    return "".join(lines).rstrip("\n")


def format_exception_without_messages(exc: BaseException) -> str:
    """The traceback frames and exception class names of the whole chain, never an exception message (B23: an SMTP /
    IMAP error's text can hold addresses). Passed as a log field instead of ``exc_info``, so no formatter sees the
    exception itself."""
    lines: list[str] = []
    for link in _chain(exc):
        if lines:
            lines.append("\nThe above exception was the cause of / led to the following exception:\n\n")
        if link.__traceback__ is not None:
            lines.append("Traceback (most recent call last):\n")
            lines.extend(traceback.format_tb(link.__traceback__))
        lines.append(f"{type(link).__module__}.{type(link).__qualname__}\n")
    return "".join(lines).rstrip("\n")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update({k: v for k, v in vars(record).items() if k not in _RESERVED})
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)

    def formatException(self, ei: _ExcInfo) -> str:  # noqa: N802 - logging.Formatter's name
        exc = ei[1]
        return "" if exc is None else format_exception_safely(exc)


def setup_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    # uvicorn logs unhandled request errors on "uvicorn.error" with its own handler and formatter, which would print a
    # database error's message; send them through the JSON formatter above instead.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers[:] = []
        uvicorn_logger.propagate = True
