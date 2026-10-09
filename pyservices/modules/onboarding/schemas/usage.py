"""Models of the AI usage and bank validation spend group (PRD API §18)."""

from pyservices.core.http import CamelModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ
from pyservices.modules.onboarding.schemas.history import RelatedRef


class AiUsageDay(CamelModel):
    date: str  # local date (mailing.timezone)
    calls: int
    cost_usd: float


class AiUsageModel(CamelModel):
    provider: str
    model: str
    calls: int
    cost_usd: float


class AiUsage(CamelModel):
    month: str
    provider: str
    model: str
    calls: int
    succeeded: int
    errors: int
    skipped_budget: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    estimated_cost_usd: float
    estimated_cost_inr: float
    budget_usd: float
    budget_left_usd: float
    by_day: list[AiUsageDay]
    by_model: list[AiUsageModel]


class AiCallItem(CamelModel):
    id: str
    occurred_at: DateTimeZ
    provider: str
    model: str
    status: str
    input_tokens: int | None
    cached_input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float | None
    masked_values_count: int | None
    duration_ms: int | None
    related: RelatedRef | None


class BankValidationUsage(CamelModel):
    month: str
    checks: int
    by_status: dict[str, int]
    by_method: dict[str, int]
    cost_inr: float
    budget_inr: float
    budget_left_inr: float
