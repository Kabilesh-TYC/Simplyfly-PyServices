"""Dashboard (PRD API §6.1) and its weekly grid (§6.2), computed live. Local days and months use setting
``mailing.timezone``."""

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, case, func, or_, select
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
    OnboardingZohoSubmission,
)
from pyservices.modules.onboarding.options import ANSWER_SET_STATUSES, MATCH_STATUSES
from pyservices.modules.onboarding.schemas.dashboard import (
    AirportsSummary,
    AiSpend,
    BankValidationSpend,
    ByAnswerStatus,
    Dashboard,
    DashboardWeek,
    InboxSummary,
    JobSummary,
    MailingSummary,
    RepliesSummary,
    ReviewSummary,
    SuperadminsSummary,
    Today,
    WeekRow,
)
from pyservices.modules.onboarding.services import mailing as mailing_rules
from pyservices.modules.onboarding.services import status
from pyservices.modules.onboarding.services.answers import WARNING_STATUSES
from pyservices.modules.onboarding.services.replies import ZOHO_TO_MATCH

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


def _inbox(session: Session, mailbox: str | None, folders: Sequence[str]) -> InboxSummary:
    """The worst folder of the mailbox read now and of the folders read now (B108: rows of an earlier mailbox or of a
    folder no longer in ``inbox.folders`` stay in the table, unread): most consecutive failures, then the oldest last
    success (never = oldest), then the oldest check."""
    row = session.scalar(
        select(OnboardingInboxState)
        .where(OnboardingInboxState.mailbox == mailbox, OnboardingInboxState.folder.in_(folders))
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
    mailbox: str | None,
    with_jobs: bool,
    live_admins: Sequence[NodeAdmin] | None,
    with_ai_spend: bool,
    with_bank_spend: bool,
) -> Dashboard:
    """§6.1. ``jobs`` only for a confirmed superadmin, ``superadmins`` only when ``live_admins`` is given (the
    caller passes ``NodeAdminDirectory.list_live()`` for a confirmed superadmin), ``aiSpend`` with ``ai_spend.view``,
    ``bankValidationSpend`` with ``bank.validate`` (omitted otherwise). ``mailbox`` = ``Settings.mailbox_address``."""
    return Dashboard(
        generated_at=now,
        mailing=_mailing(session, settings, now),
        airports=_airports(session),
        review=_review(session),
        replies=RepliesSummary(
            # B88: with the Zoho deliveries a person must assign (§21a.4)
            unmatched=_count(session, select(func.count()).where(OnboardingInboundEmail.match_status.in_(UNMATCHED)))
            + _count(session, select(func.count()).where(OnboardingZohoSubmission.status.in_(ZOHO_TO_MATCH)))
        ),
        inbox=_inbox(session, mailbox, settings["inbox.folders"]),
        jobs=_jobs(session) if with_jobs else None,
        superadmins=None if live_admins is None else _superadmins(session, live_admins),
        ai_spend=_ai_spend(session, settings, now) if with_ai_spend else None,
        bank_validation_spend=_bank_spend(session, settings, now) if with_bank_spend else None,
    )


# --- §6.2 the weekly activity grid ---------------------------------------------------------------------------------

AIRPORT_CHANNELS = ("hosted_form", "email_reply", "zoho_form")  # from the airport (B73); admin_edit is not
REPLY_KINDS = ("reply", "forward_request")  # not auto_reply, bounce, other


def _per_day(
    session: Session, column: Any, bounds: Sequence[datetime], query: Any, *conditions: ColumnElement[bool]
) -> list[int]:
    """Counts of ``query``'s rows by the local day of ``column``: one grouped query over the week's UTC range, the day
    found in SQL from the 8 day bounds (exact across a DST change)."""
    day = case(*((column < bound, index) for index, bound in enumerate(bounds[1:-1])), else_=len(bounds) - 2)
    rows = session.execute(
        query.add_columns(day.label("day"), func.count())
        .where(column >= bounds[0], column < bounds[-1], *conditions)
        .group_by("day")
    ).all()
    counts = [0] * (len(bounds) - 1)
    for index, count in rows:
        counts[index] = count
    return counts


def week(session: Session, settings: Mapping[str, Any], now: datetime, start: date | None) -> DashboardWeek:
    """§6.2: the local week (Monday to Sunday in ``mailing.timezone``) holding ``start``, else today. Data of deleted
    airports is left out; replies matched to no airport count."""
    tz = settings["mailing.timezone"]
    today = clock.local_date(now, tz)
    monday = (start or today) - timedelta(days=(start or today).weekday())
    days = [monday + timedelta(days=offset) for offset in range(7)]
    bounds = [clock.day_bounds_utc(day, tz)[0] for day in days] + [clock.day_bounds_utc(days[-1], tz)[1]]
    live = OnboardingAirport.deleted_at.is_(None)
    email = OnboardingEmail
    emails = select().select_from(email).join(OnboardingAirport, OnboardingAirport.id == email.airport_id)
    inbound = OnboardingInboundEmail
    replies = (
        select().select_from(inbound).outerjoin(OnboardingAirport, OnboardingAirport.id == inbound.matched_airport_id)
    )
    answer_set = OnboardingAnswerSet
    answer_sets = (
        select().select_from(answer_set).join(OnboardingAirport, OnboardingAirport.id == answer_set.airport_id)
    )
    counts = {
        "requestsSent": _per_day(
            session, email.sent_at, bounds, emails, live, email.kind == "request", email.status == "sent"
        ),
        "remindersSent": _per_day(
            session, email.sent_at, bounds, emails, live, email.kind == "reminder", email.status == "sent"
        ),
        # Every failure on its day, whatever the email's status now: a failed email queued again keeps ``failed_at``,
        # so one that failed and was later sent counts here and in its sent row (as failedLast7Days, §6.1).
        "emailsFailed": _per_day(session, email.failed_at, bounds, emails, live),
        "repliesReceived": _per_day(
            session,
            inbound.received_at,
            bounds,
            replies,
            inbound.kind.in_(REPLY_KINDS),
            or_(inbound.matched_airport_id.is_(None), live),
            inbound.match_status.in_(MATCH_STATUSES),  # every status: lets ix_onboarding_inbound_emails_match range
        ),
        "answersSubmitted": _per_day(
            session,
            answer_set.submitted_at,
            bounds,
            answer_sets,
            live,
            answer_set.channel.in_(AIRPORT_CHANNELS),
            answer_set.status.in_(ANSWER_SET_STATUSES),  # every status: ix_onboarding_answer_sets_status_submitted
        ),
        # A set is confirmed once (review confirm or admin edit / restore, both through answers._confirm, which sets
        # reviewed_at); a confirmed set never changes status again.
        "answersConfirmed": _per_day(
            session, answer_set.reviewed_at, bounds, answer_sets, live, answer_set.status == "confirmed"
        ),
    }
    return DashboardWeek(
        from_=days[0].isoformat(),
        to=days[-1].isoformat(),
        today=today.isoformat(),
        timezone=tz,
        days=[day.isoformat() for day in days],
        rows=[WeekRow(key=key, counts=values, total=sum(values)) for key, values in counts.items()],
    )
