"""Retention cleanup (PRD API §23.8, B17) and its worker rules (§23.1: due at the first tick at/after 02:00 local,
``has_work``, a failed day retried at most hourly). Every step crosses the batch boundary (501 rows, batches of 500);
evidence under review is kept until the set is confirmed or rejected; no history rows. Fake values only."""

from datetime import datetime, timedelta
from functools import partial

import pytest
from api.factory import Data
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.ids import new_id
from pyservices.core.jobs import run_job
from pyservices.core.models.core import CoreChangeSet, CoreChangeSetIp, CoreFieldChange, CoreFile, CoreJobRun
from pyservices.core.storage import FileService, LocalBlobStore
from pyservices.modules.onboarding.jobs import retention
from pyservices.modules.onboarding.models import OnboardingAnswerSet, OnboardingInboundEmail
from pyservices.worker import RegisteredJob, Worker, daily_due, next_daily, retention_has_work

from .conftest import NOW, Clock

PAST = NOW - timedelta(days=1)
FUTURE = NOW + timedelta(days=1)
MANY = 501  # one more than a batch


def run(db_session: Session, app_settings: Settings) -> CoreJobRun:
    db_session.flush()
    result = run_job(
        "onboarding",
        "retention_cleanup",
        partial(retention.run, settings=app_settings),
        trigger="schedule",
        connection=db_session.connection(),
    )
    db_session.expire_all()
    return result


def history_count(db_session: Session) -> tuple[int, int]:
    return (
        db_session.scalar(select(func.count()).select_from(CoreChangeSet)),
        db_session.scalar(select(func.count()).select_from(CoreFieldChange)),
    )


def inbound_row(crypto: Crypto, **values) -> OnboardingInboundEmail:
    defaults = {
        "id": new_id(),
        "received_via": "imap",
        "message_id": f"<{new_id()}@mail.example.org>",
        "kind": "reply",
        "from_address": "director@example.org",
        "to_addresses": ["desk@example.com"],
        "received_at": NOW - timedelta(days=181),
        "fetched_at": NOW - timedelta(days=181),
        "match_status": "unmatched",
        "processing_status": "received",
        "text_body_enc": crypto.encrypt_text("the reply text", 100),
        "enc_key_id": crypto.current_key_id,
        "content_delete_after": PAST,
    }
    return OnboardingInboundEmail(**(defaults | values))


def file_row(**values) -> CoreFile:
    defaults = {
        "id": new_id(),
        "module": "onboarding",
        "purpose": "attachment",
        "storage_backend": "local",
        "storage_key": f"onboarding/attachments/2026/04/{new_id()}",
        "original_filename": "slots.pdf",
        "content_type": "application/pdf",
        "size_bytes": 10,
        "sha256": b"\x00" * 32,
        "enc_key_id": "t1",
        "delete_after": PAST,
    }
    return CoreFile(**(defaults | values))


# --- Each step, across a batch boundary ------------------------------------------------------------------------------


def test_reply_contents_and_their_raw_files(
    db_session: Session, crypto: Crypto, app_settings: Settings, tmp_path
) -> None:
    store = LocalBlobStore(tmp_path / "storage")
    files = FileService(db_session, store, crypto, "local", "")
    raw = files.save(module="onboarding", purpose="raw_email", filename="m.eml", data=b"raw", delete_after=FUTURE)
    rows = [inbound_row(crypto) for _ in range(MANY)]
    rows[0].raw_file_id = raw.id
    later = inbound_row(crypto, content_delete_after=FUTURE)
    db_session.add_all([*rows, later])
    db_session.commit()
    before = history_count(db_session)

    result = run(db_session, app_settings)
    assert result.status == "succeeded" and result.summary["replyContentsDeleted"] == MANY
    for row in (
        db_session.get(OnboardingInboundEmail, rows[0].id),
        db_session.get(OnboardingInboundEmail, rows[-1].id),
    ):
        assert (row.text_body_enc, row.html_body_enc, row.content_deleted_at) == (None, None, NOW)
    assert db_session.get(CoreFile, raw.id).content_deleted_at == NOW
    assert not (tmp_path / "storage" / raw.storage_key).exists()  # deleted after the commit
    assert db_session.get(OnboardingInboundEmail, later.id).text_body_enc is not None
    assert history_count(db_session) == before  # operational deletions: no history


def test_files_past_delete_after(db_session: Session, app_settings: Settings) -> None:
    rows = [file_row() for _ in range(MANY)]
    kept = [file_row(delete_after=FUTURE), file_row(delete_after=None)]
    db_session.add_all([*rows, *kept])
    db_session.commit()
    assert run(db_session, app_settings).summary["filesDeleted"] == MANY
    assert all(db_session.get(CoreFile, row.id).content_deleted_at == NOW for row in rows)
    assert all(db_session.get(CoreFile, row.id).content_deleted_at is None for row in kept)


def test_raw_payloads(db_session: Session, data: Data, crypto: Crypto, app_settings: Settings) -> None:
    airport = data.airport()
    token = crypto.encrypt_text("the reply text", 100)
    common = {
        "airport_id": airport.id,
        "questionnaire_version": "v3",
        "channel": "email_reply",
        "parse_method": "rules",
    }
    rows = [
        OnboardingAnswerSet(
            id=new_id(),
            status="rejected",
            review_note="test",
            raw_payload_enc=token,
            enc_key_id="t1",
            raw_payload_delete_after=PAST,
            **common,
        )
        for _ in range(MANY)
    ]
    db_session.add_all(rows)
    db_session.commit()
    assert run(db_session, app_settings).summary["rawPayloadsDeleted"] == MANY
    row = db_session.get(OnboardingAnswerSet, rows[-1].id)
    assert (row.raw_payload_enc, row.raw_payload_deleted_at, row.lock_version) == (None, NOW, 1)


def test_ip_addresses_and_old_job_runs(db_session: Session, app_settings: Settings) -> None:
    change_sets = [
        CoreChangeSet(id=new_id(), module="onboarding", occurred_at=NOW, actor_type="system", source="system")
        for _ in range(MANY + 1)
    ]
    db_session.add_all(change_sets)
    db_session.flush()
    ips = [CoreChangeSetIp(change_set_id=cs.id, ip_address="192.0.2.1", delete_after=PAST) for cs in change_sets[:-1]]
    kept_ip = CoreChangeSetIp(change_set_id=change_sets[-1].id, ip_address="192.0.2.2", delete_after=FUTURE)
    old = NOW - timedelta(days=181)
    runs = [
        CoreJobRun(
            id=new_id(),
            module="onboarding",
            job="scheduler",
            run_trigger="schedule",
            status="succeeded",
            created_at=old,
        )
        for _ in range(MANY)
    ]
    recent = CoreJobRun(
        id=new_id(),
        module="onboarding",
        job="scheduler",
        run_trigger="schedule",
        status="succeeded",
        created_at=NOW - timedelta(days=179),
    )
    db_session.add_all([*ips, kept_ip, *runs, recent])
    db_session.commit()
    first_old, kept_ids = runs[0].id, (change_sets[-1].id, recent.id)
    result = run(db_session, app_settings)
    assert (result.summary["ipAddressesDeleted"], result.summary["jobRunsDeleted"]) == (MANY, MANY)
    assert db_session.scalars(select(CoreChangeSetIp.change_set_id)).all() == [kept_ids[0]]
    assert db_session.get(CoreJobRun, kept_ids[1]) is not None and db_session.get(CoreJobRun, first_old) is None


# --- Evidence under review is kept (B17) --------------------------------------------------------------------------


@pytest.mark.parametrize("decision", ["confirmed", "rejected"])
def test_evidence_under_review_kept_until_decided(
    decision: str, db_session: Session, data: Data, crypto: Crypto, app_settings: Settings, tmp_path
) -> None:
    airport = data.airport()
    raw = file_row(purpose="raw_email", content_type="message/rfc822", storage_key=f"onboarding/raw/{new_id()}")
    db_session.add(raw)
    reply = inbound_row(
        crypto,
        match_status="matched",
        matched_by="token",
        matched_airport_id=airport.id,
        processing_status="answer_set_created",
        raw_file_id=raw.id,
    )
    db_session.add(reply)
    db_session.flush()
    answer_set = OnboardingAnswerSet(
        id=new_id(),
        airport_id=airport.id,
        inbound_email_id=reply.id,
        questionnaire_version="v3",
        channel="email_reply",
        parse_method="rules",
        status="needs_review",
        raw_payload_enc=crypto.encrypt_text("the reply text", 100),
        enc_key_id="t1",
        raw_payload_delete_after=PAST,
    )
    db_session.add(answer_set)
    db_session.commit()

    summary = run(db_session, app_settings).summary
    assert (summary["replyContentsDeleted"], summary["filesDeleted"], summary["rawPayloadsDeleted"]) == (0, 0, 0)
    assert db_session.get(OnboardingInboundEmail, reply.id).text_body_enc is not None
    assert db_session.get(CoreFile, raw.id).content_deleted_at is None
    assert db_session.get(OnboardingAnswerSet, answer_set.id).raw_payload_enc is not None

    answer_set = db_session.get(OnboardingAnswerSet, answer_set.id)
    answer_set.status = decision
    answer_set.version_number = 1 if decision == "confirmed" else None
    answer_set.review_note = "test" if decision == "rejected" else None
    db_session.commit()
    summary = run(db_session, app_settings).summary  # a later day
    assert (summary["replyContentsDeleted"], summary["rawPayloadsDeleted"]) == (1, 1)
    assert db_session.get(OnboardingInboundEmail, reply.id).content_deleted_at == NOW
    assert db_session.get(CoreFile, raw.id).content_deleted_at == NOW
    assert db_session.get(OnboardingAnswerSet, answer_set.id).raw_payload_deleted_at == NOW


# --- The worker: due at 02:00 local, has_work (§23.1) -------------------------------------------------------------


def local(hour: int, minute: int = 0, day: int = 7) -> datetime:
    """``hour:minute`` in Asia/Kolkata on ``day`` October 2026, as UTC."""
    return datetime(2026, 10, day, hour, minute, tzinfo=clock.IST).astimezone(NOW.tzinfo)


def test_daily_due_and_next_02_00() -> None:
    assert daily_due("retention_cleanup", local(1, 59), "Asia/Kolkata") is False
    assert daily_due("retention_cleanup", local(2, 0), "Asia/Kolkata") is True
    assert next_daily("retention_cleanup", local(1, 0), "Asia/Kolkata") == local(2, 0)
    assert next_daily("retention_cleanup", local(2, 0), "Asia/Kolkata") == local(2, 0, day=8)
    # mailing.timezone decides: 02:00 in UTC is 07:30 in Kolkata.
    assert next_daily("retention_cleanup", local(7, 0), "UTC") == local(7, 30)


def scheduled_run(db_session: Session, started: datetime, status: str) -> None:
    db_session.add(
        CoreJobRun(
            id=new_id(),
            module="onboarding",
            job="retention_cleanup",
            run_trigger="schedule",
            status=status,
            started_at=started,
            created_at=started,
        )
    )
    db_session.commit()


def test_has_work(db_session: Session, frozen: Clock) -> None:
    frozen.now = local(10)
    assert retention_has_work(db_session) is True
    scheduled_run(db_session, local(2, 0, day=6), "succeeded")  # yesterday's run
    assert retention_has_work(db_session) is True
    scheduled_run(db_session, local(9, 30), "failed")  # 30 minutes ago: retried at most hourly
    assert retention_has_work(db_session) is False
    frozen.now = local(10, 31)
    assert retention_has_work(db_session) is True
    scheduled_run(db_session, local(10, 31), "succeeded")
    frozen.now = local(23, 0)
    assert retention_has_work(db_session) is False  # done today
    frozen.now = local(2, 0, day=8)
    assert retention_has_work(db_session) is True


def test_worker_runs_it_once_a_day_from_02_00(db_session: Session, frozen: Clock) -> None:
    ran: list[str] = []
    registry = {"retention_cleanup": RegisteredJob(retention_has_work, lambda ctx: ran.append(ctx.trigger))}
    db_session.flush()
    worker = Worker(registry, connection=db_session.connection())
    worker.seed()
    frozen.now = local(1, 59)
    worker.tick()
    assert ran == []  # not due before 02:00 local
    frozen.now = local(2, 0)
    worker.tick()
    frozen.now = local(2, 15)
    worker.tick()
    assert ran == ["schedule"]  # the first tick at/after 02:00, once
    frozen.now = local(2, 1, day=8)
    worker.tick()
    assert ran == ["schedule", "schedule"]


def test_failed_day_retried_hourly(db_session: Session, frozen: Clock) -> None:
    attempts: list[datetime] = []

    def failing(ctx) -> None:
        attempts.append(clock.utcnow())
        raise RuntimeError("storage unavailable")

    db_session.flush()
    worker = Worker(
        {"retention_cleanup": RegisteredJob(retention_has_work, failing)}, connection=db_session.connection()
    )
    for moment in (local(2, 0), local(2, 30), local(3, 1)):
        frozen.now = moment
        worker.tick()
    assert attempts == [local(2, 0), local(3, 1)]


def test_registry_entry_runs_the_job(db_session: Session, app_settings: Settings) -> None:
    from pyservices.worker import build_registry

    registry = build_registry(app_settings, mailer=None, company=None)
    assert registry["retention_cleanup"].has_work is retention_has_work
    db_session.flush()
    result = run_job(
        "onboarding",
        "retention_cleanup",
        registry["retention_cleanup"].run,
        trigger="schedule",
        connection=db_session.connection(),
    )
    assert result.status == "succeeded" and set(result.summary) == set(retention.SUMMARY_KEYS)
