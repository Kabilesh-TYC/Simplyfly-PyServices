"""Group 2 — Dashboard (PRD API §6.1, §25): every count with data for it, the mailing window, the worst inbox folder,
jobs only for a confirmed superadmin, the spend blocks only with their permissions. Invented values only."""

from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ids import new_id
from pyservices.core.jobs import JOBS
from pyservices.core.models.core import CoreAiCall, CoreJobRun
from pyservices.modules.onboarding.models import OnboardingInboxState

from .answer_data import NOW, accounts_of, give_status, make_set
from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers
from .test_files import inbound

URL = "/api/v1/onboarding/dashboard"
TOP_KEYS = {"generatedAt", "mailing", "airports", "review", "replies", "inbox"}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)  # Wednesday 12:00 in Asia/Kolkata, inside the window


def get(client: TestClient, user: str) -> dict:
    response = client.get(URL, headers=bearer(user))
    assert response.status_code == 200, response.text
    assert_headers(response)
    return response.json()


def ai_call(session: Session, cost: str, created_at) -> None:
    session.add(
        CoreAiCall(
            id=new_id(),
            module="onboarding",
            purpose="reply_parse",
            provider="anthropic",
            model="claude-haiku-4-5",
            status="success",
            estimated_cost_usd=Decimal(cost),
            created_at=created_at,
        )
    )
    session.commit()


def test_empty_dashboard_shape(client: TestClient, admin: str) -> None:
    body = get(client, admin)
    assert set(body) == TOP_KEYS  # jobs, aiSpend and bankValidationSpend omitted for this admin
    assert body["generatedAt"] == "2026-10-07T06:30:00.000Z"
    assert body["mailing"] == {
        "enabled": False,
        "today": {"date": "2026-10-07", "addressesSent": 0, "dailyLimit": 150},
        "windowOpen": True,
        "nextWindowAt": None,
        "queued": 0,
        "unknown": 0,
        "failedLast7Days": 0,
        "bouncedRecipients": 0,
        "pausedAirports": 0,
    }
    assert body["airports"] == {
        "total": 0,
        "byAnswerStatus": {
            "neverAsked": 0,
            "awaitingAnswer": 0,
            "inReview": 0,
            "upToDate": 0,
            "noResponse": 0,
            "notContactable": 0,
        },
    }
    assert body["review"] == {
        "needsReview": 0,
        "oldestSubmittedAt": None,
        "bankWarnings": 0,
        "bankNoticesAwaitingApproval": 0,
    }
    assert body["replies"] == {"unmatched": 0}
    assert body["inbox"] == {"lastCheckAt": None, "lastSuccessAt": None, "consecutiveFailures": 0}
    assert_error(client.get(URL), 403, "forbidden")
    expired = client.get(URL, headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


def test_every_count(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    data.setting("mailing.enabled", True)
    # Airports by answer status; a deleted airport counts nowhere.
    data.airport()  # never asked
    awaiting = data.airport()
    asked = data.cycle(awaiting)
    in_review = data.airport()
    review_cycle = data.cycle(in_review)
    oldest = make_set(db_session, in_review, cycle=review_cycle, submitted_at=NOW - timedelta(days=3))
    give_status(db_session, accounts_of(db_session, oldest.id)[0], "name_mismatch")
    make_set(db_session, in_review, submitted_at=NOW - timedelta(days=1))
    up_to_date = data.airport()
    current = data.answer_set(up_to_date, status="confirmed")
    up_to_date.current_answer_set_id = current.id
    no_response = data.airport()
    data.cycle(no_response, status="no_response")
    data.airport(email_contactable=False, not_contactable_reason="test")
    gone = data.airport(deleted_at=NOW)
    data.answer_set(gone)  # a deleted airport's set is not in the review counts

    # Mailing.
    sent = data.email(awaiting, asked, status="sent", sending_started_at=NOW - timedelta(hours=1), sent_at=NOW)
    data.email_recipient(sent)
    data.email_recipient(sent, role="cc")
    data.email(awaiting, asked, kind="reminder", sequence_in_cycle=None, status="queued")
    data.email(awaiting, asked, status="unknown", sending_started_at=NOW - timedelta(days=1))
    data.email(awaiting, asked, status="failed", failed_at=NOW - timedelta(days=6))
    data.email(awaiting, asked, status="failed", failed_at=NOW - timedelta(days=8))  # older than 7 x 24 h
    data.email(
        in_review,
        kind="bank_validation_notice",
        sequence_in_cycle=None,
        status="awaiting_approval",
        answer_set_id=oldest.id,
    )
    data.recipient(awaiting, bounced_at=NOW)
    data.recipient(awaiting, bounced_at=NOW, deleted_at=NOW)  # deleted: not counted
    paused = data.mailing(no_response)
    paused.pause_code, paused.pause_source = "admin", "admin"
    expired = data.mailing(up_to_date)
    expired.pause_code, expired.pause_source, expired.paused_until = "admin", "admin", NOW - timedelta(hours=1)
    data.commit()

    # Replies and the inbox.
    inbound(data)  # unmatched
    inbound(data, match_status="ambiguous")
    inbound(data, awaiting)  # matched: not counted
    for folder, failures, success in (("INBOX", 0, NOW), ("[Gmail]/Spam", 3, NOW - timedelta(days=2))):
        db_session.add(
            OnboardingInboxState(
                id=new_id(),
                mailbox="desk@example.com",
                folder=folder,
                last_checked_at=NOW - timedelta(minutes=5),
                last_success_at=success,
                consecutive_failures=failures,
            )
        )
    data.commit()

    body = get(client, admin)
    assert body["mailing"] == {
        "enabled": True,
        "today": {"date": "2026-10-07", "addressesSent": 2, "dailyLimit": 150},
        "windowOpen": True,
        "nextWindowAt": None,
        "queued": 1,
        "unknown": 1,
        "failedLast7Days": 1,
        "bouncedRecipients": 1,
        "pausedAirports": 1,
    }
    assert body["airports"] == {
        "total": 6,
        "byAnswerStatus": {
            "neverAsked": 1,
            "awaitingAnswer": 1,
            "inReview": 1,
            "upToDate": 1,
            "noResponse": 1,
            "notContactable": 1,
        },
    }
    assert body["review"] == {
        "needsReview": 2,
        "oldestSubmittedAt": "2026-10-04T06:30:00.000Z",
        "bankWarnings": 1,
        "bankNoticesAwaitingApproval": 1,
    }
    assert body["replies"] == {"unmatched": 2}
    assert body["inbox"] == {
        "lastCheckAt": "2026-10-07T06:25:00.000Z",
        "lastSuccessAt": "2026-10-05T06:30:00.000Z",
        "consecutiveFailures": 3,
    }


def test_window_closed(client: TestClient, admin: str, data: Data) -> None:
    data.setting("mailing.window_start", "13:00")
    mailing = get(client, admin)["mailing"]
    assert (mailing["windowOpen"], mailing["nextWindowAt"]) == (False, "2026-10-07T07:30:00.000Z")  # 13:00 IST
    data.setting("mailing.blackout_dates", ["2026-10-07"])
    mailing = get(client, admin)["mailing"]
    assert (mailing["windowOpen"], mailing["nextWindowAt"]) == (False, "2026-10-08T07:30:00.000Z")


def test_jobs_only_for_a_confirmed_superadmin(
    client: TestClient, admin: str, boss: str, node_admins: Callable[..., str], db_session: Session
) -> None:
    db_session.add(
        CoreJobRun(
            id=new_id(),
            module="onboarding",
            job="scheduler",
            run_trigger="schedule",
            status="succeeded",
            started_at=NOW - timedelta(minutes=3),
            finished_at=NOW - timedelta(minutes=2),
        )
    )
    db_session.add(
        CoreJobRun(
            id=new_id(), module="onboarding", job="sender", run_trigger="manual", requested_by=boss, status="queued"
        )
    )
    db_session.commit()
    jobs = get(client, boss)["jobs"]
    assert [item["job"] for item in jobs] == list(JOBS)
    assert jobs[0] == {"job": "scheduler", "lastRunAt": "2026-10-07T06:27:00.000Z", "lastStatus": "succeeded"}
    assert jobs[1] == {"job": "sender", "lastRunAt": None, "lastStatus": None}  # a queued run has not run
    unconfirmed = node_admins(role="superadmin", first_name="Uma", last_name="Iyer", email="uma.iyer@example.org")
    assert "jobs" not in get(client, unconfirmed)
    assert "jobs" not in get(client, admin)


def test_superadmins_awaiting_confirmation(
    client: TestClient,
    admin: str,
    boss: str,
    node_admins: Callable[..., str],
    confirm_superadmin: Callable[..., None],
) -> None:
    """§6.1 (B44): live Node superadmins without an active core_superadmins row; only for a confirmed superadmin."""
    assert get(client, boss)["superadmins"] == {"awaitingConfirmation": 0}  # boss is confirmed: not counted
    waiting = node_admins(role="superadmin", first_name="Uma", last_name="Iyer", email="uma.iyer@example.org")
    node_admins(role="admin")  # not a Node superadmin
    node_admins(role="user")  # not an admin at all
    node_admins(role="superadmin", deleted_at=NOW)  # not live
    assert get(client, boss)["superadmins"] == {"awaitingConfirmation": 1}
    revoked = node_admins(role="superadmin")
    confirm_superadmin(revoked, active=False)  # a revoked row waits again
    assert get(client, boss)["superadmins"] == {"awaitingConfirmation": 2}
    confirm_superadmin(waiting)
    assert get(client, boss)["superadmins"] == {"awaitingConfirmation": 1}
    assert "superadmins" not in get(client, admin)
    assert "superadmins" not in get(client, revoked)  # an unconfirmed Node superadmin is an admin here


def test_spend_blocks_need_their_permissions(
    client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable[..., None]
) -> None:
    ai_call(db_session, "0.500000", NOW - timedelta(days=1))
    ai_call(db_session, "0.250001", NOW)
    ai_call(db_session, "9.000000", NOW - timedelta(days=10))  # September (local month)
    answer_set = make_set(db_session, data.airport())
    [account] = accounts_of(db_session, answer_set.id)
    give_status(db_session, account, "valid", cost_inr=Decimal("12.50"))
    body = get(client, admin)
    assert "aiSpend" not in body and "bankValidationSpend" not in body
    grant(admin, "onboarding.ai_spend.view")
    body = get(client, admin)
    assert body["aiSpend"] == {"month": "2026-10", "spentUsd": 0.750001, "spentInr": 66.0, "budgetUsd": 10}
    assert "bankValidationSpend" not in body
    grant(admin, "onboarding.bank.validate")
    body = get(client, admin)
    assert body["bankValidationSpend"] == {"month": "2026-10", "spentInr": 12.5, "budgetInr": 0}
