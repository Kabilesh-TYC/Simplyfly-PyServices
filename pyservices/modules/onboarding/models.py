"""The 17 ``onboarding_*`` models (PRD database §8, §9), mirroring the DDL column for column, constraint for constraint.

``created_at`` / ``updated_at`` come from ``clock.utcnow()`` (§6, B16); the DDL defaults are only a fallback.
Generated columns are never written by the application. The four circular foreign keys of §9 are declared with
``use_alter=True``.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    DECIMAL,
    JSON,
    BigInteger,
    Boolean,
    Computed,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from pyservices.core.models import Ascii, Base, Check, Code, CodeChar, Id, UtcDateTime
from pyservices.core.models.core import SoftDeleteColumns, StandardColumns, created_at_column, updated_at_column


class OnboardingImport(StandardColumns, Base):
    __tablename__ = "onboarding_imports"
    __table_args__ = (
        UniqueConstraint("open_marker", name="uq_onboarding_imports_one_open"),
        Index("ix_onboarding_imports_created", "created_at"),
        ForeignKeyConstraint(["file_id"], ["core_files.id"], name="fk_oim_file"),
        ForeignKeyConstraint(["change_set_id"], ["core_change_sets.id"], name="fk_oim_change_set"),
        Check(
            "status IN ('uploaded','preview_ready','applying','applied','cancelled','failed')",
            "ck_oim_status",
        ),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    file_id: Mapped[str] = mapped_column(Id(), nullable=False)
    sheet_format_version: Mapped[str] = mapped_column(Ascii(20), nullable=False)
    status: Mapped[str] = mapped_column(Code(15), nullable=False)
    uploaded_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    applied_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cancelled_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    preview_fingerprint: Mapped[bytes | None] = mapped_column(mysql.BINARY(32), nullable=True)
    rows_total: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_added: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_updated: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_unchanged: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_skipped: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rows_conflicts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    changes_sheet_imported: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    change_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    open_marker: Mapped[int | None] = mapped_column(
        mysql.TINYINT,
        Computed("IF(status IN ('uploaded','preview_ready','applying'), 1, NULL)", persisted=True),
        nullable=True,
    )


class OnboardingAirport(SoftDeleteColumns, StandardColumns, Base):
    __tablename__ = "onboarding_airports"
    __table_args__ = (
        UniqueConstraint("icao_code", name="uq_onboarding_airports_icao"),
        UniqueConstraint("iata_code", name="uq_onboarding_airports_iata"),
        Index("ix_onboarding_airports_state", "state"),
        Index("ix_onboarding_airports_operator_type", "operator_type"),
        Index("ix_onboarding_airports_active_contactable", "is_active", "email_contactable"),
        Index("ix_onboarding_airports_current_set", "current_answer_set_id", "id"),
        ForeignKeyConstraint(["source_import_id"], ["onboarding_imports.id"], name="fk_oa_source_import"),
        ForeignKeyConstraint(
            ["current_answer_set_id", "id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_oa_current_answer_set",
            use_alter=True,
        ),
        Check("REGEXP_LIKE(icao_code, '^[A-Z]{4}$', 'c')", "ck_oa_icao"),
        Check("iata_code IS NULL OR REGEXP_LIKE(iata_code, '^[A-Z]{3}$', 'c')", "ck_oa_iata"),
        Check(
            "operator_type IN ('aai','private','state_govt','psu','defence','civil_defence_joint','other')",
            "ck_oa_operator_type",
        ),
        Check("source IN ('excel_import','manual')", "ck_oa_source"),
        Check("email_contactable = TRUE OR not_contactable_reason IS NOT NULL", "ck_oa_not_contactable_reason"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    icao_code: Mapped[str] = mapped_column(CodeChar(4), nullable=False)
    iata_code: Mapped[str | None] = mapped_column(CodeChar(3), nullable=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    operator_name: Mapped[str] = mapped_column(String(255), nullable=False)
    operator_type: Mapped[str] = mapped_column(Code(30), nullable=False)
    state: Mapped[str] = mapped_column(String(100), nullable=False)
    city: Mapped[str] = mapped_column(String(150), nullable=False)
    atc_satco_applicable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    email_contactable: Mapped[bool] = mapped_column(Boolean, nullable=False)
    not_contactable_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("TRUE"))
    current_answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    last_confirmed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    source: Mapped[str] = mapped_column(Code(20), nullable=False)
    source_import_id: Mapped[str | None] = mapped_column(Id(), nullable=True)


class OnboardingAirportMailing(StandardColumns, Base):
    __tablename__ = "onboarding_airport_mailing"
    __table_args__ = (
        UniqueConstraint("airport_id", name="uq_onboarding_airport_mailing_airport"),
        Index("ix_onboarding_airport_mailing_due", "auto_mailing_enabled", "next_send_due_at"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_oam_airport"),
        Check("interval_days_override IS NULL OR interval_days_override BETWEEN 1 AND 730", "ck_oam_interval"),
        Check(
            "pause_code IS NULL OR pause_code IN ('admin','no_to_recipient','restored','no_response')",
            "ck_oam_pause_code",
        ),
        Check("pause_source IS NULL OR pause_source IN ('admin','system')", "ck_oam_pause_source"),
        Check("pause_code IS NOT NULL OR paused_until IS NULL", "ck_oam_pause_until_needs_code"),
        Check("(pause_code IS NULL) = (pause_source IS NULL)", "ck_oam_pause_code_source_pair"),
        Check("next_send_kind IS NULL OR next_send_kind IN ('request','reminder')", "ck_oam_next_kind"),
        Check("(next_send_due_at IS NULL) = (next_send_kind IS NULL)", "ck_oam_next_pair"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    auto_mailing_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    interval_days_override: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    reminder_days_override: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True), nullable=True)  # B116
    paused_until: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    pause_code: Mapped[str | None] = mapped_column(Code(20), nullable=True)
    pause_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pause_source: Mapped[str | None] = mapped_column(Code(10), nullable=True)
    next_send_due_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    next_send_kind: Mapped[str | None] = mapped_column(Code(10), nullable=True)
    next_send_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("0"))  # B114
    last_sent_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class OnboardingRecipient(SoftDeleteColumns, StandardColumns, Base):
    __tablename__ = "onboarding_recipients"
    __table_args__ = (
        UniqueConstraint("airport_id", "email_normalized", "alive_marker", name="uq_onboarding_recipients_live_email"),
        Index("ix_onboarding_recipients_email", "email_normalized"),
        Index("ix_onboarding_recipients_airport_role", "airport_id", "mail_role"),
        Index("ix_onboarding_recipients_source_inbound", "source_inbound_email_id"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_orc_airport"),
        ForeignKeyConstraint(["source_import_id"], ["onboarding_imports.id"], name="fk_orc_source_import"),
        ForeignKeyConstraint(
            ["source_inbound_email_id"],
            ["onboarding_inbound_emails.id"],
            name="fk_orc_source_inbound",
            use_alter=True,
        ),
        Check("designation IN ('apd','terminal_manager','other')", "ck_orc_designation"),
        Check("designation <> 'other' OR designation_other IS NOT NULL", "ck_orc_designation_other"),
        Check("mail_role IN ('to','cc','none')", "ck_orc_mail_role"),
        Check("do_not_contact = FALSE OR do_not_contact_reason IS NOT NULL", "ck_orc_dnc_reason"),
        Check("source IN ('excel_import','manual','forwarded')", "ck_orc_source"),
        Check("source <> 'forwarded' OR source_inbound_email_id IS NOT NULL", "ck_orc_forwarded_inbound"),
        Check("bounce_count >= 0", "ck_orc_bounce_count"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    designation: Mapped[str] = mapped_column(Code(30), nullable=False)
    designation_other: Mapped[str | None] = mapped_column(String(100), nullable=True)
    email: Mapped[str] = mapped_column(Ascii(254), nullable=False)
    email_normalized: Mapped[str] = mapped_column(
        Ascii(254), Computed("LOWER(TRIM(email))", persisted=True), nullable=False
    )
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    mail_role: Mapped[str] = mapped_column(Code(10), nullable=False)
    do_not_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("FALSE"))
    do_not_contact_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    bounced_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    bounce_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    bounce_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    source: Mapped[str] = mapped_column(Code(20), nullable=False)
    source_import_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    source_inbound_email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)  # B66: forwarded
    alive_marker: Mapped[int | None] = mapped_column(
        mysql.TINYINT,
        Computed("IF(deleted_at IS NULL, 1, NULL)", persisted=True),
        nullable=True,
        sort_order=2,  # after deleted_at / deleted_by
    )


class OnboardingCycle(StandardColumns, Base):
    __tablename__ = "onboarding_cycles"
    __table_args__ = (
        UniqueConstraint("id", "airport_id", name="uq_onboarding_cycles_id_airport"),
        UniqueConstraint("airport_id", "cycle_number", name="uq_onboarding_cycles_airport_number"),
        UniqueConstraint("airport_id", "open_marker", name="uq_onboarding_cycles_one_open"),
        Index("ix_onboarding_cycles_closing_set", "closing_answer_set_id", "airport_id"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_ocy_airport"),
        ForeignKeyConstraint(
            ["closing_answer_set_id", "airport_id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_ocy_closing_answer_set",
            use_alter=True,
        ),
        Check("cycle_number >= 1", "ck_ocy_number"),
        Check("purpose IN ('first_request','revalidation')", "ck_ocy_purpose"),
        Check(
            "status IN ('awaiting_answer','answer_received','closed','no_response','cancelled')",
            "ck_ocy_status",
        ),
        Check("status <> 'cancelled' OR cancel_reason IS NOT NULL", "ck_ocy_cancel_reason"),
        Check("(status IN ('awaiting_answer','answer_received')) = (closed_at IS NULL)", "ck_ocy_closed_at"),
        Check("reminders_sent >= 0", "ck_ocy_reminders"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    cycle_number: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    purpose: Mapped[str] = mapped_column(Code(20), nullable=False)
    status: Mapped[str] = mapped_column(Code(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    reminders_sent: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    last_reminder_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    closing_answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    cancel_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    open_marker: Mapped[int | None] = mapped_column(
        mysql.TINYINT,
        Computed("IF(status IN ('awaiting_answer','answer_received'), 1, NULL)", persisted=True),
        nullable=True,
    )


class OnboardingEmail(StandardColumns, Base):
    __tablename__ = "onboarding_emails"
    __table_args__ = (
        UniqueConstraint("id", "airport_id", name="uq_onboarding_emails_id_airport"),
        UniqueConstraint("message_id", name="uq_onboarding_emails_message_id"),
        UniqueConstraint("form_token_hash", name="uq_onboarding_emails_form_token"),
        UniqueConstraint("reply_token_hash", name="uq_onboarding_emails_reply_token"),
        Index("ix_onboarding_emails_status_queued", "status", "queued_at"),
        Index("ix_onboarding_emails_sent", "sent_at"),
        Index("ix_onboarding_emails_airport_sent", "airport_id", "sent_at"),
        Index("ix_onboarding_emails_cycle", "cycle_id", "airport_id"),
        Index("ix_onboarding_emails_answer_set", "answer_set_id", "airport_id"),
        Index("ix_onboarding_emails_forward_recipient", "forward_recipient_id"),
        Index("ix_onboarding_emails_forward_inbound", "forward_inbound_email_id"),
        ForeignKeyConstraint(["forward_recipient_id"], ["onboarding_recipients.id"], name="fk_oe_forward_recipient"),
        ForeignKeyConstraint(
            ["forward_inbound_email_id"],
            ["onboarding_inbound_emails.id"],
            name="fk_oe_forward_inbound",
            use_alter=True,
        ),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_oe_airport"),
        ForeignKeyConstraint(
            ["cycle_id", "airport_id"], ["onboarding_cycles.id", "onboarding_cycles.airport_id"], name="fk_oe_cycle"
        ),
        ForeignKeyConstraint(
            ["answer_set_id", "airport_id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_oe_answer_set",
            use_alter=True,
        ),
        Check(
            "kind IN ('request','reminder','bank_validation_notice','forward','answers_followup')", "ck_oe_kind"
        ),  # B75
        Check(
            "(kind = 'forward') = (forward_recipient_id IS NOT NULL AND forward_inbound_email_id IS NOT NULL)",
            "ck_oe_forward",
        ),
        Check(
            "status IN ('awaiting_approval','queued','sending','sent','failed','unknown','discarded')",
            "ck_oe_status",
        ),
        Check("triggered_by IN ('system','admin')", "ck_oe_triggered_by"),
        Check("triggered_by <> 'admin' OR triggered_by_user_id IS NOT NULL", "ck_oe_admin_has_user"),
        Check("kind IN ('bank_validation_notice','answers_followup') OR cycle_id IS NOT NULL", "ck_oe_cycle_required"),
        Check(
            "kind NOT IN ('bank_validation_notice','answers_followup') OR answer_set_id IS NOT NULL",
            "ck_oe_notice_answer_set",
        ),
        Check(
            "status NOT IN ('awaiting_approval','discarded') OR kind IN ('bank_validation_notice','answers_followup')",
            "ck_oe_notice_only_status",
        ),
        Check("status <> 'discarded' OR discard_reason IS NOT NULL", "ck_oe_discard_reason"),
        Check("attempt_count >= 0", "ck_oe_attempts"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    cycle_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    kind: Mapped[str] = mapped_column(Code(25), nullable=False)
    sequence_in_cycle: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    triggered_by: Mapped[str] = mapped_column(Code(10), nullable=False)
    triggered_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    template_key: Mapped[str] = mapped_column(Code(50), nullable=False)
    template_version: Mapped[str] = mapped_column(Ascii(20), nullable=False)
    render_context: Mapped[Any] = mapped_column(JSON, nullable=False)
    subject: Mapped[str] = mapped_column(String(500), nullable=False)
    form_token_hash: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    reply_token_hash: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    link_expires_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    message_id: Mapped[str] = mapped_column(Ascii(255), nullable=False)
    status: Mapped[str] = mapped_column(Code(20), nullable=False)
    approved_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    discarded_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    discarded_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    discard_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sending_started_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    attempt_count: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    html_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    settings_snapshot: Mapped[Any] = mapped_column(JSON, nullable=False)
    # B66: a ``forward`` email goes to this recipient only, asked for by this inbound forward request.
    forward_recipient_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    forward_inbound_email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)


class OnboardingEmailRecipient(Base):
    __tablename__ = "onboarding_email_recipients"
    __table_args__ = (
        UniqueConstraint("email_id", "email_address", name="uq_onboarding_email_recipients_email_address"),
        Index("ix_onboarding_email_recipients_recipient", "recipient_id"),
        ForeignKeyConstraint(["email_id"], ["onboarding_emails.id"], name="fk_oer_email"),
        ForeignKeyConstraint(["recipient_id"], ["onboarding_recipients.id"], name="fk_oer_recipient"),
        Check("role IN ('to','cc')", "ck_oer_role"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    email_id: Mapped[str] = mapped_column(Id(), nullable=False)
    recipient_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    role: Mapped[str] = mapped_column(Code(5), nullable=False)
    email_address: Mapped[str] = mapped_column(Ascii(254), nullable=False)
    bounced_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    bounce_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class OnboardingInboundEmail(StandardColumns, Base):
    __tablename__ = "onboarding_inbound_emails"
    __table_args__ = (
        UniqueConstraint("mailbox", "folder", "imap_uidvalidity", "imap_uid", name="uq_onboarding_inbound_emails_imap"),
        UniqueConstraint("provider_event_id", name="uq_onboarding_inbound_emails_event"),
        UniqueConstraint("message_id", name="uq_onboarding_inbound_emails_message_id"),
        Index("ix_onboarding_inbound_emails_match", "match_status", "received_at"),
        Index("ix_onboarding_inbound_emails_processing", "processing_status"),
        Index("ix_onboarding_inbound_emails_from", "from_normalized"),
        Index("ix_onboarding_inbound_emails_retention", "content_delete_after"),
        Index("ix_onboarding_inbound_emails_airport", "matched_airport_id", "received_at"),
        Index("ix_onboarding_inbound_emails_matched_email", "matched_email_id", "matched_airport_id"),
        ForeignKeyConstraint(["matched_airport_id"], ["onboarding_airports.id"], name="fk_oie_airport"),
        ForeignKeyConstraint(
            ["matched_email_id", "matched_airport_id"],
            ["onboarding_emails.id", "onboarding_emails.airport_id"],
            name="fk_oie_email",
        ),
        ForeignKeyConstraint(["ai_call_id"], ["core_ai_calls.id"], name="fk_oie_ai_call"),
        ForeignKeyConstraint(["raw_file_id"], ["core_files.id"], name="fk_oie_raw_file"),
        Check("received_via IN ('imap','webhook','graph')", "ck_oie_received_via"),
        Check("kind IN ('reply','auto_reply','bounce','other','forward_request')", "ck_oie_kind"),
        Check("match_status IN ('matched','unmatched','ambiguous','ignored')", "ck_oie_match_status"),
        Check(
            "matched_by IS NULL OR matched_by IN ('token','in_reply_to','sender','admin')",
            "ck_oie_matched_by",
        ),
        Check(
            "match_status <> 'matched' OR (matched_airport_id IS NOT NULL AND matched_by IS NOT NULL)",
            "ck_oie_matched_needs_airport",
        ),
        Check("matched_email_id IS NULL OR matched_airport_id IS NOT NULL", "ck_oie_email_needs_airport"),
        Check(
            "matched_by IS NULL OR matched_by <> 'admin' OR matched_by_user_id IS NOT NULL",
            "ck_oie_admin_match_user",
        ),
        Check(
            "processing_status IN ('received','parsed','answer_set_created','failed','ignored')",
            "ck_oie_processing",
        ),
        Check("parse_method IS NULL OR parse_method IN ('rules','rules_ai')", "ck_oie_parse_method"),
        Check(
            "(text_body_enc IS NULL AND html_body_enc IS NULL) OR enc_key_id IS NOT NULL",
            "ck_oie_body_key",
        ),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    received_via: Mapped[str] = mapped_column(Code(15), nullable=False)
    mailbox: Mapped[str | None] = mapped_column(String(254), nullable=True)
    folder: Mapped[str | None] = mapped_column(String(100), nullable=True)
    imap_uidvalidity: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    imap_uid: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    provider_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    message_id: Mapped[str] = mapped_column(Ascii(255), nullable=False)
    in_reply_to: Mapped[str | None] = mapped_column(Ascii(255), nullable=True)
    references_header: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str] = mapped_column(Code(15), nullable=False)
    from_address: Mapped[str] = mapped_column(String(254), nullable=False)
    from_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    from_normalized: Mapped[str] = mapped_column(
        String(254), Computed("LOWER(TRIM(from_address))", persisted=True), nullable=False
    )
    to_addresses: Mapped[Any] = mapped_column(JSON, nullable=False)
    cc_addresses: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    subject: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    fetched_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    match_status: Mapped[str] = mapped_column(Code(15), nullable=False)
    matched_by: Mapped[str | None] = mapped_column(Code(15), nullable=True)
    matched_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    matched_airport_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    matched_email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    processing_status: Mapped[str] = mapped_column(Code(25), nullable=False)
    processing_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    parse_method: Mapped[str | None] = mapped_column(Code(10), nullable=True)
    rules_fields_found: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    ai_call_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    text_body_enc: Mapped[bytes | None] = mapped_column(mysql.MEDIUMBLOB, nullable=True)
    html_body_enc: Mapped[bytes | None] = mapped_column(mysql.MEDIUMBLOB, nullable=True)
    raw_file_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    skipped_attachments: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    enc_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)
    content_delete_after: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    content_deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    forward_result: Mapped[Any | None] = mapped_column(JSON, nullable=True)  # B66: a forward request's outcome


class OnboardingInboxState(StandardColumns, Base):
    __tablename__ = "onboarding_inbox_state"
    __table_args__ = (UniqueConstraint("mailbox", "folder", name="uq_onboarding_inbox_state_mailbox_folder"),)

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    mailbox: Mapped[str] = mapped_column(String(254), nullable=False)
    folder: Mapped[str] = mapped_column(String(100), nullable=False)
    read_cursor: Mapped[str | None] = mapped_column(Text, nullable=True)  # the source's bookmark (B108)
    last_checked_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    consecutive_failures: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default=text("0"))


class OnboardingAnswerSet(StandardColumns, Base):
    __tablename__ = "onboarding_answer_sets"
    __table_args__ = (
        UniqueConstraint("id", "airport_id", name="uq_onboarding_answer_sets_id_airport"),
        UniqueConstraint("airport_id", "version_number", name="uq_onboarding_answer_sets_airport_version"),
        Index("ix_onboarding_answer_sets_status_submitted", "status", "submitted_at"),
        Index("ix_onboarding_answer_sets_airport_status", "airport_id", "status"),
        Index("ix_onboarding_answer_sets_inbound", "inbound_email_id"),
        Index("ix_onboarding_answer_sets_cycle", "cycle_id", "airport_id"),
        Index("ix_onboarding_answer_sets_email", "email_id", "airport_id"),
        Index("ix_onboarding_answer_sets_raw_retention", "raw_payload_delete_after"),
        Index("ix_onboarding_answer_sets_based_on", "based_on_answer_set_id", "airport_id"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_oas_airport"),
        ForeignKeyConstraint(
            ["cycle_id", "airport_id"], ["onboarding_cycles.id", "onboarding_cycles.airport_id"], name="fk_oas_cycle"
        ),
        ForeignKeyConstraint(
            ["email_id", "airport_id"], ["onboarding_emails.id", "onboarding_emails.airport_id"], name="fk_oas_email"
        ),
        ForeignKeyConstraint(["inbound_email_id"], ["onboarding_inbound_emails.id"], name="fk_oas_inbound"),
        ForeignKeyConstraint(
            ["based_on_answer_set_id", "airport_id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_oas_based_on",
        ),
        Check("channel IN ('hosted_form','email_reply','admin_edit','zoho_form')", "ck_oas_channel"),
        Check("parse_method IN ('form','rules','rules_ai','manual')", "ck_oas_parse_method"),
        Check(
            "(channel = 'hosted_form' AND parse_method = 'form') OR (channel = 'email_reply' AND parse_method IN "
            "('rules','rules_ai')) OR (channel = 'admin_edit' AND parse_method = 'manual') OR "
            "(channel = 'zoho_form' AND parse_method = 'form')",
            "ck_oas_channel_method",
        ),
        Check("status IN ('needs_review','confirmed','rejected')", "ck_oas_status"),
        Check("(status = 'confirmed') = (version_number IS NOT NULL)", "ck_oas_version_iff_confirmed"),
        Check("status <> 'rejected' OR review_note IS NOT NULL", "ck_oas_reject_note"),
        Check("raw_payload_enc IS NULL OR enc_key_id IS NOT NULL", "ck_oas_payload_key"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    cycle_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    inbound_email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    based_on_answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    questionnaire_version: Mapped[str] = mapped_column(Ascii(20), nullable=False)
    channel: Mapped[str] = mapped_column(Code(20), nullable=False)
    parse_method: Mapped[str] = mapped_column(Code(10), nullable=False)
    status: Mapped[str] = mapped_column(Code(15), nullable=False)
    version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    submitted_by_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    raw_payload_enc: Mapped[bytes | None] = mapped_column(mysql.MEDIUMBLOB, nullable=True)
    raw_payload_delete_after: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    raw_payload_deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    extra_answers: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    field_meta: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    reviewed_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    enc_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)


class OnboardingAnswer(Base):
    __tablename__ = "onboarding_answers"
    __table_args__ = (ForeignKeyConstraint(["answer_set_id"], ["onboarding_answer_sets.id"], name="fk_oan_answer_set"),)

    answer_set_id: Mapped[str] = mapped_column(Id(), primary_key=True)
    slot_format: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    slot_followup: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    ppr_mandatory: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    landing_parking_restrictions: Mapped[str | None] = mapped_column(String(500), nullable=True)
    atc_satco_not_applicable: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    security_team_required: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    gha_none_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    catering_none_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mro_none_available: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class OnboardingAnswerContact(Base):
    __tablename__ = "onboarding_answer_contacts"
    __table_args__ = (
        UniqueConstraint("answer_set_id", "category", "position", name="uq_onboarding_answer_contacts_position"),
        Index("ix_onboarding_answer_contacts_email", "category", "email_normalized"),
        Index("ix_onboarding_answer_contacts_phone", "phone_digits"),
        ForeignKeyConstraint(["answer_set_id"], ["onboarding_answer_sets.id"], name="fk_oac_answer_set"),
        Check(
            "category IN ('slot_request','slot_followup','aocc','atc','satco','security_org','gha','catering','mro')",
            "ck_oac_category",
        ),
        Check("position >= 1", "ck_oac_position"),
        Check("email IS NOT NULL OR phone IS NOT NULL", "ck_oac_email_or_phone"),
        Check("category <> 'slot_request' OR email IS NOT NULL", "ck_oac_slot_request_email"),
        Check("category <> 'slot_followup' OR phone IS NOT NULL", "ck_oac_slot_followup_phone"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    answer_set_id: Mapped[str] = mapped_column(Id(), nullable=False)
    category: Mapped[str] = mapped_column(Code(20), nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    organization_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    contact_person: Mapped[str | None] = mapped_column(String(150), nullable=True)
    email: Mapped[str | None] = mapped_column(Ascii(254), nullable=True)
    email_normalized: Mapped[str | None] = mapped_column(
        Ascii(254), Computed("LOWER(TRIM(email))", persisted=True), nullable=True
    )
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    phone_digits: Mapped[str | None] = mapped_column(
        Ascii(20), Computed("REGEXP_REPLACE(phone, '[^0-9]', '')", persisted=True), nullable=True
    )


class OnboardingAnswerBankAccount(Base):
    __tablename__ = "onboarding_answer_bank_accounts"
    __table_args__ = (
        UniqueConstraint(
            "answer_set_id", "purpose", "position", "live_marker", name="uq_onboarding_answer_bank_accounts_position"
        ),
        Index("ix_onboarding_answer_bank_accounts_hmac", "account_hmac"),
        Index("ix_onboarding_answer_bank_accounts_latest", "latest_validation_id"),
        Index("ix_onboarding_answer_bank_accounts_key", "enc_key_id"),
        ForeignKeyConstraint(["answer_set_id"], ["onboarding_answer_sets.id"], name="fk_oba_answer_set"),
        ForeignKeyConstraint(
            ["latest_validation_id"],
            ["onboarding_bank_validations.id"],
            name="fk_oba_latest_validation",
            use_alter=True,
        ),
        Check("purpose IN ('bank_aai_ans','bank_landing_parking_housing','other_agency_fees')", "ck_oba_purpose"),
        Check("position BETWEEN 1 AND 10 AND (purpose = 'other_agency_fees' OR position <= 3)", "ck_oba_position"),
        Check("fee_description_enc IS NULL OR purpose = 'other_agency_fees'", "ck_oba_fee_description"),
        Check("(account_hmac IS NULL) = (hmac_key_id IS NULL)", "ck_oba_hmac_pair"),
        Check(
            "validation_status IN ('not_validated','queued','pending','valid','invalid','name_mismatch','error',"
            "'skipped_budget')",
            "ck_oba_validation_status",
        ),
        Check(
            "mismatch_ack_at IS NULL OR (mismatch_ack_reason IS NOT NULL AND mismatch_ack_by_user_id IS NOT NULL)",
            "ck_oba_ack_reason",
        ),
        Check("(removed_at IS NULL) = (removed_by_user_id IS NULL)", "ck_oba_removed_by"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    answer_set_id: Mapped[str] = mapped_column(Id(), nullable=False)
    purpose: Mapped[str] = mapped_column(Code(40), nullable=False)
    position: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    account_holder_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1200), nullable=True)
    bank_branch_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1200), nullable=True)
    account_number_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(128), nullable=True)
    ifsc_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(128), nullable=True)
    billing_email_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(512), nullable=True)
    fee_description_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1200), nullable=True)
    account_hmac: Mapped[bytes | None] = mapped_column(mysql.BINARY(32), nullable=True)
    hmac_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)
    enc_key_id: Mapped[str] = mapped_column(Ascii(20), nullable=False)
    validation_status: Mapped[str] = mapped_column(Code(15), nullable=False, server_default=text("'not_validated'"))
    latest_validation_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    validated_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    mismatch_ack_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mismatch_ack_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    mismatch_ack_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    removed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    removed_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    live_marker: Mapped[int | None] = mapped_column(
        mysql.TINYINT, Computed("IF(removed_at IS NULL, 1, NULL)", persisted=True), nullable=True
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()


class OnboardingBankValidation(Base):
    __tablename__ = "onboarding_bank_validations"
    __table_args__ = (
        Index("ix_onboarding_bank_validations_account", "bank_account_id"),
        Index("ix_onboarding_bank_validations_status_requested", "status", "requested_at"),
        Index("ix_onboarding_bank_validations_requested", "requested_at"),
        ForeignKeyConstraint(["bank_account_id"], ["onboarding_answer_bank_accounts.id"], name="fk_obv_account"),
        Check("method IN ('ifsc_lookup','provider','manual','carry_over')", "ck_obv_method"),
        Check("method <> 'provider' OR provider IS NOT NULL", "ck_obv_provider_needed"),
        Check(
            "status IN ('queued','pending','valid','invalid','name_mismatch','error','skipped_budget')",
            "ck_obv_status",
        ),
        Check("name_match_score IS NULL OR name_match_score <= 100", "ck_obv_score"),
        Check("triggered_by IN ('system','admin')", "ck_obv_triggered_by"),
        Check("triggered_by <> 'admin' OR triggered_by_user_id IS NOT NULL", "ck_obv_admin_has_user"),
        Check(
            "(name_at_bank_enc IS NULL AND provider_reference_enc IS NULL) OR enc_key_id IS NOT NULL",
            "ck_obv_enc_key",
        ),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    bank_account_id: Mapped[str] = mapped_column(Id(), nullable=False)
    method: Mapped[str] = mapped_column(Code(15), nullable=False)
    provider: Mapped[str | None] = mapped_column(Code(30), nullable=True)
    status: Mapped[str] = mapped_column(Code(15), nullable=False)
    name_at_bank_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1200), nullable=True)
    name_match_score: Mapped[int | None] = mapped_column(mysql.TINYINT(unsigned=True), nullable=True)
    ifsc_bank_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    ifsc_branch_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    provider_reference_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(512), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Code(50), nullable=True)
    error_message: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    cost_inr: Mapped[Decimal | None] = mapped_column(DECIMAL(10, 2), nullable=True)
    triggered_by: Mapped[str] = mapped_column(Code(10), nullable=False)
    triggered_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    enc_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class OnboardingAttachment(StandardColumns, Base):
    __tablename__ = "onboarding_attachments"
    __table_args__ = (
        UniqueConstraint("file_id", name="uq_onboarding_attachments_file"),
        Index("ix_onboarding_attachments_answer_set", "answer_set_id"),
        Index("ix_onboarding_attachments_inbound", "inbound_email_id"),
        ForeignKeyConstraint(["file_id"], ["core_files.id"], name="fk_oat_file"),
        ForeignKeyConstraint(["answer_set_id"], ["onboarding_answer_sets.id"], name="fk_oat_answer_set"),
        ForeignKeyConstraint(["inbound_email_id"], ["onboarding_inbound_emails.id"], name="fk_oat_inbound"),
        Check("answer_set_id IS NOT NULL OR inbound_email_id IS NOT NULL", "ck_oat_owner"),
        Check("source IN ('form_upload','email_attachment','zoho_upload')", "ck_oat_source"),
        Check("source <> 'email_attachment' OR inbound_email_id IS NOT NULL", "ck_oat_source_owner"),
        Check(  # 0006 (B78): the account of a bank question's attachment
            "bank_position IS NULL OR (bank_position BETWEEN 1 AND 10 AND question_key IS NOT NULL AND "
            "question_key IN ('bank_aai_ans','bank_landing_parking_housing','other_agency_fees') AND "
            "(question_key = 'other_agency_fees' OR bank_position <= 3))",
            "ck_oat_bank_position",
        ),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    file_id: Mapped[str] = mapped_column(Id(), nullable=False)
    answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    inbound_email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    source: Mapped[str] = mapped_column(Code(20), nullable=False)
    question_key: Mapped[str | None] = mapped_column(Ascii(50), nullable=True)
    bank_position: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)  # 0006 (B78)


class OnboardingImportRow(Base):
    __tablename__ = "onboarding_import_rows"
    __table_args__ = (
        UniqueConstraint("import_id", "sheet", "excel_row", name="uq_onboarding_import_rows_row"),
        Index("ix_onboarding_import_rows_action", "import_id", "action"),
        ForeignKeyConstraint(["import_id"], ["onboarding_imports.id"], name="fk_oir_import"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_oir_airport"),
        Check("sheet IN ('airports','changes')", "ck_oir_sheet"),
        Check("action IN ('add','update','unchanged','skip','conflict')", "ck_oir_action"),
        Check("action <> 'skip' OR skip_reason IS NOT NULL", "ck_oir_skip_reason"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    import_id: Mapped[str] = mapped_column(Id(), nullable=False)
    sheet: Mapped[str] = mapped_column(Code(50), nullable=False)
    excel_row: Mapped[int] = mapped_column(Integer, nullable=False)
    icao_code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    action: Mapped[str] = mapped_column(Code(10), nullable=False)
    skip_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    diffs: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    raw_values: Mapped[Any] = mapped_column(JSON, nullable=False)
    airport_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    created_at: Mapped[datetime] = created_at_column()


class OnboardingZohoSubmission(StandardColumns, Base):
    """One Zoho Forms webhook delivery (B73, migration ``0004``): the payload as received (encrypted), how it was
    matched to an airport and the answer set made from it."""

    __tablename__ = "onboarding_zoho_submissions"
    __table_args__ = (
        UniqueConstraint("entry_hash", name="uq_onboarding_zoho_submissions_entry"),
        Index("ix_onboarding_zoho_submissions_status", "status", "received_at"),
        Index("ix_onboarding_zoho_submissions_airport", "airport_id", "received_at"),
        Index("ix_onboarding_zoho_submissions_email", "email_id", "airport_id"),
        Index("ix_onboarding_zoho_submissions_answer_set", "answer_set_id", "airport_id"),
        Index("ix_onboarding_zoho_submissions_retention", "payload_delete_after"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_ozs_airport"),
        ForeignKeyConstraint(
            ["email_id", "airport_id"], ["onboarding_emails.id", "onboarding_emails.airport_id"], name="fk_ozs_email"
        ),
        ForeignKeyConstraint(
            ["answer_set_id", "airport_id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_ozs_answer_set",
        ),
        Check("status IN ('answer_set_created','unmatched','no_answers','failed')", "ck_ozs_status"),
        Check("(status = 'answer_set_created') = (answer_set_id IS NOT NULL)", "ck_ozs_answer_set_iff_created"),
        Check("matched_by IS NULL OR matched_by IN ('ref','admin')", "ck_ozs_matched_by"),
        Check("matched_by IS NULL OR airport_id IS NOT NULL", "ck_ozs_matched_needs_airport"),
        Check("matched_by IS NULL OR matched_by <> 'admin' OR matched_by_user_id IS NOT NULL", "ck_ozs_admin_user"),
        Check("email_id IS NULL OR airport_id IS NOT NULL", "ck_ozs_email_needs_airport"),
        Check("answer_set_id IS NULL OR airport_id IS NOT NULL", "ck_ozs_set_needs_airport"),
        Check("payload_enc IS NULL OR enc_key_id IS NOT NULL", "ck_ozs_payload_key"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    entry_hash: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    status: Mapped[str] = mapped_column(Code(20), nullable=False)
    error: Mapped[str | None] = mapped_column(String(100), nullable=True)
    matched_by: Mapped[str | None] = mapped_column(Code(10), nullable=True)
    matched_by_user_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    airport_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    submitted_by_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    files: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    unknown_fields: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    warnings: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    payload_enc: Mapped[bytes | None] = mapped_column(mysql.MEDIUMBLOB, nullable=True)
    payload_delete_after: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    payload_deleted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    enc_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)


class OnboardingManualEntry(StandardColumns, Base):
    """A single-use link to the hosted form for a person who enters an airport's answers (B89, migration ``0007``):
    who opened it, the current answer set it was opened on, the reply it was typed from or the cycle awaiting an answer
    it answers (B90, ``0008``) and the set it created."""

    __tablename__ = "onboarding_manual_entries"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_onboarding_manual_entries_token"),
        Index("ix_onboarding_manual_entries_airport", "airport_id", "created_at"),
        Index("ix_onboarding_manual_entries_based_on", "based_on_answer_set_id", "airport_id"),
        Index("ix_onboarding_manual_entries_inbound", "inbound_email_id"),
        Index("ix_onboarding_manual_entries_answer_set", "answer_set_id", "airport_id"),
        Index("ix_onboarding_manual_entries_cycle", "cycle_id", "airport_id"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_ome_airport"),
        ForeignKeyConstraint(
            ["based_on_answer_set_id", "airport_id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_ome_based_on",
        ),
        ForeignKeyConstraint(["inbound_email_id"], ["onboarding_inbound_emails.id"], name="fk_ome_inbound"),
        ForeignKeyConstraint(
            ["cycle_id", "airport_id"],
            ["onboarding_cycles.id", "onboarding_cycles.airport_id"],
            name="fk_ome_cycle",
        ),
        ForeignKeyConstraint(
            ["answer_set_id", "airport_id"],
            ["onboarding_answer_sets.id", "onboarding_answer_sets.airport_id"],
            name="fk_ome_answer_set",
        ),
        Check("(used_at IS NULL) = (answer_set_id IS NULL)", "ck_ome_used_iff_answer_set"),
        Check("inbound_email_id IS NULL OR cycle_id IS NULL", "ck_ome_one_source"),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    token_hash: Mapped[bytes] = mapped_column(mysql.BINARY(32), nullable=False)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    based_on_answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    inbound_email_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    cycle_id: Mapped[str | None] = mapped_column(Id(), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    answer_set_id: Mapped[str | None] = mapped_column(Id(), nullable=True)


class OnboardingVendor(StandardColumns, Base):
    """B107 (migration 0010): a third-party vendor SimplyFly uses at an airport -- a ground handler, caterer or MRO the
    airport did not approve and has no tie to. Entered by people on the airport page only; never part of an answer set,
    the questionnaire, the forms or the emails. Removed rows are deleted (soft delete is for airports and recipients
    only); the change history keeps them."""

    __tablename__ = "onboarding_vendors"
    __table_args__ = (
        Index("ix_onboarding_vendors_airport", "airport_id", "category"),
        ForeignKeyConstraint(["airport_id"], ["onboarding_airports.id"], name="fk_ove_airport"),
        Check("category IN ('gha','catering','mro')", "ck_ove_category"),
        Check("email IS NOT NULL OR phone IS NOT NULL", "ck_ove_email_or_phone"),
        Check(
            "(account_holder_enc IS NULL) = (enc_key_id IS NULL) "
            "AND (account_number_enc IS NULL) = (enc_key_id IS NULL) AND (ifsc_enc IS NULL) = (enc_key_id IS NULL) "
            "AND (bank_branch_enc IS NULL OR enc_key_id IS NOT NULL)",
            "ck_ove_bank",
        ),
    )

    id: Mapped[str] = mapped_column(Id(), primary_key=True)
    airport_id: Mapped[str] = mapped_column(Id(), nullable=False)
    category: Mapped[str] = mapped_column(Code(20), nullable=False)
    organization_name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_person: Mapped[str | None] = mapped_column(String(150), nullable=True)
    email: Mapped[str | None] = mapped_column(Ascii(254), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # Bank details (B118, migration 0016): one account, all NULL when there is none.
    account_holder_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1200), nullable=True)
    bank_branch_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(1200), nullable=True)
    account_number_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(128), nullable=True)
    ifsc_enc: Mapped[bytes | None] = mapped_column(mysql.VARBINARY(128), nullable=True)
    enc_key_id: Mapped[str | None] = mapped_column(Ascii(20), nullable=True)
