"""setup_logging: uvicorn's error logger goes through our formatters (PRD database §10.1, B21); the console format, the
readable lines and the month-folder log files (B69)."""

import json
import logging
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest

from pyservices.core.config import Settings
from pyservices.core.logging import (
    JsonFormatter,
    MonthFolderFileHandler,
    TextFormatter,
    job_log_context,
    month_dir_name,
    prune_month_folders,
    setup_logging,
    week_of_month,
)


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    saved = root.handlers[:], root.level
    names = ("uvicorn", "uvicorn.error")
    saved_uvicorn = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).propagate) for name in names}
    saved_httpx = logging.getLogger("httpx").level
    try:
        yield
    finally:
        for handler in root.handlers:
            if handler not in saved[0]:
                handler.close()
        root.handlers[:], level = saved[0], saved[1]
        root.setLevel(level)
        for name, (handlers, propagate) in saved_uvicorn.items():
            logging.getLogger(name).handlers[:] = handlers
            logging.getLogger(name).propagate = propagate
        logging.getLogger("httpx").setLevel(saved_httpx)


def _record(name: str, msg: str, level: int = logging.INFO, **extra: object) -> logging.LogRecord:
    record = logging.makeLogRecord(
        {"name": name, "msg": msg, "levelno": level, "levelname": logging.getLevelName(level)}
    )
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_uvicorn_errors_go_through_the_json_formatter(restore_logging):
    logging.getLogger("uvicorn").addHandler(logging.StreamHandler())
    logging.getLogger("uvicorn").propagate = False
    setup_logging(Settings(_env_file=None, log_format="json"))
    for name in ("uvicorn", "uvicorn.error"):
        assert logging.getLogger(name).handlers == [] and logging.getLogger(name).propagate
    assert isinstance(logging.getLogger().handlers[0].formatter, JsonFormatter)


@pytest.mark.parametrize("environment", ["development", "production"])
def test_text_is_the_default_everywhere(restore_logging, tmp_path: Path, environment):
    setup_logging(Settings(_env_file=None, environment=environment, log_dir=str(tmp_path)), file_tag="api")
    console, file_handler = logging.getLogger().handlers
    assert type(console.formatter) is TextFormatter and not console.formatter.full
    assert type(file_handler.formatter) is TextFormatter and file_handler.formatter.full
    assert not file_handler.formatter.colour


def test_json_on_request(restore_logging, tmp_path: Path):
    setup_logging(Settings(_env_file=None, log_format="json", log_dir=str(tmp_path)), file_tag="api")
    assert [type(h.formatter) for h in logging.getLogger().handlers] == [JsonFormatter, JsonFormatter]


def test_access_line_is_readable_and_leaves_out_the_request_id():
    record = _record(
        "pyservices.access",
        "request",
        requestId="48612254e8db40b69eda9c2930ae240a",
        method="GET",
        route="/api/v1/onboarding/airports",
        status=200,
        durationMs=49.4,
        userId="f9235280-89f5-4b89-bd69-e1034527f06b",
    )
    line = TextFormatter().format(record)
    assert line.endswith(" INFO  access   GET /api/v1/onboarding/airports 200 49ms user=f9235280")
    assert "48612254" not in line and "\033[" not in line


def test_file_lines_have_the_date_and_whole_ids():
    record = _record(
        "pyservices.access",
        "request",
        requestId="48612254e8db40b69eda9c2930ae240a",
        method="GET",
        route="/api/v1/onboarding/airports",
        status=200,
        durationMs=49.4,
        userId="f9235280-89f5-4b89-bd69-e1034527f06b",
    )
    record.created = datetime(2026, 10, 13, 23, 37, 11, 259000).timestamp()
    assert TextFormatter(full=True).format(record) == (
        "2026-10-13 23:37:11.259 INFO  access   GET /api/v1/onboarding/airports 200 49ms "
        "user=f9235280-89f5-4b89-bd69-e1034527f06b req=48612254e8db40b69eda9c2930ae240a"
    )


def test_a_multi_line_message_cannot_start_a_new_entry():
    lines = (
        TextFormatter(full=True)
        .format(_record("pyservices.worker", "one\n2026-01-01 00:00:00.000 ERROR fake"))
        .splitlines()
    )
    assert lines[1] == "  2026-01-01 00:00:00.000 ERROR fake"


def test_access_line_without_route_or_user():
    record = _record(
        "pyservices.access", "request", requestId="r", method="GET", route=None, status=404, durationMs=0.4, userId=None
    )
    assert TextFormatter().format(record).endswith("access   GET - 404 0ms")


def test_other_records_show_their_fields_and_tracebacks_indented():
    record = _record(
        "pyservices.modules.onboarding.jobs.sender",
        "job_failed",
        logging.ERROR,
        jobs=["sender", "scheduler"],
        error="SMTPAuthenticationError",
        note="two words",
        missing=None,
        traceback="Traceback (most recent call last):\n  File x\nsmtplib.SMTPAuthenticationError",
    )
    first, *rest = TextFormatter().format(record).splitlines()
    assert first.endswith(
        ' ERROR sender   job_failed jobs=sender,scheduler error=SMTPAuthenticationError note="two words"'
    )
    assert rest == ["  Traceback (most recent call last):", "    File x", "  smtplib.SMTPAuthenticationError"]


def test_text_exceptions_are_formatted_safely():
    try:
        raise ValueError("the message")
    except ValueError as exc:
        record = _record("pyservices.worker", "boom", logging.ERROR)
        record.exc_info = (type(exc), exc, exc.__traceback__)
    text = TextFormatter().format(record)
    assert "\n  Traceback (most recent call last):" in text and "ValueError: the message" in text


def test_colour_only_when_asked():
    record = _record("pyservices.access", "request", method="GET", route="/x", status=500, durationMs=1.0)
    coloured = TextFormatter(colour=True).format(record)
    assert "\033[31m500\033[0m" in coloured
    assert "\033[" not in TextFormatter().format(record)


@pytest.mark.parametrize(
    ("day", "week"),
    [
        (date(2026, 10, 1), 1),  # Thursday: week 1 is the 1st to the first Sunday
        (date(2026, 10, 4), 1),  # Sunday
        (date(2026, 10, 5), 2),  # Monday
        (date(2026, 10, 13), 3),
        (date(2026, 6, 1), 1),  # a month that starts on Monday
        (date(2026, 6, 8), 2),
        (date(2026, 8, 31), 6),  # August 2026 starts on Saturday
    ],
)
def test_week_of_month_changes_on_monday(day, week):
    assert week_of_month(day) == week


def test_prune_keeps_the_last_months_and_leaves_other_folders(tmp_path: Path):
    for name in ("2026-07-July", "2026-08-August", "2026-09-September", "2026-10-October", "2025-10-October", "keep"):
        (tmp_path / name).mkdir()
    removed = prune_month_folders(tmp_path, 3, today=date(2026, 10, 13))
    assert sorted(removed) == ["2025-10-October", "2026-07-July"]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "2026-08-August",
        "2026-09-September",
        "2026-10-October",
        "keep",
    ]
    assert prune_month_folders(tmp_path, 0, today=date(2030, 1, 1)) == []


def test_file_handler_writes_json_lines_and_switches_file_on_a_new_week(tmp_path: Path, monkeypatch):
    days = iter([date(2026, 10, 4), date(2026, 10, 4), date(2026, 10, 5), date(2026, 11, 2)])

    class FakeDate(date):
        @classmethod
        def today(cls):
            return next(days)

    monkeypatch.setattr("pyservices.core.logging.date", FakeDate)
    (tmp_path / "api" / "2026-07-July").mkdir(parents=True)
    handler = MonthFolderFileHandler(tmp_path, "api", retention_months=3)  # today(): Sunday 4 October
    handler.setFormatter(JsonFormatter())
    try:
        handler.handle(_record("pyservices.worker", "one"))  # still Sunday: week 1
        handler.handle(_record("pyservices.worker", "two"))  # Monday 5 October: week 2
        handler.handle(_record("pyservices.worker", "three"))  # Monday 2 November (week 2): a new month, July is pruned
    finally:
        handler.close()
    week1 = tmp_path / "api" / month_dir_name(date(2026, 10, 1)) / "week_1.log"
    week2 = tmp_path / "api" / "2026-10-October" / "week_2.log"
    november = tmp_path / "api" / "2026-11-November" / "week_2.log"
    assert [json.loads(line)["msg"] for line in week1.read_text(encoding="utf-8").splitlines()] == ["one"]
    assert [json.loads(line)["msg"] for line in week2.read_text(encoding="utf-8").splitlines()] == ["two"]
    assert [json.loads(line)["msg"] for line in november.read_text(encoding="utf-8").splitlines()] == ["three"]
    assert not (tmp_path / "api" / "2026-07-July").exists()


def test_setup_logging_adds_the_process_file_only_with_a_tag(restore_logging, tmp_path: Path):
    settings = Settings(_env_file=None, environment="development", log_dir=str(tmp_path))
    setup_logging(settings)
    assert len(logging.getLogger().handlers) == 1
    setup_logging(settings, file_tag="worker")
    console, file_handler = logging.getLogger().handlers
    assert isinstance(console.formatter, TextFormatter)
    assert isinstance(file_handler, MonthFolderFileHandler) and isinstance(file_handler.formatter, TextFormatter)
    assert Path(file_handler.baseFilename).parent.parent == tmp_path / "worker"


def test_worker_job_records_also_go_to_the_job_folder(restore_logging, tmp_path: Path):
    setup_logging(Settings(_env_file=None, log_dir=str(tmp_path)), file_tag="worker", job_files=True)
    log = logging.getLogger("pyservices.modules.onboarding.services.emails")
    try:
        log.info("outside a run")
        with job_log_context("sender"):
            log.info("sending")
            with job_log_context("inbox_reader"):
                log.info("reading")
            log.info("sent")
    finally:
        for handler in logging.getLogger().handlers[1:]:
            handler.close()

    def messages(folder: str) -> list[str]:
        [path] = (tmp_path / folder).glob("*/week_*.log")
        return [line.rsplit(" ", 1)[-1] for line in path.read_text(encoding="utf-8").splitlines()]

    assert messages("worker") == ["run", "sending", "reading", "sent"]
    assert messages("sender") == ["sending", "sent"]
    assert messages("inbox_reader") == ["reading"]


def test_job_files_only_for_the_worker(restore_logging, tmp_path: Path):
    setup_logging(Settings(_env_file=None, log_dir=str(tmp_path)), file_tag="api")
    with job_log_context("sender"):
        logging.getLogger("pyservices.x").info("hello")
    for handler in logging.getLogger().handlers[1:]:
        handler.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["api"]


def test_blank_log_dir_means_no_files(restore_logging):
    settings = Settings(_env_file=None, log_dir="")
    assert settings.log_dir is None
    setup_logging(settings, file_tag="api")
    assert len(logging.getLogger().handlers) == 1


def test_relative_log_dir_resolves_against_the_project():
    from pyservices.core.config import PROJECT_ROOT

    assert Settings(_env_file=None, log_dir="var/logs").log_dir == PROJECT_ROOT / "var" / "logs"


def test_uvicorn_colour_message_is_never_a_field():
    record = _record(
        "uvicorn.error", "Started server process [1]", color_message="Started server process [\033[36m1\033[0m]"
    )
    assert "color_message" not in json.loads(JsonFormatter().format(record))
    assert TextFormatter().format(record).endswith("uvicorn  Started server process [1]")


def test_httpx_request_lines_are_left_out(restore_logging):
    """httpx logs each request URL at INFO (the Graph mailbox address, delta links: B108); only its warnings pass."""
    setup_logging(Settings(_env_file=None, log_dir=None))
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert logging.getLogger("httpx").isEnabledFor(logging.WARNING)
