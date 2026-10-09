"""Group 18 — Jobs endpoints (PRD API §22, §4.8 ``JobRun``, §25; B30): confirmed superadmins only."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ids import new_id
from pyservices.core.jobs import JOBS
from pyservices.core.models.core import CoreChangeSet, CoreJobRun

from .conftest import bearer
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
RUN_KEYS = {
    "id",
    "job",
    "runTrigger",
    "requestedBy",
    "status",
    "requestedAt",
    "startedAt",
    "finishedAt",
    "summary",
    "error",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def add_run(db_session: Session) -> Callable[..., CoreJobRun]:
    def add(job: str, *, created_at: datetime = NOW, **values) -> CoreJobRun:
        defaults = {
            "id": new_id(),
            "module": "onboarding",
            "job": job,
            "run_trigger": "schedule",
            "status": "succeeded",
            "started_at": created_at,
            "finished_at": created_at,
            "created_at": created_at,
        }
        run = CoreJobRun(**(defaults | values))
        db_session.add(run)
        db_session.commit()
        return run

    return add


def test_list_jobs(client: TestClient, boss: str, add_run: Callable[..., CoreJobRun]) -> None:
    started = NOW - timedelta(minutes=2)
    last = add_run("scheduler", created_at=started, summary={"airportsChecked": 3})
    add_run("retention_cleanup", created_at=started)
    queued = add_run(
        "sender", run_trigger="manual", requested_by=boss, status="queued", started_at=None, finished_at=None
    )
    response = client.get(f"{BASE}/jobs", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = {item["job"]: item for item in response.json()["items"]}
    assert list(items) == list(JOBS)  # all six
    assert set(items["scheduler"]) == {"job", "lastRun", "nextScheduledAt", "queuedManualRun"}
    assert items["scheduler"]["lastRun"]["id"] == last.id and set(items["scheduler"]["lastRun"]) == RUN_KEYS
    assert items["scheduler"]["lastRun"]["summary"] == {"airportsChecked": 3}
    assert items["scheduler"]["nextScheduledAt"] == clock.iso_z(started + timedelta(seconds=300))
    # §22: the next 02:00 local (Asia/Kolkata) after now (12:00 local on 7 October) = 20:30 UTC that day.
    assert items["retention_cleanup"]["nextScheduledAt"] == "2026-10-07T20:30:00.000Z"
    assert items["sender"]["lastRun"] is None and items["sender"]["queuedManualRun"]["id"] == queued.id
    assert items["sender"]["queuedManualRun"]["requestedBy"] == {"userId": boss, "name": "Mira Sen"}
    assert items["sender"]["nextScheduledAt"] is None  # no scheduled run yet
    assert items["reencryption"]["nextScheduledAt"] is None  # manual only


@pytest.mark.parametrize("path", ["/jobs", "/jobs/runs", f"/jobs/runs/{MISSING_ID}"])
def test_jobs_need_a_confirmed_superadmin(
    client: TestClient, admin: str, node_admins: Callable[..., str], path: str
) -> None:
    unconfirmed = node_admins(role="superadmin")  # no core_superadmins row: treated as admin
    for user in (admin, unconfirmed):
        assert_error(client.get(BASE + path, headers=bearer(user)), 403, "forbidden")
    assert_error(client.get(BASE + path), 403, "forbidden")
    expired = client.get(BASE + path, headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


def test_list_runs(client: TestClient, boss: str, add_run: Callable[..., CoreJobRun]) -> None:
    old = add_run("scheduler", created_at=NOW - timedelta(hours=1))
    failed = add_run("sender", created_at=NOW - timedelta(minutes=30), status="failed", error="SMTPException")
    new = add_run("sender", created_at=NOW, status="skipped")
    response = client.get(f"{BASE}/jobs/runs", headers=bearer(boss))
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [new.id, failed.id, old.id]  # newest first
    assert set(body["items"][0]) == RUN_KEYS and body["total"] == 3
    assert body["items"][1]["error"] == "SMTPException"

    def get(query: str) -> list[str]:
        return [item["id"] for item in client.get(f"{BASE}/jobs/runs?{query}", headers=bearer(boss)).json()["items"]]

    assert get("job=sender") == [new.id, failed.id]
    assert get("status=failed,succeeded") == [failed.id, old.id]
    assert get("job=sender&status=skipped") == [new.id]
    assert_error(client.get(f"{BASE}/jobs/runs?status=done", headers=bearer(boss)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/jobs/runs?job=mailer", headers=bearer(boss)), 422, "validation_failed")


def test_get_run(client: TestClient, boss: str, add_run: Callable[..., CoreJobRun]) -> None:
    run = add_run("scheduler", summary={"airportsChecked": 1})
    response = client.get(f"{BASE}/jobs/runs/{run.id}", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == RUN_KEYS
    assert (body["job"], body["runTrigger"], body["requestedBy"], body["requestedAt"]) == (
        "scheduler",
        "schedule",
        None,
        clock.iso_z(NOW),
    )
    assert_error(client.get(f"{BASE}/jobs/runs/{MISSING_ID}", headers=bearer(boss)), 404, "not_found")
    assert_error(client.get(f"{BASE}/jobs/runs/x", headers=bearer(boss)), 400, "bad_request")


def test_run_now_queues_a_manual_run(client: TestClient, boss: str, db_session: Session) -> None:
    change_sets = db_session.scalar(select(func.count()).select_from(CoreChangeSet))
    response = client.post(f"{BASE}/jobs/sender/run", headers=bearer(boss))
    assert response.status_code == 202, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"runId", "created"} and body["created"] is True
    run = db_session.get(CoreJobRun, body["runId"])
    assert (run.job, run.run_trigger, run.status, run.requested_by) == ("sender", "manual", "queued", boss)
    again = client.post(f"{BASE}/jobs/sender/run", json={}, headers=bearer(boss))  # an empty {} is accepted
    assert again.status_code == 202 and again.json() == {"runId": run.id, "created": False}
    # Every job can be queued, built or not (B30).
    assert client.post(f"{BASE}/jobs/reencryption/run", headers=bearer(boss)).status_code == 202
    assert db_session.scalar(select(func.count()).select_from(CoreChangeSet)) == change_sets  # no history


def test_run_now_errors(client: TestClient, admin: str, boss: str) -> None:
    assert_error(
        client.post(f"{BASE}/jobs/sender/run", json={"reason": "x"}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert_error(client.post(f"{BASE}/jobs/mailer/run", headers=bearer(boss)), 404, "not_found")
    assert_error(client.post(f"{BASE}/jobs/sender/run", headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(f"{BASE}/jobs/sender/run"), 403, "forbidden")
