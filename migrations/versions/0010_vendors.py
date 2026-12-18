"""Third-party vendors on the airport page (B107): ``onboarding_vendors``.

A new table, nothing existing changes. Each row is a ground handler, caterer or MRO that SimplyFly uses at an airport;
the airport did not approve it and has no tie to it. It is entered by people on the airport page only and is never
part of an answer set, the questionnaire, the forms or the emails. Removed rows are deleted; the change history keeps
them.

downgrade() refuses while ``onboarding_vendors`` has rows (they would be lost); otherwise it drops the table.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-18

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VENDORS_TABLE = """CREATE TABLE onboarding_vendors (
  id                 CHAR(36) CHARACTER SET ascii COLLATE ascii_bin       NOT NULL,
  airport_id         CHAR(36) CHARACTER SET ascii COLLATE ascii_bin       NOT NULL,
  category           VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  organization_name  VARCHAR(200)  NOT NULL,
  contact_person     VARCHAR(150)  NULL,
  email              VARCHAR(254) CHARACTER SET ascii  NULL,
  phone              VARCHAR(20)   NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  KEY ix_onboarding_vendors_airport (airport_id, category),
  CONSTRAINT fk_ove_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT ck_ove_category CHECK (category IN ('gha','catering','mro')),
  CONSTRAINT ck_ove_email_or_phone CHECK (email IS NOT NULL OR phone IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""


def upgrade() -> None:
    op.execute(VENDORS_TABLE)


def downgrade() -> None:
    if op.get_bind().execute(text("SELECT EXISTS (SELECT 1 FROM onboarding_vendors)")).scalar():
        raise RuntimeError("third-party vendors exist; remove them first")
    op.execute("DROP TABLE onboarding_vendors")
