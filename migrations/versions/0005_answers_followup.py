"""Follow-up on answers (PRD database v2.3.11 §8.6; B75).

New value: ``onboarding_emails.kind`` ``answers_followup`` — like a bank notice it has no cycle, belongs to its answer
set and may wait in ``awaiting_approval`` or end ``discarded``.

downgrade() refuses while such an email exists (the restored CHECKs would be violated); otherwise it adds back the
CHECKs exactly as they were before (``ck_oe_kind`` as ``0003_forwarding`` made it, the others as ``0001_initial``).

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-20

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (constraint, CHECK text before 0005, CHECK text of 0005) on onboarding_emails
CHECKS = (
    (
        "ck_oe_kind",
        "CHECK (kind IN ('request','reminder','bank_validation_notice','forward'))",
        "CHECK (kind IN ('request','reminder','bank_validation_notice','forward','answers_followup'))",
    ),
    (
        "ck_oe_cycle_required",
        "CHECK (kind = 'bank_validation_notice' OR cycle_id IS NOT NULL)",
        "CHECK (kind IN ('bank_validation_notice','answers_followup') OR cycle_id IS NOT NULL)",
    ),
    (
        "ck_oe_notice_answer_set",
        "CHECK (kind <> 'bank_validation_notice' OR answer_set_id IS NOT NULL)",
        "CHECK (kind NOT IN ('bank_validation_notice','answers_followup') OR answer_set_id IS NOT NULL)",
    ),
    (
        "ck_oe_notice_only_status",
        "CHECK (status NOT IN ('awaiting_approval','discarded') OR kind = 'bank_validation_notice')",
        "CHECK (status NOT IN ('awaiting_approval','discarded') OR kind IN ('bank_validation_notice','answers_followup'))",
    ),
)
IN_USE = "SELECT EXISTS (SELECT 1 FROM onboarding_emails WHERE kind = 'answers_followup')"


def upgrade() -> None:
    for constraint, _, new in CHECKS:
        op.execute(f"ALTER TABLE onboarding_emails DROP CHECK {constraint}")
        op.execute(f"ALTER TABLE onboarding_emails ADD CONSTRAINT {constraint} {new}")


def downgrade() -> None:
    if op.get_bind().execute(text(IN_USE)).scalar():
        raise RuntimeError("answers follow-up emails exist; remove them first")
    for constraint, old, _ in CHECKS:
        op.execute(f"ALTER TABLE onboarding_emails DROP CHECK {constraint}")
        op.execute(f"ALTER TABLE onboarding_emails ADD CONSTRAINT {constraint} {old}")
