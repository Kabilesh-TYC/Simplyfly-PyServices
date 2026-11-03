"""Answers entered by a person for the request the airport did not answer (PRD database v2.3.15 §8.18; B90).

New column ``onboarding_manual_entries.cycle_id``: the cycle awaiting the airport's answer that the entry answers
(the airport answered by phone, letter or in a meeting); the saved set is linked to it and closes it. A link is
typed from a reply or answers a cycle, not both (``ck_ome_one_source``).

downgrade() drops the CHECK, the key and the column (the answer sets keep their cycle).

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-30

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ALTER = """ALTER TABLE onboarding_manual_entries
  ADD COLUMN cycle_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL AFTER inbound_email_id,
  ADD KEY ix_onboarding_manual_entries_cycle (cycle_id, airport_id),
  ADD CONSTRAINT fk_ome_cycle FOREIGN KEY (cycle_id, airport_id) REFERENCES onboarding_cycles (id, airport_id),
  ADD CONSTRAINT ck_ome_one_source CHECK (inbound_email_id IS NULL OR cycle_id IS NULL)"""


def upgrade() -> None:
    op.execute(ALTER)


def downgrade() -> None:
    op.execute("ALTER TABLE onboarding_manual_entries DROP CHECK ck_ome_one_source, DROP FOREIGN KEY fk_ome_cycle")
    op.execute(
        "ALTER TABLE onboarding_manual_entries DROP KEY ix_onboarding_manual_entries_cycle, DROP COLUMN cycle_id"
    )
