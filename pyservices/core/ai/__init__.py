"""AI fallback (PRD API §23.6, B11, B42): one AI call with masking, its budget, cost and ``core_ai_calls`` row.

``call_ai`` does, in order:

1. budget: this local month's ``estimated_cost_usd`` (``mailing.timezone``) ≥ ``ai.monthly_budget_usd`` → a
   ``skipped_budget`` row, no call;
2. B42: ``ai.model`` not in ``ai.prices`` → an ``error`` row ``NoPriceForModel``; the provider's API key not set →
   an ``error`` row ``MissingApiKey``; no call, cost NULL;
3. masking (``Masker``), then the call to the configured provider (``ai.provider``, ``ai.model``,
   ``ai.timeout_seconds``); a provider exception → an ``error`` row with the exception's class name;
4. success → a ``success`` row with tokens, ``estimated_cost_usd`` from ``ai.prices[model]`` and its
   ``price_snapshot``, ``masked_values_count`` and ``duration_ms``; the data is returned unmasked.

The row is added and flushed in the caller's transaction; the caller commits it at once (with the reply's
``ai_call_id``, §23.5 B42). ``provider`` is always the configured value (``anthropic`` / ``openai``): a test that
injects ``FakeAiProvider`` still writes the configured name (``ck_cai_provider``). Neither the prompt, the masked text
nor the response is stored or logged.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ai.base import (
    PROMPT_VERSION,
    AiProvider,
    AiResult,
    InvalidAiResponse,
    MissingApiKey,
    NoPriceForModel,
)
from pyservices.core.ai.masking import Masker, has_placeholder
from pyservices.core.config import Settings
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreAiCall

__all__ = [
    "PROMPT_VERSION",
    "AiCallOutcome",
    "AiProvider",
    "AiResult",
    "ProviderFactory",
    "call_ai",
    "estimated_cost_usd",
    "has_placeholder",
    "month_bounds",
    "month_spend_usd",
    "provider_for",
]

logger = logging.getLogger(__name__)

ProviderFactory = Callable[[str, Settings], AiProvider]
COST_PLACES = Decimal("0.000001")  # DECIMAL(10,6)


def provider_for(name: str, settings: Settings) -> AiProvider:
    """The adapter of ``ai.provider`` with its key from the app settings (``ANTHROPIC_API_KEY`` /
    ``OPENAI_API_KEY``); ``MissingApiKey`` when the key is not set. Tests pass their own factory instead."""
    if name == "anthropic":
        key = settings.anthropic_api_key
        if key is None:
            raise MissingApiKey("the provider's API key is not set")
        from pyservices.core.ai.anthropic import AnthropicProvider

        return AnthropicProvider(key.get_secret_value())
    if name == "openai":
        key = settings.openai_api_key
        if key is None:
            raise MissingApiKey("the provider's API key is not set")
        from pyservices.core.ai.openai import OpenAiProvider

        return OpenAiProvider(key.get_secret_value())
    raise ValueError("unknown AI provider")


def month_bounds(now: datetime, timezone: str) -> tuple[str, datetime, datetime]:
    """``("YYYY-MM", start, end)`` of the local month of ``now`` in ``timezone``, in UTC."""
    local = clock.to_zone(now, timezone)
    start, end = clock.month_bounds_utc(local.year, local.month, timezone)
    return f"{local.year:04d}-{local.month:02d}", start, end


def month_spend_usd(session: Session, module: str, timezone: str, now: datetime) -> Decimal:
    """The ``estimated_cost_usd`` of the module's AI calls in the local month of ``now``."""
    _, start, end = month_bounds(now, timezone)
    spent = session.scalar(
        select(func.coalesce(func.sum(CoreAiCall.estimated_cost_usd), 0)).where(
            CoreAiCall.module == module, CoreAiCall.created_at >= start, CoreAiCall.created_at < end
        )
    )
    return Decimal(spent)


def estimated_cost_usd(result: AiResult, price: Mapping[str, Any]) -> Decimal:
    """``((input − cached) × price.input + cached × price.cachedInput + output × price.output) / 1e6``."""
    cached = result.cached_input_tokens
    total = (
        Decimal(result.input_tokens - cached) * Decimal(str(price["input"]))
        + Decimal(cached) * Decimal(str(price["cachedInput"]))
        + Decimal(result.output_tokens) * Decimal(str(price["output"]))
    )
    return (total / Decimal(1_000_000)).quantize(COST_PLACES)


@dataclass(frozen=True)
class AiCallOutcome:
    """The ``core_ai_calls`` row (flushed, not committed) and, on success, the AI's data unmasked."""

    call: CoreAiCall
    data: dict[str, Any] | None


def call_ai(
    session: Session,
    *,
    module: str,
    purpose: str,
    related: tuple[str, str] | None,
    text: str,
    schema: dict[str, Any],
    settings: Mapping[str, Any],
    app_settings: Settings,
    provider_factory: ProviderFactory = provider_for,
    now: datetime | None = None,
) -> AiCallOutcome:
    """Steps 1-4 above. ``settings`` = the module's settings (``ai.*``, ``mailing.timezone``), read fresh by the
    caller."""
    now = now or clock.utcnow()
    provider_name, model = settings["ai.provider"], settings["ai.model"]
    row = CoreAiCall(
        id=new_id(),
        module=module,
        purpose=purpose,
        related_type=related[0] if related else None,
        related_id=related[1] if related else None,
        provider=provider_name,
        model=model,
        created_at=now,
    )
    data: dict[str, Any] | None = None
    budget = Decimal(str(settings["ai.monthly_budget_usd"]))
    price = settings["ai.prices"].get(model)
    if month_spend_usd(session, module, settings["mailing.timezone"], now) >= budget:
        row.status = "skipped_budget"
    elif price is None:
        row.status, row.error = "error", NoPriceForModel.__name__
    else:
        try:
            provider = provider_factory(provider_name, app_settings)
        except MissingApiKey:
            provider = None
            row.status, row.error = "error", MissingApiKey.__name__
        if provider is not None:
            data = _call(row, provider, text, schema, model, settings["ai.timeout_seconds"], price)
    session.add(row)
    session.flush()
    logger.info(
        "ai_call",
        extra={"ai_call_id": row.id, "status": row.status, "error": row.error, "durationMs": row.duration_ms},
    )
    return AiCallOutcome(row, data)


def _call(
    row: CoreAiCall,
    provider: AiProvider,
    text: str,
    schema: dict[str, Any],
    model: str,
    timeout: int,
    price: Mapping[str, Any],
) -> dict[str, Any] | None:
    masker = Masker()
    masked = masker.mask(text)
    row.masked_values_count = masker.count
    row.price_snapshot = dict(price)
    started = time.perf_counter()
    result: AiResult | None = None
    try:
        result = provider.parse(masked, schema, model, timeout)
    except InvalidAiResponse as exc:  # answered (and paid for), but not with a JSON object
        row.status, row.error = "error", type(exc).__name__
        _record_usage(row, exc.usage, price)
    except Exception as exc:  # the class name only: SDK messages may echo request content
        row.status, row.error = "error", type(exc).__name__
    else:
        row.status = "success"
        _record_usage(row, result, price)
    row.duration_ms = round((time.perf_counter() - started) * 1000)
    return masker.unmask(result.data) if result is not None else None


def _record_usage(row: CoreAiCall, result: AiResult, price: Mapping[str, Any]) -> None:
    row.input_tokens = result.input_tokens
    row.cached_input_tokens = result.cached_input_tokens
    row.output_tokens = result.output_tokens
    row.estimated_cost_usd = estimated_cost_usd(result, price)
