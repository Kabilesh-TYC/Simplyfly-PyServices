"""The worker process (PRD API §23.1): ``uv run pyservices-worker``.

Every 15 s, jobs in the order ``sender``, ``bank_validation``, ``inbox_reader``, ``scheduler``, ``retention_cleanup``,
``reencryption``; for each **registered** job: (1) every queued manual run, oldest first; (2) the scheduled run when
its cadence has passed and ``has_work()`` is true (DB F7: no work → no run row). The cadence counts from the last
scheduled run's start, kept in memory and seeded from ``core_job_runs`` at start.

B30: only built jobs are in the registry (MS4: ``scheduler``, ``sender``; MS5: ``inbox_reader``, B32; MS7:
``bank_validation``; MS9: ``retention_cleanup``, ``reencryption``; B111: ``mail_check``); a job that is not gets no
scheduled run, and its
queued manual runs stay ``queued``. ``retention_cleanup`` is due at the first tick at or after 02:00 local
(``mailing.timezone``) and runs when its ``has_work`` holds; ``reencryption`` runs on manual runs only.
SIGINT / SIGTERM finish the current job and exit 0.
"""

import logging
import signal
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from functools import partial
from typing import Any

from sqlalchemy import Connection, Engine, exists, func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.config import Settings, check_settings, get_settings, read_key_list
from pyservices.core.db import get_engine
from pyservices.core.jobs import HasWork, JobContext, run_job
from pyservices.core.logging import db_error_summary, setup_logging
from pyservices.core.models.core import CoreJobRun

logger = logging.getLogger("pyservices.worker")

MODULE = "onboarding"
TICK_SECONDS = 15
ORDER = ("sender", "bank_validation", "inbox_reader", "scheduler", "retention_cleanup", "reencryption", "mail_check")
# §23.1: seconds since the last scheduled run started. retention_cleanup is daily (DAILY_AT, local time) and
# reencryption manual only.
CADENCE_SECONDS: Mapping[str, int] = {
    "scheduler": 300,
    "sender": 60,
    "bank_validation": 60,
    "inbox_reader": 60,
    "mail_check": 15,  # B111: every tick while an account waits for its check
}
DAILY_AT: Mapping[str, time] = {"retention_cleanup": time(2, 0)}  # the first tick at/after 02:00 local
RETENTION_RETRY = timedelta(minutes=60)  # a failed day is retried at most hourly (B17)
STUCK_SENDING = timedelta(minutes=10)
REQUIRED_KEYS = ("DATABASE_URL", "NODE_DB_NAME", "ENCRYPTION_KEYS", "HMAC_KEYS")
# NODE_DB_NAME only while Node signs people in (AUTH_SOURCE=node). No job reads Node; with AUTH_SOURCE=local the key may
# be absent (B104).
NODE_ONLY_KEYS = ("NODE_DB_NAME",)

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


def inbox_reader_has_work(session: Session, *, settings: Settings) -> bool:
    """A folder of the mail account in use (B111) has no state row yet (fresh install, B10), or its
    ``last_checked_at`` is NULL or older than ``inbox.check_interval_minutes``, or a matched ``reply`` in
    ``received`` exists."""
    from pyservices.modules.onboarding.jobs import inbox_reader

    return inbox_reader.has_work(session, settings=settings)


def _timezone(session: Session) -> str:
    from pyservices.modules.onboarding.services.mailing import load_settings

    return load_settings(session)["mailing.timezone"]


def retention_has_work(session: Session) -> bool:
    """No **succeeded** scheduled run today (local, ``mailing.timezone``) and no scheduled run started in the last
    60 minutes (a failed day is retried at most hourly, B17)."""
    now = clock.utcnow()
    timezone = _timezone(session)
    day_start, _ = clock.day_bounds_utc(clock.local_date(now, timezone), timezone)
    scheduled = (
        CoreJobRun.module == MODULE,
        CoreJobRun.job == "retention_cleanup",
        CoreJobRun.run_trigger == "schedule",
    )
    succeeded_today = exists().where(*scheduled, CoreJobRun.status == "succeeded", CoreJobRun.started_at >= day_start)
    recent = exists().where(*scheduled, CoreJobRun.started_at >= now - RETENTION_RETRY)
    return not session.scalar(select(succeeded_today | recent))


def manual_only(session: Session) -> bool:
    """``reencryption`` has no scheduled run (§23.1)."""
    return False


def daily_due(job: str, now: datetime, timezone: str) -> bool:
    """A daily job is due from its local time on (``DAILY_AT``); its ``has_work`` keeps it to once a day."""
    return clock.to_zone(now, timezone).time() >= DAILY_AT[job]


def next_daily(job: str, now: datetime, timezone: str) -> datetime:
    """The next ``DAILY_AT`` local time after ``now``, in UTC."""
    local = clock.to_zone(now, timezone)
    day: date = local.date()
    if local.time() >= DAILY_AT[job]:
        day += timedelta(days=1)
    return datetime.combine(day, DAILY_AT[job], tzinfo=local.tzinfo).astimezone(now.tzinfo)


# The jobs built so far (B30); build_registry registers exactly these. GET /jobs reads it (nextScheduledAt).
REGISTERED_JOBS = frozenset(
    {"scheduler", "sender", "inbox_reader", "bank_validation", "retention_cleanup", "reencryption", "mail_check"}
)


def build_registry(settings: Settings, company: Any) -> dict[str, RegisteredJob]:
    """The built jobs (B30, ``REGISTERED_JOBS``): MS4 ``scheduler`` and ``sender``, MS5 ``inbox_reader`` (B32), MS7
    ``bank_validation``, MS9 ``retention_cleanup`` and ``reencryption``, B111 ``mail_check``."""
    from pyservices.modules.onboarding.jobs import (
        bank_validation,
        inbox_reader,
        mail_check,
        reencryption,
        retention,
        scheduler,
        sender,
    )

    return {
        "scheduler": RegisteredJob(scheduler_has_work, partial(scheduler.run, company=company)),
        "sender": RegisteredJob(sender_has_work, partial(sender.run, settings=settings)),
        "inbox_reader": RegisteredJob(
            partial(inbox_reader_has_work, settings=settings),
            partial(inbox_reader.run, settings=settings, company=company),
        ),
        "bank_validation": RegisteredJob(
            bank_validation.has_work, partial(bank_validation.run, settings=settings, company=company)
        ),
        "retention_cleanup": RegisteredJob(retention_has_work, partial(retention.run, settings=settings)),
        "reencryption": RegisteredJob(manual_only, partial(reencryption.run, settings=settings)),
        "mail_check": RegisteredJob(mail_check.has_work, partial(mail_check.run, settings=settings)),
    }


def next_scheduled_at(
    job: str, last_scheduled_start: datetime | None, registered: bool, *, now: datetime, timezone: str
) -> datetime | None:
    """``GET /jobs`` (§22): the last scheduled run's start + cadence (null before its first scheduled run); the next
    02:00 local for ``retention_cleanup``; null for ``reencryption`` (manual only) and for a job not in the registry
    (B30)."""
    if not registered:
        return None
    if job in DAILY_AT:
        return next_daily(job, now, timezone)
    if job not in CADENCE_SECONDS or last_scheduled_start is None:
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

    def _daily_due(self, name: str, now: datetime) -> bool:
        with self._session() as session:
            return daily_due(name, now, _timezone(session))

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
            now = clock.utcnow()
            if name in DAILY_AT:
                if not self._daily_due(name, now):
                    continue
            else:
                cadence = CADENCE_SECONDS.get(name)
                if cadence is None:  # manual only
                    continue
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
    """The required keys (DB §3, B16) that are not set or not readable; names only, never values. ``NODE_DB_NAME`` is
    required only with ``AUTH_SOURCE=node`` (B104)."""
    required = [k for k in REQUIRED_KEYS if settings.auth_source == "node" or k not in NODE_ONLY_KEYS]
    missing = [key for key in required if getattr(settings, key.lower()) is None]
    for key in ("ENCRYPTION_KEYS", "HMAC_KEYS"):
        if key not in missing:
            try:
                read_key_list(settings, key)
            except ValueError:
                missing.append(key)
    return missing


def main() -> int:
    """Entry point of ``pyservices-worker``."""
    settings = get_settings()
    setup_logging(settings, file_tag="worker", job_files=True)
    missing = missing_config(settings)
    if missing:
        logger.error("worker_config_missing", extra={"keys": missing})
        return 1
    check_settings(settings)
    from pyservices.modules.onboarding.settings import get_onboarding_settings

    worker = Worker(build_registry(settings, get_onboarding_settings()))
    signal.signal(signal.SIGINT, worker.stop)
    signal.signal(signal.SIGTERM, worker.stop)
    logger.info("worker_started", extra={"jobs": sorted(worker.registry)})
    worker.run_forever()
    logger.info("worker_stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
