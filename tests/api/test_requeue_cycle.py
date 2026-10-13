"""B58 (PRD API §10.5): requeue of a request / reminder needs its cycle ``awaiting_answer`` (409 ``not_mailable``)
and no other request / reminder of the cycle ``queued`` or ``sending`` (409 ``already_queued``, the §9.8 message).
Bank notices are unchanged."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle, OnboardingEmail
from pyservices.modules.onboarding.services.mailing import MSG_ALREADY_QUEUED

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error
from .test_bank import notice
from .test_emails import BASE, NOW, _frozen  # noqa: F401 (the autouse fixture)

BODY = {"reason": "Send it again", "lockVersion": 1}


def requeue(client: TestClient, user: str, email: OnboardingEmail):
    return client.post(f"{BASE}/emails/{email.id}/requeue", json=BODY, headers=bearer(user))


def cycle_with_failed_reminder(
    data: Data, **cycle_values
) -> tuple[OnboardingAirport, OnboardingCycle, OnboardingEmail]:
    """An airport whose open cycle had its request sent and a reminder that failed."""
    airport = data.airport()
    data.recipient(airport)
    cycle = data.cycle(airport, **cycle_values)
    sent = NOW - timedelta(days=8)
    data.email(airport, cycle, status="sent", sent_at=sent, sending_started_at=sent)
    failed = data.email(
        airport, cycle, kind="reminder", status="failed", failed_at=NOW - timedelta(hours=1), last_error="smtp 550"
    )
    return airport, cycle, failed


@pytest.mark.parametrize("status", ["queued", "sending"])
def test_refused_while_another_reminder_waits(client: TestClient, boss: str, data: Data, status: str) -> None:
    airport, cycle, failed = cycle_with_failed_reminder(data)
    data.email(airport, cycle, kind="reminder", status=status, sending_started_at=NOW)
    body = assert_error(requeue(client, boss, failed), 409, "already_queued")
    assert body["message"] == MSG_ALREADY_QUEUED


def test_refused_for_an_answer_received_cycle(client: TestClient, boss: str, data: Data) -> None:
    _, _, failed = cycle_with_failed_reminder(data, status="answer_received")
    assert_error(requeue(client, boss, failed), 409, "not_mailable")


def test_allowed_otherwise(client: TestClient, boss: str, data: Data) -> None:
    _, _, failed = cycle_with_failed_reminder(data)
    response = requeue(client, boss, failed)
    assert (response.status_code, response.json()) == (202, {"emailId": failed.id})


def test_a_notice_is_unaffected(client: TestClient, boss: str, data: Data) -> None:
    """A failed notice of an airport whose cycle has an answer and a reminder waiting is still requeued."""
    airport, cycle, _ = cycle_with_failed_reminder(data, status="answer_received")
    data.email(airport, cycle, kind="reminder", status="queued")
    failed = notice(data, airport, data.answer_set(airport).id, status="failed", failed_at=NOW, last_error="smtp 550")
    response = requeue(client, boss, failed)
    assert (response.status_code, response.json()) == (202, {"emailId": failed.id})
