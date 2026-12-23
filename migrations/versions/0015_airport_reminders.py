"""``onboarding_airport_mailing.reminder_days_override`` (B116): the airport's own reminder waits, in place of the
setting ``reminders.schedule_days``; NULL = the setting.

downgrade() drops the column: every airport follows the setting again.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-23

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0015"
down_revision: str | Sequence[str] | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE onboarding_airport_mailing "
        "ADD COLUMN reminder_days_override JSON NULL AFTER interval_days_override"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE onboarding_airport_mailing DROP COLUMN reminder_days_override")
