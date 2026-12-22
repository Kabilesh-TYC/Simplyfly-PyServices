"""Mail accounts on the Settings page (B111): ``core_mail_accounts``, and ``mail_check`` as a job.

``core_mail_accounts``: one row per mail provider (``gmail``, ``microsoft``) with its address, the Microsoft tenant
and client IDs, the encrypted secret (``secret_enc`` + ``enc_key_id``, as ``core_field_change_secrets``), the folders
the inbox reader reads, and whether it is the one in use (``active``; ``active_marker`` lets at most one row be in
use, as ``queued_manual_marker`` on ``core_job_runs``). The ``last_check_*`` / ``check_requested_*`` columns belong
to the ``mail_check`` job.

The value of the ``inbox.folders`` setting (a ``core_settings`` row of module ``onboarding``), when one was saved,
becomes the folders of a new ``gmail`` row (no address, no secret, not in use), and the setting row is deleted: the
setting leaves the catalogue. Nothing is read from ``.env``.

``core_job_runs.ck_cjr_job`` allows ``mail_check``.

downgrade() deletes the ``mail_check`` job runs, puts the old CHECK back and drops ``core_mail_accounts`` (saved
credentials are lost; the folders are not put back into ``core_settings``, so ``inbox.folders`` shows its default).

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-22

"""

import json
from collections.abc import Sequence

import uuid_utils
from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_JOBS = "'scheduler','sender','inbox_reader','bank_validation','retention_cleanup','reencryption'"
NEW_JOBS = OLD_JOBS + ",'mail_check'"
FOLDERS_SETTING = "module = 'onboarding' AND setting_key = 'inbox.folders'"

MAIL_ACCOUNTS_TABLE = """CREATE TABLE core_mail_accounts (
  id                 CHAR(36) CHARACTER SET ascii COLLATE ascii_bin       NOT NULL,
  provider           VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  address            VARCHAR(254) CHARACTER SET ascii  NULL,
  tenant_id          CHAR(36) CHARACTER SET ascii COLLATE ascii_bin       NULL,
  client_id          CHAR(36) CHARACTER SET ascii COLLATE ascii_bin       NULL,
  secret_enc         VARBINARY(1024) NULL,
  enc_key_id         VARCHAR(20) CHARACTER SET ascii  NULL,
  secret_set_at      DATETIME(6)  NULL,
  secret_set_by      VARCHAR(255) NULL,
  folders            JSON         NOT NULL,
  active             TINYINT(1)   NOT NULL DEFAULT 0,
  active_marker      TINYINT AS (IF(active = 1, 1, NULL)) STORED,
  check_requested_at DATETIME(6)  NULL,
  check_requested_by VARCHAR(255) NULL,
  last_check_at      DATETIME(6)  NULL,
  last_check_ok      TINYINT(1)   NULL,
  last_check_error   VARCHAR(200) NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_mail_accounts_provider (provider),
  UNIQUE KEY uq_core_mail_accounts_one_active (active_marker),
  CONSTRAINT ck_cma_provider CHECK (provider IN ('gmail','microsoft')),
  CONSTRAINT ck_cma_secret_key CHECK ((secret_enc IS NULL) = (enc_key_id IS NULL)),
  CONSTRAINT ck_cma_secret_set CHECK ((secret_enc IS NULL) = (secret_set_at IS NULL)),
  CONSTRAINT ck_cma_ids CHECK (provider = 'microsoft' OR (tenant_id IS NULL AND client_id IS NULL)),
  CONSTRAINT ck_cma_check_ok CHECK ((last_check_at IS NULL) = (last_check_ok IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""


def _set_jobs(jobs: str) -> None:
    op.execute("ALTER TABLE core_job_runs DROP CHECK ck_cjr_job")
    op.execute(f"ALTER TABLE core_job_runs ADD CONSTRAINT ck_cjr_job CHECK (job IN ({jobs}))")


def upgrade() -> None:
    op.execute(MAIL_ACCOUNTS_TABLE)
    bind = op.get_bind()
    folders = bind.execute(text(f"SELECT value FROM core_settings WHERE {FOLDERS_SETTING}")).scalar()
    if folders is not None:  # the saved "Folders to read" become the Gmail account's folders (B111)
        bind.execute(
            text("INSERT INTO core_mail_accounts (id, provider, folders) VALUES (:id, 'gmail', :folders)"),
            {"id": str(uuid_utils.uuid7()), "folders": folders if isinstance(folders, str) else json.dumps(folders)},
        )
        op.execute(f"DELETE FROM core_settings WHERE {FOLDERS_SETTING}")
    _set_jobs(NEW_JOBS)


def downgrade() -> None:
    op.execute("DELETE FROM core_job_runs WHERE job = 'mail_check'")
    _set_jobs(OLD_JOBS)
    op.execute("DROP TABLE core_mail_accounts")
