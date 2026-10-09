"""Group 14 — AI usage and bank validation spend (PRD API §18).

``month`` (``YYYY-MM``) defaults to the current local month; its boundaries are ``clock.month_bounds_utc`` in
``mailing.timezone``. ``provider`` / ``model`` are the current settings. Counts, tokens and costs only — never content.
"""

from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ai import month_bounds
from pyservices.core.auth import require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute, HttpError, Page
from pyservices.core.models.core import CoreAiCall
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding.models import OnboardingBankValidation
from pyservices.modules.onboarding.routers.airports import Limit, Page_, comma_list
from pyservices.modules.onboarding.schemas.history import RelatedRef
from pyservices.modules.onboarding.schemas.usage import (
    AiCallItem,
    AiUsage,
    AiUsageDay,
    AiUsageModel,
    BankValidationUsage,
)
from pyservices.modules.onboarding.services.mailing import load_settings

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

MODULE = "onboarding"
MSG_INVALID = "The request is invalid."
AI_STATUSES = ("success", "error", "skipped_budget")  # ck_cai_status

AiSpendViewer = Annotated[AuthUser, Depends(require("ai_spend.view"))]
BankValidator = Annotated[AuthUser, Depends(require("bank.validate"))]
Month = Annotated[str | None, Query(max_length=7)]


def _usd(value: Decimal | None) -> float | None:
    return None if value is None else round(float(value), 6)


def _month(session: Session, month: str | None) -> tuple[str, datetime, datetime, str]:
    """``(month, start, end, timezone)``: the given month (422 when not ``YYYY-MM``) or the current local month."""
    timezone = load_settings(session)["mailing.timezone"]
    if month is None:
        name, start, end = month_bounds(clock.utcnow(), timezone)
        return name, start, end, timezone
    try:
        year, number = clock.parse_month(month.strip())
    except ValueError:
        raise HttpError(
            422, "validation_failed", MSG_INVALID, [{"field": "month", "message": "expected a month as YYYY-MM"}]
        ) from None
    start, end = clock.month_bounds_utc(year, number, timezone)
    return f"{year:04d}-{number:02d}", start, end, timezone


@router.get("/ai/usage", response_model=AiUsage)
def ai_usage(session: DbSession, user: AiSpendViewer, month: Month = None) -> AiUsage:
    settings = load_settings(session)
    name, start, end, timezone = _month(session, month)
    calls = session.scalars(
        select(CoreAiCall)
        .where(CoreAiCall.module == MODULE, CoreAiCall.created_at >= start, CoreAiCall.created_at < end)
        .order_by(CoreAiCall.created_at, CoreAiCall.id)
    ).all()
    statuses = Counter(call.status for call in calls)
    cost = sum((call.estimated_cost_usd or Decimal(0) for call in calls), Decimal(0))
    days: dict[str, list[CoreAiCall]] = {}
    models: dict[tuple[str, str], list[CoreAiCall]] = {}
    for call in calls:
        days.setdefault(clock.local_date(call.created_at, timezone).isoformat(), []).append(call)
        models.setdefault((call.provider, call.model), []).append(call)

    def cost_of(rows: list[CoreAiCall]) -> float:
        return _usd(sum((row.estimated_cost_usd or Decimal(0) for row in rows), Decimal(0)))

    budget = Decimal(str(settings["ai.monthly_budget_usd"]))
    return AiUsage(
        month=name,
        provider=settings["ai.provider"],
        model=settings["ai.model"],
        calls=len(calls),
        succeeded=statuses["success"],
        errors=statuses["error"],
        skipped_budget=statuses["skipped_budget"],
        input_tokens=sum(call.input_tokens or 0 for call in calls),
        cached_input_tokens=sum(call.cached_input_tokens or 0 for call in calls),
        output_tokens=sum(call.output_tokens or 0 for call in calls),
        estimated_cost_usd=_usd(cost),
        estimated_cost_inr=round(float(cost * Decimal(str(settings["ai.usd_to_inr"]))), 2),
        budget_usd=float(budget),
        budget_left_usd=_usd(max(budget - cost, Decimal(0))),
        by_day=[AiUsageDay(date=day, calls=len(rows), cost_usd=cost_of(rows)) for day, rows in days.items()],
        by_model=[
            AiUsageModel(provider=provider, model=model, calls=len(rows), cost_usd=cost_of(rows))
            for (provider, model), rows in sorted(models.items())
        ],
    )


@router.get("/ai/calls", response_model=Page[AiCallItem])
def ai_calls(
    session: DbSession,
    user: AiSpendViewer,
    month: Month = None,
    status: str | None = None,
    page: Page_ = 1,
    limit: Limit = 50,
) -> Page[AiCallItem]:
    """Newest first (tie-breaker ``id`` ascending); ``status`` is a comma list."""
    statuses = comma_list("status", status, AI_STATUSES)
    _, start, end, _ = _month(session, month)
    conditions = [CoreAiCall.module == MODULE, CoreAiCall.created_at >= start, CoreAiCall.created_at < end]
    if statuses is not None:
        conditions.append(CoreAiCall.status.in_(statuses))
    total = session.scalar(select(func.count()).select_from(CoreAiCall).where(*conditions))
    rows = session.scalars(
        select(CoreAiCall)
        .where(*conditions)
        .order_by(CoreAiCall.created_at.desc(), CoreAiCall.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    items = [
        AiCallItem(
            id=row.id,
            occurred_at=row.created_at,
            provider=row.provider,
            model=row.model,
            status=row.status,
            input_tokens=row.input_tokens,
            cached_input_tokens=row.cached_input_tokens,
            output_tokens=row.output_tokens,
            estimated_cost_usd=_usd(row.estimated_cost_usd),
            masked_values_count=row.masked_values_count,
            duration_ms=row.duration_ms,
            related=None if row.related_type is None else RelatedRef(type=row.related_type, id=row.related_id),
        )
        for row in rows
    ]
    return Page[AiCallItem].of(items, total=total, page=page, limit=limit)


@router.get("/bank-validation/usage", response_model=BankValidationUsage)
def bank_validation_usage(session: DbSession, user: BankValidator, month: Month = None) -> BankValidationUsage:
    """The validations requested in the month (B40: the spend of §6 and the §23.7 budget)."""
    settings = load_settings(session)
    name, start, end, _ = _month(session, month)
    validation = OnboardingBankValidation
    rows = session.execute(
        select(validation.status, validation.method, validation.cost_inr).where(
            validation.requested_at >= start, validation.requested_at < end
        )
    ).all()
    cost = sum((row.cost_inr or Decimal(0) for row in rows), Decimal(0))
    budget = Decimal(str(settings["bank_validation.monthly_budget_inr"]))
    return BankValidationUsage(
        month=name,
        checks=len(rows),
        by_status=dict(sorted(Counter(row.status for row in rows).items())),
        by_method=dict(sorted(Counter(row.method for row in rows).items())),
        cost_inr=round(float(cost), 2),
        budget_inr=float(budget),
        budget_left_inr=round(float(max(budget - cost, Decimal(0))), 2),
    )
