"""The helpers MS2 builds for later milestones (B26): ``recalculate_airport`` (§23.2 step 3, one test per rule),
``reject_answer_set`` (§11.6, B17), the sending-window functions (§4.2, §23.3 step 4b) and ``is_restorable`` (§15.3)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.exceptions import WrongState
from pyservices.core.history import SYSTEM, Actor
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreFieldChange
from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport
from pyservices.modules.onboarding.models import OnboardingAirport
from pyservices.modules.onboarding.services import mailing as window
from pyservices.modules.onboarding.services.answers import reject_answer_set
from pyservices.modules.onboarding.services.restore import is_restorable
from pyservices.modules.onboarding.settings_defs import ONBOARDING_SETTINGS

from .factory import Data, recorder

NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata
DAY = timedelta(days=1)
DEFAULTS = {definition.key: definition.default for definition in ONBOARDING_SETTINGS}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def settings(**values: Any) -> dict[str, Any]:
    return DEFAULTS | {key.replace("__", "."): value for key, value in values.items()}


# --- recalculate_airport (§23.2 step 3) -------------------------------------------------------------------------------


def next_send(data: Data, airport: OnboardingAirport, **values: Any) -> tuple[datetime | None, str | None]:
    recalculate_airport(data.session, airport.id, now=NOW, settings=settings(**values))
    mailing = data.mailing(airport)
    return mailing.next_send_due_at, mailing.next_send_kind


def test_signature_defaults_read_the_stored_settings(data: Data) -> None:
    data.setting("mailing.default_interval_days", 30)
    airport = data.airport(last_confirmed_at=NOW)
    recalculate_airport(data.session, airport.id)
    assert (data.mailing(airport).next_send_due_at, data.mailing(airport).next_send_kind) == (NOW + 30 * DAY, "request")


@pytest.mark.parametrize(
    "airport_values, mailing_values",
    [
        ({"is_active": False}, {}),
        ({"email_contactable": False, "not_contactable_reason": "x"}, {}),
        ({}, {"auto_mailing_enabled": False}),
    ],
)
def test_inactive_not_contactable_or_auto_off_is_null(data: Data, airport_values: dict, mailing_values: dict) -> None:
    airport = data.airport(
        mailing={"next_send_due_at": NOW, "next_send_kind": "request"} | mailing_values, **airport_values
    )
    assert next_send(data, airport) == (None, None)


def test_open_cycle_answer_received_is_null(data: Data) -> None:
    airport = data.airport()
    data.cycle(airport, status="answer_received")
    assert next_send(data, airport) == (None, None)


def test_awaiting_answer_reminder_after_the_last_send(data: Data) -> None:
    airport = data.airport()
    cycle = data.cycle(airport, reminders_sent=1)
    data.email(airport, cycle, status="sent", sent_at=NOW - 10 * DAY)
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="sent", sent_at=NOW - 3 * DAY)
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=3, status="failed")
    # The failed one has no failed_at: the last one that ended + the second wait.
    assert next_send(data, airport, reminders__schedule_days=[7, 5]) == (NOW + 2 * DAY, "reminder")


def test_awaiting_answer_reminders_disabled_is_null(data: Data) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="sent", sent_at=NOW)
    assert next_send(data, airport, reminders__enabled=False) == (None, None)


@pytest.mark.parametrize("status", ["queued", "sending"])
def test_awaiting_answer_with_an_email_queued_or_sending_is_null(data: Data, status: str) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="sent", sent_at=NOW - 10 * DAY)
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status=status)
    assert next_send(data, airport) == (None, None)


def test_awaiting_answer_nothing_sent_yet_is_null(data: Data) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="failed")
    assert next_send(data, airport) == (None, None)


def test_awaiting_answer_reminder_limit(data: Data) -> None:
    airport = data.airport()
    cycle = data.cycle(airport, reminders_sent=3)
    data.email(airport, cycle, status="sent", sent_at=NOW - DAY)
    assert next_send(data, airport) == (None, None)  # after_max no_response, 2 reminders
    assert next_send(data, airport, reminders__after_max="keep_reminding") == (NOW, "reminder")  # the last wait, 1


def test_rule_1_anchor_confirmed_after_the_newest_cycle(data: Data) -> None:
    airport = data.airport(last_confirmed_at=NOW - 5 * DAY)
    data.cycle(airport, status="closed", closed_at=NOW - 6 * DAY)
    assert next_send(data, airport, mailing__default_interval_days=100) == (NOW + 95 * DAY, "request")


def test_rule_1_confirmed_without_any_cycle_and_the_override(data: Data) -> None:
    airport = data.airport(last_confirmed_at=NOW - 5 * DAY, mailing={"interval_days_override": 10})
    assert next_send(data, airport) == (NOW + 5 * DAY, "request")


def test_rule_2_no_cycle_never_confirmed_is_now(data: Data) -> None:
    airport = data.airport()
    assert next_send(data, airport) == (NOW, "request")


def test_rule_2_no_cycle_anchor_last_sent_uses_the_confirmation(data: Data) -> None:
    airport = data.airport(last_confirmed_at=NOW - DAY)
    assert next_send(data, airport, mailing__cycle_anchor="last_sent") == (NOW + 59 * DAY, "request")


def test_rule_3_closed_anchor_last_sent(data: Data) -> None:
    airport = data.airport(last_confirmed_at=NOW - 2 * DAY)
    cycle = data.cycle(airport, status="closed", closed_at=NOW - 2 * DAY)
    data.email(airport, cycle, status="sent", sent_at=NOW - 20 * DAY)
    assert next_send(data, airport, mailing__cycle_anchor="last_sent") == (NOW + 40 * DAY, "request")


def test_rule_3_closed_anchor_confirmed(data: Data) -> None:
    # Confirmed before the cycle closed (rule 1 does not apply): closed_at + I.
    airport = data.airport(last_confirmed_at=NOW - 30 * DAY)
    data.cycle(airport, status="closed", closed_at=NOW - 2 * DAY)
    assert next_send(data, airport) == (NOW + 58 * DAY, "request")


def test_rule_4_cancelled(data: Data) -> None:
    airport = data.airport()
    data.cycle(airport, status="cancelled", closed_at=NOW - DAY, cancel_reason="wrong contact")
    assert next_send(data, airport) == (NOW + 59 * DAY, "request")


def test_rule_4_cancelled_request_not_delivered(data: Data) -> None:
    airport = data.airport()
    data.cycle(airport, status="cancelled", closed_at=NOW - DAY, cancel_reason="request not delivered")
    assert next_send(data, airport) == (NOW + 59 * DAY, "request")  # mailing.no_response_retry_days (60)


def test_rule_4_no_response(data: Data) -> None:
    airport = data.airport()
    data.cycle(airport, status="closed", closed_at=NOW - 300 * DAY)
    data.cycle(airport, status="no_response", closed_at=NOW - DAY)
    assert next_send(data, airport, mailing__no_response_retry_days=30) == (NOW + 29 * DAY, "request")


def test_no_lock_version_and_no_history(data: Data) -> None:
    airport = data.airport()
    next_send(data, airport)
    mailing = data.mailing(airport)
    assert mailing.lock_version == 1
    assert data.change_sets(airport.id) == []


# --- reject_answer_set (§11.6, B17) -----------------------------------------------------------------------------------


def test_reject_returns_the_cycle_to_awaiting_answer(data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VABB")
    cycle = data.cycle(airport, status="answer_received")
    answer_set = data.answer_set(airport, cycle_id=cycle.id)
    kept = data.attachment(answer_set)
    changes = recorder(db_session, Actor(type="admin", user_id="u-1", name="A"), airport.id, source="review_rejected")
    reject_answer_set(answer_set, "Wrong airport", "u-1", changes)
    db_session.refresh(kept)
    assert (answer_set.status, answer_set.review_note, answer_set.reviewed_by_user_id) == (
        "rejected",
        "Wrong airport",
        "u-1",
    )
    assert answer_set.reviewed_at == NOW
    assert cycle.status == "awaiting_answer"
    assert kept.delete_after == NOW + timedelta(days=180)
    recorded = [(c.entity_type, c.field, c.old_value, c.new_value) for c in data.field_changes(changes.change_set_id)]
    assert recorded == [
        ("onboarding_answer_sets", "status", "needs_review", "rejected"),
        ("onboarding_answer_sets", "review_note", None, "Wrong airport"),
        ("onboarding_answer_sets", "reviewed_by_user_id", None, "u-1"),
        ("onboarding_cycles", "status", "answer_received", "awaiting_answer"),
    ]


def test_reject_keeps_answer_received_while_another_set_waits(data: Data, db_session: Session) -> None:
    airport = data.airport()
    cycle = data.cycle(airport, status="answer_received")
    first = data.answer_set(airport, cycle_id=cycle.id)
    data.answer_set(airport, cycle_id=cycle.id)
    reject_answer_set(first, "Duplicate", None, recorder(db_session, SYSTEM, airport.id, source="system"))
    assert (first.status, first.reviewed_by_user_id) == ("rejected", None)
    assert cycle.status == "answer_received"


def test_reject_leaves_other_cycle_states_alone(data: Data, db_session: Session) -> None:
    airport = data.airport()
    cycle = data.cycle(airport, status="closed")
    answer_set = data.answer_set(airport, cycle_id=cycle.id)
    reject_answer_set(answer_set, "Late", None, recorder(db_session, SYSTEM, airport.id, source="system"))
    assert cycle.status == "closed"


def test_reject_only_needs_review(data: Data, db_session: Session) -> None:
    airport = data.airport()
    answer_set = data.answer_set(airport, status="rejected")
    with pytest.raises(WrongState):
        reject_answer_set(answer_set, "x", None, recorder(db_session, SYSTEM, airport.id, source="system"))


# --- Sending window (§23.3 step 4b) and the daily count (§9.6) --------------------------------------------------------


@pytest.mark.parametrize(
    "moment, open_",
    [
        (datetime(2026, 10, 7, 4, 29, tzinfo=UTC), False),  # 09:59 IST
        (datetime(2026, 10, 7, 4, 30, tzinfo=UTC), True),  # 10:00 IST: start included
        (datetime(2026, 10, 7, 11, 29, tzinfo=UTC), True),  # 16:59 IST
        (datetime(2026, 10, 7, 11, 30, tzinfo=UTC), False),  # 17:00 IST: end excluded
        (datetime(2026, 10, 10, 6, 30, tzinfo=UTC), False),  # Saturday
    ],
)
def test_window_open(moment: datetime, open_: bool) -> None:
    assert window.window_open(moment, settings()) is open_
    assert window.in_window_hours(moment, settings()) is open_


def test_window_blackout_and_next_openings() -> None:
    blackout = settings(mailing__blackout_dates=["2026-10-07", "2026-10-09"])
    assert window.in_window_hours(NOW, blackout) and not window.window_open(NOW, blackout)
    assert window.is_blackout_date(NOW, blackout)
    assert window.next_window_opening(NOW, blackout) == NOW  # open now, blackout dates not considered
    # Thursday 10:00 IST is the next opening on a date that is not a blackout date.
    assert window.next_non_blackout_opening(NOW, blackout) == datetime(2026, 10, 8, 4, 30, tzinfo=UTC)
    friday_evening = datetime(2026, 10, 9, 12, 0, tzinfo=UTC)
    assert window.next_window_opening(friday_evening, settings()) == datetime(2026, 10, 12, 4, 30, tzinfo=UTC)
    early = datetime(2026, 10, 7, 1, 0, tzinfo=UTC)  # 06:30 IST
    assert window.next_window_opening(early, settings()) == datetime(2026, 10, 7, 4, 30, tzinfo=UTC)


def test_window_uses_mailing_timezone() -> None:
    london = settings(mailing__timezone="Europe/London")
    assert not window.window_open(NOW, london)  # 07:30 in London
    assert window.next_window_opening(NOW, london) == datetime(2026, 10, 7, 9, 0, tzinfo=UTC)
    assert window.next_local_midnight(NOW, london) == datetime(2026, 10, 7, 23, 0, tzinfo=UTC)
    assert window.next_local_midnight(NOW, settings()) == datetime(2026, 10, 7, 18, 30, tzinfo=UTC)


def test_todays_counted_addresses(data: Data) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    for status, started in (
        ("sent", NOW - timedelta(hours=1)),
        ("sending", NOW),
        ("unknown", NOW - timedelta(hours=11, minutes=59)),  # 00:01 IST today
        ("failed", NOW),  # not counted
        ("sent", NOW - timedelta(hours=12, minutes=1)),  # 23:59 IST yesterday: not counted
    ):
        email = data.email(airport, cycle, kind="reminder", status=status, sending_started_at=started)
        data.email_recipient(email, "to")
        data.email_recipient(email, "cc")
    assert window.todays_counted_addresses(data.session, NOW, settings()) == 6


# --- is_restorable (§15.3, B26) ---------------------------------------------------------------------------------------


def change(entity_type: str, field: str | None, action: str = "changed", old: Any = None) -> CoreFieldChange:
    return CoreFieldChange(
        id=new_id(), entity_type=entity_type, entity_id=new_id(), field=field, action=action, old_value=old
    )


@pytest.mark.parametrize("action", ["changed", "added", "removed"])
@pytest.mark.parametrize("entity_type", ["core_settings", "core_admin_permissions", "core_permission_defaults"])
def test_settings_and_permission_rows_any_action(entity_type: str, action: str) -> None:
    state = {"id": "row"} if entity_type == "core_admin_permissions" else None  # the override row exists
    assert is_restorable(change(entity_type, "onboarding.view", action), state, truncated=False)


@pytest.mark.parametrize("action", ["changed", "added", "removed"])
def test_override_row_gone_not_restorable(action: str) -> None:
    """B42: the admin of an override is known only from its row."""
    assert not is_restorable(change("core_admin_permissions", "onboarding.view", action), None, truncated=False)


@pytest.mark.parametrize(
    "row, state, truncated",
    [
        (change("core_settings", "mailing.enabled"), None, True),  # truncated: never
        (change("core_superadmins", "active"), None, False),
        (change("onboarding_answer_sets", "answers.ppr_mandatory"), None, False),
        (change("onboarding_airports", "name", "viewed"), None, False),
        (change("onboarding_airports", None, "exported"), None, False),
        (change("onboarding_airports", "name", "added"), None, False),
        (change("onboarding_recipients", "name", "removed"), None, False),
        (change("onboarding_airports", "icao_code"), {"iata_code": None}, False),
        (change("onboarding_airports", "deleted_by"), {"iata_code": None}, False),
        (change("onboarding_recipients", "email"), {}, False),
        (change("onboarding_recipients", "deleted_at"), {}, False),
        (change("onboarding_airports", "iata_code", old="BOM"), None, False),  # the record no longer exists
        (change("onboarding_airport_mailing", "next_send_due_at"), {}, False),  # a scheduler field
        # B27: only the fields a person edits; columns written by confirm, import or bounces are not restorable.
        (change("onboarding_airports", "current_answer_set_id"), {"iata_code": None}, False),
        (change("onboarding_recipients", "bounced_at"), {}, False),
    ],
)
def test_not_restorable(row: CoreFieldChange, state: dict | None, truncated: bool) -> None:
    assert not is_restorable(row, state, truncated=truncated)


@pytest.mark.parametrize(
    "row, state",
    [
        (change("onboarding_airports", "is_active"), {}),
        (change("onboarding_airports", "iata_code", old="BOM"), {"iata_code": None}),
        (change("onboarding_recipients", "mail_role"), {}),
        (change("onboarding_airport_mailing", "interval_days_override"), {}),
        (change("onboarding_airport_mailing", "reminder_days_override"), {}),
        (change("onboarding_airport_mailing", "paused_until"), {}),
    ],
)
def test_restorable(row: CoreFieldChange, state: dict) -> None:
    assert is_restorable(row, state, truncated=False)
