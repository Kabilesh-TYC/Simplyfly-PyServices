"""The worker process (PRD API §23.1): ``uv run pyservices-worker``.

Every 15 s, jobs in the order ``sender``, ``bank_validation``, ``inbox_reader``, ``scheduler``, ``retention_cleanup``,
``reencryption``; for each **registered** job: (1) every queued manual run, oldest first; (2) the scheduled run when
its cadence has passed and ``has_work()`` is true (DB F7: no work → no run row). The cadence counts from the last
scheduled run's start, kept in memory and seeded from ``core_job_runs`` at start.

B30: only built jobs are in the registry (MS4: ``scheduler``, ``sender``; MS5: ``inbox_reader``, B32; MS7:
``bank_validation``); a job that is not gets no scheduled run, and its queued manual runs stay ``queued``.
SIGINT / SIGTERM finish the current job and exit 0.
"""

import logging
import signal
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import Connection, Engine, exists, func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.config import Settings, check_settings, get_settings, read_key_list
from pyservices.core.db import get_engine
from pyservices.core.jobs import HasWork, JobContext, run_job
from pyservices.core.logging import db_error_summary, setup_logging
from pyservices.core.mailer import Mailer, get_mailer
from pyservices.core.models.core import CoreJobRun

logger = logging.getLogger("pyservices.worker")

MODULE = "onboarding"
TICK_SECONDS = 15
ORDER = ("sender", "bank_validation", "inbox_reader", "scheduler", "retention_cleanup", "reencryption")
# §23.1: seconds since the last scheduled run started. retention_cleanup (daily at 02:00 local) and reencryption
# (manual only) are added with their jobs (MS9).
CADENCE_SECONDS: Mapping[str, int] = {"scheduler": 300, "sender": 60, "bank_validation": 60, "inbox_reader": 60}
STUCK_SENDING = timedelta(minutes=10)
REQUIRED_KEYS = ("DATABASE_URL", "NODE_DB_NAME", "ENCRYPTION_KEYS", "HMAC_KEYS")

JobFunction = Callable[[JobContext], None]


@dataclass(frozen=True)
class RegisteredJob:
    has_work: HasWork
    run: JobFunction


# --- has_work (§23.1 table, DB F7) -----------------------------------------------------------------------------------


def scheduler_has_work(session: Session) -> bool:
    """Always true: every scheduler run is recorded."""
    return True


def sender_has_work(session: Session) -> bool:
    """A ``queued`` email exists, or a ``sending`` email older than 10 minutes."""
    from pyservices.modules.onboarding.models import OnboardingEmail

    cutoff = clock.utcnow() - STUCK_SENDING
    queued = exists().where(OnboardingEmail.status == "queued")
    stuck = exists().where(OnboardingEmail.status == "sending", OnboardingEmail.sending_started_at < cutoff)
    return bool(session.scalar(select(queued | stuck)))


def inbox_reader_has_work(session: Session, *, mailbox: str | None) -> bool:
    """A folder of ``inbox.folders`` has no state row yet (fresh install, B10), or its ``last_checked_at`` is NULL or
    older than ``inbox.check_interval_minutes``, or a matched ``reply`` in ``received`` exists."""
    from pyservices.modules.onboarding.jobs import inbox_reader

    return inbox_reader.has_work(session, mailbox=mailbox)


# The jobs built so far (B30); build_registry registers exactly these. GET /jobs reads it (nextScheduledAt).
REGISTERED_JOBS = frozenset({"scheduler", "sender", "inbox_reader", "bank_validation"})


def build_registry(settings: Settings, mailer: Mailer, company: Any) -> dict[str, RegisteredJob]:
    """The built jobs (B30, ``REGISTERED_JOBS``). MS5 adds ``inbox_reader`` (B32), MS7 ``bank_validation``, MS9
    ``retention_cleanup`` and ``reencryption``."""
    from pyservices.modules.onboarding.jobs import bank_validation, inbox_reader, scheduler, sender

    return {
        "scheduler": RegisteredJob(scheduler_has_work, partial(scheduler.run, company=company)),
        "sender": RegisteredJob(sender_has_work, partial(sender.run, mailer=mailer, settings=settings)),
        "inbox_reader": RegisteredJob(
            partial(inbox_reader_has_work, mailbox=settings.imap_username),
            partial(inbox_reader.run, settings=settings),
        ),
        "bank_validation": RegisteredJob(
            bank_validation.has_work, partial(bank_validation.run, settings=settings, company=company)
        ),
    }


def next_scheduled_at(job: str, last_scheduled_start: datetime | None, registered: bool) -> datetime | None:
    """``GET /jobs`` (§22): the last scheduled run's start + cadence; null for a job not in the registry (B30) and
    before its first scheduled run."""
    if not registered or job not in CADENCE_SECONDS or last_scheduled_start is None:
        return None
    return last_scheduled_start + timedelta(seconds=CADENCE_SECONDS[job])


def last_scheduled_starts(session: Session) -> dict[str, datetime]:
    """Per job, the start of its newest scheduled run (``core_job_runs``)."""
    rows = session.execute(
        select(CoreJobRun.job, func.max(CoreJobRun.started_at))
        .where(CoreJobRun.module == MODULE, CoreJobRun.run_trigger == "schedule")
        .group_by(CoreJobRun.job)
    ).all()
    return {job: started for job, started in rows if started is not None}


# --- The loop --------------------------------------------------------------------------------------------------------


class Worker:
    """The loop of §23.1. ``connection`` (tests): every run and check uses it (``run_job(..., connection=…)``)."""

    def __init__(
        self,
        registry: Mapping[str, RegisteredJob],
        *,
        engine: Engine | None = None,
        connection: Connection | None = None,
    ) -> None:
        self.registry = dict(registry)
        self.engine = engine
        self.connection = connection
        self.stop_event = threading.Event()
        self.last_started: dict[str, datetime] = {}

    def _session(self) -> Session:
        if self.connection is not None:
            return Session(bind=self.connection, join_transaction_mode="create_savepoint")
        return Session(bind=self.engine or get_engine())

    def seed(self) -> None:
        """The cadence starts from the last scheduled run of each job in ``core_job_runs``."""
        with self._session() as session:
            self.last_started = last_scheduled_starts(session)

    def _queued_manual_runs(self, job: str) -> list[str]:
        with self._session() as session:
            return list(
                session.scalars(
                    select(CoreJobRun.id)
                    .where(
                        CoreJobRun.module == MODULE,
                        CoreJobRun.job == job,
                        CoreJobRun.run_trigger == "manual",
                        CoreJobRun.status == "queued",
                    )
                    .order_by(CoreJobRun.created_at, CoreJobRun.id)
                )
            )

    def _has_work(self, job: RegisteredJob) -> bool:
        with self._session() as session:
            return job.has_work(session)

    def _run(self, name: str, job: RegisteredJob, trigger: str, run_id: str | None = None) -> CoreJobRun:
        return run_job(
            MODULE, name, job.run, trigger=trigger, run_id=run_id, engine=self.engine, connection=self.connection
        )

    def tick(self) -> None:
        """One pass over the jobs in §23.1 order."""
        for name in ORDER:
            if self.stop_event.is_set():
                return
            job = self.registry.get(name)
            if job is None:  # not built yet (B30): its manual runs stay queued
                continue
            for run_id in self._queued_manual_runs(name):
                self._run(name, job, "manual", run_id)
            cadence = CADENCE_SECONDS.get(name)
            if cadence is None:
                continue
            now = clock.utcnow()
            last = self.last_started.get(name)
            if last is not None and now - last < timedelta(seconds=cadence):
                continue
            if not self._has_work(job):
                continue  # no work → no run row (DB F7)
            run = self._run(name, job, "schedule")
            self.last_started[name] = run.started_at or now

    def run_forever(self) -> None:
        self.seed()
        while not self.stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:  # e.g. the database is down: logged, tried again on the next tick
                logger.error("worker_tick_failed", extra={"error": db_error_summary(exc)})
            self.stop_event.wait(TICK_SECONDS)

    def stop(self, *_: Any) -> None:
        """SIGINT / SIGTERM: the current job finishes, then the loop ends."""
        logger.info("worker_stopping")
        self.stop_event.set()


def missing_config(settings: Settings) -> list[str]:
    """The required keys (DB §3, B16) that are not set or not readable; names only, never values."""
    missing = [key for key in REQUIRED_KEYS if getattr(settings, key.lower()) is None]
    for key in ("ENCRYPTION_KEYS", "HMAC_KEYS"):
        if key not in missing:
            try:
                read_key_list(settings, key)
            except ValueError:
                missing.append(key)
    return missing


def main() -> int:
    """Entry point of ``pyservices-worker``."""
    setup_logging()
    settings = get_settings()
    missing = missing_config(settings)
    if missing:
        logger.error("worker_config_missing", extra={"keys": missing})
        return 1
    check_settings(settings)
    from pyservices.modules.onboarding.settings import get_onboarding_settings

    worker = Worker(build_registry(settings, get_mailer(settings), get_onboarding_settings()))
    signal.signal(signal.SIGINT, worker.stop)
    signal.signal(signal.SIGTERM, worker.stop)
    logger.info("worker_started", extra={"jobs": sorted(worker.registry)})
    worker.run_forever()
    logger.info("worker_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
