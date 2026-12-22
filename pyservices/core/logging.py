"""Logging: readable text (or JSON lines with ``LOG_FORMAT=json``) and weekly files in month folders (B69).

Database errors are never logged with their message (B21): MySQL repeats the offending value (e.g. ``Duplicate entry
'<email>'``), so an exception chain that holds one is written with the class, the MySQL error code and the constraint
name only.
"""

import calendar
import json
import logging
import os
import re
import shutil
import sys
import traceback
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, date, datetime
from pathlib import Path
from types import TracebackType
from typing import IO, Any

import pymysql
from sqlalchemy.exc import StatementError

from pyservices.core.config import Settings, get_settings

# Attributes every LogRecord has; anything else was passed via ``extra=`` and is emitted as a field. uvicorn's
# ``color_message`` repeats ``msg`` with terminal colour codes.
_RESERVED = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "color_message"}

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


# --- Readable console lines (development) ---------------------------------------------------------------------------

_LEVELS = {"DEBUG": "DEBUG", "INFO": "INFO", "WARNING": "WARN", "ERROR": "ERROR", "CRITICAL": "CRIT"}
_RESET = "\033[0m"
_DIM = "\033[2m"
_NAME_COLOUR = "\033[36m"
_LEVEL_COLOURS = {
    "DEBUG": _DIM,
    "INFO": "\033[32m",
    "WARNING": "\033[33m",
    "ERROR": "\033[31m",
    "CRITICAL": "\033[1;31m",
}


def _short_name(name: str) -> str:
    """``pyservices.modules.onboarding.jobs.sender`` -> ``sender``; every ``uvicorn.*`` logger -> ``uvicorn``."""
    return "uvicorn" if name.split(".")[0] == "uvicorn" else name.rsplit(".", 1)[-1]


def _plain(value: Any) -> str:
    if isinstance(value, list | tuple | set | frozenset):
        return ",".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, default=str)
    text = str(value)
    return json.dumps(text) if text == "" or any(ch.isspace() for ch in text) else text


class TextFormatter(logging.Formatter):
    """Readable lines, in local time (B69).

    Console (``full=False``): ``17:11:57 INFO  access   GET /api/v1/onboarding/airports 200 49ms user=f9235280``.
    Files (``full=True``): the date and milliseconds, and the whole user and request IDs, so a ``requestId`` from an
    error report can be found with grep::

        2026-10-13 17:11:57.302 INFO  access   GET /api/v1/onboarding/airports 200 49ms user=<uuid> req=<id>

    The same fields as ``JsonFormatter`` (so nothing is logged that JSON would not log); only the layout differs. Every
    line after the first (a traceback, a multi-line field or message) is indented, so a new entry is always a line
    that starts with the time."""

    def __init__(self, *, colour: bool = False, full: bool = False) -> None:
        super().__init__()
        self.colour = colour
        self.full = full

    def _paint(self, text: str, code: str) -> str:
        return f"{code}{text}{_RESET}" if self.colour and code else text

    def _time(self, created: float) -> str:
        when = datetime.fromtimestamp(created)
        if self.full:
            return when.strftime("%Y-%m-%d %H:%M:%S.") + f"{when.microsecond // 1000:03d}"
        return when.strftime("%H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        time_text = self._paint(self._time(record.created), _DIM)
        level_name = _LEVELS.get(record.levelname, record.levelname)
        level = self._paint(f"{level_name:<5}", _LEVEL_COLOURS.get(record.levelname, ""))
        name = self._paint(f"{_short_name(record.name):<8}", _NAME_COLOUR)
        fields = {k: v for k, v in vars(record).items() if k not in _RESERVED}
        message = self._access_text(fields) if record.name == "pyservices.access" else record.getMessage()

        parts = [message]
        blocks: list[str] = []
        for key, value in fields.items():
            if value is None:
                continue
            if isinstance(value, str) and "\n" in value:
                blocks.append(value)
            else:
                parts.append(f"{key}={_plain(value)}")
        if record.exc_info:
            blocks.append(self.formatException(record.exc_info))
        first, *more = f"{time_text} {level} {name} {' '.join(parts)}".splitlines() or [""]
        rows = [*more, *(row for block in blocks for row in block.splitlines())]
        return "\n".join([first, *("  " + row for row in rows)])

    def _access_text(self, fields: dict[str, Any]) -> str:
        """``METHOD route status duration user``; in files also ``req=<request ID>``."""
        method = fields.pop("method", None) or "-"
        route = fields.pop("route", None) or "-"
        status = fields.pop("status", None)
        duration = fields.pop("durationMs", None)
        user_id = fields.pop("userId", None)
        request_id = fields.pop("requestId", None)
        status_text = "-" if status is None else str(status)
        if isinstance(status, int) and status >= 400:
            status_text = self._paint(status_text, _LEVEL_COLOURS["ERROR" if status >= 500 else "WARNING"])
        text = f"{method} {route} {status_text}"
        if duration is not None:
            text += f" {round(duration)}ms"
        if user_id is not None:
            text += f" user={user_id if self.full else str(user_id)[:8]}"
        if self.full and request_id is not None:
            text += f" req={request_id}"
        return text

    def formatException(self, ei: _ExcInfo) -> str:  # noqa: N802 - logging.Formatter's name
        exc = ei[1]
        return "" if exc is None else format_exception_safely(exc)


def _colour_supported(stream: IO[str]) -> bool:
    """A terminal that shows ANSI colours, unless ``NO_COLOR`` is set. On Windows the console's VT mode is switched on
    (PowerShell 5.1's console does not do it by itself); if that fails, no colour."""
    if os.environ.get("NO_COLOR") or not hasattr(stream, "isatty") or not stream.isatty():
        return False
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        import msvcrt

        kernel32 = ctypes.windll.kernel32
        handle = msvcrt.get_osfhandle(stream.fileno())
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except (AttributeError, OSError, ValueError):
        return False


# --- Log files: <LOG_DIR>/<api|worker|job>/<YYYY-MM-Month>/week_<N>.log ---------------------------------------------

# "2026-10-October": sorts by date as text and still reads as a month. Only folders named like this are ever pruned.
_MONTH_DIR_RE = re.compile(r"^(\d{4})-(\d{2})-[A-Za-z]+$")


def week_of_month(day: date) -> int:
    """1-6: week 1 runs from the 1st to the first Sunday, every later week from Monday to Sunday."""
    return (day.day + day.replace(day=1).weekday() - 1) // 7 + 1


def month_dir_name(day: date) -> str:
    return f"{day.year:04d}-{day.month:02d}-{calendar.month_name[day.month]}"


def prune_month_folders(base_dir: Path, keep_months: int, today: date | None = None) -> list[str]:
    """Delete the month folders older than the last ``keep_months`` months (the current month counts); 0 keeps all.
    Never raises: a folder that cannot be deleted must not stop the API or the worker."""
    if keep_months <= 0:
        return []
    today = today or date.today()
    oldest_kept = today.year * 12 + today.month - keep_months
    removed: list[str] = []
    try:
        folders = sorted(path for path in base_dir.iterdir() if path.is_dir())
    except OSError:
        return []
    for folder in folders:
        match = _MONTH_DIR_RE.match(folder.name)
        if match and int(match.group(1)) * 12 + int(match.group(2)) <= oldest_kept:
            try:
                shutil.rmtree(folder)
                removed.append(folder.name)
            except OSError:
                pass
    return removed


class MonthFolderFileHandler(logging.FileHandler):
    """Appends to ``<base_dir>/<tag>/<YYYY-MM-Month>/week_<N>.log`` (server local date).

    The path carries the date, so a new day switches the file only when the week or the month changed. No file is
    ever renamed, so several processes (uvicorn workers) can append to the same file. The tag's old month folders are
    pruned at start and whenever the file switches."""

    def __init__(self, base_dir: Path, tag: str, *, retention_months: int = 3) -> None:
        self.base_dir = base_dir
        self.tag = tag
        self.retention_months = retention_months
        self._day = date.today()
        super().__init__(self._path_for(self._day), encoding="utf-8", errors="replace", delay=True)
        prune_month_folders(base_dir / tag, retention_months, self._day)

    def _path_for(self, day: date) -> str:
        return os.path.abspath(self.base_dir / self.tag / month_dir_name(day) / f"week_{week_of_month(day)}.log")

    def _open(self) -> IO[str]:
        Path(self.baseFilename).parent.mkdir(parents=True, exist_ok=True)
        return super()._open()

    def emit(self, record: logging.LogRecord) -> None:
        # Handler.handle() holds the handler's lock here.
        today = date.today()
        if today != self._day:
            self._day = today
            path = self._path_for(today)
            if path != self.baseFilename:
                if self.stream is not None:
                    self.stream.close()
                    self.stream = None  # type: ignore[assignment]  # FileHandler.emit reopens it (delay=True)
                self.baseFilename = path
                prune_month_folders(self.base_dir / self.tag, self.retention_months, today)
        super().emit(record)


# The job whose run is logging now (set by core.jobs.run_job); its records also go to the job's own folder.
_current_job: ContextVar[str | None] = ContextVar("pyservices_log_job", default=None)


@contextmanager
def job_log_context(job: str) -> Iterator[None]:
    """Everything logged inside, by any module, also goes to ``<LOG_DIR>/<job>/`` (when the worker writes files)."""
    token = _current_job.set(job)
    try:
        yield
    finally:
        _current_job.reset(token)


class JobFileHandler(logging.Handler):
    """Writes a record logged during a job run to that job's ``MonthFolderFileHandler`` (opened on first use);
    records logged outside a run are ignored here (the worker's own file has every record)."""

    def __init__(self, base_dir: Path, *, retention_months: int = 3) -> None:
        super().__init__()
        self.base_dir = base_dir
        self.retention_months = retention_months
        self._files: dict[str, MonthFolderFileHandler] = {}

    def emit(self, record: logging.LogRecord) -> None:
        job = _current_job.get()
        if job is None:
            return
        file_handler = self._files.get(job)
        if file_handler is None:
            file_handler = MonthFolderFileHandler(self.base_dir, job, retention_months=self.retention_months)
            file_handler.setFormatter(self.formatter)
            self._files[job] = file_handler
        file_handler.handle(record)

    def close(self) -> None:
        for file_handler in self._files.values():
            file_handler.close()
        super().close()


def setup_logging(settings: Settings | None = None, *, file_tag: str | None = None, job_files: bool = False) -> None:
    """Readable text by default, JSON lines with ``LOG_FORMAT=json`` (for a log collection tool), on the console and,
    with ``file_tag`` (``api``, ``worker``) and ``LOG_DIR`` set, in ``<LOG_DIR>/<file_tag>/``. ``job_files`` (the
    worker) also writes each job's records to ``<LOG_DIR>/<job>/`` (B69)."""
    settings = settings or get_settings()
    text = settings.log_format == "text"
    console = logging.StreamHandler()
    console.setFormatter(TextFormatter(colour=_colour_supported(console.stream)) if text else JsonFormatter())
    handlers: list[logging.Handler] = [console]
    if file_tag is not None and settings.log_dir is not None:
        files: list[logging.Handler] = [
            MonthFolderFileHandler(settings.log_dir, file_tag, retention_months=settings.log_retention_months)
        ]
        if job_files:
            files.append(JobFileHandler(settings.log_dir, retention_months=settings.log_retention_months))
        for file_handler in files:
            file_handler.setFormatter(TextFormatter(full=True) if text else JsonFormatter())
        handlers.extend(files)
    root = logging.getLogger()
    for old in root.handlers:
        if isinstance(old, MonthFolderFileHandler | JobFileHandler):
            old.close()
    root.handlers[:] = handlers
    root.setLevel(logging.INFO)
    # httpx logs every request URL at INFO: for Microsoft Graph that is the mailbox address and delta links (a bookmark
    # that reads the mailbox, B108). Only its warnings get through.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # uvicorn logs unhandled request errors on "uvicorn.error" with its own handler and formatter, which would print a
    # database error's message; send them through the formatters above instead.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers[:] = []
        uvicorn_logger.propagate = True
