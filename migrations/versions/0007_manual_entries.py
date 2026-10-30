"""Answers entered by a person on the hosted form (PRD database v2.3.14 §8.18; B89).

New table ``onboarding_manual_entries``: one single-use link per opening of the hosted form from the airport page.
The link's token is stored only as its SHA-256 hash; the row keeps who opened it, the airport's current answer set at
that moment (the submission must still be based on it), the reply it was typed from, and the answer set it created.

downgrade() refuses while the table has rows (the links and their record of who entered what would be lost);
otherwise it drops the table.

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-29

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ENTRIES_TABLE = """CREATE TABLE onboarding_manual_entries (
  id                      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  airport_id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  token_hash              BINARY(32)     NOT NULL,
  user_id                 VARCHAR(255)   NOT NULL,
  based_on_answer_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  inbound_email_id        CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  expires_at              DATETIME(6)    NOT NULL,
  used_at                 DATETIME(6)    NULL,
  answer_set_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_manual_entries_token (token_hash),
  KEY ix_onboarding_manual_entries_airport (airport_id, created_at),
  KEY ix_onboarding_manual_entries_based_on (based_on_answer_set_id, airport_id),
  KEY ix_onboarding_manual_entries_inbound (inbound_email_id),
  KEY ix_onboarding_manual_entries_answer_set (answer_set_id, airport_id),
  CONSTRAINT fk_ome_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_ome_based_on FOREIGN KEY (based_on_answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT fk_ome_inbound FOREIGN KEY (inbound_email_id) REFERENCES onboarding_inbound_emails (id),
  CONSTRAINT fk_ome_answer_set FOREIGN KEY (answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT ck_ome_used_iff_answer_set CHECK ((used_at IS NULL) = (answer_set_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""


def upgrade() -> None:
    op.execute(ENTRIES_TABLE)


def downgrade() -> None:
    if op.get_bind().execute(text("SELECT EXISTS (SELECT 1 FROM onboarding_manual_entries)")).scalar():
        raise RuntimeError("manual entry links exist; remove them first")
    op.execute("DROP TABLE onboarding_manual_entries")
