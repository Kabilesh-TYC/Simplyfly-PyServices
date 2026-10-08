"""Job tests (PRD database §10.12, §14.2 ``test_jobs.py``).

Runs that pass ``connection=`` use the test connection inside its outer transaction, so all they commit is rolled
back (B16). Lock tests use real connections outside the rollback transaction, write no history, and delete their own
``core_job_runs`` rows (§14.1).
"""

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import Connection, Engine, delete, func, select, text
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import jobs as jobs_module
from pyservices.core.crypto import Crypto
from pyservices.core.db import job_connection
from pyservices.core.ids import new_id
from pyservices.core.jobs import JobContext, lock_name, queue_manual_run, run_job
from pyservices.core.logging import JsonFormatter
from pyservices.core.models.core import CoreChangeSet, CoreJobRun, CoreSetting
from pyservices.core.storage import FileService, LocalBlobStore

NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)


@pytest.fixture
def connection(test_engine: Engine) -> Iterator[Connection]:
    """The test connection inside an outer transaction that is rolled back."""
    with test_engine.connect() as conn:
        transaction = conn.begin()
        try:
            yield conn
        finally:
            transaction.rollback()


@pytest.fixture
def cleanup_runs(own_engine: Engine) -> Iterator[list[str]]:
    """Ids of committed job runs to delete after a lock test (job runs have no trigger)."""
    ids: list[str] = []
    yield ids
    if ids:
        with own_engine.begin() as conn:
            conn.execute(delete(CoreJobRun).where(CoreJobRun.id.in_(ids)))


def _count(connection: Connection) -> int:
    return connection.execute(select(func.count()).select_from(CoreJobRun)).scalar_one()


def test_run_records_running_then_succeeded(connection: Connection, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)
    seen = {}

    def job(ctx: JobContext) -> None:
        run = ctx.session.get(CoreJobRun, ctx.run_id)
        seen.update(status=run.status, trigger=ctx.trigger, started_at=run.started_at)
        ctx.summary["sent"] = 3

    run = run_job("onboarding", "sender", job, trigger="schedule", connection=connection)
    assert seen == {"status": "running", "trigger": "schedule", "started_at": NOW}
    assert (run.status, run.run_trigger, run.summary, run.finished_at, run.error) == (
        "succeeded",
        "schedule",
        {"sent": 3},
        NOW,
        None,
    )
    stored = connection.execute(select(CoreJobRun.status, CoreJobRun.summary).where(CoreJobRun.id == run.id)).one()
    assert (stored.status, json.loads(stored.summary) if isinstance(stored.summary, str) else stored.summary) == (
        "succeeded",
        {"sent": 3},
    )


def test_exception_records_failed_with_the_class_name_only(connection: Connection, caplog: pytest.LogCaptureFixture):
    def job(ctx: JobContext) -> None:
        ctx.summary["sent"] = 1
        raise RuntimeError("smtp refused the message")

    with caplog.at_level(logging.ERROR, logger=jobs_module.__name__):
        run = run_job("onboarding", "sender", job, trigger="schedule", connection=connection)
    assert (run.status, run.error, run.summary) == ("failed", "RuntimeError", None)
    assert [record.getMessage() for record in caplog.records] == ["job_failed"]


def test_job_error_is_logged_without_any_exception_message(connection: Connection, caplog: pytest.LogCaptureFixture):
    """B23: an SMTP / IMAP error's text can hold an address; the log gets class names and frames only."""
    sentinel = "job-msg-sentinel@example.org"

    def send_one() -> None:
        raise LookupError(f"no route to {sentinel}")

    def job(ctx: JobContext) -> None:
        try:
            send_one()
        except LookupError as exc:
            raise RuntimeError(f"recipient {sentinel} refused") from exc

    with caplog.at_level(logging.ERROR, logger=jobs_module.__name__):
        run = run_job("onboarding", "sender", job, trigger="schedule", connection=connection)
    assert (run.status, run.error) == ("failed", "RuntimeError")
    [record] = caplog.records
    assert not record.exc_info
    assert "builtins.LookupError" in record.traceback and "builtins.RuntimeError" in record.traceback
    assert "send_one" in record.traceback  # the frames are kept
    assert sentinel not in JsonFormatter().format(record)
    assert sentinel not in caplog.text


def test_interrupted_running_run_is_marked_failed(connection: Connection, monkeypatch: pytest.MonkeyPatch):
    """B23 step 4: holding the lock proves a `running` row of the same module and job lost its process."""
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)
    started = datetime(2026, 10, 7, 5, 0, tzinfo=UTC)
    with Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False) as session:
        left, other_job, other_module = (
            CoreJobRun(
                id=new_id(), module=module, job=job, run_trigger="schedule", status="running", started_at=started
            )
            for module, job in (("onboarding", "sender"), ("onboarding", "scheduler"), ("test", "sender"))
        )
        session.add_all([left, other_job, other_module])
        session.commit()

    run = run_job("onboarding", "sender", lambda ctx: None, trigger="schedule", connection=connection)
    assert run.status == "succeeded"
    rows = {
        row.id: (row.status, row.error, row.finished_at)
        for row in connection.execute(
            select(CoreJobRun.id, CoreJobRun.status, CoreJobRun.error, CoreJobRun.finished_at).where(
                CoreJobRun.id.in_([left.id, other_job.id, other_module.id])
            )
        )
    }
    assert rows == {
        left.id: ("failed", "Interrupted", NOW),
        other_job.id: ("running", None, None),
        other_module.id: ("running", None, None),
    }


def test_interrupted_runs_are_not_touched_without_the_lock(own_engine: Engine, cleanup_runs: list[str]):
    """A skipped run must not fail the run that holds the lock."""

    def job(ctx: JobContext) -> None:
        cleanup_runs.append(ctx.run_id)
        skipped = run_job("onboarding", "reencryption", lambda c: None, trigger="schedule", engine=own_engine)
        cleanup_runs.append(skipped.id)
        assert skipped.status == "skipped"
        assert ctx.session.get(CoreJobRun, ctx.run_id, populate_existing=True).status == "running"

    assert run_job("onboarding", "reencryption", job, trigger="schedule", engine=own_engine).status == "succeeded"


def test_job_database_error_is_logged_without_its_message(connection: Connection, caplog: pytest.LogCaptureFixture):
    sentinel = "job-dup-sentinel@example.org"

    def job(ctx: JobContext) -> None:
        for value in (1, 2):
            ctx.session.add(CoreSetting(id=new_id(), module="test", setting_key=sentinel, value=value))
        ctx.session.flush()  # 1062 Duplicate entry '<sentinel>' …

    with caplog.at_level(logging.ERROR, logger=jobs_module.__name__):
        run = run_job("onboarding", "sender", job, trigger="schedule", connection=connection)
    assert (run.status, run.error) == ("failed", "IntegrityError")
    [record] = caplog.records
    assert not record.exc_info and record.error == "IntegrityError (MySQL 1062, uq_core_settings_module_key)"
    line = JsonFormatter().format(record)
    assert sentinel not in line
    assert "IntegrityError (MySQL 1062, uq_core_settings_module_key)" in line


def test_job_units_commit_and_a_failed_unit_rolls_back(connection: Connection):
    def job(ctx: JobContext) -> None:
        ctx.session.add(CoreSetting(id=new_id(), module="test", setting_key="jobs.kept", value=1))
        ctx.session.commit()
        ctx.session.add(CoreSetting(id=new_id(), module="test", setting_key="jobs.dropped", value=1))
        raise ValueError("second unit fails")

    run_job("onboarding", "scheduler", job, trigger="schedule", connection=connection)
    keys = connection.execute(select(CoreSetting.setting_key).where(CoreSetting.module == "test")).scalars().all()
    assert keys == ["jobs.kept"]


def test_blob_of_a_failed_job_unit_is_deleted(connection: Connection, crypto: Crypto, tmp_path: Path):
    store = LocalBlobStore(tmp_path)
    keys: list[str] = []

    def job(ctx: JobContext) -> None:
        files = FileService(ctx.session, store, crypto, "local", "")
        keys.append(files.save(module="onboarding", purpose="raw_email", filename="a.eml", data=b"one").storage_key)
        ctx.session.commit()
        keys.append(files.save(module="onboarding", purpose="raw_email", filename="b.eml", data=b"two").storage_key)
        raise ValueError("the unit fails after saving its blob")

    assert run_job("onboarding", "inbox_reader", job, trigger="schedule", connection=connection).status == "failed"
    assert (tmp_path / keys[0]).exists() and not (tmp_path / keys[1]).exists()


def test_two_concurrent_scheduled_runs_one_is_skipped(own_engine: Engine, cleanup_runs: list[str]):
    inner: list[CoreJobRun] = []

    def job(ctx: JobContext) -> None:  # runs while the outer run holds the lock
        cleanup_runs.append(ctx.run_id)  # each committed row is registered as soon as it exists
        inner.append(run_job("onboarding", "sender", lambda c: None, trigger="schedule", engine=own_engine))
        cleanup_runs.append(inner[0].id)

    outer = run_job("onboarding", "sender", job, trigger="schedule", engine=own_engine)
    assert outer.status == "succeeded"
    assert (inner[0].status, inner[0].run_trigger) == ("skipped", "schedule")
    assert inner[0].started_at == inner[0].finished_at is not None


def test_manual_run_whose_lock_is_held_stays_queued(own_engine: Engine, cleanup_runs: list[str]):
    with Session(own_engine, expire_on_commit=False) as session:
        run, created = queue_manual_run(session, "onboarding", "bank_validation", "admin-7")
        session.commit()
    cleanup_runs.append(run.id)
    assert created

    with job_connection(own_engine) as holder:
        name = lock_name(holder, "onboarding", "bank_validation")
        assert holder.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar_one() == 1
        held = run_job(
            "onboarding", "bank_validation", lambda c: None, trigger="manual", run_id=run.id, engine=own_engine
        )
        assert (held.status, held.started_at) == ("queued", None)
        holder.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})

    done = run_job("onboarding", "bank_validation", lambda c: None, trigger="manual", run_id=run.id, engine=own_engine)
    assert (done.status, done.run_trigger, done.requested_by) == ("succeeded", "manual", "admin-7")
    again = run_job("onboarding", "bank_validation", lambda c: None, trigger="manual", run_id=run.id, engine=own_engine)
    assert (again.status, again.finished_at) == ("succeeded", done.finished_at)  # not queued: returned unchanged


def test_lock_released_after_failure(own_engine: Engine, test_engine: Engine, connection: Connection):
    def job(ctx: JobContext) -> None:
        raise RuntimeError("fails")

    run = run_job("onboarding", "retention_cleanup", job, trigger="schedule", connection=connection)
    assert run.status == "failed"
    assert (
        connection.execute(
            text("SELECT IS_USED_LOCK(:n)"), {"n": lock_name(connection, "onboarding", "retention_cleanup")}
        ).scalar()
        is None
    )
    with own_engine.connect() as other:
        name = lock_name(other, "onboarding", "retention_cleanup")
        assert other.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar_one() == 1
        other.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})


def test_lock_name_contains_database_and_module(connection: Connection):
    database = connection.execute(text("SELECT DATABASE()")).scalar_one()
    assert lock_name(connection, "onboarding", "sender") == f"pyservices:{database}:onboarding:sender"
    with pytest.raises(ValueError):
        lock_name(connection, "m" * 60, "sender")


def test_queue_manual_run_twice_returns_the_same_run(db_session: Session):
    first, created = queue_manual_run(db_session, "onboarding", "sender", "admin-7")
    second, created_again = queue_manual_run(db_session, "onboarding", "sender", "admin-8")
    assert created and not created_again
    assert second.id == first.id and second.requested_by == "admin-7"
    with pytest.raises(ValueError):
        queue_manual_run(db_session, "onboarding", "not_a_job", "admin-7")


def test_queue_manual_run_after_a_concurrent_insert(db_session: Session, monkeypatch: pytest.MonkeyPatch):
    """The unique key catches a run queued between the SELECT and the INSERT; the existing run is returned."""
    existing, _ = queue_manual_run(db_session, "onboarding", "sender", "admin-7")
    real = jobs_module._queued_manual_run
    calls = []

    def first_misses(session, module, job):
        calls.append(job)
        return None if len(calls) == 1 else real(session, module, job)

    monkeypatch.setattr(jobs_module, "_queued_manual_run", first_misses)
    run, created = queue_manual_run(db_session, "onboarding", "sender", "admin-8")
    assert (run.id, created, len(calls)) == (existing.id, False, 2)


def test_manual_run_with_connection(connection: Connection):
    with Session(bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False) as session:
        queued, _ = queue_manual_run(session, "onboarding", "reencryption", "admin-7")
        session.commit()
    run = run_job(
        "onboarding", "reencryption", lambda c: None, trigger="manual", run_id=queued.id, connection=connection
    )
    assert (run.id, run.status) == (queued.id, "succeeded")
    with pytest.raises(ValueError):
        run_job("onboarding", "sender", lambda c: None, trigger="manual", connection=connection)  # no run id


def test_run_with_connection_leaves_no_rows(test_engine: Engine):
    with test_engine.connect() as conn:
        transaction = conn.begin()
        before = _count(conn)
        run = run_job("onboarding", "scheduler", lambda c: None, trigger="schedule", connection=conn)
        assert _count(conn) == before + 1
        transaction.rollback()
    with test_engine.connect() as other:
        assert other.execute(select(CoreJobRun).where(CoreJobRun.id == run.id)).first() is None
        assert other.execute(select(func.count()).select_from(CoreChangeSet)).scalar_one() == 0


def test_job_connection_frees_a_lock_that_was_never_released(own_engine: Engine, test_engine: Engine):
    name = f"pyservices:test:{new_id()}"

    with pytest.raises(RuntimeError), job_connection(own_engine) as connection:
        assert connection.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar_one() == 1
        raise RuntimeError("the job dies before RELEASE_LOCK")

    with test_engine.connect() as other:
        # A short wait covers the server finishing the disconnect; a lock kept by a pooled connection never frees.
        assert other.execute(text("SELECT GET_LOCK(:n, 5)"), {"n": name}).scalar_one() == 1
        other.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})


def test_job_connection_is_not_reused(own_engine: Engine):
    with job_connection(own_engine) as connection:
        first = connection.execute(text("SELECT CONNECTION_ID()")).scalar_one()
    with job_connection(own_engine) as connection:
        second = connection.execute(text("SELECT CONNECTION_ID()")).scalar_one()
    assert first != second


def test_two_runs_never_share_a_connection(own_engine: Engine, cleanup_runs: list[str]):
    ids = []

    def job(ctx: JobContext) -> None:
        ids.append(ctx.session.execute(text("SELECT CONNECTION_ID()")).scalar_one())

    for _ in range(2):
        cleanup_runs.append(run_job("onboarding", "scheduler", job, trigger="schedule", engine=own_engine).id)
    assert len(set(ids)) == 2
