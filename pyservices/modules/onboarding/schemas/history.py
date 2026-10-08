"""Models of the history group (PRD API §4.8, §15.1-§15.3)."""

from typing import Any

from pyservices.core.http import CamelModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ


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
