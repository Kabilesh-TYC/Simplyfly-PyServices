"""Follow-ups on answers (PRD API §11.10-§11.13, B75)."""

import re
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, field_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import EmailListItem, Reason

FOLLOWUP_PROBLEMS = ("not_answered", "invalid_format", "unclear", "file_missing")
MAX_ITEMS = 30
NOTE_MAX = 500
# §11.10: the note is stored in render_context (JSON) and mailed, so it must not hold bank details (D1): an IFSC or a
# run of 9 or more digits (spaces and dashes between them allowed) is refused.
_BANKISH_RE = re.compile(r"[A-Za-z]{4}0[A-Za-z0-9]{6}|\d(?:[ -]?\d){8,}")


class FollowupItem(RequestModel):
    question_key: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    position: Annotated[int, Field(ge=1)] | None = None
    problem: Literal["not_answered", "invalid_format", "unclear", "file_missing"]


class FollowupCreate(RequestModel):
    """§11.10: 1-30 questions; the note at most 500 characters, trimmed, empty = none."""

    items: Annotated[list[FollowupItem], Field(min_length=1, max_length=MAX_ITEMS)]
    note: Annotated[str, StringConstraints(max_length=NOTE_MAX)] | None = None
    reason: Reason | None = None

    @field_validator("note")
    @classmethod
    def _trimmed(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if _BANKISH_RE.search(value):
            raise ValueError("the note must not contain bank details (an IFSC or a long number)")
        return value.strip() or None


class PlannedAddresses(CamelModel):
    """§11.11: where a follow-up not sent yet would go now (§23.3 step 4c)."""

    to: list[str]
    cc: list[str]


class FollowupListItem(EmailListItem):
    """§11.11: ``EmailListItem`` + ``plannedAddresses`` while ``awaiting_approval`` or ``queued`` (else null)."""

    planned_addresses: PlannedAddresses | None


class FollowupItems(CamelModel):
    """§11.11: the set's follow-ups, newest first."""

    items: list[FollowupListItem]
