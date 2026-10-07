"""Initial schema (PRD database §7, §8, §9, §9.1).

Every statement is copied verbatim from docs/prd-database.md and executed one by one with ``op.execute``, in the order
given there. Phase 2 builds part 1 (§7 core tables + §9.1 history triggers); phase 3 inserts §8 and §9 at the marked
place, before the triggers.

Revision ID: 0001
Revises:
Create Date: 2026-10-07

"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# §7 — core tables (create in this order).
CORE_TABLES = (
    """CREATE TABLE core_settings (
  id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  module        VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  setting_key   VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  value         JSON         NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_settings_module_key (module, setting_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_permission_defaults (
  id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  module          VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  permission_key  VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  allowed         BOOLEAN      NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_permission_defaults_module_key (module, permission_key),
  CONSTRAINT ck_cpd_view_always_on CHECK (NOT (permission_key = 'onboarding.view' AND allowed = FALSE))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_admin_permissions (
  id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  module          VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  admin_user_id   VARCHAR(255) NOT NULL,
  permission_key  VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  allowed         BOOLEAN      NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_admin_permissions_module_user_key (module, admin_user_id, permission_key),
  KEY ix_core_admin_permissions_user (admin_user_id),
  CONSTRAINT ck_cap_view_always_on CHECK (NOT (permission_key = 'onboarding.view' AND allowed = FALSE))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_change_sets (
  id                        CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  module                    VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  occurred_at               DATETIME(6)   NOT NULL,
  actor_type                VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  actor_user_id             VARCHAR(255)  NULL,
  actor_name                VARCHAR(255)  NULL,
  actor_email               VARCHAR(254)  NULL,
  actor_role                VARCHAR(20)   NULL,
  source                    VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  reason                    VARCHAR(2000) NULL,
  timeline_type             VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  timeline_id               CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  related_type              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  related_id                CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  restore_of_change_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  created_at                DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_core_change_sets_timeline (timeline_type, timeline_id, occurred_at),
  KEY ix_core_change_sets_module_occurred (module, occurred_at),
  KEY ix_core_change_sets_actor (actor_user_id),
  KEY ix_core_change_sets_source (source),
  KEY ix_core_change_sets_related (related_type, related_id),
  CONSTRAINT fk_ccs_restore_of FOREIGN KEY (restore_of_change_set_id) REFERENCES core_change_sets (id),
  CONSTRAINT ck_ccs_actor_type CHECK (actor_type IN ('admin','system','airport')),
  CONSTRAINT ck_ccs_admin_has_user CHECK (actor_type <> 'admin' OR actor_user_id IS NOT NULL),
  CONSTRAINT ck_ccs_source CHECK (source IN ('admin_edit','review_confirmed','review_rejected','airport_submission','settings','permissions','superadmins','system','excel_import','restore','access')),
  CONSTRAINT ck_ccs_restore_reason CHECK (source <> 'restore' OR (reason IS NOT NULL AND restore_of_change_set_id IS NOT NULL)),
  CONSTRAINT ck_ccs_timeline_pair CHECK ((timeline_type IS NULL) = (timeline_id IS NULL)),
  CONSTRAINT ck_ccs_related_pair CHECK ((related_type IS NULL) = (related_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_change_set_ips (
  change_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  ip_address     VARCHAR(45) CHARACTER SET ascii    NOT NULL,
  delete_after   DATETIME(6)  NOT NULL,
  created_at     DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (change_set_id),
  KEY ix_core_change_set_ips_delete_after (delete_after),
  CONSTRAINT fk_ccsip_change_set FOREIGN KEY (change_set_id) REFERENCES core_change_sets (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_field_changes (
  id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  change_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  entity_type    VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  entity_id      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  entity_label   VARCHAR(255)  NULL,
  field          VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin    NULL,
  action         VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  old_value      JSON          NULL,
  new_value      JSON          NULL,
  is_sensitive   BOOLEAN       NOT NULL DEFAULT FALSE,
  created_at     DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_core_field_changes_change_set (change_set_id),
  KEY ix_core_field_changes_entity (entity_type, entity_id),
  CONSTRAINT fk_cfc_change_set FOREIGN KEY (change_set_id) REFERENCES core_change_sets (id),
  CONSTRAINT ck_cfc_action CHECK (action IN ('added','changed','removed','viewed','exported')),
  CONSTRAINT ck_cfc_sensitive_no_values CHECK (is_sensitive = FALSE OR (old_value IS NULL AND new_value IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_field_change_secrets (
  field_change_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NOT NULL,
  old_value_enc    VARBINARY(1536)  NULL,
  new_value_enc    VARBINARY(1536)  NULL,
  enc_key_id       VARCHAR(20) CHARACTER SET ascii        NOT NULL,
  created_at       DATETIME(6)      NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (field_change_id),
  KEY ix_core_field_change_secrets_key (enc_key_id),
  CONSTRAINT fk_cfcs_field_change FOREIGN KEY (field_change_id) REFERENCES core_field_changes (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_files (
  id                  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  module              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  purpose             VARCHAR(30) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  storage_backend     VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  storage_key         VARCHAR(500) CHARACTER SET ascii    NOT NULL,
  original_filename   VARCHAR(255)  NOT NULL,
  content_type        VARCHAR(100) CHARACTER SET ascii    NOT NULL,
  size_bytes          INT           NOT NULL,
  sha256              BINARY(32)    NOT NULL,
  enc_key_id          VARCHAR(20) CHARACTER SET ascii     NOT NULL,
  scan_status         VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL DEFAULT 'not_scanned',
  scanned_at          DATETIME(6)   NULL,
  delete_after        DATETIME(6)   NULL,
  content_deleted_at  DATETIME(6)   NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_files_storage_key (storage_key),
  KEY ix_core_files_sha256 (sha256),
  KEY ix_core_files_retention (delete_after, content_deleted_at),
  KEY ix_core_files_key (enc_key_id),
  CONSTRAINT ck_cf_purpose CHECK (purpose IN ('attachment','raw_email','excel_import')),
  CONSTRAINT ck_cf_backend CHECK (storage_backend IN ('local','s3')),
  CONSTRAINT ck_cf_scan_status CHECK (scan_status IN ('not_scanned','clean','infected','error')),
  CONSTRAINT ck_cf_size CHECK (size_bytes >= 0 AND size_bytes <= (CASE purpose WHEN 'raw_email' THEN 26214400 ELSE 5242880 END))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_ai_calls (
  id                   CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  module               VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  purpose              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  related_type         VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NULL,
  related_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  provider             VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  model                VARCHAR(100)   NOT NULL,
  status               VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  input_tokens         INT            NULL,
  cached_input_tokens  INT            NULL,
  output_tokens        INT            NULL,
  estimated_cost_usd   DECIMAL(10,6)  NULL,
  price_snapshot       JSON           NULL,
  masked_values_count  SMALLINT       NULL,
  duration_ms          INT            NULL,
  error                VARCHAR(1000)  NULL,
  created_at           DATETIME(6)    NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_core_ai_calls_module_created (module, created_at),
  KEY ix_core_ai_calls_related (related_type, related_id),
  CONSTRAINT ck_cai_status CHECK (status IN ('success','error','skipped_budget')),
  CONSTRAINT ck_cai_provider CHECK (provider IN ('anthropic','openai'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_job_runs (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  module                VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  job                   VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  run_trigger           VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  requested_by          VARCHAR(255)   NULL,
  status                VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL DEFAULT 'queued',
  queued_manual_marker  TINYINT        GENERATED ALWAYS AS (IF(run_trigger = 'manual' AND status = 'queued', 1, NULL)) STORED,
  started_at            DATETIME(6)    NULL,
  finished_at           DATETIME(6)    NULL,
  summary               JSON           NULL,
  error                 VARCHAR(1000)  NULL,
  created_at            DATETIME(6)    NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_job_runs_one_queued_manual (module, job, queued_manual_marker),
  KEY ix_core_job_runs_module_job_created (module, job, created_at),
  KEY ix_core_job_runs_status (status),
  CONSTRAINT ck_cjr_job CHECK (job IN ('scheduler','sender','inbox_reader','bank_validation','retention_cleanup','reencryption')),
  CONSTRAINT ck_cjr_trigger CHECK (run_trigger IN ('schedule','manual')),
  CONSTRAINT ck_cjr_status CHECK (status IN ('queued','running','succeeded','failed','skipped')),
  CONSTRAINT ck_cjr_manual_has_user CHECK (run_trigger <> 'manual' OR requested_by IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
    """CREATE TABLE core_superadmins (
  id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  admin_user_id  VARCHAR(255)  NOT NULL,
  active         BOOLEAN       NOT NULL,
  reason         VARCHAR(500)  NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_superadmins_user (admin_user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;""",
)

# ======== PHASE 3 INSERTS HERE: §8 onboarding tables (in §8 order), then §9 circular foreign keys. ========
# They run after CORE_TABLES and before HISTORY_TRIGGERS (see upgrade()); downgrade() drops the §9 keys and the §8
# tables (27 -> 12) between the triggers and the core tables.

# §9.1 — history triggers (after §9). Each CREATE TRIGGER is one statement; no DELIMITER.
HISTORY_TRIGGERS = (
    """CREATE TRIGGER trg_core_change_sets_no_update BEFORE UPDATE ON core_change_sets FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_change_sets is append-only';""",
    """CREATE TRIGGER trg_core_change_sets_no_delete BEFORE DELETE ON core_change_sets FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_change_sets is append-only';""",
    """CREATE TRIGGER trg_core_field_changes_no_update BEFORE UPDATE ON core_field_changes FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_changes is append-only';""",
    """CREATE TRIGGER trg_core_field_changes_no_delete BEFORE DELETE ON core_field_changes FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_changes is append-only';""",
    """CREATE TRIGGER trg_core_field_change_secrets_no_delete BEFORE DELETE ON core_field_change_secrets FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_change_secrets rows are never deleted';""",
    """CREATE TRIGGER trg_core_field_change_secrets_keep_link BEFORE UPDATE ON core_field_change_secrets FOR EACH ROW
BEGIN
  IF NEW.field_change_id <> OLD.field_change_id THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_change_secrets.field_change_id cannot change';
  END IF;
END;""",
)

# downgrade(): drop the 6 triggers, then (phase 3: the four §9 keys and the §8 tables), then the tables in reverse
# creation order.
TRIGGER_NAMES = (
    "trg_core_change_sets_no_update",
    "trg_core_change_sets_no_delete",
    "trg_core_field_changes_no_update",
    "trg_core_field_changes_no_delete",
    "trg_core_field_change_secrets_no_delete",
    "trg_core_field_change_secrets_keep_link",
)
CORE_TABLE_NAMES = (
    "core_settings",
    "core_permission_defaults",
    "core_admin_permissions",
    "core_change_sets",
    "core_change_set_ips",
    "core_field_changes",
    "core_field_change_secrets",
    "core_files",
    "core_ai_calls",
    "core_job_runs",
    "core_superadmins",
)


def upgrade() -> None:
    for statement in CORE_TABLES:
        op.execute(statement)
    # ======== PHASE 3: execute the §8 tables and the §9 foreign keys here. ========
    for statement in HISTORY_TRIGGERS:
        op.execute(statement)


def downgrade() -> None:
    for name in reversed(TRIGGER_NAMES):
        op.execute(f"DROP TRIGGER {name}")
    # ======== PHASE 3: drop the four §9 foreign keys, then the §8 tables in reverse order, here. ========
    for name in reversed(CORE_TABLE_NAMES):
        op.execute(f"DROP TABLE {name}")
