"""Group 14 — AI usage and bank validation spend (PRD API §18, §25): month default and boundaries in
``mailing.timezone``, byDay / byModel, INR, budget left never below 0, filters, never content; the bank validation
usage equals the MS7 spend (B40)."""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreAiCall
from pyservices.modules.onboarding.models import OnboardingAnswerBankAccount, OnboardingBankValidation
from pyservices.modules.onboarding.services.bank import month_spend
from pyservices.modules.onboarding.services.mailing import load_settings

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # 12:00 in Asia/Kolkata
USAGE_KEYS = {
    "month",
    "provider",
    "model",
    "calls",
    "succeeded",
    "errors",
    "skippedBudget",
    "inputTokens",
    "cachedInputTokens",
    "outputTokens",
    "estimatedCostUsd",
    "estimatedCostInr",
    "budgetUsd",
    "budgetLeftUsd",
    "byDay",
    "byModel",
}
CALL_KEYS = {
    "id",
    "occurredAt",
    "provider",
    "model",
    "status",
    "inputTokens",
    "cachedInputTokens",
    "outputTokens",
    "estimatedCostUsd",
    "maskedValuesCount",
    "durationMs",
    "related",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def kolkata(day: int, hour: int, minute: int = 0, month: int = 10) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=clock.IST).astimezone(UTC)


@pytest.fixture
def ai_call(db_session: Session) -> Callable[..., CoreAiCall]:
    def add(at: datetime, status: str = "success", cost: str | None = "0.500000", **values) -> CoreAiCall:
        defaults = {
            "id": new_id(),
            "module": "onboarding",
            "purpose": "reply_parse",
            "provider": "anthropic",
            "model": "claude-haiku-4-5",
            "status": status,
            "input_tokens": 1000 if status != "skipped_budget" else None,
            "cached_input_tokens": 100 if status != "skipped_budget" else None,
            "output_tokens": 200 if status != "skipped_budget" else None,
            "estimated_cost_usd": Decimal(cost) if cost is not None else None,
            "masked_values_count": 3,
            "duration_ms": 900,
            "created_at": at,
        }
        row = CoreAiCall(**(defaults | values))
        db_session.add(row)
        db_session.commit()
        return row

    return add


# --- GET /ai/usage ------------------------------------------------------------------------------------------------


def test_ai_usage_month_default_and_boundaries(
    client: TestClient, admin: str, grant: Callable, ai_call: Callable
) -> None:
    grant(admin, "onboarding.ai_spend.view")
    ai_call(kolkata(30, 23, 50, month=9))  # September in Kolkata (18:20 UTC on the 30th)
    ai_call(kolkata(1, 0, 10))  # October in Kolkata, though still 30 September in UTC
    ai_call(kolkata(7, 9), status="error", cost=None, error="TimeoutError")
    ai_call(kolkata(7, 10), status="skipped_budget", cost=None, masked_values_count=None)
    ai_call(kolkata(7, 11), cost="0.250000", provider="openai", model="gpt-4o-mini", related_type="inbound_email")
    response = client.get(f"{BASE}/ai/usage", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == USAGE_KEYS
    assert (body["month"], body["provider"], body["model"]) == ("2026-10", "openai", "gpt-4o-mini")  # defaults (B51)
    assert (body["calls"], body["succeeded"], body["errors"], body["skippedBudget"]) == (4, 2, 1, 1)
    assert (body["inputTokens"], body["cachedInputTokens"], body["outputTokens"]) == (3000, 300, 600)
    assert (body["estimatedCostUsd"], body["estimatedCostInr"]) == (0.75, 66.0)  # ai.usd_to_inr 88
    assert (body["budgetUsd"], body["budgetLeftUsd"]) == (10.0, 9.25)
    assert body["byDay"] == [
        {"date": "2026-10-01", "calls": 1, "costUsd": 0.5},
        {"date": "2026-10-07", "calls": 3, "costUsd": 0.25},
    ]
    assert body["byModel"] == [
        {"provider": "anthropic", "model": "claude-haiku-4-5", "calls": 3, "costUsd": 0.5},
        {"provider": "openai", "model": "gpt-4o-mini", "calls": 1, "costUsd": 0.25},
    ]
    september = client.get(f"{BASE}/ai/usage?month=2026-09", headers=bearer(admin)).json()
    assert (september["month"], september["calls"], september["byDay"][0]["date"]) == ("2026-09", 1, "2026-09-30")


def test_ai_usage_timezone_setting_and_budget_floor(
    client: TestClient, boss: str, data: Data, ai_call: Callable
) -> None:
    data.setting("mailing.timezone", "UTC")
    data.setting("ai.monthly_budget_usd", 1)
    ai_call(kolkata(1, 0, 10), cost="3.000000")  # 30 September in UTC
    ai_call(kolkata(7, 9), cost="2.000000")
    body = client.get(f"{BASE}/ai/usage", headers=bearer(boss)).json()
    assert (body["calls"], body["estimatedCostUsd"], body["budgetUsd"], body["budgetLeftUsd"]) == (1, 2.0, 1.0, 0.0)


@pytest.mark.parametrize("month", ["2026-13", "Oct-2026", "2026-1"])
def test_ai_usage_bad_month(client: TestClient, boss: str, month: str) -> None:
    body = assert_error(client.get(f"{BASE}/ai/usage?month={month}", headers=bearer(boss)), 422, "validation_failed")
    assert [detail["field"] for detail in body["details"]] == ["month"]


def test_usage_permissions(client: TestClient, admin: str) -> None:
    for path in ("/ai/usage", "/ai/calls", "/bank-validation/usage"):
        assert_error(client.get(f"{BASE}{path}", headers=bearer(admin)), 403, "forbidden")
        assert_error(client.get(f"{BASE}{path}"), 403, "forbidden")
    expired = client.get(f"{BASE}/ai/usage", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


# --- GET /ai/calls ------------------------------------------------------------------------------------------------


def test_ai_calls_page_filters_and_order(client: TestClient, boss: str, ai_call: Callable) -> None:
    older = ai_call(kolkata(2, 9))
    newer = ai_call(kolkata(7, 9), status="error", cost=None, related_type="inbound_email", related_id=new_id())
    ai_call(kolkata(30, 9, month=9))  # last month
    response = client.get(f"{BASE}/ai/calls", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (2, 1, 50, 1)
    assert [item["id"] for item in body["items"]] == [newer.id, older.id]  # newest first
    item = body["items"][0]
    assert set(item) == CALL_KEYS
    assert item["related"] == {"type": "inbound_email", "id": newer.related_id}
    assert body["items"][1]["related"] is None and body["items"][1]["estimatedCostUsd"] == 0.5
    assert item["occurredAt"] == clock.iso_z(kolkata(7, 9))
    errors = client.get(f"{BASE}/ai/calls?status=error,skipped_budget", headers=bearer(boss)).json()
    assert [row["id"] for row in errors["items"]] == [newer.id]
    september = client.get(f"{BASE}/ai/calls?month=2026-09", headers=bearer(boss)).json()
    assert september["total"] == 1
    body = assert_error(client.get(f"{BASE}/ai/calls?status=paid", headers=bearer(boss)), 422, "validation_failed")
    assert body["details"] == [{"field": "status", "message": "unknown value"}]


# --- GET /bank-validation/usage -----------------------------------------------------------------------------------


def test_bank_validation_usage(
    client: TestClient, admin: str, grant: Callable, data: Data, db_session: Session
) -> None:
    grant(admin, "onboarding.bank.validate")
    data.setting("bank_validation.monthly_budget_inr", 100)
    answer_set = data.answer_set(data.airport())
    account = OnboardingAnswerBankAccount(
        id=new_id(), answer_set_id=answer_set.id, purpose="bank_aai_ans", position=1, enc_key_id="t1"
    )
    db_session.add(account)
    db_session.flush()

    def check(at: datetime, method: str, status: str, cost: str | None) -> None:
        db_session.add(
            OnboardingBankValidation(
                id=new_id(),
                bank_account_id=account.id,
                method=method,
                provider="fake" if method == "provider" else None,
                status=status,
                cost_inr=Decimal(cost) if cost is not None else None,
                triggered_by="system",
                requested_at=at,
            )
        )

    check(kolkata(1, 0, 5), "provider", "valid", "40.00")
    check(kolkata(5, 12), "provider", "name_mismatch", "40.00")
    check(kolkata(6, 12), "ifsc_lookup", "invalid", None)
    check(kolkata(7, 9), "manual", "pending", None)
    check(kolkata(30, 23, month=9), "provider", "valid", "40.00")  # September
    db_session.commit()
    response = client.get(f"{BASE}/bank-validation/usage", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {
        "month": "2026-10",
        "checks": 4,
        "byStatus": {"invalid": 1, "name_mismatch": 1, "pending": 1, "valid": 1},
        "byMethod": {"ifsc_lookup": 1, "manual": 1, "provider": 2},
        "costInr": 80.0,
        "budgetInr": 100.0,
        "budgetLeftInr": 20.0,
    }
    assert month_spend(db_session, load_settings(db_session), NOW) == Decimal("80.00")  # the MS7 spend (B40)
    data.setting("bank_validation.monthly_budget_inr", 50)
    assert client.get(f"{BASE}/bank-validation/usage", headers=bearer(admin)).json()["budgetLeftInr"] == 0.0
    september = client.get(f"{BASE}/bank-validation/usage?month=2026-09", headers=bearer(admin)).json()
    assert (september["checks"], september["costInr"]) == (1, 40.0)
