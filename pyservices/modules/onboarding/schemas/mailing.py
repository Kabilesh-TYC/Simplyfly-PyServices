"""Models of the airport mailing and cycles group (PRD API §4.3, §4.4, §9)."""

from typing import Annotated

from pydantic import Field

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import Cycle, EmailListItem, LocalDate, Reason, ShortReason

IntervalDays = Annotated[int, Field(ge=1, le=730)]
ReminderDays = Annotated[list[Annotated[int, Field(ge=1, le=90)]], Field(max_length=10)]  # as reminders.schedule_days


class MailingUpdate(RequestModel):
    """§9.2: only the keys that are sent change; ``intervalDaysOverride: null`` and
    ``reminderDaysOverride: null`` (B116) remove the override, ``nextSendOn: null`` a picked day (B114)."""

    auto_mailing_enabled: bool = None  # type: ignore[assignment]  # optional, but never null when sent
    interval_days_override: IntervalDays | None = None
    reminder_days_override: ReminderDays | None = None  # B116
    next_send_on: LocalDate | None = None  # B114: the day of the next email, once
    lock_version: int
    reason: Reason | None = None


class MailingPause(RequestModel):
    """§9.3: ``until`` (a local date after today) or null = until resumed."""

    until: LocalDate | None
    reason: ShortReason  # copied into pause_reason
    lock_version: int


class MailingResume(RequestModel):
    lock_version: int
    reason: Reason | None = None


class CycleCancel(RequestModel):
    reason: ShortReason  # copied into cancel_reason
    lock_version: int


class CycleList(CamelModel):
    items: list[Cycle]


class CycleDetail(Cycle):
    emails: list[EmailListItem]  # oldest first


class CycleStart(RequestModel):
    """§9.6."""

    reason: Reason


class CycleStarted(CamelModel):
    """202 of §9.6."""

    cycle_id: str
    email_id: str


class ReminderRequest(RequestModel):
    """§9.8."""

    reason: Reason | None = None
