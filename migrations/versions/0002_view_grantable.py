"""`view` becomes grantable: drop the two CHECKs that kept it always on (PRD database v2.3.4 §7.2, §7.3, §12; B44).

downgrade() first deletes the ``onboarding.view`` rows with ``allowed = FALSE`` (they would violate the restored
CHECKs), then adds both constraints back exactly as ``0001_initial`` created them.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-09

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, constraint) — the CHECK text is the one of 0001_initial.
VIEW_CHECKS = (
    ("core_permission_defaults", "ck_cpd_view_always_on"),
    ("core_admin_permissions", "ck_cap_view_always_on"),
)
VIEW_CHECK = "CHECK (NOT (permission_key = 'onboarding.view' AND allowed = FALSE))"


def upgrade() -> None:
    for table, constraint in VIEW_CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CHECK {constraint}")


def downgrade() -> None:
    for table, _ in VIEW_CHECKS:
        op.execute(f"DELETE FROM {table} WHERE permission_key = 'onboarding.view' AND allowed = FALSE")
    for table, constraint in VIEW_CHECKS:
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {VIEW_CHECK}")
