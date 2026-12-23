"""Scheduler job (PRD API §23.2): ``recalculate_airport`` (step 3, built in MS2, B26) and the job ``run`` (MS4).

The job works on every mailing row of a live airport, in **one transaction per airport** that first locks the airport
row (§3.6) and re-reads its state. An exception for one airport is rolled back, logged as WARNING
``scheduler_airport_failed`` (airport id and exception class only) and counted in ``airportsFailed``; the next airport
is processed (B11). History (D15, B7): only the business events — dated-pause expiry, automatic pause, cycle started,
cycle closed as ``no_response``, cycle cancelled as not delivered — never ``next_send_*``, ``last_sent_at``, automatic
reminders or their cycle counters.
"""

import logging
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, ChangeRecorder
from pyservices.core.jobs import JobContext
from pyservices.modules.onboarding.context import missing_company_details
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingCycle,
    OnboardingEmail,
)
from pyservices.modules.onboarding.services.emails import ZOHO_TEMPLATE, zoho_form_base
from pyservices.modules.onboarding.services.mailing import clear_next_send, load_settings
from pyservices.modules.onboarding.settings import OnboardingSettings

logger = logging.getLogger(__name__)

MODULE = "onboarding"
OPEN_CYCLE_STATUSES = ("awaiting_answer", "answer_received")
CYCLE_EMAIL_KINDS = ("request", "reminder")
REQUEST_NOT_DELIVERED = "request not delivered"  # cancel_reason of §23.2 step 2a
FINAL_WAIT_DAYS = 7  # B113: from a cycle's last email to its closing (steps 2 and 2a); not a setting
SUMMARY_KEYS = (
    "airportsChecked",
    "cyclesStarted",
    "remindersQueued",
    "noResponse",
    "notDelivered",
    "pausesEnded",
    "airportsFailed",
)
NO_RESPONSE_PAUSE = {
    "pause_code": "no_response",
    "paused_until": None,
    "pause_source": "system",
    "pause_reason": "No response after reminders",
}


def reminder_schedule(mailing: OnboardingAirportMailing, settings: Mapping[str, Any]) -> list[int]:
    """B116: the airport's own reminder waits, else ``reminders.schedule_days``."""
    override = mailing.reminder_days_override
    return override if override is not None else settings["reminders.schedule_days"]


def reminder_limit_applies(
    cycle: OnboardingCycle, mailing: OnboardingAirportMailing, settings: Mapping[str, Any]
) -> bool:
    """B113: every reminder of the airport's ``reminder_schedule`` was used, unless ``reminders.after_max`` is
    ``keep_reminding``; an empty list means no reminders whatever ``after_max`` says."""
    schedule = reminder_schedule(mailing, settings)
    return cycle.reminders_sent >= len(schedule) and (
        settings["reminders.after_max"] != "keep_reminding" or not schedule
    )


def reminder_wait_days(cycle: OnboardingCycle, mailing: OnboardingAirportMailing, settings: Mapping[str, Any]) -> int:
    """B113: the days before the cycle's next reminder; after the end of the list (``keep_reminding``) its last wait
    repeats. Only when ``reminder_limit_applies`` is false, so the list is never empty."""
    schedule = reminder_schedule(mailing, settings)
    return schedule[min(cycle.reminders_sent, len(schedule) - 1)]


def _is_mailed(airport: OnboardingAirport, mailing: OnboardingAirportMailing) -> bool:
    return airport.is_active and airport.email_contactable and mailing.auto_mailing_enabled


def _reminders_count_from(emails: list[OnboardingEmail], settings: Mapping[str, Any]) -> datetime | None:
    """What the next reminder's wait counts from: when the newest of the open cycle's ``emails`` ended (B113: so a
    reminder that failed does not make the next one due at once). None when no reminder can follow: reminders are off,
    an email is still ``queued`` / ``sending``, or none was sent."""
    statuses = {email.status for email in emails}
    if not settings["reminders.enabled"] or statuses & {"queued", "sending"} or "sent" not in statuses:
        return None
    return max(ended for email in emails if (ended := _ended_at(email)) is not None)


def reminder_progress(
    session: Session, airport: OnboardingAirport, mailing: OnboardingAirportMailing, settings: Mapping[str, Any]
) -> tuple[list[datetime | None], datetime | None]:
    """B116, for the airport page: when each reminder of the cycle awaiting an answer was sent, oldest first (None =
    not sent), and what the next one's wait counts from."""
    cycle = session.scalar(
        select(OnboardingCycle).where(
            OnboardingCycle.airport_id == airport.id, OnboardingCycle.status == "awaiting_answer"
        )
    )
    if cycle is None:
        return [], None
    emails = _cycle_emails(session, cycle.id)
    sent_at = [email.sent_at for email in reversed(emails) if email.kind == "reminder"]
    return sent_at, _reminders_count_from(emails, settings) if _is_mailed(airport, mailing) else None


def _next_send(
    session: Session,
    airport: OnboardingAirport,
    mailing: OnboardingAirportMailing,
    settings: Mapping[str, Any],
    now: datetime,
) -> tuple[datetime, str] | None:
    if not _is_mailed(airport, mailing):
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
        count_from = _reminders_count_from(_cycle_emails(session, open_cycle.id), settings)
        if count_from is None or reminder_limit_applies(open_cycle, mailing, settings):
            return None
        return count_from + timedelta(days=reminder_wait_days(open_cycle, mailing, settings)), "reminder"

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
      ``queued`` / ``sending``, if none of them was sent yet, or if the reminder limit applies (step 2); else the
      time the newest of them ended (``_ended_at``) + ``reminder_wait_days``, kind ``reminder`` (B113);
    - no open cycle (kind ``request``), first matching rule: (1) anchor ``confirmed``, ``last_confirmed_at`` set and
      (no cycle or ≥ the newest cycle's ``closed_at``) → ``last_confirmed_at + I``; (2) no cycle → ``last_confirmed_at
      + I`` if set, else now; (3) newest cycle ``closed`` → anchor ``last_sent``: its request's ``sent_at + I``, anchor
      ``confirmed``: ``closed_at + I``; (4) newest ``cancelled`` → ``closed_at + I`` (``closed_at +
      mailing.no_response_retry_days`` when cancelled as "request not delivered"), newest ``no_response`` →
      ``closed_at + mailing.no_response_retry_days``.

    A day picked by a person (``next_send_manual``, B114) is kept while an email of the same kind is still planned.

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
    if due is None:
        clear_next_send(mailing)
    elif not (mailing.next_send_manual and mailing.next_send_kind == due[1]):  # B114: a picked day stays
        mailing.next_send_due_at, mailing.next_send_kind = due
        mailing.next_send_manual = False
    session.flush()


# --- The job (§23.2 steps 1, 2, 2a, 4, 5) ----------------------------------------------------------------------------


def _system_recorder(
    session: Session, airport_id: str, reason: str | None, related: tuple[str, str] | None = None
) -> ChangeRecorder:
    return ChangeRecorder(
        session,
        module=MODULE,
        actor=SYSTEM,
        source="system",
        reason=reason,
        timeline=("airport", airport_id),
        related=related,
    )


def _cycle_emails(session: Session, cycle_id: str) -> list[OnboardingEmail]:
    """The cycle's request / reminder emails, newest first."""
    return list(
        session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.cycle_id == cycle_id, OnboardingEmail.kind.in_(CYCLE_EMAIL_KINDS))
            .order_by(
                OnboardingEmail.sequence_in_cycle.desc(), OnboardingEmail.created_at.desc(), OnboardingEmail.id.desc()
            )
        )
    )


def _set_all(recorder: ChangeRecorder, entity: str, row: Any, label: str, values: Mapping[str, Any]) -> None:
    for field, value in values.items():
        recorder.changed(entity, row.id, label, field, getattr(row, field), value)
        setattr(row, field, value)


def _reminder_limit_reached(
    cycle: OnboardingCycle,
    mailing: OnboardingAirportMailing,
    emails: list[OnboardingEmail],
    settings: Mapping[str, Any],
    now: datetime,
) -> bool:
    """Step 2: the limit applies, the newest request / reminder ended (B57: sent, failed or unknown, ``_ended_at``)
    at least ``FINAL_WAIT_DAYS`` ago, and no email of the cycle is ``queued`` / ``sending``."""
    if cycle.status != "awaiting_answer" or not reminder_limit_applies(cycle, mailing, settings) or not emails:
        return False
    if any(email.status in ("queued", "sending") for email in emails):
        return False
    ended = _ended_at(emails[0])
    return ended is not None and ended + timedelta(days=FINAL_WAIT_DAYS) <= now


def _ended_at(email: OnboardingEmail) -> datetime | None:
    """When the email ended: ``sent_at`` when ``sent``, ``failed_at`` when ``failed``, ``sending_started_at`` when
    ``unknown`` (B57); None in any other status."""
    ended = {"sent": email.sent_at, "failed": email.failed_at, "unknown": email.sending_started_at}
    return ended.get(email.status)


def _never_delivered(
    cycle: OnboardingCycle, emails: list[OnboardingEmail], settings: Mapping[str, Any], now: datetime
) -> bool:
    """Step 2a (B17): every request / reminder of the cycle ended ``failed`` or ``unknown`` (none is ``sent``,
    ``queued`` or ``sending``), and the newest of them ended at least ``FINAL_WAIT_DAYS`` ago."""
    if cycle.status != "awaiting_answer" or not emails:
        return False
    if any(email.status not in ("failed", "unknown") for email in emails):
        return False
    ended = _ended_at(emails[0])
    return ended is not None and ended + timedelta(days=FINAL_WAIT_DAYS) <= now


def has_addresses(counts: Mapping[str, int], settings: Mapping[str, Any]) -> bool:
    """Step 4: a usable ``to``, or a usable ``cc`` with ``bounce.no_to_action = 'use_cc'``."""
    return counts["to"] > 0 or (counts["cc"] > 0 and settings["bounce.no_to_action"] == "use_cc")


def process_airport(
    session: Session,
    airport_id: str,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
    now: datetime,
) -> dict[str, int]:
    """Steps 1-4 for one airport in the caller's transaction (the caller commits or rolls back); returns its counts."""
    from pyservices.modules.onboarding.services import mailing as mailing_service
    from pyservices.modules.onboarding.services import status
    from pyservices.modules.onboarding.services.emails import queue_email
    from pyservices.modules.onboarding.services.recipients import apply_recipient_rules

    counts = dict.fromkeys(SUMMARY_KEYS, 0)
    airport = session.get(OnboardingAirport, airport_id, with_for_update=True, populate_existing=True)
    if airport is None or airport.deleted_at is not None:
        return counts  # deleted since the list was read
    counts["airportsChecked"] = 1
    mailing = mailing_service.lock_mailing(session, airport.id)
    label = f"{airport.icao_code}: mailing"

    # 1. Expired dated pause.
    if mailing.pause_code is not None and mailing.paused_until is not None and mailing.paused_until <= now:
        recorder = _system_recorder(session, airport.id, "pause ended")
        _set_all(recorder, mailing_service.MAILING, mailing, label, dict.fromkeys(mailing_service.PAUSE_COLUMNS))
        counts["pausesEnded"] = 1

    cycle = session.scalar(
        select(OnboardingCycle)
        .where(OnboardingCycle.airport_id == airport.id, OnboardingCycle.status.in_(OPEN_CYCLE_STATUSES))
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if cycle is not None:
        emails = _cycle_emails(session, cycle.id)
        cycle_label = mailing_service.cycle_label(airport, cycle)
        # 2a. Request never delivered (B57: checked first; with every email failed / unknown it wins over step 2).
        if _never_delivered(cycle, emails, settings, now):
            recorder = _system_recorder(session, airport.id, f"cycle cancelled: {REQUEST_NOT_DELIVERED}")
            values = {"status": "cancelled", "cancel_reason": REQUEST_NOT_DELIVERED, "closed_at": now}
            _set_all(recorder, mailing_service.CYCLES, cycle, cycle_label, values)
            counts["notDelivered"] = 1
        # 2. Reminder limit.
        elif _reminder_limit_reached(cycle, mailing, emails, settings, now):
            recorder = _system_recorder(session, airport.id, None)
            _set_all(recorder, mailing_service.CYCLES, cycle, cycle_label, {"status": "no_response", "closed_at": now})
            if settings["reminders.after_max"] == "pause_airport":
                _set_all(recorder, mailing_service.MAILING, mailing, label, NO_RESPONSE_PAUSE)
            counts["noResponse"] = 1
        session.flush()

    # 3. Next send.
    recalculate_airport(session, airport.id, now=now, settings=settings)

    # 4. Queue.
    due = mailing.next_send_due_at
    if not settings["mailing.enabled"] or due is None or due > now or status.is_paused(mailing, now):
        return counts
    if not has_addresses(status.usable_counts(session, airport.id), settings):
        recorder = _system_recorder(session, airport.id, None)
        apply_recipient_rules(session, airport, recorder, settings, now)  # §8.8 step 2 (none usable: no step 3)
        return counts
    if missing_company_details(company):
        return counts  # O19: nothing is queued (the send stays due) until the company details are set; logged by run
    if settings["template.active"] == ZOHO_TEMPLATE and zoho_form_base(settings) is None:
        return counts  # B74: as O19, until zoho_forms.form_url is set; logged by run
    if mailing.next_send_kind == "request":
        cycle = mailing_service.create_cycle(session, airport, None, now)
        first = cycle.cycle_number == 1 and settings["mailing.first_email"] == "immediately"
        email = queue_email(
            session,
            kind="request",
            airport=airport,
            cycle=cycle,
            triggered_by="system",
            user_id=None,
            ignore_window=first,
            settings=settings,
            company=company,
            now=now,
        )
        recorder = _system_recorder(session, airport.id, "cycle started", related=("email", email.id))
        mailing_service.record_cycle_started(recorder, airport, cycle)
        counts["cyclesStarted"] = 1
    else:  # reminder: the open cycle awaits an answer (step 3)
        queue_email(
            session,
            kind="reminder",
            airport=airport,
            cycle=cycle,
            triggered_by="system",
            user_id=None,
            ignore_window=False,
            settings=settings,
            company=company,
            now=now,
        )
        cycle.reminders_sent += 1  # automatic reminders and their counters are not recorded (D15)
        cycle.last_reminder_at = now
        counts["remindersQueued"] = 1
    clear_next_send(mailing)
    session.flush()
    return counts


def run(ctx: JobContext, *, company: OnboardingSettings) -> None:
    """The scheduler job: every mailing row of a live airport, one transaction each (§23.2); step 5 summary."""
    session = ctx.session
    now = clock.utcnow()
    settings = load_settings(session)  # read fresh at the start of every run (§23.1)
    airport_ids = session.scalars(
        select(OnboardingAirportMailing.airport_id)
        .join(OnboardingAirport, OnboardingAirport.id == OnboardingAirportMailing.airport_id)
        .where(OnboardingAirport.deleted_at.is_(None))
        .order_by(OnboardingAirportMailing.airport_id)
    ).all()
    session.commit()
    missing = missing_company_details(company)
    if missing:  # O19: once per run; process_airport queues nothing meanwhile
        logger.warning("scheduler_company_details_missing", extra={"requestId": ctx.run_id, "missing": missing})
    if settings["template.active"] == ZOHO_TEMPLATE and zoho_form_base(settings) is None:  # B74: once per run
        logger.warning("scheduler_zoho_form_url_missing", extra={"requestId": ctx.run_id})
    summary = dict.fromkeys(SUMMARY_KEYS, 0)
    for airport_id in airport_ids:
        try:
            counts = process_airport(session, airport_id, settings, company, now)
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.warning(
                "scheduler_airport_failed",
                extra={"requestId": ctx.run_id, "airport_id": airport_id, "error": type(exc).__name__},
            )
            summary["airportsChecked"] += 1
            summary["airportsFailed"] += 1
            continue
        for key, value in counts.items():
            summary[key] += value
    ctx.summary.update(summary)
