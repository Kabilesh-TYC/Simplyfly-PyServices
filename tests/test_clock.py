from datetime import UTC, date, datetime

import pytest

from pyservices.core import clock


def test_ist_date_of_late_utc_evening():
    assert clock.local_date(datetime(2026, 10, 4, 23, 30, tzinfo=UTC)) == date(2026, 10, 5)


def test_day_bounds_utc():
    assert clock.day_bounds_utc(date(2026, 10, 5)) == (
        datetime(2026, 10, 4, 18, 30, tzinfo=UTC),
        datetime(2026, 10, 5, 18, 30, tzinfo=UTC),
    )
    assert clock.local_midnight_utc(date(2026, 10, 5)) == datetime(2026, 10, 4, 18, 30, tzinfo=UTC)


def test_month_bounds_utc():
    assert clock.month_bounds_utc(2026, 10) == (
        datetime(2026, 9, 30, 18, 30, tzinfo=UTC),
        datetime(2026, 10, 31, 18, 30, tzinfo=UTC),
    )
    assert clock.month_bounds_utc(2026, 12)[1] == datetime(2026, 12, 31, 18, 30, tzinfo=UTC)
    assert clock.month_bounds_utc(2026, 10, tz="UTC")[0] == datetime(2026, 10, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    "call",
    [
        lambda naive: clock.to_zone(naive),
        lambda naive: clock.local_date(naive),
        lambda naive: clock.iso_z(naive),
    ],
)
def test_naive_datetime_refused(call):
    with pytest.raises(ValueError):
        call(datetime(2026, 10, 5, 6, 12))


def test_iso_z_format():
    assert clock.iso_z(datetime(2026, 10, 5, 6, 12, 0, 123456, tzinfo=UTC)) == "2026-10-05T06:12:00.123Z"
    assert clock.iso_z(datetime(2026, 10, 5, 11, 42, tzinfo=clock.IST)) == "2026-10-05T06:12:00.000Z"
    assert clock.iso_z(None) is None


def test_utcnow_is_aware_utc():
    now = clock.utcnow()
    assert now.tzinfo is not None
    assert now.utcoffset().total_seconds() == 0


def test_parse_local_date_and_month():
    assert clock.parse_local_date("2026-10-05") == date(2026, 10, 5)
    assert clock.parse_month("2026-10") == (2026, 10)
    for bad in ["20261005", "2026-10-5", "2026-02-30", "2026-10-05T00:00", ""]:
        with pytest.raises(ValueError):
            clock.parse_local_date(bad)
    for bad in ["2026-13", "2026-00", "2026-1", "202610", "2026-10-05"]:
        with pytest.raises(ValueError):
            clock.parse_month(bad)
