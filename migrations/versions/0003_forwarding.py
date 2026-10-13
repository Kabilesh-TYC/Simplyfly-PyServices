"""Forward to a colleague (PRD database v2.3.8 §8.4, §8.6, §8.8; B66).

New values: ``onboarding_emails.kind`` ``forward`` (with ``forward_recipient_id`` / ``forward_inbound_email_id``),
``onboarding_inbound_emails.kind`` ``forward_request`` (with ``forward_result``) and ``onboarding_recipients.source``
``forwarded`` (with ``source_inbound_email_id``). The new columns are placed where the models declare them.

downgrade() refuses while a row uses one of the new values (it would violate the restored CHECKs); otherwise it
removes the keys, the CHECKs and the columns and adds back the CHECKs exactly as ``0001_initial`` created them.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-13

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ID = "CHAR(36) CHARACTER SET ascii COLLATE ascii_bin"

# (table, constraint, CHECK text of 0001_initial, CHECK text of 0003)
CHECKS = (
    (
        "onboarding_recipients",
        "ck_orc_source",
        "CHECK (source IN ('excel_import','manual'))",
        "CHECK (source IN ('excel_import','manual','forwarded'))",
    ),
    (
        "onboarding_emails",
        "ck_oe_kind",
        "CHECK (kind IN ('request','reminder','bank_validation_notice'))",
        "CHECK (kind IN ('request','reminder','bank_validation_notice','forward'))",
    ),
    (
        "onboarding_inbound_emails",
        "ck_oie_kind",
        "CHECK (kind IN ('reply','auto_reply','bounce','other'))",
        "CHECK (kind IN ('reply','auto_reply','bounce','other','forward_request'))",
    ),
)
NEW_CHECKS = (
    (
        "onboarding_recipients",
        "ck_orc_forwarded_inbound",
        "CHECK (source <> 'forwarded' OR source_inbound_email_id IS NOT NULL)",
    ),
    (
        "onboarding_emails",
        "ck_oe_forward",
        "CHECK ((kind = 'forward') = (forward_recipient_id IS NOT NULL AND forward_inbound_email_id IS NOT NULL))",
    ),
)
COLUMNS = (
    f"ALTER TABLE onboarding_recipients ADD COLUMN source_inbound_email_id {ID} NULL AFTER source_import_id, "
    "ADD KEY ix_onboarding_recipients_source_inbound (source_inbound_email_id)",
    f"ALTER TABLE onboarding_emails ADD COLUMN forward_recipient_id {ID} NULL AFTER settings_snapshot, "
    f"ADD COLUMN forward_inbound_email_id {ID} NULL AFTER forward_recipient_id, "
    "ADD KEY ix_onboarding_emails_forward_recipient (forward_recipient_id), "
    "ADD KEY ix_onboarding_emails_forward_inbound (forward_inbound_email_id)",
    "ALTER TABLE onboarding_inbound_emails ADD COLUMN forward_result JSON NULL AFTER content_deleted_at",
)
FOREIGN_KEYS = (
    (
        "onboarding_recipients",
        "fk_orc_source_inbound",
        "FOREIGN KEY (source_inbound_email_id) REFERENCES onboarding_inbound_emails (id)",
    ),
    (
        "onboarding_emails",
        "fk_oe_forward_recipient",
        "FOREIGN KEY (forward_recipient_id) REFERENCES onboarding_recipients (id)",
    ),
    (
        "onboarding_emails",
        "fk_oe_forward_inbound",
        "FOREIGN KEY (forward_inbound_email_id) REFERENCES onboarding_inbound_emails (id)",
    ),
)
DROP_COLUMNS = (
    "ALTER TABLE onboarding_recipients DROP COLUMN source_inbound_email_id",
    "ALTER TABLE onboarding_emails DROP COLUMN forward_inbound_email_id, DROP COLUMN forward_recipient_id",
    "ALTER TABLE onboarding_inbound_emails DROP COLUMN forward_result",
)
IN_USE = (
    "SELECT EXISTS (SELECT 1 FROM onboarding_recipients WHERE source = 'forwarded') "
    "OR EXISTS (SELECT 1 FROM onboarding_emails WHERE kind = 'forward') "
    "OR EXISTS (SELECT 1 FROM onboarding_inbound_emails WHERE kind = 'forward_request')"
)


def upgrade() -> None:
    for statement in COLUMNS:
        op.execute(statement)
    for table, constraint, _, new in CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CHECK {constraint}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {new}")
    for table, constraint, check in NEW_CHECKS:
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {check}")
    for table, constraint, key in FOREIGN_KEYS:
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {key}")


def downgrade() -> None:
    if op.get_bind().execute(text(IN_USE)).scalar():
        raise RuntimeError("forwarded recipients, forward emails or forward requests exist; remove them first")
    for table, constraint, _ in FOREIGN_KEYS:
        op.execute(f"ALTER TABLE {table} DROP FOREIGN KEY {constraint}")
    for table, constraint, _ in NEW_CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CHECK {constraint}")
    for table, constraint, old, _ in CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CHECK {constraint}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {old}")
    for statement in DROP_COLUMNS:
        op.execute(statement)
