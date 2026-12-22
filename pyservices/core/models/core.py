"""The 12 ``core_*`` models (PRD database §7). They mirror the DDL column for column, constraint for constraint.

``created_at`` / ``updated_at`` come from ``clock.utcnow()`` (§6, B16); the DDL defaults are only a fallback.
Generated columns are never written by the application.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DECIMAL,
    JSON,
    Boolean,
    Computed,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, MappedColumn, mapped_column

from pyservices.core.models import Ascii, Base, Check, Code, Id, UtcDateTime, utcnow

_NOW = text("CURRENT_TIMESTAMP(6)")
_NOW_ON_UPDATE = text("CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6)")


def created_at_column() -> MappedColumn[datetime]:
    """``created_at``: set from the application clock on insert."""
    return mapped_column(UtcDateTime(), nullable=False, server_default=_NOW, default=utcnow)


def updated_at_column() -> MappedColumn[datetime]:
    """``updated_at``: set from the application clock on insert and on every update."""
    return mapped_column(UtcDateTime(), nullable=False, server_default=_NOW_ON_UPDATE, default=utcnow, onupdate=utcnow)


class StandardColumns:
    """The [std] columns: ``created_at``, ``created_by``, ``updated_at``, ``updated_by``, ``lock_version``."""

    created_at: Mapped[datetime] = created_at_column()
    created_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    updated_at: Mapped[datetime] = updated_at_column()
    updated_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lock_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))


class SoftDeleteColumns:
    """``deleted_at``, ``deleted_by`` (airports and recipients, D9), placed after the [std] columns (``sort_order``)."""

    deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, sort_order=1)
    deleted_by: Mapped[str | None] = mapped_column(String(255), nullable=True, sort_order=1)


class CoreSetting(StandardColumns, Base):
    __tablename__ = "core_settings"
    __table_args__ = (UniqueConstraint("module", "setting_key", name="uq_core_settings_module_key"),)

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    setting_key: Mapped[str] = mapped_column(Code(100), nullable=False)
    value: Mapped[Any] = mapped_column(JSON, nullable=False)


class CorePermissionDefault(StandardColumns, Base):
    __tablename__ = "core_permission_defaults"
    __table_args__ = (UniqueConstraint("module", "permission_key", name="uq_core_permission_defaults_module_key"),)

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    permission_key: Mapped[str] = mapped_column(Code(100), nullable=False)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False)


class CoreAdminPermission(StandardColumns, Base):
    __tablename__ = "core_admin_permissions"
    __table_args__ = (
        UniqueConstraint("module", "admin_user_id", "permission_key", name="uq_core_admin_permissions_module_user_key"),
        Index("ix_core_admin_permissions_user", "admin_user_id"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    admin_user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    permission_key: Mapped[str] = mapped_column(Code(100), nullable=False)
    allowed: Mapped[bool] = mapped_column(Boolean, nullable=False)


class CoreChangeSet(Base):
    __tablename__ = "core_change_sets"
    __table_args__ = (
        Index("ix_core_change_sets_timeline", "timeline_type", "timeline_id", "occurred_at"),
        Index("ix_core_change_sets_module_occurred", "module", "occurred_at"),
        Index("ix_core_change_sets_actor", "actor_user_id"),
        Index("ix_core_change_sets_source", "source"),
        Index("ix_core_change_sets_related", "related_type", "related_id"),
        ForeignKeyConstraint(["restore_of_change_set_id"], ["core_change_sets.id"], name="fk_ccs_restore_of"),
        Check("actor_type IN ('admin','system','airport')", "ck_ccs_actor_type"),
        Check("actor_type <> 'admin' OR actor_user_id IS NOT NULL", "ck_ccs_admin_has_user"),
        Check(
            "source IN ('admin_edit','review_confirmed','review_rejected','airport_submission','settings',"
            "'permissions','superadmins','system','excel_import','restore','access')",
            "ck_ccs_source",
        ),
        Check(
            "source <> 'restore' OR (reason IS NOT NULL AND restore_of_change_set_id IS NOT NULL)",
            "ck_ccs_restore_reason",
        ),
        Check("(timeline_type IS NULL) = (timeline_id IS NULL)", "ck_ccs_timeline_pair"),
        Check("(related_type IS NULL) = (related_id IS NULL)", "ck_ccs_related_pair"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    actor_type: Mapped[str] = mapped_column(Code(10), nullable=False)
    actor_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(20), nullable=True)
    source: Mapped[str] = mapped_column(Code(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    timeline_type: Mapped[str | None] = mapped_column(Code(50), nullable=True)
    timeline_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    related_type: Mapped[str | None] = mapped_column(Code(50), nullable=True)
    related_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    restore_of_change_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class CoreChangeSetIp(Base):
    __tablename__ = "core_change_set_ips"
    __table_args__ = (
        Index("ix_core_change_set_ips_delete_after", "delete_after"),
        ForeignKeyConstraint(["change_set_id"], ["core_change_sets.id"], name="fk_ccsip_change_set"),
    )

    change_set_id: Mapped[str] = mapped_column(Id(), primary_key=True)
    ip_address: Mapped[str] = mapped_column(Ascii(45), nullable=False)
    delete_after: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()


class CoreFieldChange(Base):
    __tablename__ = "core_field_changes"
    __table_args__ = (
        Index("ix_core_field_changes_change_set", "change_set_id"),
        Index("ix_core_field_changes_entity", "entity_type", "entity_id"),
        ForeignKeyConstraint(["change_set_id"], ["core_change_sets.id"], name="fk_cfc_change_set"),
        Check("action IN ('added','changed','removed','viewed','exported')", "ck_cfc_action"),
        Check("is_sensitive = FALSE OR (old_value IS NULL AND new_value IS NULL)", "ck_cfc_sensitive_no_values"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    change_set_id: Mapped[str] = mapped_column(Id(), nullable=False)
    entity_type: Mapped[str] = mapped_column(Code(50), nullable=False)
    entity_id: Mapped[str] = mapped_column(Id(), nullable=False)
    entity_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    field: Mapped[str | None] = mapped_column(Code(100), nullable=True)
    action: Mapped[str] = mapped_column(Code(10), nullable=False)
    old_value: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    new_value: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    created_at: Mapped[datetime] = created_at_column()


class CoreFieldChangeSecret(Base):
    __tablename__ = "core_field_change_secrets"
    __table_args__ = (
        Index("ix_core_field_change_secrets_key", "enc_key_id"),
        ForeignKeyConstraint(["field_change_id"], ["core_field_changes.id"], name="fk_cfcs_field_change"),
    )

    field_change_id: Mapped[str] = mapped_column(Id(), primary_key=True)
    old_value_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1536), nullable=True)
    new_value_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1536), nullable=True)
    enc_key_id: Mapped[str] = mapped_column(Ascii(20), nullable=False)
    created_at: Mapped[datetime] = created_at_column()


class CoreFile(StandardColumns, Base):
    __tablename__ = "core_files"
    __table_args__ = (
        UniqueConstraint("storage_key", name="uq_core_files_storage_key"),
        Index("ix_core_files_sha256", "sha256"),
        Index("ix_core_files_retention", "delete_after", "content_deleted_at"),
        Index("ix_core_files_key", "enc_key_id"),
        Check("purpose IN ('attachment','raw_email','excel_import')", "ck_cf_purpose"),
        Check("storage_backend IN ('local','s3')", "ck_cf_backend"),
        Check("scan_status IN ('not_scanned','clean','infected','error')", "ck_cf_scan_status"),
        Check(
            "size_bytes >= 0 AND size_bytes <= (CASE purpose WHEN 'raw_email' THEN 26214400 ELSE 5242880 END)",
            "ck_cf_size",
        ),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    purpose: Mapped[str] = mapped_column(Code(30), nullable=False)
    storage_backend: Mapped[str] = mapped_column(Code(10), nullable=False)
    storage_key: Mapped[str] = mapped_column(Ascii(500), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(Ascii(100), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    enc_key_id: Mapped[str] = mapped_column(Ascii(20), nullable=False)
    scan_status: Mapped[str] = mapped_column(Code(15), nullable=False, server_default=text("'not_scanned'"))
    scanned_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    delete_after: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    content_deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class CoreAiCall(Base):
    __tablename__ = "core_ai_calls"
    __table_args__ = (
        Index("ix_core_ai_calls_module_created", "module", "created_at"),
        Index("ix_core_ai_calls_related", "related_type", "related_id"),
        Check("status IN ('success','error','skipped_budget')", "ck_cai_status"),
        Check("provider IN ('anthropic','openai')", "ck_cai_provider"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    purpose: Mapped[str] = mapped_column(Code(50), nullable=False)
    related_type: Mapped[str | None] = mapped_column(Code(50), nullable=True)
    related_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    provider: Mapped[str] = mapped_column(Code(20), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(Code(20), nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost_usd: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 6), nullable=True)
    price_snapshot: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    masked_values_count: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class CoreJobRun(Base):
    __tablename__ = "core_job_runs"
    __table_args__ = (
        UniqueConstraint("module", "job", "queued_manual_marker", name="uq_core_job_runs_one_queued_manual"),
        Index("ix_core_job_runs_module_job_created", "module", "job", "created_at"),
        Index("ix_core_job_runs_status", "status"),
        Check(
            "job IN ('scheduler','sender','inbox_reader','bank_validation','retention_cleanup','reencryption',"
            "'mail_check')",
            "ck_cjr_job",
        ),
        Check("run_trigger IN ('schedule','manual')", "ck_cjr_trigger"),
        Check("status IN ('queued','running','succeeded','failed','skipped')", "ck_cjr_status"),
        Check("run_trigger <> 'manual' OR requested_by IS NOT NULL", "ck_cjr_manual_has_user"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    module: Mapped[str] = mapped_column(Code(50), nullable=False)
    job: Mapped[str] = mapped_column(Code(50), nullable=False)
    run_trigger: Mapped[str] = mapped_column(Code(10), nullable=False)
    requested_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(Code(15), nullable=False, server_default=text("'queued'"))
    queued_manual_marker: Mapped[int | None] = mapped_column(
        mysql.TINYINT,
        Computed("IF(run_trigger = 'manual' AND status = 'queued', 1, NULL)", persisted=True),
        nullable=True,
    )
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    summary: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class CoreSuperadmin(StandardColumns, Base):
    __tablename__ = "core_superadmins"
    __table_args__ = (UniqueConstraint("admin_user_id", name="uq_core_superadmins_user"),)

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    admin_user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    reason: Mapped[str] = mapped_column(String(500), nullable=False)


class CoreMailAccount(StandardColumns, Base):
    """B111 (migration 0012): a mail provider's account, entered on the Settings page. One row per provider; at most
    one in use (``active_marker``). ``secret_enc`` is the Gmail app password or the Microsoft client secret, encrypted
    with ``ENCRYPTION_KEYS`` (``enc_key_id``); it is never returned, logged or recorded in history. ``folders``: the
    folders the inbox reader reads. ``check_requested_*`` / ``last_check_*`` belong to the ``mail_check`` job."""

    __tablename__ = "core_mail_accounts"
    __table_args__ = (
        UniqueConstraint("provider", name="uq_core_mail_accounts_provider"),
        UniqueConstraint("active_marker", name="uq_core_mail_accounts_one_active"),
        Check("provider IN ('gmail','microsoft')", "ck_cma_provider"),
        Check("(secret_enc IS NULL) = (enc_key_id IS NULL)", "ck_cma_secret_key"),
        Check("(secret_enc IS NULL) = (secret_set_at IS NULL)", "ck_cma_secret_set"),
        Check("provider = 'microsoft' OR (tenant_id IS NULL AND client_id IS NULL)", "ck_cma_ids"),
        Check("(last_check_at IS NULL) = (last_check_ok IS NULL)", "ck_cma_check_ok"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    provider: Mapped[str] = mapped_column(Code(20), nullable=False)
    address: Mapped[str | None] = mapped_column(Ascii(254), nullable=True)
    tenant_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    client_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    secret_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1024), nullable=True)
    enc_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)
    secret_set_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    secret_set_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    folders: Mapped[list[str]] = mapped_column(JSON, nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"), default=False)
    active_marker: Mapped[int | None] = mapped_column(
        mysql.TINYINT, Computed("IF(active = 1, 1, NULL)", persisted=True), nullable=True
    )
    check_requested_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    check_requested_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_check_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_check_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_check_error: Mapped[str | None] = mapped_column(String(200), nullable=True)
