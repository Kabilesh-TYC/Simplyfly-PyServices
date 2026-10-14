"""O19: a request or reminder is refused (409 ``company_details_missing``) while an ``ONBOARDING_*`` company detail is
missing, and the preview of a stored email whose context lacks a value answers 409 ``cannot_render`` (never a 500)."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.context import missing_company_details
from pyservices.modules.onboarding.models import OnboardingCycle, OnboardingEmail
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

from .conftest import COMPANY, bearer
from .factory import Data
from .test_airports import assert_error
from .test_queueing import BASE, awaiting, mailable, remind, start

INCOMPLETE = COMPANY.model_copy(update={"cin": None, "website_url": "example.com"})


def test_missing_company_details_names_the_settings() -> None:
    assert missing_company_details(COMPANY) == []
    assert missing_company_details(INCOMPLETE) == ["ONBOARDING_CIN", "ONBOARDING_WEBSITE_URL"]
    placeholder = COMPANY.model_copy(update={"gstin": "[Insert GSTIN here]", "sender_name": "  "})
    assert missing_company_details(placeholder) == ["ONBOARDING_GSTIN", "ONBOARDING_SENDER_NAME"]
    assert len(missing_company_details(OnboardingSettings(_env_file=None))) == 6


def _counts(db_session: Session) -> tuple[int, int]:
    return (
        db_session.scalar(select(func.count()).select_from(OnboardingCycle)),
        db_session.scalar(select(func.count()).select_from(OnboardingEmail)),
    )


def test_start_cycle_refused_without_company_details(
    client: TestClient, db_app: FastAPI, boss: str, data: Data, db_session: Session
) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    db_app.dependency_overrides[company_settings] = lambda: INCOMPLETE
    before = _counts(db_session)
    response = start(client, boss, airport)
    assert_error(response, 409, "company_details_missing")
    message = response.json()["message"]
    assert "ONBOARDING_CIN" in message and "ONBOARDING_WEBSITE_URL" in message and "example.com" not in message
    assert _counts(db_session) == before  # no cycle, no email
    db_app.dependency_overrides[company_settings] = lambda: COMPANY
    assert start(client, boss, airport).status_code == 202


def test_send_reminder_refused_without_company_details(
    client: TestClient, db_app: FastAPI, admin: str, data: Data, db_session: Session
) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    cycle = awaiting(data, airport)
    db_app.dependency_overrides[company_settings] = lambda: INCOMPLETE
    before = _counts(db_session)
    assert_error(remind(client, admin, airport), 409, "company_details_missing")
    assert _counts(db_session) == before
    db_session.refresh(cycle)
    assert cycle.reminders_sent == 0


def test_preview_of_an_incomplete_stored_email(client: TestClient, admin: str, data: Data) -> None:
    airport = data.airport()
    email = data.email(airport, data.cycle(airport))  # render_context holds the questionnaire version only
    response = client.get(f"{BASE}/emails/{email.id}/preview", headers=bearer(admin))
    assert_error(response, 409, "cannot_render")
    assert "airport_name" in response.json()["message"] and "cin" in response.json()["message"]
