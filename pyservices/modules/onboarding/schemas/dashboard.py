"""Models of the dashboard (PRD API §6)."""

from typing import Any

from pydantic import Field, model_serializer

from pyservices.core.http import CamelModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ


class Today(CamelModel):
    date: str  # Date, the local day in mailing.timezone
    addresses_sent: int
    daily_limit: int


class MailingSummary(CamelModel):
    enabled: bool
    today: Today
    window_open: bool
    next_window_at: DateTimeZ | None
    queued: int
    unknown: int
    failed_last_7_days: int
    bounced_recipients: int
    paused_airports: int


class ByAnswerStatus(CamelModel):
    never_asked: int
    awaiting_answer: int
    in_review: int
    up_to_date: int
    no_response: int
    not_contactable: int


class AirportsSummary(CamelModel):
    total: int
    by_answer_status: ByAnswerStatus


class ReviewSummary(CamelModel):
    needs_review: int
    oldest_submitted_at: DateTimeZ | None
    bank_warnings: int
    bank_notices_awaiting_approval: int


class RepliesSummary(CamelModel):
    unmatched: int


class InboxSummary(CamelModel):
    last_check_at: DateTimeZ | None
    last_success_at: DateTimeZ | None
    consecutive_failures: int


class JobSummary(CamelModel):
    job: str
    last_run_at: DateTimeZ | None
    last_status: str | None


class SuperadminsSummary(CamelModel):
    awaiting_confirmation: int


class AiSpend(CamelModel):
    month: str  # "YYYY-MM"
    spent_usd: float
    spent_inr: float
    budget_usd: float


class BankValidationSpend(CamelModel):
    month: str  # "YYYY-MM"
    spent_inr: float
    budget_inr: float


# Keys left out for a user who may not see them (§6.1), by alias and by name.
_OPTIONAL = ("jobs", "superadmins", "aiSpend", "ai_spend", "bankValidationSpend", "bank_validation_spend")


class Dashboard(CamelModel):
    """§6.1: ``jobs`` and ``superadmins`` omitted when not a confirmed superadmin, ``aiSpend`` without
    ``ai_spend.view``, ``bankValidationSpend`` without ``bank.validate``."""

    generated_at: DateTimeZ
    mailing: MailingSummary
    airports: AirportsSummary
    review: ReviewSummary
    replies: RepliesSummary
    inbox: InboxSummary
    jobs: list[JobSummary] | None = None
    superadmins: SuperadminsSummary | None = None
    ai_spend: AiSpend | None = None
    bank_validation_spend: BankValidationSpend | None = None

    @model_serializer(mode="wrap")
    def _omit_hidden(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        for key in _OPTIONAL:
            if key in data and data[key] is None:
                del data[key]
        return data


class WeekRow(CamelModel):
    key: str
    counts: list[int]  # one per day of ``days``
    total: int


class DashboardWeek(CamelModel):
    """§6.2: one local week (Monday to Sunday in ``mailing.timezone``), one row per activity."""

    from_: str = Field(alias="from")  # Date, the Monday
    to: str  # Date, the Sunday
    today: str  # Date, the local today
    timezone: str
    days: list[str]  # Date x 7
    rows: list[WeekRow]
