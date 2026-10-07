"""UTC and local-time helpers (PRD database §10.3).

``utcnow()`` is the only way code reads the time (tests patch it). The database and API times are UTC; day and
month boundaries are taken in a named zone (setting ``mailing.timezone`` where the caller has it, else Asia/Kolkata).
Naive datetimes are refused everywhere.
"""

import re
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

IST: ZoneInfo = ZoneInfo("Asia/Kolkata")

_LOCAL_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def _require_aware(dt: datetime) -> None:
    if dt.tzinfo is None or dt.tzinfo.utcoffset(dt) is None:
        raise ValueError("naive datetime")


def utcnow() -> datetime:
    """The current time, timezone-aware UTC."""
    return datetime.now(UTC)


def to_zone(dt: datetime, tz: str = "Asia/Kolkata") -> datetime:
    _require_aware(dt)
    return dt.astimezone(ZoneInfo(tz))


def local_date(dt: datetime, tz: str = "Asia/Kolkata") -> date:
    return to_zone(dt, tz).date()


def local_midnight_utc(d: date, tz: str = "Asia/Kolkata") -> datetime:
    """00:00 local time of ``d``, in UTC."""
    return datetime.combine(d, time(0), tzinfo=ZoneInfo(tz)).astimezone(UTC)


def day_bounds_utc(d: date, tz: str = "Asia/Kolkata") -> tuple[datetime, datetime]:
    """``[start, end)`` of the local day ``d``, in UTC."""
    return local_midnight_utc(d, tz), local_midnight_utc(d + timedelta(days=1), tz)


def month_bounds_utc(year: int, month: int, tz: str = "Asia/Kolkata") -> tuple[datetime, datetime]:
    """``[start, end)`` of the local month, in UTC."""
    next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
    return local_midnight_utc(date(year, month, 1), tz), local_midnight_utc(date(next_year, next_month, 1), tz)


def parse_local_date(value: str) -> date:
    """``"YYYY-MM-DD"``, else ``ValueError``."""
    if not isinstance(value, str) or not _LOCAL_DATE_RE.fullmatch(value):
        raise ValueError("expected a date as YYYY-MM-DD")
    return date.fromisoformat(value)


def parse_month(value: str) -> tuple[int, int]:
    """``"YYYY-MM"`` → ``(year, month)``, else ``ValueError``."""
    match = _MONTH_RE.fullmatch(value) if isinstance(value, str) else None
    if match is None or not 1 <= int(match.group(2)) <= 12:
        raise ValueError("expected a month as YYYY-MM")
    return int(match.group(1)), int(match.group(2))


def iso_z(dt: datetime | None) -> str | None:
    """``"2026-10-05T06:12:00.123Z"`` (UTC, milliseconds, ``Z``); ``None`` → ``None``."""
    if dt is None:
        return None
    _require_aware(dt)
    utc = dt.astimezone(UTC)
    return f"{utc:%Y-%m-%dT%H:%M:%S}.{utc.microsecond // 1000:03d}Z"
