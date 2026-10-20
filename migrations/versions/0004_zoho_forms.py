"""Zoho Forms (PRD database v2.3.9 §8.10, §8.15, §8.17; B73).

New values: ``onboarding_answer_sets.channel`` ``zoho_form`` (with ``parse_method`` ``form``) and
``onboarding_attachments.source`` ``zoho_upload``; new table ``onboarding_zoho_submissions`` (one row per webhook
delivery: the encrypted payload, the match and the answer set made from it).

downgrade() refuses while a row uses one of the new values or the new table has rows (the restored CHECKs would be
violated, and the payloads would be lost); otherwise it drops the table and adds back the CHECKs exactly as
``0001_initial`` created them.

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-16

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (table, constraint, CHECK text of 0001_initial, CHECK text of 0004)
CHECKS = (
    (
        "onboarding_answer_sets",
        "ck_oas_channel",
        "CHECK (channel IN ('hosted_form','email_reply','admin_edit'))",
        "CHECK (channel IN ('hosted_form','email_reply','admin_edit','zoho_form'))",
    ),
    (
        "onboarding_answer_sets",
        "ck_oas_channel_method",
        "CHECK ((channel = 'hosted_form' AND parse_method = 'form') OR (channel = 'email_reply' AND parse_method IN "
        "('rules','rules_ai')) OR (channel = 'admin_edit' AND parse_method = 'manual'))",
        "CHECK ((channel = 'hosted_form' AND parse_method = 'form') OR (channel = 'email_reply' AND parse_method IN "
        "('rules','rules_ai')) OR (channel = 'admin_edit' AND parse_method = 'manual') OR (channel = 'zoho_form' AND "
        "parse_method = 'form'))",
    ),
    (
        "onboarding_attachments",
        "ck_oat_source",
        "CHECK (source IN ('form_upload','email_attachment'))",
        "CHECK (source IN ('form_upload','email_attachment','zoho_upload'))",
    ),
)
SUBMISSIONS_TABLE = """CREATE TABLE onboarding_zoho_submissions (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  received_at           DATETIME(6)    NOT NULL,
  entry_hash            BINARY(32)     NOT NULL,
  status                VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  error                 VARCHAR(100)   NULL,
  matched_by            VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin    NULL,
  matched_by_user_id    VARCHAR(255)   NULL,
  airport_id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  email_id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  answer_set_id         CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  submitted_by_email    VARCHAR(254)   NULL,
  files                 JSON           NULL,
  unknown_fields        JSON           NULL,
  warnings              JSON           NULL,
  payload_enc           MEDIUMBLOB     NULL,
  payload_delete_after  DATETIME(6)    NULL,
  payload_deleted_at    DATETIME(6)    NULL,
  enc_key_id            VARCHAR(20) CHARACTER SET ascii      NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_zoho_submissions_entry (entry_hash),
  KEY ix_onboarding_zoho_submissions_status (status, received_at),
  KEY ix_onboarding_zoho_submissions_airport (airport_id, received_at),
  KEY ix_onboarding_zoho_submissions_email (email_id, airport_id),
  KEY ix_onboarding_zoho_submissions_answer_set (answer_set_id, airport_id),
  KEY ix_onboarding_zoho_submissions_retention (payload_delete_after),
  CONSTRAINT fk_ozs_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_ozs_email FOREIGN KEY (email_id, airport_id) REFERENCES onboarding_emails (id, airport_id),
  CONSTRAINT fk_ozs_answer_set FOREIGN KEY (answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT ck_ozs_status CHECK (status IN ('answer_set_created','unmatched','no_answers','failed')),
  CONSTRAINT ck_ozs_answer_set_iff_created CHECK ((status = 'answer_set_created') = (answer_set_id IS NOT NULL)),
  CONSTRAINT ck_ozs_matched_by CHECK (matched_by IS NULL OR matched_by IN ('ref','admin')),
  CONSTRAINT ck_ozs_matched_needs_airport CHECK (matched_by IS NULL OR airport_id IS NOT NULL),
  CONSTRAINT ck_ozs_admin_user CHECK (matched_by IS NULL OR matched_by <> 'admin' OR matched_by_user_id IS NOT NULL),
  CONSTRAINT ck_ozs_email_needs_airport CHECK (email_id IS NULL OR airport_id IS NOT NULL),
  CONSTRAINT ck_ozs_set_needs_airport CHECK (answer_set_id IS NULL OR airport_id IS NOT NULL),
  CONSTRAINT ck_ozs_payload_key CHECK (payload_enc IS NULL OR enc_key_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""
IN_USE = (
    "SELECT EXISTS (SELECT 1 FROM onboarding_answer_sets WHERE channel = 'zoho_form') "
    "OR EXISTS (SELECT 1 FROM onboarding_attachments WHERE source = 'zoho_upload') "
    "OR EXISTS (SELECT 1 FROM onboarding_zoho_submissions)"
)


def upgrade() -> None:
    for table, constraint, _, new in CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CHECK {constraint}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {new}")
    op.execute(SUBMISSIONS_TABLE)


def downgrade() -> None:
    if op.get_bind().execute(text(IN_USE)).scalar():
        raise RuntimeError("Zoho Forms submissions, answer sets or attachments exist; remove them first")
    op.execute("DROP TABLE onboarding_zoho_submissions")
    for table, constraint, old, _ in CHECKS:
        op.execute(f"ALTER TABLE {table} DROP CHECK {constraint}")
        op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {constraint} {old}")
