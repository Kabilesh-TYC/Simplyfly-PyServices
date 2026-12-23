"""``onboarding_airport_mailing.next_send_manual`` (B114): ``next_send_due_at`` was picked by a person, so the
scheduler keeps it instead of working it out again.

downgrade() drops the column: picked days become automatic again on the scheduler's next run.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-22

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE onboarding_airport_mailing "
        "ADD COLUMN next_send_manual TINYINT(1) NOT NULL DEFAULT 0 AFTER next_send_kind"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE onboarding_airport_mailing DROP COLUMN next_send_manual")
