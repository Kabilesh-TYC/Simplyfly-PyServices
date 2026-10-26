"""A cheque per bank account (PRD database v2.3.13 §8.15; B78).

New column ``onboarding_attachments.bank_position``: for an attachment of a bank question (4.1-4.3), the position of
the account it belongs to (1-3, 1-10 for ``other_agency_fees``), else NULL; ``ck_oat_bank_position``.

downgrade() drops the CHECK and the column (the positions are lost; the attachments stay on their question).

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-26

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMN = "bank_position SMALLINT NULL AFTER question_key"
CHECK = (
    "CHECK (bank_position IS NULL OR (bank_position BETWEEN 1 AND 10 AND question_key IS NOT NULL AND "
    "question_key IN ('bank_aai_ans','bank_landing_parking_housing','other_agency_fees') AND "
    "(question_key = 'other_agency_fees' OR bank_position <= 3)))"
)


def upgrade() -> None:
    op.execute(f"ALTER TABLE onboarding_attachments ADD COLUMN {COLUMN}")
    op.execute(f"ALTER TABLE onboarding_attachments ADD CONSTRAINT ck_oat_bank_position {CHECK}")


def downgrade() -> None:
    op.execute("ALTER TABLE onboarding_attachments DROP CHECK ck_oat_bank_position")
    op.execute("ALTER TABLE onboarding_attachments DROP COLUMN bank_position")
