"""Dashboard (PRD API §6.1), computed live. Local days and months use setting ``mailing.timezone``."""

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.jobs import JOBS
from pyservices.core.models.core import CoreAiCall, CoreJobRun, CoreSuperadmin
from pyservices.core.node_admins import NodeAdmin
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingEmail,
    OnboardingInboundEmail,
    OnboardingInboxState,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.dashboard import (
    AirportsSummary,
    AiSpend,
    BankValidationSpend,
    ByAnswerStatus,
    Dashboard,
    InboxSummary,
    JobSummary,
    MailingSummary,
    RepliesSummary,
    ReviewSummary,
    SuperadminsSummary,
    Today,
)
from pyservices.modules.onboarding.services import mailing as mailing_rules
from pyservices.modules.onboarding.services import status
from pyservices.modules.onboarding.services.answers import WARNING_STATUSES

MODULE = "onboarding"
FAILED_WINDOW = timedelta(days=7)  # failedLast7Days: the last 7 x 24 h
UNMATCHED = ("unmatched", "ambiguous")


def _count(session: Session, query: Any) -> int:
    return session.scalar(query) or 0


def _mailing(session: Session, settings: Mapping[str, Any], now: datetime) -> MailingSummary:
    email = OnboardingEmail
    window_open = mailing_rules.window_open(now, settings)
    live_airport = OnboardingAirport.deleted_at.is_(None)
    return MailingSummary(
        enabled=settings["mailing.enabled"],
        today=Today(
            date=clock.local_date(now, settings["mailing.timezone"]).isoformat(),
            addresses_sent=mailing_rules.todays_counted_addresses(session, now, settings),
            daily_limit=settings["mailing.daily_limit"],
        ),
        window_open=window_open,
        # §23.3 window rule: the next opening on a window day that is not a blackout date; null while it is open.
        next_window_at=None if window_open else mailing_rules.next_non_blackout_opening(now, settings),
        queued=_count(session, select(func.count()).where(email.status == "queued")),
        unknown=_count(session, select(func.count()).where(email.status == "unknown")),
        failed_last_7_days=_count(session, select(func.count()).where(email.failed_at >= now - FAILED_WINDOW)),
        bounced_recipients=_count(
            session,
            select(func.count())
            .select_from(OnboardingRecipient)
            .join(OnboardingAirport, OnboardingAirport.id == OnboardingRecipient.airport_id)
            .where(  # B36: live recipients of live airports
                live_airport, OnboardingRecipient.deleted_at.is_(None), OnboardingRecipient.bounced_at.is_not(None)
            ),
        ),
        paused_airports=_count(
            session,
            select(func.count())
            .select_from(OnboardingAirport)
            .join(OnboardingAirportMailing, OnboardingAirportMailing.airport_id == OnboardingAirport.id)
            .where(live_airport, status.paused_expr(now)),
        ),
    )


def _airports(session: Session) -> AirportsSummary:
    live = OnboardingAirport.deleted_at.is_(None)
    expression = status.answer_status_expr()
    counts = dict(
        session.execute(
            select(expression.label("answer_status"), func.count())
            .select_from(OnboardingAirport)
            .where(live)
            .group_by("answer_status")
        ).all()
    )
    return AirportsSummary(
        total=_count(session, select(func.count()).select_from(OnboardingAirport).where(live)),
        by_answer_status=ByAnswerStatus(
            never_asked=counts.get("never_asked", 0),
            awaiting_answer=counts.get("awaiting_answer", 0),
            in_review=counts.get("in_review", 0),
            up_to_date=counts.get("up_to_date", 0),
            no_response=counts.get("no_response", 0),
            not_contactable=counts.get("not_contactable", 0),
        ),
    )


def _review(session: Session) -> ReviewSummary:
    in_review = (
        select(OnboardingAnswerSet.id)
        .join(OnboardingAirport, OnboardingAirport.id == OnboardingAnswerSet.airport_id)
        .where(OnboardingAnswerSet.status == "needs_review", OnboardingAirport.deleted_at.is_(None))
    )
    count, oldest = session.execute(
        select(func.count(), func.min(OnboardingAnswerSet.submitted_at)).where(OnboardingAnswerSet.id.in_(in_review))
    ).one()
    return ReviewSummary(
        needs_review=count,
        oldest_submitted_at=oldest,
        bank_warnings=_count(
            session,
            select(func.count()).where(
                OnboardingAnswerBankAccount.answer_set_id.in_(in_review),
                OnboardingAnswerBankAccount.removed_at.is_(None),
                OnboardingAnswerBankAccount.validation_status.in_(WARNING_STATUSES),
            ),
        ),
        bank_notices_awaiting_approval=_count(
            session,
            select(func.count()).where(
                OnboardingEmail.kind == "bank_validation_notice", OnboardingEmail.status == "awaiting_approval"
            ),
        ),
    )


def _inbox(session: Session) -> InboxSummary:
    """The worst folder: most consecutive failures, then the oldest last success (never = oldest), then the oldest
    check."""
    row = session.scalar(
        select(OnboardingInboxState)
        .order_by(
            OnboardingInboxState.consecutive_failures.desc(),
            OnboardingInboxState.last_success_at.is_not(None),
            OnboardingInboxState.last_success_at,
            OnboardingInboxState.last_checked_at.is_not(None),
            OnboardingInboxState.last_checked_at,
            OnboardingInboxState.id,
        )
        .limit(1)
    )
    if row is None:
        return InboxSummary(last_check_at=None, last_success_at=None, consecutive_failures=0)
    return InboxSummary(
        last_check_at=row.last_checked_at,
        last_success_at=row.last_success_at,
        consecutive_failures=row.consecutive_failures,
    )


def _jobs(session: Session) -> list[JobSummary]:
    """Every job (``core.jobs.JOBS``) with its newest run that is not waiting (as ``GET /jobs``)."""
    items = []
    for job in JOBS:
        run = session.scalar(
            select(CoreJobRun)
            .where(CoreJobRun.module == MODULE, CoreJobRun.job == job, CoreJobRun.status != "queued")
            .order_by(CoreJobRun.created_at.desc(), CoreJobRun.id.desc())
            .limit(1)
        )
        items.append(
            JobSummary(
                job=job,
                last_run_at=None if run is None else run.started_at or run.created_at,
                last_status=None if run is None else run.status,
            )
        )
    return items


def _superadmins(session: Session, live_admins: Sequence[NodeAdmin]) -> SuperadminsSummary:
    """Live Node superadmins without an active ``core_superadmins`` row (the waiting rows of the Access page)."""
    confirmed = set(session.scalars(select(CoreSuperadmin.admin_user_id).where(CoreSuperadmin.active.is_(True))))
    waiting = {admin.user_id for admin in live_admins if admin.role == "superadmin"} - confirmed
    return SuperadminsSummary(awaiting_confirmation=len(waiting))


def _month(now: datetime, settings: Mapping[str, Any]) -> tuple[str, datetime, datetime]:
    local = clock.to_zone(now, settings["mailing.timezone"])
    start, end = clock.month_bounds_utc(local.year, local.month, settings["mailing.timezone"])
    return f"{local.year:04d}-{local.month:02d}", start, end


def _ai_spend(session: Session, settings: Mapping[str, Any], now: datetime) -> AiSpend:
    month, start, end = _month(now, settings)
    spent = session.scalar(
        select(func.coalesce(func.sum(CoreAiCall.estimated_cost_usd), 0)).where(
            CoreAiCall.module == MODULE, CoreAiCall.created_at >= start, CoreAiCall.created_at < end
        )
    )
    spent_usd = Decimal(spent)
    return AiSpend(
        month=month,
        spent_usd=round(float(spent_usd), 6),
        spent_inr=round(float(spent_usd * Decimal(str(settings["ai.usd_to_inr"]))), 2),
        budget_usd=settings["ai.monthly_budget_usd"],
    )


def _bank_spend(session: Session, settings: Mapping[str, Any], now: datetime) -> BankValidationSpend:
    month, start, end = _month(now, settings)
    spent = session.scalar(
        select(func.coalesce(func.sum(OnboardingBankValidation.cost_inr), 0)).where(
            OnboardingBankValidation.requested_at >= start, OnboardingBankValidation.requested_at < end
        )
    )
    return BankValidationSpend(
        month=month, spent_inr=round(float(spent), 2), budget_inr=settings["bank_validation.monthly_budget_inr"]
    )


def dashboard(
    session: Session,
    settings: Mapping[str, Any],
    now: datetime,
    *,
    with_jobs: bool,
    live_admins: Sequence[NodeAdmin] | None,
    with_ai_spend: bool,
    with_bank_spend: bool,
) -> Dashboard:
    """§6.1. ``jobs`` only for a confirmed superadmin, ``superadmins`` only when ``live_admins`` is given (the
    caller passes ``NodeAdminDirectory.list_live()`` for a confirmed superadmin), ``aiSpend`` with ``ai_spend.view``,
    ``bankValidationSpend`` with ``bank.validate`` (omitted otherwise)."""
    return Dashboard(
        generated_at=now,
        mailing=_mailing(session, settings, now),
        airports=_airports(session),
        review=_review(session),
        replies=RepliesSummary(
            unmatched=_count(session, select(func.count()).where(OnboardingInboundEmail.match_status.in_(UNMATCHED)))
        ),
        inbox=_inbox(session),
        jobs=_jobs(session) if with_jobs else None,
        superadmins=None if live_admins is None else _superadmins(session, live_admins),
        ai_spend=_ai_spend(session, settings, now) if with_ai_spend else None,
        bank_validation_spend=_bank_spend(session, settings, now) if with_bank_spend else None,
    )
