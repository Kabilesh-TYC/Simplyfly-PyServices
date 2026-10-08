"""Calculated statuses (PRD API §4.2): ``answerStatus`` and ``mailingState`` as SQL expressions, so lists filter, count
and page in the database, and the ``blockers`` of one airport's mailing.

The expressions are correlated to ``OnboardingAirport``; ``mailing_state_expr`` also needs ``OnboardingAirportMailing``
joined on ``airport_id``. Nothing here takes an HTTP type.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, case, exists, func, or_, select
from sqlalchemy.orm import Session, aliased

from pyservices.core import clock
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerSet,
    OnboardingCycle,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services import mailing as mailing_rules

OPEN_CYCLE_STATUSES = ("awaiting_answer", "answer_received")


def usable(recipient: Any = OnboardingRecipient) -> ColumnElement[bool]:
    """DB §8.4: ``deleted_at IS NULL AND do_not_contact = FALSE AND mail_role <> 'none' AND bounced_at IS NULL``."""
    return and_(
        recipient.deleted_at.is_(None),
        recipient.do_not_contact.is_(False),
        recipient.mail_role != "none",
        recipient.bounced_at.is_(None),
    )


def has_usable(role: str, airport_id: Any = OnboardingAirport.id) -> ColumnElement[bool]:
    """EXISTS a usable recipient of the airport with ``mail_role = role``."""
    recipient = aliased(OnboardingRecipient)
    return exists().where(recipient.airport_id == airport_id, usable(recipient), recipient.mail_role == role)


def lacks_to(use_cc: bool, airport_id: Any = OnboardingAirport.id) -> ColumnElement[bool]:
    """No usable ``to`` recipient, unless ``bounce.no_to_action = 'use_cc'`` and a usable ``cc`` exists (B17)."""
    no_to = ~has_usable("to", airport_id)
    return and_(no_to, ~has_usable("cc", airport_id)) if use_cc else no_to


def paused_expr(now: datetime, mailing: Any = OnboardingAirportMailing) -> ColumnElement[bool]:
    """DB §8.3: ``pause_code IS NOT NULL AND (paused_until IS NULL OR paused_until > now)``."""
    return and_(mailing.pause_code.is_not(None), or_(mailing.paused_until.is_(None), mailing.paused_until > now))


def answer_status_expr() -> ColumnElement[str]:
    """§4.2 ``answerStatus``, first matching rule wins."""
    in_review_set = aliased(OnboardingAnswerSet)
    awaiting = aliased(OnboardingCycle)
    open_cycle = aliased(OnboardingCycle)
    newest = aliased(OnboardingCycle)
    airport = OnboardingAirport
    newest_status = (
        select(newest.status)
        .where(newest.airport_id == airport.id)
        .order_by(newest.cycle_number.desc())
        .limit(1)
        .scalar_subquery()
    )
    return case(
        (airport.email_contactable.is_(False), "not_contactable"),
        (
            exists().where(in_review_set.airport_id == airport.id, in_review_set.status == "needs_review"),
            "in_review",
        ),
        (exists().where(awaiting.airport_id == airport.id, awaiting.status == "awaiting_answer"), "awaiting_answer"),
        (
            and_(
                airport.current_answer_set_id.is_not(None),
                ~exists().where(open_cycle.airport_id == airport.id, open_cycle.status.in_(OPEN_CYCLE_STATUSES)),
            ),
            "up_to_date",
        ),
        (newest_status == "no_response", "no_response"),
        else_="never_asked",
    )


def mailing_state_expr(now: datetime, use_cc: bool) -> ColumnElement[str]:
    """§4.2 ``mailingState``, first matching rule wins; ``use_cc`` = setting ``bounce.no_to_action == 'use_cc'``."""
    airport, mailing = OnboardingAirport, OnboardingAirportMailing
    return case(
        (airport.deleted_at.is_not(None), "deleted"),
        (airport.is_active.is_(False), "inactive"),
        (airport.email_contactable.is_(False), "not_contactable"),
        (mailing.auto_mailing_enabled.is_(False), "off"),
        (paused_expr(now), "paused"),
        (lacks_to(use_cc), "no_recipient"),
        (mailing.next_send_due_at.is_not(None), "scheduled"),
        else_="idle",
    )


def uses_cc(settings: Mapping[str, Any]) -> bool:
    return settings["bounce.no_to_action"] == "use_cc"


def statuses_of(session: Session, airport_id: str, settings: Mapping[str, Any], now: datetime) -> tuple[str, str]:
    """``(answerStatus, mailingState)`` of one airport, from the same expressions as the lists."""
    row = session.execute(
        select(answer_status_expr(), mailing_state_expr(now, uses_cc(settings)))
        .select_from(OnboardingAirport)
        .join(OnboardingAirportMailing, OnboardingAirportMailing.airport_id == OnboardingAirport.id)
        .where(OnboardingAirport.id == airport_id)
    ).one()
    return row[0], row[1]


def is_paused(mailing: OnboardingAirportMailing, now: datetime) -> bool:
    """DB §8.3, for a loaded row."""
    return mailing.pause_code is not None and (mailing.paused_until is None or mailing.paused_until > now)


def usable_counts(session: Session, airport_id: str) -> dict[str, int]:
    """Usable recipients of the airport by ``mail_role`` (``to``, ``cc``)."""
    rows = session.execute(
        select(OnboardingRecipient.mail_role, func.count())
        .where(OnboardingRecipient.airport_id == airport_id, usable())
        .group_by(OnboardingRecipient.mail_role)
    ).all()
    counts = {"to": 0, "cc": 0}
    counts.update({role: count for role, count in rows})
    return counts


def blockers(
    session: Session,
    airport: OnboardingAirport,
    mailing: OnboardingAirportMailing,
    settings: Mapping[str, Any],
    now: datetime | None = None,
) -> list[tuple[str, datetime | None]]:
    """§4.2 ``blockers``: why nothing would go out now, as ``(code, until)`` in the listed order; empty = would go out
    when due."""
    now = now or clock.utcnow()
    found: list[tuple[str, datetime | None]] = []
    if not settings["mailing.enabled"]:
        found.append(("mailing_disabled", None))
    if not airport.is_active:
        found.append(("inactive", None))
    if not airport.email_contactable:
        found.append(("not_contactable", None))
    if not mailing.auto_mailing_enabled:
        found.append(("auto_off", None))
    if is_paused(mailing, now):
        found.append(("paused", mailing.paused_until))
    counts = usable_counts(session, airport.id)
    if counts["to"] == 0 and not (uses_cc(settings) and counts["cc"] > 0):
        found.append(("no_to_recipient", None))
    if not mailing_rules.in_window_hours(now, settings):
        found.append(("outside_window", mailing_rules.next_window_opening(now, settings)))
    if mailing_rules.is_blackout_date(now, settings):
        found.append(("blackout_date", mailing_rules.next_non_blackout_opening(now, settings)))
    # B26: the §9.6 count -- today's counted addresses + this airport's usable addresses > mailing.daily_limit.
    if (
        mailing_rules.todays_counted_addresses(session, now, settings) + counts["to"] + counts["cc"]
        > settings["mailing.daily_limit"]
    ):
        found.append(("daily_limit_reached", mailing_rules.next_local_midnight(now, settings)))
    if settings["reminders.after_max"] != "keep_reminding":
        cycle = session.scalar(
            select(OnboardingCycle).where(
                OnboardingCycle.airport_id == airport.id, OnboardingCycle.status == "awaiting_answer"
            )
        )
        if cycle is not None and cycle.reminders_sent >= settings["reminders.max_per_cycle"]:
            found.append(("max_reminders_reached", None))
    return found
