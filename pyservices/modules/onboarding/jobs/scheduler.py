"""Scheduler job (PRD API §23.2). MS2 builds only ``recalculate_airport`` (step 3, B26); the job itself is MS4."""

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingCycle,
    OnboardingEmail,
)
from pyservices.modules.onboarding.services.mailing import load_settings

OPEN_CYCLE_STATUSES = ("awaiting_answer", "answer_received")
CYCLE_EMAIL_KINDS = ("request", "reminder")
REQUEST_NOT_DELIVERED = "request not delivered"  # cancel_reason of §23.2 step 2a


def reminder_limit_applies(cycle: OnboardingCycle, settings: Mapping[str, Any]) -> bool:
    """§23.2 step 2: ``reminders.after_max <> 'keep_reminding'`` and ``reminders_sent >= reminders.max_per_cycle``."""
    return (
        settings["reminders.after_max"] != "keep_reminding"
        and cycle.reminders_sent >= settings["reminders.max_per_cycle"]
    )


def _next_send(
    session: Session,
    airport: OnboardingAirport,
    mailing: OnboardingAirportMailing,
    settings: Mapping[str, Any],
    now: datetime,
) -> tuple[datetime, str] | None:
    if not airport.is_active or not airport.email_contactable or not mailing.auto_mailing_enabled:
        return None
    override = mailing.interval_days_override
    interval = timedelta(days=override if override is not None else settings["mailing.default_interval_days"])
    open_cycle = session.scalar(
        select(OnboardingCycle).where(
            OnboardingCycle.airport_id == airport.id, OnboardingCycle.status.in_(OPEN_CYCLE_STATUSES)
        )
    )
    if open_cycle is not None:
        if open_cycle.status == "answer_received":
            return None
        # awaiting_answer
        if not settings["reminders.enabled"]:
            return None
        statuses = session.scalars(
            select(OnboardingEmail.status).where(
                OnboardingEmail.cycle_id == open_cycle.id, OnboardingEmail.kind.in_(CYCLE_EMAIL_KINDS)
            )
        ).all()
        if any(status in ("queued", "sending") for status in statuses):
            return None
        last_sent = session.scalar(
            select(func.max(OnboardingEmail.sent_at)).where(
                OnboardingEmail.cycle_id == open_cycle.id, OnboardingEmail.kind.in_(CYCLE_EMAIL_KINDS)
            )
        )
        if last_sent is None or reminder_limit_applies(open_cycle, settings):
            return None
        return last_sent + timedelta(days=settings["reminders.interval_days"]), "reminder"

    # No open cycle: kind "request", first matching rule.
    newest = session.scalar(
        select(OnboardingCycle)
        .where(OnboardingCycle.airport_id == airport.id)
        .order_by(OnboardingCycle.cycle_number.desc())
        .limit(1)
    )
    confirmed = airport.last_confirmed_at
    anchor = settings["mailing.cycle_anchor"]
    # 1. anchor "confirmed", answers confirmed, and no cycle or confirmed at / after the newest cycle closed.
    if anchor == "confirmed" and confirmed is not None and (newest is None or confirmed >= newest.closed_at):
        return confirmed + interval, "request"
    # 2. No cycle at all.
    if newest is None:
        return (confirmed + interval if confirmed is not None else now), "request"
    retry = timedelta(days=settings["mailing.no_response_retry_days"])
    # 3. Newest cycle closed.
    if newest.status == "closed":
        if anchor == "last_sent":
            request_sent_at = session.scalar(
                select(OnboardingEmail.sent_at)
                .where(OnboardingEmail.cycle_id == newest.id, OnboardingEmail.kind == "request")
                .order_by(OnboardingEmail.sequence_in_cycle, OnboardingEmail.id)
                .limit(1)
            )
            # A closed cycle whose request was never sent has no send date: its closing date stands in for it.
            return (request_sent_at or newest.closed_at) + interval, "request"
        return newest.closed_at + interval, "request"
    # 4. Newest cycle cancelled or no_response.
    if newest.status == "cancelled":
        if newest.cancel_reason == REQUEST_NOT_DELIVERED:
            return newest.closed_at + retry, "request"
        return newest.closed_at + interval, "request"
    return newest.closed_at + retry, "request"  # no_response


def recalculate_airport(
    session: Session,
    airport_id: str,
    *,
    now: datetime | None = None,
    settings: Mapping[str, Any] | None = None,
) -> None:
    """§23.2 step 3: sets the airport's ``next_send_due_at`` / ``next_send_kind`` (no ``lock_version``, no history).

    Interval ``I`` = ``interval_days_override`` or ``mailing.default_interval_days``.

    - airport inactive, not contactable, or ``auto_mailing_enabled = FALSE`` → NULL;
    - open cycle ``answer_received`` → NULL;
    - open cycle ``awaiting_answer``: NULL if ``reminders.enabled`` is false, if a request / reminder of the cycle is
      ``queued`` / ``sending``, if none of them was sent yet, or if the reminder limit applies (step 2); else
      ``max(sent_at)`` of those emails + ``reminders.interval_days``, kind ``reminder``;
    - no open cycle (kind ``request``), first matching rule: (1) anchor ``confirmed``, ``last_confirmed_at`` set and
      (no cycle or ≥ the newest cycle's ``closed_at``) → ``last_confirmed_at + I``; (2) no cycle → ``last_confirmed_at
      + I`` if set, else now; (3) newest cycle ``closed`` → anchor ``last_sent``: its request's ``sent_at + I``, anchor
      ``confirmed``: ``closed_at + I``; (4) newest ``cancelled`` → ``closed_at + I`` (``closed_at +
      mailing.no_response_retry_days`` when cancelled as "request not delivered"), newest ``no_response`` →
      ``closed_at + mailing.no_response_retry_days``.

    The caller holds the airport row lock (§3.6) and commits; ``settings`` default to the stored onboarding settings.
    Called by the API (§9.2, §9.4, §9.7, later §11.5) and the worker (scheduler, sender).
    """
    now = now or clock.utcnow()
    settings = settings if settings is not None else load_settings(session)
    airport = session.get(OnboardingAirport, airport_id)
    mailing = session.scalars(
        select(OnboardingAirportMailing).where(OnboardingAirportMailing.airport_id == airport_id)
    ).one()
    session.flush()
    due = _next_send(session, airport, mailing, settings, now)
    mailing.next_send_due_at, mailing.next_send_kind = due if due is not None else (None, None)
    session.flush()
