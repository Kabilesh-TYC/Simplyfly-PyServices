"""Airport mailing and cycles (PRD API §9.1-§9.5, §9.7) and the sending-window functions (§4.2, §23.3 step 4b).

The window functions are shared with the sender (MS4, B26): they take the time and the settings (``load_settings``)
and never an HTTP type. Local days and the window use setting ``mailing.timezone`` (B17).
"""

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.exceptions import NotFound, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.core.settings_registry import WEEKDAYS, SettingsService
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingEmailRecipient,
)
from pyservices.modules.onboarding.schemas.common import (
    AirportMailing,
    AirportRef,
    Blocker,
    Cycle,
    EmailListItem,
    RecipientCounts,
    TriggeredBy,
)
from pyservices.modules.onboarding.settings import OnboardingSettings
from pyservices.modules.onboarding.settings_defs import MODULE, ONBOARDING_SETTINGS

MAILING = "onboarding_airport_mailing"
CYCLES = "onboarding_cycles"
COUNTED_EMAIL_STATUSES = ("sending", "sent", "unknown")  # the daily / hourly limits count their addresses
PAUSE_COLUMNS = ("pause_code", "paused_until", "pause_source", "pause_reason")
MAX_DAYS_AHEAD = 730  # B114: of a picked day, as the longest interval_days_override
MSG_ALREADY_QUEUED = "A request or reminder of this cycle is already waiting to be sent."  # §9.8, §10.5 (B58)


def load_settings(session: Session) -> dict[str, Any]:
    """Every onboarding setting (stored value or default), read fresh."""
    return SettingsService(session, MODULE, ONBOARDING_SETTINGS).get_all()


# --- The sending window (§23.3 step 4b) and the daily count (§9.6) --------------------------------------------------


def _zone(settings: Mapping[str, Any]) -> ZoneInfo:
    return ZoneInfo(settings["mailing.timezone"])


def _clock_time(value: str) -> time:
    hours, minutes = value.split(":")
    return time(int(hours), int(minutes))


def _is_window_day(day: date, settings: Mapping[str, Any]) -> bool:
    return WEEKDAYS[day.weekday()] in settings["mailing.window_days"]


def _is_blackout(day: date, settings: Mapping[str, Any]) -> bool:
    return day.isoformat() in settings["mailing.blackout_dates"]


def in_window_hours(now: datetime, settings: Mapping[str, Any]) -> bool:
    """Local ``now`` has its weekday in ``mailing.window_days`` and its time in ``[window_start, window_end)``."""
    local = clock.to_zone(now, settings["mailing.timezone"])
    start, end = _clock_time(settings["mailing.window_start"]), _clock_time(settings["mailing.window_end"])
    return _is_window_day(local.date(), settings) and start <= local.time() < end


def is_blackout_date(now: datetime, settings: Mapping[str, Any]) -> bool:
    """The local date of ``now`` is in ``mailing.blackout_dates``."""
    return _is_blackout(clock.local_date(now, settings["mailing.timezone"]), settings)


def window_open(now: datetime, settings: Mapping[str, Any]) -> bool:
    """§23.3 step 4b: weekday in ``window_days``, time in ``[window_start, window_end)``, date not a blackout date."""
    return in_window_hours(now, settings) and not is_blackout_date(now, settings)


def _next_opening(now: datetime, settings: Mapping[str, Any], *, skip_blackout: bool) -> datetime:
    zone = _zone(settings)
    local = now.astimezone(zone)
    start, end = _clock_time(settings["mailing.window_start"]), _clock_time(settings["mailing.window_end"])
    # Every blackout date can push the opening by one day; window_days holds at least one weekday (§11).
    for offset in range(len(settings["mailing.blackout_dates"]) + 8):
        day = local.date() + timedelta(days=offset)
        if not _is_window_day(day, settings) or (skip_blackout and _is_blackout(day, settings)):
            continue
        opening = datetime.combine(day, start, tzinfo=zone)
        if offset == 0 and local >= opening:
            if local < datetime.combine(day, end, tzinfo=zone):
                return now  # the window is open now
            continue
        return opening.astimezone(UTC)
    raise ValueError("no window opening found")  # unreachable with valid settings


def next_window_opening(now: datetime, settings: Mapping[str, Any]) -> datetime:
    """The next time (UTC) local time enters ``[window_start, window_end)`` on a window day; ``now`` when it is in it.
    Blackout dates are not considered (``next_non_blackout_opening`` skips them)."""
    return _next_opening(now, settings, skip_blackout=False)


def next_non_blackout_opening(now: datetime, settings: Mapping[str, Any]) -> datetime:
    """The next window opening (UTC) on a date that is not a blackout date; ``now`` when the window is open now."""
    return _next_opening(now, settings, skip_blackout=True)


def next_local_midnight(now: datetime, settings: Mapping[str, Any]) -> datetime:
    """00:00 of the next local day, in UTC."""
    tz = settings["mailing.timezone"]
    return clock.day_bounds_utc(clock.local_date(now, tz), tz)[1]


def todays_counted_addresses(session: Session, now: datetime, settings: Mapping[str, Any]) -> int:
    """§9.6: the addresses (To + CC, ``onboarding_email_recipients`` rows) of emails in ``sending`` / ``sent`` /
    ``unknown`` whose ``sending_started_at`` is since local midnight in ``mailing.timezone``."""
    tz = settings["mailing.timezone"]
    midnight = clock.day_bounds_utc(clock.local_date(now, tz), tz)[0]
    return session.scalar(
        select(func.count())
        .select_from(OnboardingEmailRecipient)
        .join(OnboardingEmail, OnboardingEmail.id == OnboardingEmailRecipient.email_id)
        .where(
            OnboardingEmail.status.in_(COUNTED_EMAIL_STATUSES),
            OnboardingEmail.sending_started_at >= midnight,
        )
    )


def effective_interval_days(mailing: OnboardingAirportMailing, settings: Mapping[str, Any]) -> int:
    """``interval_days_override`` or ``mailing.default_interval_days``."""
    override = mailing.interval_days_override
    return override if override is not None else settings["mailing.default_interval_days"]


# --- Loading with the lock order (§3.6) -----------------------------------------------------------------------------


def lock_mailing(session: Session, airport_id: str) -> OnboardingAirportMailing:
    """The airport's mailing row ``FOR UPDATE`` (after the airport row)."""
    return session.scalars(
        select(OnboardingAirportMailing)
        .where(OnboardingAirportMailing.airport_id == airport_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


def mailing_of(session: Session, airport_id: str) -> OnboardingAirportMailing:
    return session.scalars(
        select(OnboardingAirportMailing).where(OnboardingAirportMailing.airport_id == airport_id)
    ).one()


def clear_next_send(mailing: OnboardingAirportMailing) -> None:
    """Nothing is planned: an email was just queued, or none is due. A picked day ends here too (B114). Scheduler
    fields, not recorded (DB §10.6)."""
    mailing.next_send_due_at, mailing.next_send_kind, mailing.next_send_manual = None, None, False


# --- Views ---------------------------------------------------------------------------------------------------------


def mailing_view(
    session: Session,
    airport: OnboardingAirport,
    mailing: OnboardingAirportMailing,
    settings: Mapping[str, Any],
    now: datetime,
) -> AirportMailing:
    from pyservices.modules.onboarding.jobs.scheduler import reminder_progress
    from pyservices.modules.onboarding.services import status  # status imports this module

    session.flush()
    sent_at, count_from = reminder_progress(session, airport, mailing, settings)
    _, state = status.statuses_of(session, airport.id, settings, now)
    return AirportMailing(
        auto_mailing_enabled=mailing.auto_mailing_enabled,
        interval_days_override=mailing.interval_days_override,
        effective_interval_days=effective_interval_days(mailing, settings),
        reminder_days_override=mailing.reminder_days_override,
        reminder_days_default=settings["reminders.schedule_days"],
        reminders_sent_at=sent_at,
        reminders_count_from=count_from,
        paused_until=mailing.paused_until,
        pause_code=mailing.pause_code,
        pause_reason=mailing.pause_reason,
        pause_source=mailing.pause_source,
        next_send_due_at=mailing.next_send_due_at,
        next_send_kind=mailing.next_send_kind,
        next_send_manual=mailing.next_send_manual,
        sending_days=settings["mailing.window_days"],
        days_off=settings["mailing.blackout_dates"],
        last_sent_at=mailing.last_sent_at,
        state=state,
        blockers=[
            Blocker(code=code, until=until) for code, until in status.blockers(session, airport, mailing, settings, now)
        ],
        lock_version=mailing.lock_version,
    )


def cycle_view(session: Session, cycle: OnboardingCycle) -> Cycle:
    email_count = session.scalar(select(func.count()).where(OnboardingEmail.cycle_id == cycle.id))
    return Cycle(
        id=cycle.id,
        airport_id=cycle.airport_id,
        cycle_number=cycle.cycle_number,
        purpose=cycle.purpose,
        status=cycle.status,
        started_at=cycle.started_at,
        closed_at=cycle.closed_at,
        reminders_sent=cycle.reminders_sent,
        last_reminder_at=cycle.last_reminder_at,
        closing_answer_set_id=cycle.closing_answer_set_id,
        cancel_reason=cycle.cancel_reason,
        email_count=email_count,
        lock_version=cycle.lock_version,
    )


def email_list_items(session: Session, emails: list[OnboardingEmail], users: Any) -> list[EmailListItem]:
    """§4.4 ``EmailListItem`` for ``emails`` (``users``: user id → ``UserRef | None``)."""
    if not emails:
        return []
    ids = [email.id for email in emails]
    counts: dict[str, dict[str, int]] = {email_id: {"to": 0, "cc": 0, "bounced": 0} for email_id in ids}
    rows = session.execute(
        select(
            OnboardingEmailRecipient.email_id,
            OnboardingEmailRecipient.role,
            func.count(),
            func.count(OnboardingEmailRecipient.bounced_at),
        )
        .where(OnboardingEmailRecipient.email_id.in_(ids))
        .group_by(OnboardingEmailRecipient.email_id, OnboardingEmailRecipient.role)
    ).all()
    for email_id, role, count, bounced in rows:
        counts[email_id][role] += count
        counts[email_id]["bounced"] += bounced
    airports = {
        airport.id: airport
        for airport in session.scalars(
            select(OnboardingAirport).where(OnboardingAirport.id.in_({email.airport_id for email in emails}))
        )
    }
    return [
        EmailListItem(
            id=email.id,
            airport=AirportRef(
                id=email.airport_id,
                icao_code=airports[email.airport_id].icao_code,
                name=airports[email.airport_id].name,
            ),
            cycle_id=email.cycle_id,
            answer_set_id=email.answer_set_id,
            kind=email.kind,
            sequence_in_cycle=email.sequence_in_cycle,
            status=email.status,
            subject=email.subject,
            template_key=email.template_key,
            template_version=email.template_version,
            triggered_by=TriggeredBy(type=email.triggered_by, user=users(email.triggered_by_user_id)),
            queued_at=email.queued_at,
            sent_at=email.sent_at,
            failed_at=email.failed_at,
            attempt_count=email.attempt_count,
            recipients=RecipientCounts(**counts[email.id]),
            created_at=email.created_at,
        )
        for email in emails
    ]


def list_cycles(session: Session, airport_id: str) -> list[Cycle]:
    """§9.5: the airport's cycles, newest first."""
    cycles = session.scalars(
        select(OnboardingCycle)
        .where(OnboardingCycle.airport_id == airport_id)
        .order_by(OnboardingCycle.cycle_number.desc(), OnboardingCycle.id)
    ).all()
    return [cycle_view(session, cycle) for cycle in cycles]


def cycle_emails(session: Session, cycle_id: str) -> list[OnboardingEmail]:
    """The cycle's emails, oldest first."""
    return list(
        session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.cycle_id == cycle_id)
            .order_by(OnboardingEmail.created_at, OnboardingEmail.id)
        )
    )


# --- §9.2-§9.4, §9.7 -----------------------------------------------------------------------------------------------


def _label(airport: OnboardingAirport) -> str:
    return f"{airport.icao_code}: mailing"


def _set(
    recorder: ChangeRecorder, entity: str, row: Any, label: str, field: str, value: Any
) -> None:  # one recorded column change
    recorder.changed(entity, row.id, label, field, getattr(row, field), value)
    setattr(row, field, value)


def update_mailing(
    session: Session,
    airport: OnboardingAirport,
    changes: Mapping[str, Any],
    lock_version: int,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAirportMailing:
    """§9.2 (the airport row is locked): ``changes`` holds the sent keys of ``auto_mailing_enabled`` /
    ``interval_days_override`` / ``reminder_days_override`` (B116) / ``next_send_on`` (B114, applied last); then
    ``recalculate_airport`` in the same transaction."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport

    mailing = lock_mailing(session, airport.id)
    check_and_bump(mailing, lock_version)
    for field, value in changes.items():
        if field != "next_send_on":
            _set(recorder, MAILING, mailing, _label(airport), field, value)
    if "interval_days_override" in changes:
        mailing.next_send_manual = False  # the last edit wins (B114)
    mailing.updated_by = recorder.actor.user_id
    session.flush()
    recalculate_airport(session, airport.id, now=now, settings=settings)
    if "next_send_on" in changes:
        _pick_next_send(session, airport, mailing, changes["next_send_on"], recorder, settings, now)
    return mailing


def _pick_next_send(
    session: Session,
    airport: OnboardingAirport,
    mailing: OnboardingAirportMailing,
    day: date | None,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> None:
    """B114: the next email goes out on ``day`` when the window opens; None = back to the automatic date. Recorded,
    unlike the dates the scheduler sets."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport

    before = mailing.next_send_due_at
    if day is None:
        mailing.next_send_manual = False
        recalculate_airport(session, airport.id, now=now, settings=settings)
    else:
        if mailing.next_send_kind is None:
            raise WrongState("No next email is planned, so its day cannot be changed.")
        mailing.next_send_due_at, mailing.next_send_manual = _sending_time(day, settings, now), True
    recorder.changed(MAILING, mailing.id, _label(airport), "next_send_due_at", before, mailing.next_send_due_at)
    session.flush()


def _sending_time(day: date, settings: Mapping[str, Any], now: datetime) -> datetime:
    """When the sending window opens on ``day`` (``now`` when it is open already); 422 when nothing can be sent then."""
    zone = _zone(settings)
    opens = datetime.combine(day, _clock_time(settings["mailing.window_start"]), tzinfo=zone).astimezone(UTC)
    closes = datetime.combine(day, _clock_time(settings["mailing.window_end"]), tzinfo=zone).astimezone(UTC)
    message = None
    if closes <= now:
        message = "Pick a later day: sending is already over on this one."
    elif (day - clock.local_date(now, settings["mailing.timezone"])).days > MAX_DAYS_AHEAD:
        message = f"Pick a day within the next {MAX_DAYS_AHEAD} days."
    elif not _is_window_day(day, settings) or _is_blackout(day, settings):
        message = "Nothing is sent on this day. Pick a sending day."
    if message is not None:
        raise HttpError(422, "validation_failed", message, [{"field": "nextSendOn", "message": message}])
    return max(opens, now)


def pause_mailing(
    session: Session,
    airport: OnboardingAirport,
    until: date | None,
    reason: str,
    lock_version: int,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAirportMailing:
    """§9.3: ``until`` must be after today (local), else 422; replaces any existing pause."""
    tz = settings["mailing.timezone"]
    if until is not None and until <= clock.local_date(now, tz):
        raise HttpError(
            422,
            "validation_failed",
            "The request is invalid.",
            [{"field": "until", "message": "must be after today"}],
        )
    mailing = lock_mailing(session, airport.id)
    check_and_bump(mailing, lock_version)
    values = {
        "pause_code": "admin",
        "paused_until": None if until is None else clock.local_midnight_utc(until, tz),
        "pause_source": "admin",
        "pause_reason": reason,
    }
    for field, value in values.items():
        _set(recorder, MAILING, mailing, _label(airport), field, value)
    mailing.updated_by = recorder.actor.user_id
    session.flush()
    return mailing


def resume_mailing(
    session: Session,
    airport: OnboardingAirport,
    lock_version: int,
    recorder: ChangeRecorder,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingAirportMailing:
    """§9.4: 409 ``wrong_state`` when not paused; clears the four pause columns (any code) and recalculates."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
    from pyservices.modules.onboarding.services.status import is_paused

    mailing = lock_mailing(session, airport.id)
    check_and_bump(mailing, lock_version)
    if not is_paused(mailing, now):
        raise WrongState("The airport's mailing is not paused.")
    for field in PAUSE_COLUMNS:
        _set(recorder, MAILING, mailing, _label(airport), field, None)
    mailing.updated_by = recorder.actor.user_id
    session.flush()
    recalculate_airport(session, airport.id, now=now, settings=settings)
    return mailing


def cancel_cycle(
    session: Session,
    cycle_id: str,
    reason: str,
    lock_version: int,
    recorder_for: Any,  # airport id -> ChangeRecorder (services.airports.RecorderFor)
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingCycle:
    """§9.7: locks the airport, the cycle, then the cycle's emails ``FOR UPDATE`` (§3.6); 409 ``wrong_state`` unless
    ``awaiting_answer``, 409 ``email_sending`` if an email of the cycle is ``sending``. ``recorder_for(airport_id)``
    builds the change set's recorder (timeline = the airport)."""
    from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
    from pyservices.modules.onboarding.services.airports import lock_airport

    airport_id = session.scalar(select(OnboardingCycle.airport_id).where(OnboardingCycle.id == cycle_id))
    if airport_id is None:
        raise NotFound("cycle not found")
    airport = lock_airport(session, airport_id)
    cycle = session.get(OnboardingCycle, cycle_id, with_for_update=True, populate_existing=True)
    emails = session.scalars(
        select(OnboardingEmail)
        .where(OnboardingEmail.cycle_id == cycle.id)
        .order_by(OnboardingEmail.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    check_and_bump(cycle, lock_version)
    if cycle.status != "awaiting_answer":
        raise WrongState("Only a cycle awaiting an answer can be cancelled.")
    if any(email.status == "sending" for email in emails):
        raise HttpError(409, "email_sending", "An email of this cycle is being sent. Try again shortly.")
    recorder: ChangeRecorder = recorder_for(airport.id)
    label = f"{airport.icao_code}: cycle {cycle.cycle_number}"
    for field, value in (("status", "cancelled"), ("cancel_reason", reason), ("closed_at", now)):
        _set(recorder, CYCLES, cycle, label, field, value)
    cycle.updated_by = recorder.actor.user_id
    for email in emails:
        if email.status == "queued":  # withdrawn; an email status change is not recorded (DB §10.6)
            email.status = "failed"
            email.failed_at = now
            email.last_error = "withdrawn: cycle cancelled"
    session.flush()
    recalculate_airport(session, airport.id, now=now, settings=settings)
    return cycle


# --- §9.6 start a cycle now, §9.8 send a reminder now (queueing, MS4) -----------------------------------------------


def lacks_recipient(counts: Mapping[str, int], settings: Mapping[str, Any]) -> bool:
    """§9.6 ``no_to_recipient``: no usable ``to`` and ``bounce.no_to_action = pause_airport``, or no usable recipient
    at all."""
    no_to = counts["to"] == 0 and settings["bounce.no_to_action"] == "pause_airport"
    return no_to or counts["to"] + counts["cc"] == 0


def over_daily_limit(session: Session, counts: Mapping[str, int], settings: Mapping[str, Any], now: datetime) -> bool:
    """§9.6 / §9.8 ``daily_limit``: today's counted addresses + the airport's usable addresses > the limit."""
    counted = todays_counted_addresses(session, now, settings)
    return counted + counts["to"] + counts["cc"] > settings["mailing.daily_limit"]


def create_cycle(session: Session, airport: OnboardingAirport, user_id: str | None, now: datetime) -> OnboardingCycle:
    """§9.6: ``cycle_number`` = max + 1, ``purpose`` = ``first_request`` when the airport has no cycle else
    ``revalidation``, ``awaiting_answer``, ``started_at = now`` (the airport row is locked)."""
    number = session.scalar(
        select(func.max(OnboardingCycle.cycle_number)).where(OnboardingCycle.airport_id == airport.id)
    )
    cycle = OnboardingCycle(
        id=new_id(),
        airport_id=airport.id,
        cycle_number=(number or 0) + 1,
        purpose="first_request" if number is None else "revalidation",
        status="awaiting_answer",
        started_at=now,
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(cycle)
    session.flush()
    return cycle


def cycle_label(airport: OnboardingAirport, cycle: OnboardingCycle) -> str:
    return f"{airport.icao_code}: cycle {cycle.cycle_number}"


def record_cycle_started(recorder: ChangeRecorder, airport: OnboardingAirport, cycle: OnboardingCycle) -> None:
    """The ``added`` row of a new cycle (§9.6, §23.2 step 4)."""
    values = {
        "cycle_number": cycle.cycle_number,
        "purpose": cycle.purpose,
        "status": cycle.status,
        "started_at": cycle.started_at,
    }
    recorder.added(CYCLES, cycle.id, cycle_label(airport, cycle), values)


# (airport id, related email id) -> the change set's recorder (timeline = the airport, related = the email)
EmailRecorderFor = Callable[[str, str], ChangeRecorder]


def start_cycle_now(
    session: Session,
    airport_id: str,
    *,
    user_id: str,
    recorder_for: EmailRecorderFor,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
    now: datetime,
) -> tuple[OnboardingCycle, OnboardingEmail]:
    """§9.6: locks the airport row first (§3.6; a deleted airport → 404, B26 / B31), then checks, in this order → 409:
    ``not_mailable`` (inactive or not contactable) · ``cycle_open`` · ``paused`` · ``no_to_recipient`` ·
    ``mailing_disabled`` · ``daily_limit`` · ``company_details_missing`` (O19). Creates the cycle, queues its request
    (admin, ``ignoreWindow``), clears ``next_send_*``."""
    from pyservices.modules.onboarding.services import status
    from pyservices.modules.onboarding.services.airports import lock_airport, open_cycle_of
    from pyservices.modules.onboarding.services.emails import (
        queue_email,
        require_company_details,
        require_template_ready,
    )

    airport = lock_airport(session, airport_id)
    if not airport.is_active or not airport.email_contactable:
        raise HttpError(409, "not_mailable", "The airport cannot be mailed (inactive or not contactable).")
    if open_cycle_of(session, airport.id, for_update=True) is not None:
        raise HttpError(409, "cycle_open", "The airport already has an open cycle.")
    mailing = lock_mailing(session, airport.id)
    if status.is_paused(mailing, now):
        raise HttpError(409, "paused", "The airport's mailing is paused.")
    counts = status.usable_counts(session, airport.id)
    if lacks_recipient(counts, settings):
        raise HttpError(409, "no_to_recipient", "The airport has no usable To recipient.")
    if not settings["mailing.enabled"]:
        raise HttpError(409, "mailing_disabled", "Automatic mailing is switched off.")
    if over_daily_limit(session, counts, settings, now):
        raise HttpError(409, "daily_limit", "Today's sending limit would be exceeded.")
    require_company_details(company)
    require_template_ready(settings)  # B74
    cycle = create_cycle(session, airport, user_id, now)
    email = queue_email(
        session,
        kind="request",
        airport=airport,
        cycle=cycle,
        triggered_by="admin",
        user_id=user_id,
        ignore_window=True,
        settings=settings,
        company=company,
        now=now,
    )
    clear_next_send(mailing)
    record_cycle_started(recorder_for(airport.id, email.id), airport, cycle)
    session.flush()
    return cycle, email


def send_reminder(
    session: Session,
    airport_id: str,
    *,
    user_id: str,
    recorder_for: EmailRecorderFor,
    settings: Mapping[str, Any],
    company: OnboardingSettings,
    now: datetime,
) -> OnboardingEmail:
    """§9.8: locks the airport row, then the open cycle (§3.6); checks → 409: ``mailing_disabled`` · ``paused`` ·
    ``no_open_cycle`` · ``already_queued`` · ``no_to_recipient`` · ``daily_limit`` ·
    ``company_details_missing`` (O19). The reminder limit is for automatic reminders only (B117). Queues a
    reminder (admin, ``ignoreWindow``); the cycle's ``reminders_sent += 1``, ``last_reminder_at = now`` (M7)."""
    from pyservices.modules.onboarding.services import status
    from pyservices.modules.onboarding.services.airports import lock_airport, open_cycle_of
    from pyservices.modules.onboarding.services.emails import (
        CYCLE_EMAIL_KINDS,
        queue_email,
        require_company_details,
        require_template_ready,
    )

    airport = lock_airport(session, airport_id)
    cycle = open_cycle_of(session, airport.id, for_update=True)
    mailing = lock_mailing(session, airport.id)
    if not settings["mailing.enabled"]:
        raise HttpError(409, "mailing_disabled", "Automatic mailing is switched off.")
    if status.is_paused(mailing, now):
        raise HttpError(409, "paused", "The airport's mailing is paused.")
    if cycle is None or cycle.status != "awaiting_answer":
        raise HttpError(409, "no_open_cycle", "The airport has no cycle awaiting an answer.")
    pending = session.scalar(
        select(func.count()).where(
            OnboardingEmail.cycle_id == cycle.id,
            OnboardingEmail.kind.in_(CYCLE_EMAIL_KINDS),
            OnboardingEmail.status.in_(("queued", "sending")),
        )
    )
    if pending:
        raise HttpError(409, "already_queued", MSG_ALREADY_QUEUED)
    counts = status.usable_counts(session, airport.id)
    if lacks_recipient(counts, settings):
        raise HttpError(409, "no_to_recipient", "The airport has no usable To recipient.")
    if over_daily_limit(session, counts, settings, now):
        raise HttpError(409, "daily_limit", "Today's sending limit would be exceeded.")
    require_company_details(company)
    require_template_ready(settings)  # B74
    email = queue_email(
        session,
        kind="reminder",
        airport=airport,
        cycle=cycle,
        triggered_by="admin",
        user_id=user_id,
        ignore_window=True,
        settings=settings,
        company=company,
        now=now,
    )
    recorder = recorder_for(airport.id, email.id)
    label = cycle_label(airport, cycle)
    _set(recorder, CYCLES, cycle, label, "reminders_sent", cycle.reminders_sent + 1)
    _set(recorder, CYCLES, cycle, label, "last_reminder_at", now)
    clear_next_send(mailing)
    cycle.updated_by = user_id
    session.flush()
    return email
