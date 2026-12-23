"""Shared schemas (PRD API §3.1, §3.8, §4.1, §4.3, §4.4) and the request field types used by several routers."""

from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, PlainSerializer, StringConstraints

from pyservices.core import clock
from pyservices.core.http import CamelModel

# --- Output types --------------------------------------------------------------------------------------------------

# DateTime = "2026-10-05T06:12:00.123Z" (clock.iso_z, §0 rule 5).
DateTimeZ = Annotated[datetime, PlainSerializer(clock.iso_z, return_type=str)]


class UserRef(CamelModel):
    """§3.8: ``name`` = ``NodeAdminDirectory.lookup_any(userId).display_name``, null if not found."""

    user_id: str
    name: str | None


class AirportRef(CamelModel):
    id: str
    icao_code: str
    name: str


class RecipientCounts(CamelModel):
    to: int
    cc: int
    bounced: int


class Blocker(CamelModel):
    code: str
    until: DateTimeZ | None


class AirportMailing(CamelModel):
    auto_mailing_enabled: bool
    interval_days_override: int | None
    effective_interval_days: int
    reminder_days_override: list[int] | None  # B116: the airport's own reminders; None = reminders.schedule_days
    reminder_days_default: list[int]
    reminders_sent_at: list[DateTimeZ | None]  # of the request awaiting an answer; None = not sent
    reminders_count_from: DateTimeZ | None  # the next reminder's days count from here
    paused_until: DateTimeZ | None
    pause_code: str | None
    pause_reason: str | None
    pause_source: Literal["admin", "system"] | None
    next_send_due_at: DateTimeZ | None
    next_send_kind: str | None
    next_send_manual: bool  # B114: the day was picked by a person
    sending_days: list[str]  # mailing.window_days and mailing.blackout_dates: the days that can be picked
    days_off: list[str]
    last_sent_at: DateTimeZ | None
    state: str
    blockers: list[Blocker]
    lock_version: int


class Cycle(CamelModel):
    id: str
    airport_id: str
    cycle_number: int
    purpose: Literal["first_request", "revalidation"]
    status: Literal["awaiting_answer", "answer_received", "closed", "no_response", "cancelled"]
    started_at: DateTimeZ
    closed_at: DateTimeZ | None
    reminders_sent: int
    last_reminder_at: DateTimeZ | None
    closing_answer_set_id: str | None
    cancel_reason: str | None
    email_count: int
    lock_version: int


class TriggeredBy(CamelModel):
    type: Literal["system", "admin"]
    user: UserRef | None


class EmailListItem(CamelModel):
    id: str
    airport: AirportRef
    cycle_id: str | None
    answer_set_id: str | None
    kind: Literal["request", "reminder", "bank_validation_notice", "forward", "answers_followup"]
    sequence_in_cycle: int | None
    status: str
    subject: str
    template_key: str
    template_version: str
    triggered_by: TriggeredBy
    queued_at: DateTimeZ | None
    sent_at: DateTimeZ | None
    failed_at: DateTimeZ | None
    attempt_count: int
    recipients: RecipientCounts  # to / cc = rows written; bounced = rows with bounced_at
    created_at: DateTimeZ


# --- Request field types (§3.1) ------------------------------------------------------------------------------------

# Reason rule: 1-2000 characters; reasons copied into 255-character columns: at most 255.
Reason = Annotated[str, StringConstraints(min_length=1, max_length=2000)]
ShortReason = Annotated[str, StringConstraints(min_length=1, max_length=255)]
Phone = Annotated[str, StringConstraints(pattern=r"^\+?[0-9 ()\-]{6,19}$", max_length=20)]


def _local_date(value: str) -> date:
    return clock.parse_local_date(value)  # ValueError("expected a date as YYYY-MM-DD"), never the input


# Date = "YYYY-MM-DD", that local date in the zone of setting mailing.timezone (§0 rule 5).
LocalDate = Annotated[str, AfterValidator(_local_date)]


def with_key(data: Any, alias: str, name: str) -> Any:
    """For a ``mode="before"`` model validator: adds ``alias: null`` when the client sent neither the alias nor the
    field name, so the field's own validator runs and its 422 names the field by its camelCase alias (a field validated
    only through ``validate_default`` is reported under its Python name)."""
    if isinstance(data, dict) and alias not in data and name not in data:
        return {**data, alias: None}
    return data
