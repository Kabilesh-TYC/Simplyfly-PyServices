"""Models of the history group (PRD API §4.8, §15)."""

import uuid
from typing import Annotated, Any, Literal

from pydantic import Field, model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.answers import MismatchAckInput
from pyservices.modules.onboarding.schemas.common import AirportRef, DateTimeZ, Reason

MAX_FIELD_CHANGES = 50  # §15.5: fieldChangeIds 1-50


class ChangeSetActor(CamelModel):
    type: str
    user_id: str | None
    name: str | None
    role: str | None


class TimelineRef(CamelModel):
    type: str
    id: str
    label: str


class RelatedRef(CamelModel):
    type: str
    id: str


class ActionCounts(CamelModel):
    """B48: the field changes of a change set by action (airport-scoped like ``field_change_count``)."""

    added: int
    changed: int
    removed: int
    viewed: int
    exported: int


class ChangeSetItem(CamelModel):
    id: str
    occurred_at: DateTimeZ
    actor: ChangeSetActor
    source: str
    reason: str | None
    timeline: TimelineRef | None
    related: RelatedRef | None
    restore_of: str | None
    field_change_count: int
    action_counts: ActionCounts
    summary: list[str]  # ≤ 5 lines "<label>: <field> <old> → <new>", sensitive values masked (B26)


class FieldChange(CamelModel):
    id: str
    entity_type: str
    entity_id: str
    entity_label: str | None
    field: str | None
    action: str
    old_value: Any
    new_value: Any
    is_sensitive: bool
    restorable: bool


class ChangeSetDetail(ChangeSetItem):
    field_changes: list[FieldChange]


# --- §15.1a (B127) ----------------------------------------------------------------------------------------------------


class MyWorkItem(CamelModel):
    """One thing the person did: ``what`` is a code ("answers_confirmed"), ``number`` the version confirmed or the
    request started."""

    id: str  # the change set
    occurred_at: DateTimeZ
    what: str
    number: int | None
    reason: str | None
    airport: AirportRef | None
    target: RelatedRef | None  # answer_set, email, inbound_email, import or airport


class MyWorkGroup(CamelModel):
    key: Literal["review", "emails", "replies", "airports"]
    total: int
    items: list[MyWorkItem]  # the newest 100


class MyWork(CamelModel):
    groups: list[MyWorkGroup]


# --- §15.4 ------------------------------------------------------------------------------------------------------------


class FieldChangeReveal(RequestModel):
    which: Literal["old", "new"]


class RevealedValue(CamelModel):
    """``value`` is the shortened text when ``truncated`` (DB §10.6 rule 4)."""

    value: Any
    truncated: bool
    hide_after_seconds: int = 30


# --- §15.5 ------------------------------------------------------------------------------------------------------------


class RestoreRequest(RequestModel):
    """One of ``{fieldChangeIds, expectedLockVersion, reason}`` or ``{entityType, entityId, asOfChangeSetId,
    expectedLockVersion, reason}``; ``bankMismatchAcks`` only for an answer-set restore (§11.9). ``expectedLockVersion``
    is always sent (``null`` only for settings and permission rows, checked by the service)."""

    field_change_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_FIELD_CHANGES)] | None = None
    entity_type: Annotated[str, Field(max_length=50)] | None = None
    entity_id: uuid.UUID | None = None
    as_of_change_set_id: uuid.UUID | None = None
    expected_lock_version: int | None
    reason: Reason
    bank_mismatch_acks: list[MismatchAckInput] | None = None

    @model_validator(mode="after")
    def _one_shape(self) -> "RestoreRequest":
        record = (self.entity_type, self.entity_id, self.as_of_change_set_id)
        if self.field_change_ids is not None:
            if any(value is not None for value in record):
                raise ValueError("send either fieldChangeIds or entityType, entityId and asOfChangeSetId")
            if self.bank_mismatch_acks is not None:
                raise ValueError("bankMismatchAcks only with an answer-set restore")
        elif any(value is None for value in record):
            raise ValueError("send either fieldChangeIds or entityType, entityId and asOfChangeSetId")
        return self


class RestoredField(CamelModel):
    field: str
    current: Any
    restored: Any


class RestorePreview(CamelModel):
    entity_type: str
    entity_id: str
    fields: list[RestoredField]


class RestoreDone(CamelModel):
    change_set_id: str


# --- §15.6 ------------------------------------------------------------------------------------------------------------

BankAccessKind = Literal[
    "bank_reveal",
    "validation_reveal",
    "attachment_download",
    "reply_body",
    "reply_raw",
    "history_reveal",
    "bank_export",
]


class BankAccessItem(CamelModel):
    """Never a value."""

    id: str
    occurred_at: DateTimeZ
    actor: ChangeSetActor
    airport: AirportRef | None
    what: BankAccessKind
    entity_id: str
    field: str | None
    row_count: int | None
