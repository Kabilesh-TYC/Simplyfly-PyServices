"""One wait per reminder (B113): ``reminders.schedule_days`` replaces ``reminders.interval_days`` and
``reminders.max_per_cycle``. Data only, in ``core_settings`` (module ``onboarding``); no table changes.

Neither old key stored: nothing to do, the new default ``[2, 1]`` applies. Otherwise the list is the stored interval
(else 7) repeated the stored maximum (else 3) times, so the waits somebody chose stay as they are. A maximum of 0
becomes the empty list (no reminders), except with ``reminders.after_max = 'keep_reminding'``: that reminded without
end, and one entry keeps doing so. The list is stored unless it is the default; the two old rows are deleted. The time
before a cycle is closed, until now the interval too, is 7 days in the code.

Stop the worker first: one still running the old code finds no stored rows and uses its defaults (7 days, 3 reminders).

downgrade() turns a stored list back into its first wait and its length: **different waits are lost**. An empty list
with ``keep_reminding`` also puts ``reminders.after_max`` back to its default (``no_response``), because the old code
would remind without end.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-22

"""

import json
from collections.abc import Sequence
from typing import Any

import uuid_utils
from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INTERVAL = "reminders.interval_days"
MAXIMUM = "reminders.max_per_cycle"
SCHEDULE = "reminders.schedule_days"
AFTER_MAX = "reminders.after_max"
OLD_INTERVAL, OLD_MAXIMUM = 7, 3  # the defaults of the old keys
NEW_DEFAULT = [2, 1]


def _stored() -> dict[str, dict[str, Any]]:
    """The stored reminder rows by key: ``value``, ``created_by``, ``updated_by``."""
    rows = op.get_bind().execute(
        text(
            "SELECT setting_key, value, created_by, updated_by FROM core_settings "
            "WHERE module = 'onboarding' AND setting_key LIKE 'reminders.%'"
        )
    )
    return {
        row.setting_key: {
            "value": json.loads(row.value) if isinstance(row.value, str) else row.value,
            "created_by": row.created_by,
            "updated_by": row.updated_by,
        }
        for row in rows
    }


def _insert(key: str, value: Any, source: dict[str, Any]) -> None:
    op.get_bind().execute(
        text(
            "INSERT INTO core_settings (id, module, setting_key, value, created_by, updated_by) "
            "VALUES (:id, 'onboarding', :key, :value, :created_by, :updated_by)"
        ),
        {
            "id": str(uuid_utils.uuid7()),
            "key": key,
            "value": json.dumps(value),
            "created_by": source["created_by"],
            "updated_by": source["updated_by"],
        },
    )


def _delete(*keys: str) -> None:
    for key in keys:
        op.get_bind().execute(
            text("DELETE FROM core_settings WHERE module = 'onboarding' AND setting_key = :key"), {"key": key}
        )


def _keeps_reminding(stored: dict[str, dict[str, Any]]) -> bool:
    return AFTER_MAX in stored and stored[AFTER_MAX]["value"] == "keep_reminding"


def upgrade() -> None:
    stored = _stored()
    source = stored.get(INTERVAL) or stored.get(MAXIMUM)
    if source is None:
        return
    interval = stored[INTERVAL]["value"] if INTERVAL in stored else OLD_INTERVAL
    maximum = stored[MAXIMUM]["value"] if MAXIMUM in stored else OLD_MAXIMUM
    if maximum == 0 and _keeps_reminding(stored):
        maximum = 1
    schedule = [interval] * maximum
    if schedule != NEW_DEFAULT:
        _insert(SCHEDULE, schedule, source)
    _delete(INTERVAL, MAXIMUM)


def downgrade() -> None:
    stored = _stored()
    source = stored.get(SCHEDULE)
    if source is None:
        return
    schedule = source["value"]
    _insert(INTERVAL, schedule[0] if schedule else OLD_INTERVAL, source)
    _insert(MAXIMUM, len(schedule), source)
    if not schedule and _keeps_reminding(stored):
        _delete(AFTER_MAX)
    _delete(SCHEDULE)
