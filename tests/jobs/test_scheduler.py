"""Scheduler job (PRD API §23.2, §25; B11, B17, D15, B7): steps 1, 2, 2a, 4 and the summary, around
``recalculate_airport`` (step 3, MS2)."""

import logging
from collections.abc import Callable
from datetime import timedelta
from functools import partial

import pytest
from api.conftest import COMPANY
from api.factory import Data
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreJobRun
from pyservices.modules.onboarding.jobs import scheduler
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingCycle, OnboardingEmail

from .conftest import NOW, Clock, _run

ALL_ZERO = dict.fromkeys(scheduler.SUMMARY_KEYS, 0)


def summary(run: CoreJobRun, **counts: int) -> None:
    assert run.status == "succeeded", run.error
    assert run.summary == ALL_ZERO | counts


def change_sets(db_session: Session, airport: OnboardingAirport) -> list[tuple[CoreChangeSet, list[CoreFieldChange]]]:
    sets = db_session.scalars(
        select(CoreChangeSet)
        .where(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport.id)
        .order_by(CoreChangeSet.id)
    ).all()
    return [
        (
            change_set,
            list(
                db_session.scalars(
                    select(CoreFieldChange)
                    .where(CoreFieldChange.change_set_id == change_set.id)
                    .order_by(CoreFieldChange.id)
                )
            ),
        )
        for change_set in sets
    ]


def emails_of(db_session: Session, airport: OnboardingAirport) -> list[OnboardingEmail]:
    return list(
        db_session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.airport_id == airport.id)
            .order_by(OnboardingEmail.sequence_in_cycle, OnboardingEmail.id)
        )
    )


def ready(data: Data, **values) -> OnboardingAirport:
    """A live airport with a usable To recipient; mailing switched on globally."""
    data.setting("mailing.enabled", True)
    airport = data.airport(**values)
    data.recipient(airport)
    return airport


def sent_request(data: Data, airport: OnboardingAirport, sent_days_ago: float, **cycle_values) -> OnboardingCycle:
    cycle = data.cycle(airport, started_at=NOW - timedelta(days=sent_days_ago), **cycle_values)
    sent_at = NOW - timedelta(days=sent_days_ago)
    data.email(airport, cycle, status="sent", sent_at=sent_at, sending_started_at=sent_at)
    return cycle


# --- Step 1 ----------------------------------------------------------------------------------------------------------


def test_step1_expired_dated_pause_ends(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    paused = {"pause_code": "admin", "pause_source": "admin", "pause_reason": "Holiday", "paused_until": NOW}
    airport = data.airport(mailing=paused)
    still = data.airport(mailing=paused | {"paused_until": NOW + timedelta(seconds=1)})
    summary(run_scheduler(), airportsChecked=2, pausesEnded=1)
    mailing = data.mailing(airport)
    assert (mailing.pause_code, mailing.paused_until, mailing.pause_source, mailing.pause_reason) == (None,) * 4
    assert mailing.lock_version == 1  # a system change (DB §8.3)
    assert data.mailing(still).pause_code == "admin"
    [(change_set, changes)] = change_sets(db_session, airport)
    assert (change_set.source, change_set.actor_type, change_set.reason) == ("system", "system", "pause ended")
    assert [c.field for c in changes] == ["pause_code", "paused_until", "pause_source", "pause_reason"]


# --- Step 2 ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("after_max", ["no_response", "pause_airport"])
def test_step2_reminder_limit_closes_the_cycle(
    run_scheduler: Callable, data: Data, db_session: Session, after_max: str
) -> None:
    data.setting("reminders.after_max", after_max)
    airport = ready(data)
    cycle = sent_request(data, airport, 7, reminders_sent=3)
    summary(run_scheduler(), airportsChecked=1, noResponse=1)
    cycle = db_session.get(OnboardingCycle, cycle.id)
    assert (cycle.status, cycle.closed_at) == ("no_response", NOW)
    mailing = data.mailing(airport)
    [(change_set, changes)] = change_sets(db_session, airport)
    assert change_set.source == "system"
    fields = [(c.entity_type, c.field) for c in changes]
    assert fields[:2] == [("onboarding_cycles", "status"), ("onboarding_cycles", "closed_at")]
    if after_max == "pause_airport":
        assert (mailing.pause_code, mailing.pause_source, mailing.paused_until, mailing.pause_reason) == (
            "no_response",
            "system",
            None,
            "No response after reminders",
        )
        assert ("onboarding_airport_mailing", "pause_code") in fields
    else:
        assert mailing.pause_code is None and len(fields) == 2
        # No-response restart: the next request after mailing.no_response_retry_days (60).
        assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=60), "request")


def test_step2_waits_for_the_interval_and_queued_emails(
    run_scheduler: Callable, data: Data, db_session: Session
) -> None:
    early = ready(data)
    early_cycle = sent_request(data, early, 6, reminders_sent=3)
    busy = ready(data)
    busy_cycle = sent_request(data, busy, 8, reminders_sent=3)
    data.email(busy, busy_cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    summary(run_scheduler(), airportsChecked=2)
    assert db_session.get(OnboardingCycle, early_cycle.id).status == "awaiting_answer"
    assert db_session.get(OnboardingCycle, busy_cycle.id).status == "awaiting_answer"


def test_keep_reminding_never_closes(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    data.setting("reminders.after_max", "keep_reminding")
    airport = ready(data)
    cycle = sent_request(data, airport, 7, reminders_sent=5)
    summary(run_scheduler(), airportsChecked=1, remindersQueued=1)
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"


# --- Step 2a ---------------------------------------------------------------------------------------------------------


def test_step2a_request_never_delivered(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    """B17: a cycle whose only request failed is cancelled after 7 days (B113); a new request follows after
    mailing.no_response_retry_days."""
    airport = ready(data)
    cycle = data.cycle(airport, started_at=NOW - timedelta(days=8))
    data.email(airport, cycle, status="failed", failed_at=NOW - timedelta(days=7), last_error="smtp 550")
    summary(run_scheduler(), airportsChecked=1, notDelivered=1)
    cycle = db_session.get(OnboardingCycle, cycle.id)
    assert (cycle.status, cycle.cancel_reason, cycle.closed_at) == ("cancelled", "request not delivered", NOW)
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=60), "request")
    [(change_set, changes)] = change_sets(db_session, airport)
    assert (change_set.source, change_set.reason) == ("system", "cycle cancelled: request not delivered")
    assert [c.field for c in changes] == ["status", "cancel_reason", "closed_at"]


def test_step2a_unknown_counts_from_sending_start(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    airport = ready(data)
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="unknown", sending_started_at=NOW - timedelta(days=6, hours=23))
    summary(run_scheduler(), airportsChecked=1)  # not yet 7 days
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"


def test_step2a_not_when_an_email_is_waiting_or_sent(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    airport = ready(data)
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="failed", failed_at=NOW - timedelta(days=10))
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    run_scheduler()
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"


# --- Step 4 ----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("first_email", "ignore_window"), [("immediately", True), ("next_window", False)])
def test_step4_first_request(
    run_scheduler: Callable, data: Data, db_session: Session, first_email: str, ignore_window: bool
) -> None:
    data.setting("mailing.first_email", first_email)
    airport = ready(data)
    summary(run_scheduler(), airportsChecked=1, cyclesStarted=1)
    [email] = emails_of(db_session, airport)
    cycle = db_session.get(OnboardingCycle, email.cycle_id)
    assert (cycle.cycle_number, cycle.purpose, cycle.status, cycle.started_at) == (
        1,
        "first_request",
        "awaiting_answer",
        NOW,
    )
    assert (email.kind, email.sequence_in_cycle, email.triggered_by, email.triggered_by_user_id) == (
        "request",
        1,
        "system",
        None,
    )
    assert email.settings_snapshot["ignoreWindow"] is ignore_window
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (None, None)
    [(change_set, changes)] = change_sets(db_session, airport)
    assert (change_set.source, change_set.reason) == ("system", "cycle started")
    assert (change_set.related_type, change_set.related_id) == ("email", email.id)
    assert [(c.action, c.field) for c in changes] == [
        ("added", "cycle_number"),
        ("added", "purpose"),
        ("added", "status"),
        ("added", "started_at"),
    ]


def test_step4_revalidation_follows_the_window(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    airport = ready(data)
    data.cycle(airport, status="no_response", closed_at=NOW - timedelta(days=60))  # no-response restart after 60 days
    summary(run_scheduler(), airportsChecked=1, cyclesStarted=1)
    [email] = emails_of(db_session, airport)
    cycle = db_session.get(OnboardingCycle, email.cycle_id)
    assert (cycle.cycle_number, cycle.purpose) == (2, "revalidation")
    assert email.settings_snapshot["ignoreWindow"] is False


def test_late_answer_resets_the_interval(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    airport = ready(data, last_confirmed_at=NOW - timedelta(days=10))
    data.cycle(airport, status="no_response", closed_at=NOW - timedelta(days=70))
    summary(run_scheduler(), airportsChecked=1)
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=50), "request")


def test_step4_reminder(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    data.setting("reminders.schedule_days", [7, 7, 7])
    airport = ready(data)
    cycle = sent_request(data, airport, 7)
    early = ready(data)
    sent_request(data, early, 6)
    summary(run_scheduler(), airportsChecked=2, remindersQueued=1)
    request, reminder = emails_of(db_session, airport)
    assert (reminder.kind, reminder.sequence_in_cycle, reminder.triggered_by) == ("reminder", 2, "system")  # B17
    assert reminder.settings_snapshot["ignoreWindow"] is False
    cycle = db_session.get(OnboardingCycle, cycle.id)
    assert (cycle.reminders_sent, cycle.last_reminder_at, cycle.lock_version) == (1, NOW, 1)
    assert change_sets(db_session, airport) == []  # automatic reminders are not recorded (D15)
    assert len(emails_of(db_session, early)) == 1  # 6 days: not due yet
    assert data.mailing(early).next_send_due_at == NOW + timedelta(days=1)


def test_step4_no_addresses_pauses_the_airport(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    data.setting("mailing.enabled", True)
    airport = data.airport()
    data.recipient(airport, designation="terminal_manager")  # a CC only; no_to_action = pause_airport
    summary(run_scheduler(), airportsChecked=1)
    assert emails_of(db_session, airport) == []
    mailing = data.mailing(airport)
    assert (mailing.pause_code, mailing.pause_source, mailing.pause_reason) == (
        "no_to_recipient",
        "system",
        "No usable To recipient",
    )
    [(change_set, changes)] = change_sets(db_session, airport)
    assert change_set.source == "system" and [c.field for c in changes][0] == "pause_code"


def test_step4_use_cc_sends_to_a_cc(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    data.setting("mailing.enabled", True)
    data.setting("bounce.no_to_action", "use_cc")
    with_cc = data.airport()
    data.recipient(with_cc, designation="terminal_manager")
    nobody = data.airport()
    summary(run_scheduler(), airportsChecked=2, cyclesStarted=1)
    assert len(emails_of(db_session, with_cc)) == 1
    assert data.mailing(nobody).pause_code is None  # use_cc: §8.8 step 2 does nothing


def test_step4_nothing_queued_when_off_or_paused(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    off = data.airport()
    data.recipient(off)
    summary(run_scheduler(), airportsChecked=1)  # mailing.enabled false
    assert emails_of(db_session, off) == []
    assert data.mailing(off).next_send_kind == "request"  # step 3 still ran
    paused = ready(data, mailing={"pause_code": "admin", "pause_source": "admin"})
    run_scheduler()
    assert emails_of(db_session, paused) == []


def test_deleted_airports_are_skipped(run_scheduler: Callable, data: Data, db_session: Session) -> None:
    airport = ready(data, deleted_at=NOW, deleted_by="x")
    summary(run_scheduler())
    assert emails_of(db_session, airport) == []


# --- Step 5, B11, history --------------------------------------------------------------------------------------------


def test_summary_counts(run_scheduler: Callable, data: Data, frozen: Clock) -> None:
    ready(data)  # cycle started
    reminded = ready(data)
    sent_request(data, reminded, 8)  # reminder queued
    closed = ready(data)
    sent_request(data, closed, 8, reminders_sent=3)  # no response
    failed = ready(data)
    cycle = data.cycle(failed)
    data.email(failed, cycle, status="failed", failed_at=NOW - timedelta(days=8))  # not delivered
    data.airport(mailing={"pause_code": "admin", "pause_source": "admin", "paused_until": NOW})  # pause ended
    summary(
        run_scheduler(),
        airportsChecked=5,
        cyclesStarted=1,
        remindersQueued=1,
        noResponse=1,
        notDelivered=1,
        pausesEnded=1,
    )


def test_b11_one_airport_raising_does_not_stop_the_others(
    run_scheduler: Callable,
    data: Data,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    broken = ready(data, mailing={"pause_code": "admin", "pause_source": "admin", "paused_until": NOW})
    fine = ready(data)
    original = scheduler.recalculate_airport

    def recalculate(session, airport_id, **kwargs):
        if airport_id == broken.id:
            raise RuntimeError("boom with a value that must not be logged")
        return original(session, airport_id, **kwargs)

    monkeypatch.setattr(scheduler, "recalculate_airport", recalculate)
    with caplog.at_level(logging.WARNING):
        run = run_scheduler()
    summary(run, airportsChecked=2, cyclesStarted=1, airportsFailed=1)
    assert len(emails_of(db_session, fine)) == 1
    assert data.mailing(broken).pause_code == "admin"  # its step 1 was rolled back with the rest of its work
    assert change_sets(db_session, broken) == []
    [record] = [r for r in caplog.records if r.getMessage() == "scheduler_airport_failed"]
    assert (record.levelno, record.airport_id, record.error) == (logging.WARNING, broken.id, "RuntimeError")
    assert "must not be logged" not in caplog.text


def test_no_field_level_history_for_background_updates(
    run_scheduler: Callable, data: Data, db_session: Session
) -> None:
    ready(data)
    reminded = ready(data)
    sent_request(data, reminded, 8)
    run_scheduler()
    background = ("next_send_due_at", "next_send_kind", "last_sent_at", "reminders_sent", "last_reminder_at")
    count = select(func.count()).select_from(CoreFieldChange).where(CoreFieldChange.field.in_(background))
    assert db_session.scalar(count) == 0


def test_step4_queues_nothing_without_company_details(
    data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """O19: the send stays due and nothing is created until the ONBOARDING_* company details are set."""
    airport = ready(data)
    incomplete = COMPANY.model_copy(update={"contact_phone": None})
    with caplog.at_level(logging.WARNING):
        summary(_run(db_session, "scheduler", partial(scheduler.run, company=incomplete)), airportsChecked=1)
    assert emails_of(db_session, airport) == []
    assert db_session.scalar(select(func.count()).where(OnboardingCycle.airport_id == airport.id)) == 0
    assert any(record.message == "scheduler_company_details_missing" for record in caplog.records)
    summary(_run(db_session, "scheduler", partial(scheduler.run, company=COMPANY)), airportsChecked=1, cyclesStarted=1)


def test_step4_queues_nothing_with_the_zoho_template_and_no_link(
    data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """B74: as O19 — with template.active = zoho the send stays due until zoho_forms.form_url is set."""
    airport = ready(data)
    data.setting("template.active", "zoho")
    with caplog.at_level(logging.WARNING):
        summary(_run(db_session, "scheduler", partial(scheduler.run, company=COMPANY)), airportsChecked=1)
    assert emails_of(db_session, airport) == []
    assert any(record.message == "scheduler_zoho_form_url_missing" for record in caplog.records)
    data.setting("zoho_forms.form_url", "https://forms.zohopublic.in/example/form/Test/formperma/abc")
    summary(_run(db_session, "scheduler", partial(scheduler.run, company=COMPANY)), airportsChecked=1, cyclesStarted=1)
    [email] = emails_of(db_session, airport)
    assert email.template_key == "zoho" and "zohoFormUrl" in email.render_context
