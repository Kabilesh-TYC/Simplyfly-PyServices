"""Job runner with ``GET_LOCK`` (PRD database §10.12).

Only the worker runs jobs. Each run is a ``core_job_runs`` row and holds ``GET_LOCK(lock_name(...), 0)`` on one
dedicated connection for the whole run; a scheduled run that finds the lock held is recorded as ``skipped``, a manual
run stays ``queued`` for the worker's next tick.

F7: a scheduled run is started only when the job has work. Each job has a ``has_work(session) -> bool`` (``HasWork``,
implemented in the worker, API §23.1) that the worker calls **before** ``run_job(..., trigger="schedule")``: ``False``
→ no run row and no run. Manual runs always have a row (``queue_manual_run``) and are always run.

Errors: a failed run stores the exception class name only (never the text of an SMTP / IMAP / database error, which
may hold addresses or values). The log line carries ``db_error_summary`` (class, MySQL code and constraint name,
§10.1); when no database error is in the exception chain, also the traceback frames and class names without any
exception message (B23). A run left ``running`` by a killed process is marked ``failed`` / ``Interrupted`` by the next
run that gets the lock (B23).
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import Connection, Engine, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.db import job_connection
from pyservices.core.ids import new_id
from pyservices.core.logging import (
    contains_db_error,
    db_error_summary,
    format_exception_without_messages,
    job_log_context,
)
from pyservices.core.models.core import CoreJobRun

logger = logging.getLogger(__name__)

JOBS = (
    "scheduler",
    "sender",
    "inbox_reader",
    "bank_validation",
    "retention_cleanup",
    "reencryption",
    "mail_check",  # B111
)
LOCK_NAME_MAX = 64  # MySQL's limit for GET_LOCK names

HasWork = Callable[[Session], bool]  # F7: the worker's per-job check before a scheduled run


@dataclass
class JobContext:
    session: Session  # bound to the job's dedicated connection
    run_id: str
    trigger: Literal["schedule", "manual"]
    summary: dict[str, int] = field(default_factory=dict)  # the job adds counts here


def _check_job(job: str) -> None:
    if job not in JOBS:
        raise ValueError("unknown job")


def _queued_manual_run(session: Session, module: str, job: str) -> CoreJobRun | None:
    return session.scalar(
        select(CoreJobRun)
        .where(
            CoreJobRun.module == module,
            CoreJobRun.job == job,
            CoreJobRun.run_trigger == "manual",
            CoreJobRun.status == "queued",
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )


# API field JobRun.requestedAt = core_job_runs.created_at
def queue_manual_run(session: Session, module: str, job: str, requested_by: str) -> tuple[CoreJobRun, bool]:
    """``(run, created)``: the queued manual run of the job, inserted unless one is queued already
    (``uq_core_job_runs_one_queued_manual``). Runs in the caller's transaction (no commit)."""
    _check_job(job)
    run = _queued_manual_run(session, module, job)
    if run is not None:
        return run, False
    run = CoreJobRun(
        id=new_id(), module=module, job=job, run_trigger="manual", requested_by=requested_by, status="queued"
    )
    try:
        with session.begin_nested():
            session.add(run)
    except IntegrityError:  # another request queued it in between
        run = _queued_manual_run(session, module, job)
        if run is None:
            raise
        return run, False
    return run, True


def lock_name(connection: Connection, module: str, job: str) -> str:
    """``pyservices:<database>:<module>:<job>``, so databases on one server never block each other."""
    database = connection.execute(text("SELECT DATABASE()")).scalar_one()
    name = f"pyservices:{database}:{module}:{job}"
    if len(name) > LOCK_NAME_MAX:
        raise ValueError(f"the lock name is longer than {LOCK_NAME_MAX} characters")
    return name


@contextmanager
def _run_connection(engine: Engine | None, connection: Connection | None) -> Iterator[Connection]:
    if connection is not None:
        yield connection  # the caller's (tests: inside its outer transaction); never closed here
    else:
        with job_connection(engine) as own:
            yield own


def run_job(
    module: str,
    job: str,
    fn: Callable[[JobContext], None],
    *,
    trigger: Literal["schedule", "manual"],
    run_id: str | None = None,
    engine: Engine | None = None,
    connection: Connection | None = None,
) -> CoreJobRun:
    """Runs ``fn`` under the job's lock and records the run (§10.12 steps 1–7). Manual runs pass ``run_id``.

    ``connection`` given (tests): the session joins it with ``join_transaction_mode="create_savepoint"``, so the
    job's commits are savepoints the test rolls back (B16). Blobs saved in a unit that rolls back are deleted
    (``core.storage``)."""
    _check_job(job)
    if (trigger == "manual") != (run_id is not None):
        raise ValueError("a manual run needs its run id, a scheduled run has none")
    with job_log_context(job), _run_connection(engine, connection) as conn:
        name = lock_name(conn, module, job)
        locked = conn.execute(text("SELECT GET_LOCK(:name, 0)"), {"name": name}).scalar() == 1
        if connection is None:
            conn.commit()  # end the autobegun transaction, so the session's commits are real commits
        session = Session(
            bind=conn,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint" if connection is not None else "conditional_savepoint",
        )
        try:
            return (
                _run_locked(session, module, job, fn, trigger, run_id)
                if locked
                else _skip(session, module, job, run_id)
            )
        finally:
            session.close()
            if locked:
                try:
                    conn.execute(text("SELECT RELEASE_LOCK(:name)"), {"name": name})
                except Exception as exc:  # closing the connection frees the lock as well
                    logger.warning(
                        "job_lock_release_failed",
                        extra={"job_module": module, "job": job, "error": db_error_summary(exc)},
                    )


def _load_run(session: Session, run_id: str, module: str, job: str) -> CoreJobRun:
    run = session.get(CoreJobRun, run_id, populate_existing=True)
    if run is None or run.module != module or run.job != job:
        raise ValueError("no run of this job has that id")
    return run


def _skip(session: Session, module: str, job: str, run_id: str | None) -> CoreJobRun:
    """Step 3: the lock is held. A manual run stays queued; a scheduled run is recorded as skipped."""
    if run_id is not None:
        return _load_run(session, run_id, module, job)
    now = clock.utcnow()
    run = CoreJobRun(
        id=new_id(), module=module, job=job, run_trigger="schedule", status="skipped", started_at=now, finished_at=now
    )
    session.add(run)
    session.commit()
    logger.info("job_skipped", extra={"job_module": module, "job": job, "run_id": run.id})
    return run


def _fail_interrupted_runs(session: Session, module: str, job: str) -> None:
    """Step 4 (B23): we hold the lock, so nothing runs this job; a run still ``running`` lost its process."""
    runs = session.scalars(
        select(CoreJobRun)
        .where(CoreJobRun.module == module, CoreJobRun.job == job, CoreJobRun.status == "running")
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    now = clock.utcnow()
    for interrupted in runs:
        interrupted.status = "failed"
        interrupted.error = "Interrupted"
        interrupted.finished_at = now
        logger.warning("job_interrupted", extra={"job_module": module, "job": job, "run_id": interrupted.id})


def _run_locked(
    session: Session,
    module: str,
    job: str,
    fn: Callable[[JobContext], None],
    trigger: Literal["schedule", "manual"],
    run_id: str | None,
) -> CoreJobRun:
    """Steps 4–6: close interrupted runs, mark the run running, call ``fn``, record the outcome."""
    _fail_interrupted_runs(session, module, job)
    if run_id is not None:
        run = _load_run(session, run_id, module, job)
        if run.status != "queued":
            session.commit()
            return run
        run.status = "running"
        run.started_at = clock.utcnow()
    else:
        run = CoreJobRun(
            id=new_id(), module=module, job=job, run_trigger="schedule", status="running", started_at=clock.utcnow()
        )
        session.add(run)
    session.commit()

    context = JobContext(session=session, run_id=run.id, trigger=trigger)
    try:
        fn(context)
    except Exception as exc:
        session.rollback()
        extra = {"job_module": module, "job": job, "run_id": run.id, "error": db_error_summary(exc)}
        if not contains_db_error(exc):  # a database error: class, MySQL code and constraint only
            extra["traceback"] = format_exception_without_messages(exc)
        logger.error("job_failed", extra=extra)
        run = session.get(CoreJobRun, run.id, populate_existing=True)
        run.status = "failed"
        run.error = type(exc).__name__
    else:
        run = session.get(CoreJobRun, run.id, populate_existing=True)
        run.status = "succeeded"
        run.summary = dict(context.summary)
    run.finished_at = clock.utcnow()
    session.commit()
    return run
