"""The worker (PRD API §23.1, DB F7, B30): has_work per job, no run row without work, manual runs first, the cadence,
an unregistered job's manual run stays queued, stop, and the start-up checks."""

import base64
import logging
import secrets
from collections.abc import Callable
from datetime import timedelta

import pytest
from api.conftest import COMPANY
from api.factory import Data
from cryptography.fernet import Fernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices import worker as worker_module
from pyservices.core.config import Settings
from pyservices.core.jobs import JOBS, JobContext, queue_manual_run
from pyservices.core.models.core import CoreJobRun
from pyservices.worker import (
    ORDER,
    REGISTERED_JOBS,
    RegisteredJob,
    Worker,
    build_registry,
    missing_config,
    scheduler_has_work,
    sender_has_work,
)

from .conftest import NOW, Clock


def runs(db_session: Session, job: str | None = None) -> list[CoreJobRun]:
    db_session.expire_all()
    query = select(CoreJobRun).where(CoreJobRun.module == "onboarding").order_by(CoreJobRun.created_at, CoreJobRun.id)
    if job is not None:
        query = query.where(CoreJobRun.job == job)
    return list(db_session.scalars(query))


@pytest.fixture
def calls() -> list[str]:
    return []


@pytest.fixture
def make_worker(db_session: Session, calls: list[str]) -> Callable[..., Worker]:
    """A worker on the test connection whose jobs only record that they ran."""

    def recorder(name: str) -> Callable[[JobContext], None]:
        def run(ctx: JobContext) -> None:
            calls.append(f"{name}:{ctx.trigger}")

        return run

    def make(**has_work: Callable[[Session], bool]) -> Worker:
        registry = {
            "sender": RegisteredJob(has_work.get("sender", sender_has_work), recorder("sender")),
            "scheduler": RegisteredJob(has_work.get("scheduler", scheduler_has_work), recorder("scheduler")),
        }
        db_session.flush()
        worker = Worker(registry, connection=db_session.connection())
        worker.seed()
        return worker

    return make


# --- has_work (§23.1 table) -------------------------------------------------------------------------------------------


def test_sender_has_work(db_session: Session, data: Data) -> None:
    assert sender_has_work(db_session) is False
    airport = data.airport()
    cycle = data.cycle(airport)
    sending = data.email(airport, cycle, status="sending", sending_started_at=NOW - timedelta(minutes=9))
    assert sender_has_work(db_session) is False  # sending, but not stuck yet
    sending.sending_started_at = NOW - timedelta(minutes=11)
    data.commit()
    assert sender_has_work(db_session) is True  # stuck: step 1 will mark it unknown
    sending.status = "sent"
    data.commit()
    assert sender_has_work(db_session) is False
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    assert sender_has_work(db_session) is True


def test_scheduler_always_has_work(db_session: Session) -> None:
    assert scheduler_has_work(db_session) is True


def test_registry_holds_the_built_jobs_only() -> None:
    """B30 / B32: MS4 registers scheduler and sender, MS5 the inbox reader, MS7 the bank validation job, MS9 retention
    cleanup and re-encryption, B111 the mail check: all seven."""
    registry = build_registry(Settings(_env_file=None), COMPANY)
    assert set(registry) == REGISTERED_JOBS == set(JOBS) == set(ORDER)  # a job missing from ORDER never runs


# --- The loop ---------------------------------------------------------------------------------------------------------


def test_no_run_row_without_work(make_worker: Callable, db_session: Session, calls: list[str]) -> None:
    make_worker().tick()
    assert calls == ["scheduler:schedule"]  # the sender had nothing to do: never called
    assert [(run.job, run.run_trigger, run.status) for run in runs(db_session)] == [
        ("scheduler", "schedule", "succeeded")
    ]


def test_sender_runs_when_it_has_work(make_worker: Callable, db_session: Session, calls: list[str]) -> None:
    make_worker(sender=lambda session: True).tick()
    assert calls == ["sender:schedule", "scheduler:schedule"]  # §23.1 order: sender before scheduler


def test_manual_runs_first(make_worker: Callable, db_session: Session, calls: list[str], boss_id: str) -> None:
    run, _ = queue_manual_run(db_session, "onboarding", "scheduler", boss_id)
    db_session.commit()
    make_worker().tick()
    assert calls == ["scheduler:manual", "scheduler:schedule"]
    manual = db_session.get(CoreJobRun, run.id, populate_existing=True)
    assert (manual.status, manual.requested_by) == ("succeeded", boss_id)


def test_manual_run_without_work_still_runs(
    make_worker: Callable, db_session: Session, calls: list[str], boss_id: str
) -> None:
    queue_manual_run(db_session, "onboarding", "sender", boss_id)
    db_session.commit()
    make_worker().tick()
    assert calls == ["sender:manual", "scheduler:schedule"]


def test_unregistered_jobs_manual_run_stays_queued(
    make_worker: Callable, db_session: Session, calls: list[str], boss_id: str
) -> None:
    run, _ = queue_manual_run(db_session, "onboarding", "bank_validation", boss_id)
    db_session.commit()
    make_worker().tick()
    assert "bank_validation:manual" not in calls
    assert db_session.get(CoreJobRun, run.id, populate_existing=True).status == "queued"
    assert runs(db_session, "bank_validation") == [db_session.get(CoreJobRun, run.id)]  # no scheduled run either


def test_cadence_from_the_last_scheduled_start(
    make_worker: Callable, db_session: Session, calls: list[str], frozen: Clock
) -> None:
    worker = make_worker(sender=lambda session: True)
    worker.tick()
    frozen.now = NOW + timedelta(seconds=59)
    worker.tick()
    assert calls == ["sender:schedule", "scheduler:schedule"]
    frozen.now = NOW + timedelta(seconds=60)
    worker.tick()
    assert calls[-1] == "sender:schedule" and calls.count("scheduler:schedule") == 1
    frozen.now = NOW + timedelta(seconds=300)
    reseeded = make_worker(sender=lambda session: False)  # a restart: the cadence is seeded from core_job_runs
    reseeded.tick()
    assert calls[-1] == "scheduler:schedule" and calls.count("scheduler:schedule") == 2
    frozen.now = NOW + timedelta(seconds=301)
    make_worker().tick()
    assert calls.count("scheduler:schedule") == 2  # 1 s after the last scheduled start


def test_stop_finishes_without_starting_more(make_worker: Callable, calls: list[str]) -> None:
    worker = make_worker()
    worker.stop()
    worker.tick()
    worker.run_forever()  # returns at once: the stop event is set
    assert calls == []


@pytest.fixture
def boss_id(node_admins: Callable[..., str]) -> str:
    return node_admins(role="superadmin")


# --- Start-up checks --------------------------------------------------------------------------------------------------


def valid_keys() -> dict[str, str]:
    fernet = Fernet.generate_key().decode()
    hmac_key = base64.b64encode(secrets.token_bytes(32)).decode()
    return {"encryption_keys": f"k1:{fernet}", "hmac_keys": f"h1:{hmac_key}"}


def test_missing_config_names_keys_only() -> None:
    assert missing_config(Settings(_env_file=None)) == ["DATABASE_URL", "NODE_DB_NAME", "ENCRYPTION_KEYS", "HMAC_KEYS"]
    complete = Settings(
        _env_file=None, database_url="mysql+pymysql://u:p@localhost/x", node_db_name="node", **valid_keys()
    )
    assert missing_config(complete) == []
    malformed = complete.model_copy(update={"hmac_keys": Settings(_env_file=None, hmac_keys="nonsense").hmac_keys})
    assert missing_config(malformed) == ["HMAC_KEYS"]


def test_worker_refuses_to_start_without_config(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(worker_module, "setup_logging", lambda *args, **kwargs: None)
    monkeypatch.setattr(worker_module, "get_settings", lambda: Settings(_env_file=None, node_db_name="node"))
    with caplog.at_level(logging.ERROR):
        assert worker_module.main() == 1
    [record] = [r for r in caplog.records if r.getMessage() == "worker_config_missing"]
    assert record.keys == ["DATABASE_URL", "ENCRYPTION_KEYS", "HMAC_KEYS"]
