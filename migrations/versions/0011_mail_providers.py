"""Mail providers (B108): a provider-neutral bookmark per inbox folder, and ``graph`` as a way an email can arrive.

``onboarding_inbox_state``: ``read_cursor TEXT NULL`` replaces ``uidvalidity`` and ``last_seen_uid``. It is filled
from them as ``"<uidvalidity>:<last uid>"`` (either side empty when NULL; NULL when both are), so Gmail carries on
exactly where it stopped. TEXT because a Microsoft Graph delta link can be long; not called ``cursor``, a reserved
word in MySQL.

``onboarding_inbound_emails``: ``ck_oie_received_via`` allows ``graph`` too.

downgrade() refuses while a ``received_via='graph'`` row exists (the old CHECK would reject it); otherwise it adds the
two IMAP columns back, filled from ``read_cursor`` when it has the IMAP form (else NULL: the folder is read from 30
days back), drops ``read_cursor`` and puts the old CHECK back.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-21

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_CHECK = "CHECK (received_via IN ('imap','webhook'))"
NEW_CHECK = "CHECK (received_via IN ('imap','webhook','graph'))"
IMAP_CURSOR = "'^[0-9]*:[0-9]*$'"


def _set_check(check: str) -> None:
    op.execute("ALTER TABLE onboarding_inbound_emails DROP CHECK ck_oie_received_via")
    op.execute(f"ALTER TABLE onboarding_inbound_emails ADD CONSTRAINT ck_oie_received_via {check}")


def upgrade() -> None:
    op.execute("ALTER TABLE onboarding_inbox_state ADD COLUMN read_cursor TEXT NULL AFTER folder")
    op.execute(
        "UPDATE onboarding_inbox_state "
        "SET read_cursor = CONCAT(COALESCE(uidvalidity, ''), ':', COALESCE(last_seen_uid, '')) "
        "WHERE uidvalidity IS NOT NULL OR last_seen_uid IS NOT NULL"
    )
    op.execute("ALTER TABLE onboarding_inbox_state DROP COLUMN uidvalidity, DROP COLUMN last_seen_uid")
    _set_check(NEW_CHECK)


def downgrade() -> None:
    if (
        op.get_bind()
        .execute(text("SELECT EXISTS (SELECT 1 FROM onboarding_inbound_emails WHERE received_via = 'graph')"))
        .scalar()
    ):
        raise RuntimeError("emails received through Microsoft Graph exist; the old CHECK would reject them")
    _set_check(OLD_CHECK)
    op.execute(
        "ALTER TABLE onboarding_inbox_state ADD COLUMN uidvalidity BIGINT NULL AFTER folder, "
        "ADD COLUMN last_seen_uid BIGINT NULL AFTER uidvalidity"
    )
    op.execute(
        "UPDATE onboarding_inbox_state "
        "SET uidvalidity = NULLIF(SUBSTRING_INDEX(read_cursor, ':', 1), ''), "
        "last_seen_uid = NULLIF(SUBSTRING_INDEX(read_cursor, ':', -1), '') "
        f"WHERE read_cursor REGEXP {IMAP_CURSOR}"
    )
    op.execute("ALTER TABLE onboarding_inbox_state DROP COLUMN read_cursor")
