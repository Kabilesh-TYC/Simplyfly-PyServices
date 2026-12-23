"""Bank details of a third-party vendor (B118): encrypted columns on ``onboarding_vendors``, all NULL when it has none.

downgrade() refuses while a vendor has bank details (they would be lost); otherwise it drops the columns.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-23

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0016"
down_revision: str | Sequence[str] | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE onboarding_vendors "
        "ADD COLUMN account_holder_enc VARBINARY(1200) NULL AFTER phone, "
        "ADD COLUMN bank_branch_enc VARBINARY(1200) NULL AFTER account_holder_enc, "
        "ADD COLUMN account_number_enc VARBINARY(128) NULL AFTER bank_branch_enc, "
        "ADD COLUMN ifsc_enc VARBINARY(128) NULL AFTER account_number_enc, "
        "ADD COLUMN enc_key_id VARCHAR(20) CHARACTER SET ascii NULL AFTER ifsc_enc, "
        "ADD CONSTRAINT ck_ove_bank CHECK ("
        "(account_holder_enc IS NULL) = (enc_key_id IS NULL) AND (account_number_enc IS NULL) = (enc_key_id IS NULL) "
        "AND (ifsc_enc IS NULL) = (enc_key_id IS NULL) AND (bank_branch_enc IS NULL OR enc_key_id IS NOT NULL))"
    )


def downgrade() -> None:
    has_details = "SELECT EXISTS (SELECT 1 FROM onboarding_vendors WHERE enc_key_id IS NOT NULL)"
    if op.get_bind().execute(text(has_details)).scalar():
        raise RuntimeError("vendors with bank details exist; remove those details first")
    op.execute(
        "ALTER TABLE onboarding_vendors DROP CHECK ck_ove_bank, DROP COLUMN account_holder_enc, "
        "DROP COLUMN bank_branch_enc, DROP COLUMN account_number_enc, DROP COLUMN ifsc_enc, DROP COLUMN enc_key_id"
    )
