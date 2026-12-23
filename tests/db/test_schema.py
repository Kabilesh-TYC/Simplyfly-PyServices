"""Schema tests (PRD database §14.2 ``test_schema.py``): the 29 tables of §7–§9 and the four login tables of 0009
(B104), ``onboarding_vendors`` of 0010 (B107), ``core_mail_accounts`` of 0012 (B111), the migration, refusals and
UTC."""

import json
import os
import re
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, String, event, inspect, text
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import DBAPIError, StatementError
from sqlalchemy.orm import Session

from pyservices.accounts import models as _accounts_models  # noqa: F401 - registers the accounts_* tables (B104)
from pyservices.core import clock
from pyservices.core.config import PROJECT_ROOT
from pyservices.core.db import SQL_MODE, VERSION_TABLE
from pyservices.core.ids import new_id
from pyservices.core.models import Base
from pyservices.core.models.core import (
    CoreAdminPermission,
    CoreFile,
    CoreJobRun,
    CorePermissionDefault,
    CoreSetting,
)
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingImport,
    OnboardingManualEntry,
    OnboardingRecipient,
)

HEAD = "0016"  # 0016_vendor_bank_details (B118)
PRD_DATABASE = PROJECT_ROOT / "docs" / "prd-database.md"
VIEW_CHECKS = {"core_permission_defaults": "ck_cpd_view_always_on", "core_admin_permissions": "ck_cap_view_always_on"}

# Every constraint and index name of §7, per table (PRIMARY KEY excluded).
CORE_CONSTRAINTS = {
    "core_settings": {"uq_core_settings_module_key"},
    "core_permission_defaults": {"uq_core_permission_defaults_module_key"},  # ck_cpd_view_always_on: dropped by 0002
    "core_admin_permissions": {
        "uq_core_admin_permissions_module_user_key",
        "ix_core_admin_permissions_user",  # ck_cap_view_always_on: dropped by 0002 (B44)
    },
    "core_change_sets": {
        "ix_core_change_sets_timeline",
        "ix_core_change_sets_module_occurred",
        "ix_core_change_sets_actor",
        "ix_core_change_sets_source",
        "ix_core_change_sets_related",
        "fk_ccs_restore_of",
        "ck_ccs_actor_type",
        "ck_ccs_admin_has_user",
        "ck_ccs_source",
        "ck_ccs_restore_reason",
        "ck_ccs_timeline_pair",
        "ck_ccs_related_pair",
    },
    "core_change_set_ips": {"ix_core_change_set_ips_delete_after", "fk_ccsip_change_set"},
    "core_field_changes": {
        "ix_core_field_changes_change_set",
        "ix_core_field_changes_entity",
        "fk_cfc_change_set",
        "ck_cfc_action",
        "ck_cfc_sensitive_no_values",
    },
    "core_field_change_secrets": {"ix_core_field_change_secrets_key", "fk_cfcs_field_change"},
    "core_files": {
        "uq_core_files_storage_key",
        "ix_core_files_sha256",
        "ix_core_files_retention",
        "ix_core_files_key",
        "ck_cf_purpose",
        "ck_cf_backend",
        "ck_cf_scan_status",
        "ck_cf_size",
    },
    "core_ai_calls": {
        "ix_core_ai_calls_module_created",
        "ix_core_ai_calls_related",
        "ck_cai_status",
        "ck_cai_provider",
    },
    "core_job_runs": {
        "uq_core_job_runs_one_queued_manual",
        "ix_core_job_runs_module_job_created",
        "ix_core_job_runs_status",
        "ck_cjr_job",
        "ck_cjr_trigger",
        "ck_cjr_status",
        "ck_cjr_manual_has_user",
    },
    "core_superadmins": {"uq_core_superadmins_user"},
    "core_mail_accounts": {  # 0012 (B111)
        "uq_core_mail_accounts_provider",
        "uq_core_mail_accounts_one_active",
        "ck_cma_provider",
        "ck_cma_secret_key",
        "ck_cma_secret_set",
        "ck_cma_ids",
        "ck_cma_check_ok",
    },
}
# 0009 (B104): PyServices' own login, the ``accounts`` package.
ACCOUNTS_CONSTRAINTS = {
    "accounts_admins": {"uq_accounts_admins_user", "uq_accounts_admins_email", "ck_aa_role", "ck_aa_email_lower"},
    "accounts_refresh_tokens": {"uq_accounts_refresh_tokens_user", "uq_accounts_refresh_tokens_token"},
    "accounts_password_otps": {"uq_accounts_password_otps_email", "ck_apo_attempts"},
    "accounts_login_failures": {"ix_accounts_login_failures_email"},
}
# 0010 (B107): third-party vendors of an airport.
VENDOR_CONSTRAINTS = {
    "onboarding_vendors": {
        "ix_onboarding_vendors_airport",
        "fk_ove_airport",
        "ck_ove_category",
        "ck_ove_email_or_phone",
        "ck_ove_bank",  # 0016 (B118)
    },
}
# Every constraint and index name of §8 and §9, per table (PRIMARY KEY excluded).
ONBOARDING_CONSTRAINTS = {
    "onboarding_imports": {
        "uq_onboarding_imports_one_open",
        "ix_onboarding_imports_created",
        "fk_oim_file",
        "fk_oim_change_set",
        "ck_oim_status",
    },
    "onboarding_airports": {
        "uq_onboarding_airports_icao",
        "uq_onboarding_airports_iata",
        "ix_onboarding_airports_state",
        "ix_onboarding_airports_operator_type",
        "ix_onboarding_airports_active_contactable",
        "ix_onboarding_airports_current_set",
        "fk_oa_source_import",
        "ck_oa_icao",
        "ck_oa_iata",
        "ck_oa_operator_type",
        "ck_oa_source",
        "ck_oa_not_contactable_reason",
        "fk_oa_current_answer_set",
    },
    "onboarding_airport_mailing": {
        "uq_onboarding_airport_mailing_airport",
        "ix_onboarding_airport_mailing_due",
        "fk_oam_airport",
        "ck_oam_interval",
        "ck_oam_pause_code",
        "ck_oam_pause_source",
        "ck_oam_pause_until_needs_code",
        "ck_oam_pause_code_source_pair",
        "ck_oam_next_kind",
        "ck_oam_next_pair",
    },
    "onboarding_recipients": {
        "uq_onboarding_recipients_live_email",
        "ix_onboarding_recipients_email",
        "ix_onboarding_recipients_airport_role",
        "ix_onboarding_recipients_source_inbound",
        "fk_orc_airport",
        "fk_orc_source_import",
        "fk_orc_source_inbound",
        "ck_orc_forwarded_inbound",
        "ck_orc_designation",
        "ck_orc_designation_other",
        "ck_orc_mail_role",
        "ck_orc_dnc_reason",
        "ck_orc_source",
        "ck_orc_bounce_count",
    },
    "onboarding_cycles": {
        "uq_onboarding_cycles_id_airport",
        "uq_onboarding_cycles_airport_number",
        "uq_onboarding_cycles_one_open",
        "ix_onboarding_cycles_closing_set",
        "fk_ocy_airport",
        "ck_ocy_number",
        "ck_ocy_purpose",
        "ck_ocy_status",
        "ck_ocy_cancel_reason",
        "ck_ocy_closed_at",
        "ck_ocy_reminders",
        "fk_ocy_closing_answer_set",
    },
    "onboarding_emails": {
        "uq_onboarding_emails_id_airport",
        "uq_onboarding_emails_message_id",
        "uq_onboarding_emails_form_token",
        "uq_onboarding_emails_reply_token",
        "ix_onboarding_emails_status_queued",
        "ix_onboarding_emails_sent",
        "ix_onboarding_emails_airport_sent",
        "ix_onboarding_emails_cycle",
        "ix_onboarding_emails_answer_set",
        "ix_onboarding_emails_forward_recipient",
        "ix_onboarding_emails_forward_inbound",
        "fk_oe_airport",
        "fk_oe_forward_recipient",
        "fk_oe_forward_inbound",
        "ck_oe_forward",
        "fk_oe_cycle",
        "ck_oe_kind",
        "ck_oe_status",
        "ck_oe_triggered_by",
        "ck_oe_admin_has_user",
        "ck_oe_cycle_required",
        "ck_oe_notice_answer_set",
        "ck_oe_notice_only_status",
        "ck_oe_discard_reason",
        "ck_oe_attempts",
        "fk_oe_answer_set",
    },
    "onboarding_email_recipients": {
        "uq_onboarding_email_recipients_email_address",
        "ix_onboarding_email_recipients_recipient",
        "fk_oer_email",
        "fk_oer_recipient",
        "ck_oer_role",
    },
    "onboarding_inbound_emails": {
        "uq_onboarding_inbound_emails_imap",
        "uq_onboarding_inbound_emails_event",
        "uq_onboarding_inbound_emails_message_id",
        "ix_onboarding_inbound_emails_match",
        "ix_onboarding_inbound_emails_processing",
        "ix_onboarding_inbound_emails_from",
        "ix_onboarding_inbound_emails_retention",
        "ix_onboarding_inbound_emails_airport",
        "ix_onboarding_inbound_emails_matched_email",
        "fk_oie_airport",
        "fk_oie_email",
        "fk_oie_ai_call",
        "fk_oie_raw_file",
        "ck_oie_received_via",
        "ck_oie_kind",
        "ck_oie_match_status",
        "ck_oie_matched_by",
        "ck_oie_matched_needs_airport",
        "ck_oie_email_needs_airport",
        "ck_oie_admin_match_user",
        "ck_oie_processing",
        "ck_oie_parse_method",
        "ck_oie_body_key",
    },
    "onboarding_inbox_state": {"uq_onboarding_inbox_state_mailbox_folder"},
    "onboarding_answer_sets": {
        "uq_onboarding_answer_sets_id_airport",
        "uq_onboarding_answer_sets_airport_version",
        "ix_onboarding_answer_sets_status_submitted",
        "ix_onboarding_answer_sets_airport_status",
        "ix_onboarding_answer_sets_inbound",
        "ix_onboarding_answer_sets_cycle",
        "ix_onboarding_answer_sets_email",
        "ix_onboarding_answer_sets_raw_retention",
        "ix_onboarding_answer_sets_based_on",
        "fk_oas_airport",
        "fk_oas_cycle",
        "fk_oas_email",
        "fk_oas_inbound",
        "fk_oas_based_on",
        "ck_oas_channel",
        "ck_oas_parse_method",
        "ck_oas_channel_method",
        "ck_oas_status",
        "ck_oas_version_iff_confirmed",
        "ck_oas_reject_note",
        "ck_oas_payload_key",
    },
    "onboarding_answers": {"fk_oan_answer_set"},
    "onboarding_answer_contacts": {
        "uq_onboarding_answer_contacts_position",
        "ix_onboarding_answer_contacts_email",
        "ix_onboarding_answer_contacts_phone",
        "fk_oac_answer_set",
        "ck_oac_category",
        "ck_oac_position",
        "ck_oac_email_or_phone",
        "ck_oac_slot_request_email",
        "ck_oac_slot_followup_phone",
    },
    "onboarding_answer_bank_accounts": {
        "uq_onboarding_answer_bank_accounts_position",
        "ix_onboarding_answer_bank_accounts_hmac",
        "ix_onboarding_answer_bank_accounts_latest",
        "ix_onboarding_answer_bank_accounts_key",
        "fk_oba_answer_set",
        "ck_oba_purpose",
        "ck_oba_position",
        "ck_oba_fee_description",
        "ck_oba_hmac_pair",
        "ck_oba_validation_status",
        "ck_oba_ack_reason",
        "ck_oba_removed_by",
        "fk_oba_latest_validation",
    },
    "onboarding_bank_validations": {
        "ix_onboarding_bank_validations_account",
        "ix_onboarding_bank_validations_status_requested",
        "ix_onboarding_bank_validations_requested",
        "fk_obv_account",
        "ck_obv_method",
        "ck_obv_provider_needed",
        "ck_obv_status",
        "ck_obv_score",
        "ck_obv_triggered_by",
        "ck_obv_admin_has_user",
        "ck_obv_enc_key",
    },
    "onboarding_attachments": {
        "uq_onboarding_attachments_file",
        "ix_onboarding_attachments_answer_set",
        "ix_onboarding_attachments_inbound",
        "fk_oat_file",
        "fk_oat_answer_set",
        "fk_oat_inbound",
        "ck_oat_owner",
        "ck_oat_source",
        "ck_oat_source_owner",
        "ck_oat_bank_position",  # 0006 (B78)
    },
    "onboarding_import_rows": {
        "uq_onboarding_import_rows_row",
        "ix_onboarding_import_rows_action",
        "fk_oir_import",
        "fk_oir_airport",
        "ck_oir_sheet",
        "ck_oir_action",
        "ck_oir_skip_reason",
    },
    "onboarding_zoho_submissions": {  # 0004 (B73)
        "uq_onboarding_zoho_submissions_entry",
        "ix_onboarding_zoho_submissions_status",
        "ix_onboarding_zoho_submissions_airport",
        "ix_onboarding_zoho_submissions_email",
        "ix_onboarding_zoho_submissions_answer_set",
        "ix_onboarding_zoho_submissions_retention",
        "fk_ozs_airport",
        "fk_ozs_email",
        "fk_ozs_answer_set",
        "ck_ozs_status",
        "ck_ozs_answer_set_iff_created",
        "ck_ozs_matched_by",
        "ck_ozs_matched_needs_airport",
        "ck_ozs_admin_user",
        "ck_ozs_email_needs_airport",
        "ck_ozs_set_needs_airport",
        "ck_ozs_payload_key",
    },
    "onboarding_manual_entries": {  # 0007 (B89)
        "uq_onboarding_manual_entries_token",
        "ix_onboarding_manual_entries_airport",
        "ix_onboarding_manual_entries_based_on",
        "ix_onboarding_manual_entries_inbound",
        "ix_onboarding_manual_entries_answer_set",
        "ix_onboarding_manual_entries_cycle",  # 0008 (B90)
        "fk_ome_airport",
        "fk_ome_based_on",
        "fk_ome_inbound",
        "fk_ome_answer_set",
        "fk_ome_cycle",  # 0008 (B90)
        "ck_ome_used_iff_answer_set",
        "ck_ome_one_source",  # 0008 (B90)
    },
}
CONSTRAINTS = CORE_CONSTRAINTS | ONBOARDING_CONSTRAINTS | ACCOUNTS_CONSTRAINTS | VENDOR_CONSTRAINTS
TABLES = set(CONSTRAINTS)

_MYSQL = mysql.dialect()
_TYPE_ALIASES = {"integer": "int", "bool": "tinyint(1)"}  # SQLAlchemy's name -> information_schema.COLUMN_TYPE
_DEFAULT_COLLATION = {"utf8mb4": "utf8mb4_0900_ai_ci", "ascii": "ascii_general_ci"}


def _model_column(column) -> dict:
    """What information_schema.COLUMNS must show for a model column."""
    compiled = column.type.compile(dialect=_MYSQL)
    compiled = re.sub(r" CHARACTER SET \w+( COLLATE \w+)?", "", compiled).lower().replace(" ", "")
    base, paren, rest = compiled.partition("(")
    column_type = _TYPE_ALIASES.get(base, base) + paren + rest
    charset = collation = None
    if isinstance(column.type, String):
        charset = getattr(column.type, "charset", None) or "utf8mb4"
        collation = getattr(column.type, "collation", None) or _DEFAULT_COLLATION[charset]
    return {
        "type": column_type,
        "nullable": column.nullable,
        "charset": charset,
        "collation": collation,
        "generated": column.computed is not None,
    }


def _db_columns(connection, table: str) -> dict[str, dict]:
    rows = connection.execute(
        text(
            "SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, CHARACTER_SET_NAME, COLLATION_NAME, EXTRA "
            "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t "
            "ORDER BY ORDINAL_POSITION"
        ),
        {"t": table},
    )
    columns = {}
    for r in rows:
        is_text = r.CHARACTER_SET_NAME is not None  # MySQL names a character set for character columns only
        columns[r.COLUMN_NAME] = {
            "type": r.COLUMN_TYPE.replace(" ", ""),  # "tinyint unsigned"; the model side drops spaces too
            "nullable": r.IS_NULLABLE == "YES",
            "charset": r.CHARACTER_SET_NAME if is_text else None,
            "collation": r.COLLATION_NAME if is_text else None,
            "generated": r.EXTRA.upper() in ("STORED GENERATED", "VIRTUAL GENERATED"),
        }
    return columns


def _db_constraint_names(connection, table: str) -> set[str]:
    params = {"t": table}
    indexes = connection.execute(
        text(
            "SELECT DISTINCT INDEX_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND INDEX_NAME <> 'PRIMARY'"
        ),
        params,
    ).scalars()
    constraints = connection.execute(
        text(
            "SELECT CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = :t AND CONSTRAINT_TYPE <> 'PRIMARY KEY'"
        ),
        params,
    ).scalars()
    return set(indexes) | set(constraints)


def _model_constraint_names(table: str) -> set[str]:
    model = Base.metadata.tables[table]
    names = {index.name for index in model.indexes}
    names |= {c.name for c in model.constraints if c is not model.primary_key}
    return names


def _db_tables(connection) -> set[str]:
    return set(inspect(connection).get_table_names())


def _db_trigger_count(connection) -> int:
    sql = "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = DATABASE()"
    return connection.execute(text(sql)).scalar_one()


def _db_version(connection) -> str | None:
    return connection.execute(text(f"SELECT version_num FROM {VERSION_TABLE}")).scalar_one_or_none()


def _db_foreign_keys(connection) -> set[tuple[str, str]]:
    sql = (
        "SELECT TABLE_NAME, CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
        "WHERE TABLE_SCHEMA = DATABASE() AND CONSTRAINT_TYPE = 'FOREIGN KEY'"
    )
    return {tuple(row) for row in connection.execute(text(sql))}


def _model_foreign_keys() -> set[tuple[str, str]]:
    return {(table.name, fk.name) for table in Base.metadata.tables.values() for fk in table.foreign_key_constraints}


def _assert_full_schema(connection, *extra_tables: str) -> None:
    """All 34 tables (plus ``extra_tables``), every foreign key, the 6 history triggers and version ``HEAD``."""
    assert _db_tables(connection) == TABLES | {VERSION_TABLE, *extra_tables}
    assert _db_foreign_keys(connection) == _model_foreign_keys()  # includes the four §9 keys
    assert _db_trigger_count(connection) == 6
    assert _db_version(connection) == HEAD


# --- Tables, columns, constraints ----------------------------------------------------------------


def test_35_tables_exist(test_engine: Engine):
    # 29, the four login tables of 0009 (B104), onboarding_vendors of 0010 (B107) and core_mail_accounts of 0012 (B111)
    assert len(TABLES) == 35
    with test_engine.connect() as connection:
        _assert_full_schema(connection)
    assert set(Base.metadata.tables) == TABLES


@pytest.mark.parametrize("table", sorted(TABLES))
def test_columns_equal_the_model(test_engine: Engine, table: str):
    with test_engine.connect() as connection:
        db_columns = _db_columns(connection, table)
    model_columns = {c.name: _model_column(c) for c in Base.metadata.tables[table].columns}
    assert list(db_columns) == list(model_columns)  # same names, same order
    assert db_columns == model_columns


@pytest.mark.parametrize("table", sorted(TABLES))
def test_constraint_names(test_engine: Engine, table: str):
    with test_engine.connect() as connection:
        db_names = _db_constraint_names(connection, table)
    assert db_names == CONSTRAINTS[table]
    assert _model_constraint_names(table) == CONSTRAINTS[table]


def test_downgrade_base_leaves_no_table_and_upgrade_restores(test_engine: Engine, alembic_config: Config):
    command.downgrade(alembic_config, "base")
    try:
        with test_engine.connect() as connection:
            assert _db_tables(connection) == {VERSION_TABLE}
            assert _db_version(connection) is None
            assert _db_trigger_count(connection) == 0
    finally:
        command.upgrade(alembic_config, "head")
    with test_engine.connect() as connection:
        _assert_full_schema(connection)


def test_leftover_clean_up_recovers_a_half_applied_schema(
    test_engine: Engine, alembic_config: Config, rebuild_schema: Callable[[], None]
):
    migration = ScriptDirectory.from_config(alembic_config).get_revision("0001").module
    command.downgrade(alembic_config, "base")
    try:
        with test_engine.connect() as connection:
            connection.execute(text("CREATE TABLE keep_me (id INT PRIMARY KEY)"))  # not ours: must survive
            # A migration that stopped after four tables and one trigger (MySQL committed each statement).
            for statement in (*migration.CORE_TABLES[:4], migration.HISTORY_TRIGGERS[0]):
                connection.execute(text(statement))
        with pytest.raises(DBAPIError, match="already exists"):
            command.upgrade(alembic_config, "head")

        rebuild_schema()

        with test_engine.connect() as connection:
            _assert_full_schema(connection, "keep_me")
    except BaseException:
        rebuild_schema()  # leave a usable schema for the other tests
        raise
    finally:
        with test_engine.connect() as connection:
            connection.execute(text("DROP TABLE IF EXISTS keep_me"))


def test_migrations_set_a_short_lock_wait_timeout(test_engine: Engine, alembic_config: Config):
    set_timeout = "SET SESSION lock_wait_timeout = 30"
    executed: list[str] = []

    def record(conn, cursor, statement, *args) -> None:
        executed.append(statement)

    event.listen(Engine, "before_cursor_execute", record)  # every engine, however env.py builds it
    try:
        command.upgrade(alembic_config, "head")  # already at head: only the session set-up and the version check run
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert set_timeout in executed
    after_set = executed[executed.index(set_timeout) + 1 :]
    assert any(VERSION_TABLE in statement for statement in after_set)  # Alembic's own work comes after the SET


def test_fresh_connection_runs_in_utc(own_engine: Engine):
    with own_engine.connect() as connection:
        assert connection.execute(text("SELECT @@session.time_zone")).scalar_one() == "+00:00"


def test_fresh_connection_is_strict_and_hides_parameters(own_engine: Engine):
    with own_engine.connect() as connection:
        sql_mode = connection.execute(text("SELECT @@session.sql_mode")).scalar_one()
        assert set(sql_mode.split(",")) == set(SQL_MODE.split(","))
        # a too-long value is refused, never cut; the error carries no query value
        with pytest.raises(DBAPIError) as excinfo:
            connection.execute(text("CREATE TEMPORARY TABLE t_strict (v VARCHAR(3))"))
            connection.execute(text("INSERT INTO t_strict (v) VALUES (:v)"), {"v": "PARAMSENTINEL"})
        assert "PARAMSENTINEL" not in str(excinfo.value)
        assert "hidden" in str(excinfo.value)


# --- Refusals (core part) -------------------------------------------------------------------------


def _assert_refused(session: Session, row: object | None, constraint: str) -> None:
    """Flushing ``row`` (or, with None, the pending changes) fails on ``constraint``; the session stays usable."""
    with pytest.raises(DBAPIError) as excinfo, session.begin_nested():
        if row is not None:
            session.add(row)
        session.flush()
    assert constraint in str(excinfo.value.orig)


def _job_run(**values) -> CoreJobRun:
    defaults = {"id": new_id(), "module": "onboarding", "job": "sender", "run_trigger": "schedule"}
    return CoreJobRun(**(defaults | values))


def test_sensitive_field_change_with_values_refused(db_session: Session, new_change_set, new_field_change):
    change_set = new_change_set()
    db_session.add(change_set)
    db_session.flush()

    refused = "ck_cfc_sensitive_no_values"
    _assert_refused(db_session, new_field_change(change_set.id, old_value="a@example.com"), refused)
    _assert_refused(db_session, new_field_change(change_set.id, new_value="b@example.com"), refused)
    db_session.add(new_field_change(change_set.id))  # sensitive without values is fine
    db_session.add(new_field_change(change_set.id, is_sensitive=False, old_value="a", new_value="b"))
    db_session.flush()


def test_second_queued_manual_job_run_refused(db_session: Session):
    db_session.add(_job_run(run_trigger="manual", requested_by="1", status="queued"))
    db_session.flush()
    second = _job_run(run_trigger="manual", requested_by="2", status="queued")
    _assert_refused(db_session, second, "uq_core_job_runs_one_queued_manual")
    db_session.add(_job_run(run_trigger="manual", requested_by="2", status="succeeded"))  # not queued: fine
    db_session.flush()


def test_second_scheduled_job_run_allowed(db_session: Session):
    db_session.add_all([_job_run(status="running"), _job_run(status="running"), _job_run(status="queued")])
    db_session.flush()
    markers = db_session.execute(text("SELECT queued_manual_marker FROM core_job_runs")).scalars().all()
    assert markers == [None, None, None]


def test_view_permission_stored_as_false_accepted(db_session: Session):
    """B44: ``view`` may be false; the two CHECKs of 0001 are gone after head."""
    view = {"module": "onboarding", "permission_key": "onboarding.view"}
    db_session.add(CorePermissionDefault(id=new_id(), allowed=False, **view))
    db_session.add(CoreAdminPermission(id=new_id(), admin_user_id="7", allowed=False, **view))
    db_session.flush()
    names = {name for table in VIEW_CHECKS for name in _db_constraint_names(db_session.connection(), table)}
    assert names.isdisjoint(VIEW_CHECKS.values())


def _view_rows(connection) -> list[tuple[str, str, bool]]:
    rows = []
    for table in VIEW_CHECKS:
        sql = f"SELECT permission_key, allowed FROM {table} ORDER BY permission_key, allowed"
        rows.extend((table, key, bool(allowed)) for key, allowed in connection.execute(text(sql)))
    return rows


def _insert(table: str, key: str, allowed: bool) -> str:
    if table == "core_admin_permissions":
        return (
            f"INSERT INTO {table} (id, module, admin_user_id, permission_key, allowed) "
            f"VALUES ('{new_id()}', 'onboarding', '7', '{key}', {allowed})"
        )
    return (
        f"INSERT INTO {table} (id, module, permission_key, allowed) "
        f"VALUES ('{new_id()}', 'onboarding', '{key}', {allowed})"
    )


def test_view_grantable_checks_are_the_ones_of_0001(alembic_config: Config):
    """0002's downgrade adds back the exact constraint text of 0001_initial."""
    scripts = ScriptDirectory.from_config(alembic_config)
    initial, grantable = scripts.get_revision("0001").module, scripts.get_revision("0002").module
    assert scripts.get_current_head() == HEAD and grantable.down_revision == "0001"
    created = "\n".join(initial.CORE_TABLES)
    for table, constraint in grantable.VIEW_CHECKS:
        assert VIEW_CHECKS[table] == constraint
        assert f"CONSTRAINT {constraint} {grantable.VIEW_CHECK}" in created


def test_view_grantable_upgrade_downgrade_upgrade(test_engine: Engine, alembic_config: Config):
    """Down with ``view = FALSE`` rows present: those rows are deleted, the others stay, both CHECKs come back and
    refuse a false ``view``; up again drops them."""
    rows = [
        ("core_permission_defaults", "onboarding.view", False),
        ("core_permission_defaults", "onboarding.bank.reveal", False),
        ("core_admin_permissions", "onboarding.view", False),
        ("core_admin_permissions", "onboarding.bank.reveal", True),
    ]
    try:
        with test_engine.begin() as connection:
            for row in rows:
                connection.execute(text(_insert(*row)))
        command.downgrade(alembic_config, "0001")
        with test_engine.connect() as connection:
            assert _db_version(connection) == "0001"
            assert _view_rows(connection) == [row for row in rows if row[1] != "onboarding.view"]
            for table, constraint in VIEW_CHECKS.items():
                assert constraint in _db_constraint_names(connection, table)
                with pytest.raises(DBAPIError, match=constraint):
                    connection.execute(text(_insert(table, "onboarding.view", False)))
                connection.rollback()
        command.upgrade(alembic_config, "head")
        with test_engine.begin() as connection:
            _assert_full_schema(connection)
            for table, constraint in VIEW_CHECKS.items():
                assert constraint not in _db_constraint_names(connection, table)
                connection.execute(text(_insert(table, "onboarding.view", False)))  # accepted again
    finally:
        with test_engine.begin() as connection:
            for table in VIEW_CHECKS:
                connection.execute(text(f"DELETE FROM {table}"))
        command.upgrade(alembic_config, "head")


def test_zoho_forms_checks_are_the_ones_of_0001(alembic_config: Config):
    """0004's downgrade adds back the exact CHECK text of 0001_initial (B73)."""
    scripts = ScriptDirectory.from_config(alembic_config)
    initial, zoho = scripts.get_revision("0001").module, scripts.get_revision("0004").module
    assert zoho.down_revision == "0003"
    created = "\n".join(initial.ONBOARDING_TABLES)
    for _, constraint, old, new in zoho.CHECKS:
        assert f"CONSTRAINT {constraint} {old}" in created
        assert new != old
    assert zoho.SUBMISSIONS_TABLE in PRD_DATABASE.read_text(encoding="utf-8")  # the DDL of DB §8.17, verbatim


def test_zoho_forms_downgrade_refuses_while_used_then_round_trips(test_engine: Engine, alembic_config: Config):
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO onboarding_zoho_submissions (id, received_at, entry_hash, status) "
                    "VALUES (:id, UTC_TIMESTAMP(6), :hash, 'unmatched')"
                ),
                {"id": new_id(), "hash": b"h" * 32},
            )
        with pytest.raises(RuntimeError, match="Zoho Forms"):
            command.downgrade(alembic_config, "0003")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_zoho_submissions"))
        command.downgrade(alembic_config, "0003")
        with test_engine.connect() as connection:
            assert _db_version(connection) == "0003"
            assert "onboarding_zoho_submissions" not in _db_tables(connection)
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            _assert_full_schema(connection)
    finally:
        with test_engine.begin() as connection:
            if "onboarding_zoho_submissions" in _db_tables(connection):
                connection.execute(text("DELETE FROM onboarding_zoho_submissions"))
        command.upgrade(alembic_config, "head")


def test_answers_followup_checks_are_the_ones_before(alembic_config: Config):
    """0005's downgrade adds back the exact CHECK text it replaced: ck_oe_kind as 0003 made it, the others as
    0001_initial (B75); the new text is the DDL of DB §8.6."""
    scripts = ScriptDirectory.from_config(alembic_config)
    initial = scripts.get_revision("0001").module
    forwarding, followup = scripts.get_revision("0003").module, scripts.get_revision("0005").module
    assert followup.down_revision == "0004"
    created = "\n".join(initial.ONBOARDING_TABLES)
    prd = PRD_DATABASE.read_text(encoding="utf-8")
    kinds = {constraint: new for _, constraint, _, new in forwarding.CHECKS}
    for constraint, old, new in followup.CHECKS:
        before = kinds[constraint] == old if constraint == "ck_oe_kind" else f"CONSTRAINT {constraint} {old}" in created
        assert before
        assert f"CONSTRAINT {constraint} {new}" in prd and new != old


def test_answers_followup_downgrade_refuses_while_used_then_round_trips(test_engine: Engine, alembic_config: Config):
    airport_id, answer_set_id, email_id = new_id(), new_id(), new_id()
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO onboarding_airports (id, icao_code, name, operator_name, operator_type, state, city, "
                    "atc_satco_applicable, email_contactable, is_active, source) VALUES (:id, 'VZZF', 'Test Airport', "
                    "'Test Operator', 'private', 'Test State', 'Test City', FALSE, TRUE, TRUE, 'manual')"
                ),
                {"id": airport_id},
            )
            connection.execute(
                text(
                    "INSERT INTO onboarding_answer_sets (id, airport_id, questionnaire_version, channel, parse_method, "
                    "status) VALUES (:id, :airport, 'v3', 'email_reply', 'rules', 'needs_review')"
                ),
                {"id": answer_set_id, "airport": airport_id},
            )
            connection.execute(
                text(
                    "INSERT INTO onboarding_emails (id, airport_id, answer_set_id, kind, triggered_by, "
                    "triggered_by_user_id, template_key, template_version, render_context, subject, form_token_hash, "
                    "reply_token_hash, link_expires_at, message_id, status, settings_snapshot) VALUES (:id, :airport, "
                    ":answer_set, 'answers_followup', 'admin', '7', 'answers_followup', '1', '{}', 'Test', :form, "
                    ":reply, UTC_TIMESTAMP(6), '<f@pyservices.test>', 'awaiting_approval', '{}')"
                ),
                {
                    "id": email_id,
                    "airport": airport_id,
                    "answer_set": answer_set_id,
                    "form": b"f" * 32,
                    "reply": b"r" * 32,
                },
            )
        with pytest.raises(RuntimeError, match="follow-up"):
            command.downgrade(alembic_config, "0004")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_emails WHERE id = :id"), {"id": email_id})
        command.downgrade(alembic_config, "0004")
        with test_engine.connect() as connection:
            assert _db_version(connection) == "0004"
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            _assert_full_schema(connection)
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_emails WHERE id = :id"), {"id": email_id})
            connection.execute(text("DELETE FROM onboarding_answer_sets WHERE id = :id"), {"id": answer_set_id})
            connection.execute(text("DELETE FROM onboarding_airports WHERE id = :id"), {"id": airport_id})
        command.upgrade(alembic_config, "head")


def test_manual_entries_table_is_the_prd_ddl(alembic_config: Config):
    """0007 (B89): the DDL of DB §8.18, verbatim."""
    entries = ScriptDirectory.from_config(alembic_config).get_revision("0007").module
    assert entries.down_revision == "0006"
    assert entries.ENTRIES_TABLE in PRD_DATABASE.read_text(encoding="utf-8")


def test_manual_entries_downgrade_refuses_while_used_then_round_trips(test_engine: Engine, alembic_config: Config):
    airport_id, entry_id = new_id(), new_id()
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO onboarding_airports (id, icao_code, name, operator_name, operator_type, state, city, "
                    "atc_satco_applicable, email_contactable, is_active, source) VALUES (:id, 'VZZM', 'Test Airport', "
                    "'Test Operator', 'private', 'Test State', 'Test City', FALSE, TRUE, TRUE, 'manual')"
                ),
                {"id": airport_id},
            )
            connection.execute(
                text(
                    "INSERT INTO onboarding_manual_entries (id, airport_id, token_hash, user_id, expires_at) "
                    "VALUES (:id, :airport, :hash, '7', UTC_TIMESTAMP(6))"
                ),
                {"id": entry_id, "airport": airport_id, "hash": b"m" * 32},
            )
        with pytest.raises(RuntimeError, match="manual entry links exist"):
            command.downgrade(alembic_config, "0006")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_manual_entries WHERE id = :id"), {"id": entry_id})
        command.downgrade(alembic_config, "0006")
        with test_engine.connect() as connection:
            assert _db_version(connection) == "0006"
            assert "onboarding_manual_entries" not in _db_tables(connection)
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            _assert_full_schema(connection)
    finally:
        with test_engine.begin() as connection:
            if "onboarding_manual_entries" in _db_tables(connection):
                connection.execute(text("DELETE FROM onboarding_manual_entries WHERE id = :id"), {"id": entry_id})
            connection.execute(text("DELETE FROM onboarding_airports WHERE id = :id"), {"id": airport_id})
        command.upgrade(alembic_config, "head")


def test_manual_entry_used_iff_answer_set(db_session: Session):
    airport = _airport("VZZN")
    _add(db_session, airport)
    now = clock.utcnow()
    entry = OnboardingManualEntry(
        id=new_id(), airport_id=airport.id, token_hash=b"n" * 32, user_id="7", expires_at=now, used_at=now
    )
    _assert_refused(db_session, entry, "ck_ome_used_iff_answer_set")


def test_manual_entry_cycle_is_the_prd_ddl(alembic_config: Config):
    """0008 (B90): the ALTER of DB §8.18, verbatim; it follows 0007."""
    module = ScriptDirectory.from_config(alembic_config).get_revision("0008").module
    assert module.down_revision == "0007"
    assert f"{module.ALTER};" in PRD_DATABASE.read_text(encoding="utf-8")


def test_manual_entry_reply_or_cycle(db_session: Session):
    """0008 (B90): a link is typed from a reply or answers a cycle, not both (the CHECK fires before the keys)."""
    airport = _airport("VZZO")
    cycle = _cycle(airport)
    _add(db_session, airport, cycle)
    entry = OnboardingManualEntry(
        id=new_id(),
        airport_id=airport.id,
        token_hash=b"o" * 32,
        user_id="7",
        expires_at=clock.utcnow(),
        inbound_email_id=new_id(),
        cycle_id=cycle.id,
    )
    _assert_refused(db_session, entry, "ck_ome_one_source")


# --- Refusals (onboarding part) -------------------------------------------------------------------
# Rows are added and flushed one at a time (``_add``): the models have no relationships, so a single flush would not
# order the inserts by their foreign keys.


def _add(session: Session, *rows: object) -> None:
    for row in rows:
        session.add(row)
        session.flush()


def _airport(icao: str, **values) -> OnboardingAirport:
    defaults = {
        "id": new_id(),
        "icao_code": icao,
        "name": f"{icao} Test Airport",
        "operator_name": "Test Operator",
        "operator_type": "aai",
        "state": "Test State",
        "city": "Test City",
        "atc_satco_applicable": False,
        "email_contactable": True,
        "source": "manual",
    }
    return OnboardingAirport(**(defaults | values))


def _cycle(airport: OnboardingAirport, **values) -> OnboardingCycle:
    defaults = {
        "id": new_id(),
        "airport_id": airport.id,
        "cycle_number": 1,
        "purpose": "first_request",
        "status": "awaiting_answer",
        "started_at": clock.utcnow(),
    }
    return OnboardingCycle(**(defaults | values))


def _email(airport: OnboardingAirport, cycle: OnboardingCycle | None, **values) -> OnboardingEmail:
    defaults = {
        "id": new_id(),
        "airport_id": airport.id,
        "cycle_id": cycle.id if cycle else None,
        "kind": "request",
        "triggered_by": "system",
        "template_key": "onboarding_request",
        "template_version": "v3",
        "render_context": {},
        "subject": "Test subject",
        "form_token_hash": os.urandom(32),
        "reply_token_hash": os.urandom(32),
        "link_expires_at": clock.utcnow(),
        "message_id": f"<{uuid.uuid4().hex}@pyservices.test>",
        "status": "queued",
        "settings_snapshot": {"ignoreWindow": False},
    }
    return OnboardingEmail(**(defaults | values))


def _answer_set(airport: OnboardingAirport, **values) -> OnboardingAnswerSet:
    defaults = {
        "id": new_id(),
        "airport_id": airport.id,
        "questionnaire_version": "v3",
        "channel": "hosted_form",
        "parse_method": "form",
        "status": "needs_review",
    }
    return OnboardingAnswerSet(**(defaults | values))


def _recipient(airport: OnboardingAirport, email: str, **values) -> OnboardingRecipient:
    defaults = {
        "id": new_id(),
        "airport_id": airport.id,
        "designation": "apd",
        "email": email,
        "mail_role": "to",
        "source": "manual",
    }
    return OnboardingRecipient(**(defaults | values))


def _file(**values) -> CoreFile:
    file_id = new_id()
    defaults = {
        "id": file_id,
        "module": "onboarding",
        "purpose": "excel_import",
        "storage_backend": "local",
        "storage_key": f"test/{file_id}",
        "original_filename": "test.xlsx",
        "content_type": "application/octet-stream",
        "size_bytes": 10,
        "sha256": bytes(32),
        "enc_key_id": "k1",
    }
    return CoreFile(**(defaults | values))


@pytest.mark.parametrize("icao", ["vomm", "VOM1"])
def test_invalid_icao_refused(db_session: Session, icao: str):
    _assert_refused(db_session, _airport(icao), "ck_oa_icao")


@pytest.mark.parametrize("iata", ["maa", "MA1"])
def test_invalid_iata_refused(db_session: Session, iata: str):
    _assert_refused(db_session, _airport("VOMM", iata_code=iata), "ck_oa_iata")


def test_duplicate_icao_refused_even_when_soft_deleted(db_session: Session):
    _add(db_session, _airport("VOMM", deleted_at=clock.utcnow()))
    _assert_refused(db_session, _airport("VOMM"), "uq_onboarding_airports_icao")


def test_duplicate_iata_refused(db_session: Session):
    _add(db_session, _airport("VOMM", iata_code="MAA"))
    _assert_refused(db_session, _airport("VOBL", iata_code="MAA"), "uq_onboarding_airports_iata")
    _add(db_session, _airport("VOBG"), _airport("VOHS"))  # several airports without IATA are fine


def test_not_contactable_without_reason_refused(db_session: Session):
    _assert_refused(db_session, _airport("VOMM", email_contactable=False), "ck_oa_not_contactable_reason")
    _add(db_session, _airport("VOMM", email_contactable=False, not_contactable_reason="No email address"))


def test_paused_until_without_pause_code_refused(db_session: Session):
    airport = _airport("VOMM")
    _add(db_session, airport)
    mailing = {"airport_id": airport.id, "auto_mailing_enabled": True, "paused_until": clock.utcnow()}
    refused = OnboardingAirportMailing(id=new_id(), **mailing)
    _assert_refused(db_session, refused, "ck_oam_pause_until_needs_code")
    _add(db_session, OnboardingAirportMailing(id=new_id(), **mailing, pause_code="admin", pause_source="admin"))


def test_second_live_recipient_with_same_email_refused_but_allowed_after_soft_delete(db_session: Session):
    airport = _airport("VOMM")
    first = _recipient(airport, "apd@example.com")
    _add(db_session, airport, first)
    _assert_refused(db_session, _recipient(airport, " APD@Example.com "), "uq_onboarding_recipients_live_email")

    first.deleted_at = clock.utcnow()
    db_session.flush()
    _add(db_session, _recipient(airport, " APD@Example.com "))


def test_second_open_cycle_refused(db_session: Session):
    airport = _airport("VOMM")
    _add(db_session, airport, _cycle(airport))
    _assert_refused(
        db_session, _cycle(airport, cycle_number=2, status="answer_received"), "uq_onboarding_cycles_one_open"
    )
    _add(db_session, _cycle(airport, cycle_number=3, status="closed", closed_at=clock.utcnow()))  # closed: fine


def test_email_pointing_to_another_airports_cycle_refused(db_session: Session):
    airport, other = _airport("VOMM"), _airport("VOBL")
    other_cycle = _cycle(other)
    _add(db_session, airport, other, other_cycle)
    _assert_refused(db_session, _email(airport, other_cycle), "fk_oe_cycle")
    _add(db_session, _email(other, other_cycle))


def test_request_email_without_cycle_refused(db_session: Session):
    airport = _airport("VOMM")
    _add(db_session, airport)
    _assert_refused(db_session, _email(airport, None), "ck_oe_cycle_required")


def test_current_answer_set_of_another_airport_refused(db_session: Session):
    airport, other = _airport("VOMM"), _airport("VOBL")
    own_set, other_set = _answer_set(airport), _answer_set(other)
    _add(db_session, airport, other, own_set, other_set)

    airport.current_answer_set_id = other_set.id
    _assert_refused(db_session, None, "fk_oa_current_answer_set")

    airport.current_answer_set_id = own_set.id
    db_session.flush()


def test_based_on_answer_set_of_another_airport_refused(db_session: Session):
    airport, other = _airport("VOMM"), _airport("VOBL")
    own_set, other_set = _answer_set(airport), _answer_set(other)
    _add(db_session, airport, other, own_set, other_set)
    _assert_refused(db_session, _answer_set(airport, based_on_answer_set_id=other_set.id), "fk_oas_based_on")
    _add(db_session, _answer_set(airport, based_on_answer_set_id=own_set.id))


def test_hosted_form_with_rules_refused(db_session: Session):
    airport = _airport("VOMM")
    _add(db_session, airport)
    _assert_refused(db_session, _answer_set(airport, parse_method="rules"), "ck_oas_channel_method")


def test_confirmed_answer_set_without_version_refused(db_session: Session):
    airport = _airport("VOMM")
    _add(db_session, airport)
    _assert_refused(db_session, _answer_set(airport, status="confirmed"), "ck_oas_version_iff_confirmed")
    _add(db_session, _answer_set(airport, status="confirmed", version_number=1))


def test_slot_request_contact_without_email_refused(db_session: Session):
    airport = _airport("VOMM")
    answer_set = _answer_set(airport)
    _add(db_session, airport, answer_set)
    contact = {"answer_set_id": answer_set.id, "category": "slot_request", "position": 1, "phone": "044 2256 0551"}
    _assert_refused(db_session, OnboardingAnswerContact(id=new_id(), **contact), "ck_oac_slot_request_email")
    _add(db_session, OnboardingAnswerContact(id=new_id(), **contact, email="slots@example.com"))


def test_phone_digits_keeps_only_digits(db_session: Session):
    airport = _airport("VOMM")
    answer_set = _answer_set(airport)
    contact = OnboardingAnswerContact(
        id=new_id(), answer_set_id=answer_set.id, category="atc", position=1, phone="+91 98-765 43210"
    )
    _add(db_session, airport, answer_set, contact)
    db_session.refresh(contact)
    assert contact.phone_digits == "919876543210"


def _bank_account(
    answer_set: OnboardingAnswerSet, purpose: str, position: int, **values
) -> OnboardingAnswerBankAccount:
    defaults = {"id": new_id(), "answer_set_id": answer_set.id, "purpose": purpose, "position": position}
    return OnboardingAnswerBankAccount(**defaults, enc_key_id="k1", **values)


def test_bank_aai_ans_position_4_refused(db_session: Session):
    airport = _airport("VOMM")
    answer_set = _answer_set(airport)
    _add(db_session, airport, answer_set)
    _assert_refused(db_session, _bank_account(answer_set, "bank_aai_ans", 4), "ck_oba_position")
    _assert_refused(db_session, _bank_account(answer_set, "bank_aai_ans", 0), "ck_oba_position")
    _add(
        db_session,
        *(_bank_account(answer_set, "bank_aai_ans", position) for position in (1, 2, 3)),
        _bank_account(answer_set, "other_agency_fees", 4),
    )


def test_other_agency_fees_position_11_refused(db_session: Session):
    airport = _airport("VOMM")
    answer_set = _answer_set(airport)
    _add(db_session, airport, answer_set)
    _assert_refused(db_session, _bank_account(answer_set, "other_agency_fees", 11), "ck_oba_position")
    _add(db_session, _bank_account(answer_set, "other_agency_fees", 10))


def test_second_live_bank_account_at_same_position_refused_but_allowed_after_removal(db_session: Session):
    airport = _airport("VOMM")
    answer_set = _answer_set(airport)
    first = _bank_account(answer_set, "bank_aai_ans", 2)
    _add(db_session, airport, answer_set, first)
    _assert_refused(
        db_session, _bank_account(answer_set, "bank_aai_ans", 2), "uq_onboarding_answer_bank_accounts_position"
    )

    first.removed_at = clock.utcnow()
    first.removed_by_user_id = "admin-1"
    db_session.flush()
    _add(db_session, _bank_account(answer_set, "bank_aai_ans", 2))
    _add(db_session, _bank_account(answer_set, "bank_landing_parking_housing", 2))  # another purpose: fine


def test_bank_account_removed_at_and_removed_by_must_go_together(db_session: Session):
    airport = _airport("VOMM")
    answer_set = _answer_set(airport)
    _add(db_session, airport, answer_set)
    removed_at_only = _bank_account(answer_set, "bank_aai_ans", 1, removed_at=clock.utcnow())
    _assert_refused(db_session, removed_at_only, "ck_oba_removed_by")
    removed_by_only = _bank_account(answer_set, "bank_aai_ans", 1, removed_by_user_id="admin-1")
    _assert_refused(db_session, removed_by_only, "ck_oba_removed_by")
    removed = _bank_account(answer_set, "bank_aai_ans", 1, removed_at=clock.utcnow(), removed_by_user_id="admin-1")
    _add(db_session, removed)


def test_attachment_over_5_mib_refused(db_session: Session):
    _assert_refused(db_session, _file(purpose="attachment", size_bytes=5 * 1024 * 1024 + 1), "ck_cf_size")
    _add(db_session, _file(purpose="attachment", size_bytes=5 * 1024 * 1024))


@pytest.mark.parametrize(
    ("question_key", "position", "allowed"),
    [
        ("bank_aai_ans", 1, True),
        ("bank_aai_ans", 3, True),
        ("bank_aai_ans", 4, False),
        ("bank_landing_parking_housing", 4, False),
        ("other_agency_fees", 10, True),
        ("other_agency_fees", 11, False),
        ("other_agency_fees", 0, False),
        ("slot_format", 1, False),
        (None, 1, False),
        ("slot_format", None, True),
    ],
)
def test_attachment_bank_position(db_session: Session, question_key: str | None, position: int | None, allowed: bool):
    """0006 (B78): ``bank_position`` only for a bank question's attachment, within that question's accounts."""
    airport = _airport("VZAP")
    answer_set = _answer_set(airport)
    file = _file(purpose="attachment")
    _add(db_session, airport, answer_set, file)
    row = OnboardingAttachment(
        id=new_id(),
        file_id=file.id,
        answer_set_id=answer_set.id,
        source="form_upload",
        question_key=question_key,
        bank_position=position,
    )
    if allowed:
        _add(db_session, row)
    else:
        _assert_refused(db_session, row, "ck_oat_bank_position")


def test_attachment_bank_position_check_is_the_prd_ddl(alembic_config: Config):
    """0006's CHECK is the DDL of DB §8.15, verbatim; it follows 0005."""
    module = ScriptDirectory.from_config(alembic_config).get_revision("0006").module
    assert module.down_revision == "0005"
    prd = PRD_DATABASE.read_text(encoding="utf-8")
    assert f"CONSTRAINT ck_oat_bank_position {module.CHECK}" in prd
    assert re.search(r"\n  bank_position +SMALLINT +NULL,", prd)


def test_second_open_import_refused(db_session: Session):
    files = [_file(), _file(), _file()]
    _add(db_session, *files)

    def new_import(file: CoreFile, status: str) -> OnboardingImport:
        return OnboardingImport(id=new_id(), file_id=file.id, sheet_format_version="1", status=status)

    _add(db_session, new_import(files[0], "uploaded"))
    _assert_refused(db_session, new_import(files[1], "preview_ready"), "uq_onboarding_imports_one_open")
    _add(db_session, new_import(files[2], "applied"))  # not open: fine


# --- UTC datetimes and the application clock (§6) -------------------------------------------------


def test_datetimes_are_utc_aware_and_naive_refused(db_session: Session, new_change_set):
    ist = timezone(timedelta(hours=5, minutes=30))
    change_set = new_change_set(occurred_at=datetime(2026, 10, 7, 9, 0, 0, 123456, tzinfo=ist))
    db_session.add(change_set)
    db_session.flush()
    stored = db_session.execute(
        text("SELECT occurred_at FROM core_change_sets WHERE id = :id"), {"id": change_set.id}
    ).scalar_one()
    assert stored == datetime(2026, 10, 7, 3, 30, 0, 123456)  # naive UTC in MySQL
    db_session.expire(change_set)
    assert change_set.occurred_at == datetime(2026, 10, 7, 3, 30, 0, 123456, tzinfo=UTC)

    with pytest.raises(StatementError, match="naive datetime"), db_session.begin_nested():
        db_session.add(new_change_set(occurred_at=datetime(2026, 10, 7, 9, 0)))
        db_session.flush()


def test_created_and_updated_at_follow_the_clock(db_session: Session, monkeypatch):
    now = datetime(2026, 1, 2, 3, 4, 5, 678900, tzinfo=UTC)
    monkeypatch.setattr(clock, "utcnow", lambda: now)
    setting = CoreSetting(id=new_id(), module="onboarding", setting_key="mailing.timezone", value="Asia/Kolkata")
    db_session.add(setting)
    db_session.flush()
    assert (setting.created_at, setting.updated_at) == (now, now)

    later = now + timedelta(hours=1)
    monkeypatch.setattr(clock, "utcnow", lambda: later)
    setting.value = "UTC"
    db_session.flush()
    db_session.expire(setting)
    assert (setting.created_at, setting.updated_at) == (now, later)


# --- 0011 (B108): mail providers ------------------------------------------------------------------------------------

INBOX_STATE = (
    "INSERT INTO onboarding_inbox_state (id, mailbox, folder, uidvalidity, last_seen_uid) "
    "VALUES (:id, 'desk@example.com', :folder, :uidvalidity, :last)"
)
GRAPH_INBOUND = (
    "INSERT INTO onboarding_inbound_emails (id, received_via, message_id, kind, from_address, to_addresses, "
    "received_at, fetched_at, match_status, processing_status) VALUES (:id, 'graph', '<g@example.org>', 'other', "
    "'a@example.org', JSON_ARRAY(), UTC_TIMESTAMP(6), UTC_TIMESTAMP(6), 'unmatched', 'ignored')"
)


def _cursors(connection) -> dict[str, str | None]:
    return dict(connection.execute(text("SELECT folder, read_cursor FROM onboarding_inbox_state")).all())


def test_mail_providers_keep_the_imap_bookmark_and_refuse_downgrade_with_graph_rows(
    test_engine: Engine, alembic_config: Config
):
    """0011 fills ``read_cursor`` from the IMAP columns (Gmail carries on where it stopped), its downgrade puts them
    back from an IMAP bookmark only, and refuses while an email received through Graph exists."""
    module = ScriptDirectory.from_config(alembic_config).get_revision("0011").module
    initial = ScriptDirectory.from_config(alembic_config).get_revision("0001").module
    assert module.down_revision == "0010"
    assert f"CONSTRAINT ck_oie_received_via {module.OLD_CHECK}" in "\n".join(initial.ONBOARDING_TABLES)
    try:
        command.downgrade(alembic_config, "0010")
        with test_engine.begin() as connection:
            for folder, uidvalidity, last in (("both", 42, 7), ("first", 42, None), ("none", None, None)):
                connection.execute(
                    text(INBOX_STATE), {"id": new_id(), "folder": folder, "uidvalidity": uidvalidity, "last": last}
                )
        command.upgrade(alembic_config, "head")
        with test_engine.begin() as connection:
            assert _cursors(connection) == {"both": "42:7", "first": "42:", "none": None}
            connection.execute(
                text(
                    "UPDATE onboarding_inbox_state SET read_cursor = 'https://graph.microsoft.com/v1.0/x' "
                    "WHERE folder = 'none'"
                )
            )
            connection.execute(text(GRAPH_INBOUND), {"id": new_id()})
        with pytest.raises(RuntimeError, match="Microsoft Graph"):
            command.downgrade(alembic_config, "0010")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_inbound_emails"))
        command.downgrade(alembic_config, "0010")
        with test_engine.connect() as connection:
            assert _db_version(connection) == "0010"
            rows = connection.execute(
                text("SELECT folder, uidvalidity, last_seen_uid FROM onboarding_inbox_state ORDER BY folder")
            ).all()
            assert [tuple(row) for row in rows] == [("both", 42, 7), ("first", 42, None), ("none", None, None)]
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            _assert_full_schema(connection)
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_inbound_emails"))
            connection.execute(text("DELETE FROM onboarding_inbox_state"))
        command.upgrade(alembic_config, "head")


# --- 0012 (B111): mail accounts -------------------------------------------------------------------------------------

FOLDERS_SETTING = (
    "INSERT INTO core_settings (id, module, setting_key, value) "
    "VALUES (:id, 'onboarding', 'inbox.folders', '[\"inbox\", \"junkemail\"]')"
)


def test_mail_accounts_move_the_saved_folders_and_round_trip(test_engine: Engine, alembic_config: Config):
    """0012 turns a saved ``inbox.folders`` into the Gmail account's folders and deletes the setting; its downgrade
    drops the table and the ``mail_check`` runs (the old CHECK would refuse them)."""
    module = ScriptDirectory.from_config(alembic_config).get_revision("0012").module
    assert module.down_revision == "0011"
    try:
        command.downgrade(alembic_config, "0011")
        command.upgrade(alembic_config, "head")  # nothing saved: no row
        with test_engine.connect() as connection:
            assert connection.execute(text("SELECT COUNT(*) FROM core_mail_accounts")).scalar() == 0
        command.downgrade(alembic_config, "0011")
        with test_engine.begin() as connection:
            connection.execute(text(FOLDERS_SETTING), {"id": new_id()})
        command.upgrade(alembic_config, "head")
        with test_engine.begin() as connection:
            rows = connection.execute(
                text("SELECT provider, address, secret_enc, active, folders FROM core_mail_accounts")
            ).all()
            assert [(r[0], r[1], r[2], r[3], json.loads(r[4])) for r in rows] == [
                ("gmail", None, None, 0, ["inbox", "junkemail"])
            ]
            assert connection.execute(text("SELECT COUNT(*) FROM core_settings")).scalar() == 0
            connection.execute(
                text(
                    "INSERT INTO core_job_runs (id, module, job, run_trigger, status) "
                    "VALUES (:id, 'onboarding', 'mail_check', 'schedule', 'succeeded')"
                ),
                {"id": new_id()},
            )
        command.downgrade(alembic_config, "0011")
        with test_engine.connect() as connection:
            assert _db_version(connection) == "0011" and "core_mail_accounts" not in _db_tables(connection)
            assert connection.execute(text("SELECT COUNT(*) FROM core_job_runs")).scalar() == 0
        command.upgrade(alembic_config, "head")
        with test_engine.connect() as connection:
            _assert_full_schema(connection)
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM core_settings"))
            connection.execute(text("DELETE FROM core_job_runs"))
        command.upgrade(alembic_config, "head")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM core_mail_accounts"))


REMINDER_ROWS = text(
    "SELECT setting_key, value, created_by, updated_by FROM core_settings WHERE setting_key LIKE 'reminders.%'"
)


def _store_settings(engine: Engine, values: dict[str, object]) -> None:
    """Replaces every stored setting; ``created_by`` / ``updated_by`` name the key's last part."""
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM core_settings"))
        for key, value in values.items():
            who = key.split(".")[1]
            connection.execute(
                text(
                    "INSERT INTO core_settings (id, module, setting_key, value, created_by, updated_by) "
                    "VALUES (:id, 'onboarding', :key, :value, :who, :who)"
                ),
                {"id": new_id(), "key": key, "value": json.dumps(value), "who": who},
            )


def _reminder_settings(engine: Engine) -> dict[str, object]:
    with engine.connect() as connection:
        return {row[0]: json.loads(row[1]) for row in connection.execute(REMINDER_ROWS)}


def test_reminder_schedule_replaces_interval_and_maximum(test_engine: Engine, alembic_config: Config):
    """0013 (B113): the stored interval and maximum become the list, and back."""
    interval, maximum = "reminders.interval_days", "reminders.max_per_cycle"
    schedule, after = "reminders.schedule_days", "reminders.after_max"
    keep = {after: "keep_reminding"}
    upgrades = [
        ({}, {}),  # the new default applies
        (keep, keep),
        ({interval: 5}, {schedule: [5, 5, 5]}),
        ({maximum: 2}, {schedule: [7, 7]}),
        ({interval: 4, maximum: 1}, {schedule: [4]}),
        ({interval: 7, maximum: 3}, {schedule: [7, 7, 7]}),
        ({maximum: 0}, {schedule: []}),
        ({interval: 4, maximum: 0} | keep, {schedule: [4]} | keep),  # reminded without end, and still does
        ({maximum: 2} | keep, {schedule: [7, 7]} | keep),
    ]
    downgrades = [
        ({}, {}),
        ({schedule: [2, 5, 7]}, {interval: 2, maximum: 3}),
        ({schedule: []}, {interval: 7, maximum: 0}),
        ({schedule: []} | keep, {interval: 7, maximum: 0}),  # after_max back to its default, no_response
        ({schedule: [4]} | keep, {interval: 4, maximum: 1} | keep),
    ]
    try:
        for before, expected in upgrades:
            command.downgrade(alembic_config, "0012")
            _store_settings(test_engine, before)
            command.upgrade(alembic_config, "0013")
            assert _reminder_settings(test_engine) == expected, before
        for before, expected in downgrades:
            command.upgrade(alembic_config, "0013")
            _store_settings(test_engine, before)
            command.downgrade(alembic_config, "0012")
            assert _reminder_settings(test_engine) == expected, before

        _store_settings(test_engine, {interval: 4, maximum: 2})
        command.upgrade(alembic_config, "0013")
        with test_engine.connect() as connection:
            [row] = connection.execute(REMINDER_ROWS).all()
        assert (row.created_by, row.updated_by) == ("interval_days", "interval_days")
    finally:
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM core_settings"))
        command.upgrade(alembic_config, "head")


def test_next_send_manual_downgrade_and_upgrade(test_engine: Engine, alembic_config: Config):
    """0014 (B114): one column, off by default."""
    try:
        command.downgrade(alembic_config, "0013")
        with test_engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("onboarding_airport_mailing")}
        assert "next_send_manual" not in columns
    finally:
        command.upgrade(alembic_config, "head")
    with test_engine.connect() as connection:
        _assert_full_schema(connection)


def test_airport_reminders_downgrade_and_upgrade(test_engine: Engine, alembic_config: Config):
    """0015 (B116): one column, NULL by default."""
    try:
        command.downgrade(alembic_config, "0014")
        with test_engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("onboarding_airport_mailing")}
        assert "reminder_days_override" not in columns
    finally:
        command.upgrade(alembic_config, "head")
    with test_engine.connect() as connection:
        _assert_full_schema(connection)


def test_vendor_bank_details_downgrade_refuses_while_used_then_round_trips(test_engine: Engine, alembic_config: Config):
    """0016 (B118): refused while a vendor has bank details, so none is lost."""
    airport_id, vendor_id = new_id(), new_id()
    try:
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO onboarding_airports (id, icao_code, name, operator_name, operator_type, state, city, "
                    "atc_satco_applicable, email_contactable, is_active, source) VALUES (:id, 'VZZV', 'Test Airport', "
                    "'Test Operator', 'private', 'Test State', 'Test City', FALSE, TRUE, TRUE, 'manual')"
                ),
                {"id": airport_id},
            )
            connection.execute(
                text(
                    "INSERT INTO onboarding_vendors (id, airport_id, category, organization_name, email,"
                    " account_holder_enc, account_number_enc, ifsc_enc, enc_key_id)"
                    " VALUES (:id, :airport_id, 'gha', 'Example GHA', 'ops@example.com', 'x', 'x', 'x', 't1')"
                ),
                {"id": vendor_id, "airport_id": airport_id},
            )
        with pytest.raises(RuntimeError, match="bank details"):
            command.downgrade(alembic_config, "0015")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_vendors WHERE id = :id"), {"id": vendor_id})
        command.downgrade(alembic_config, "0015")
        with test_engine.connect() as connection:
            columns = {column["name"] for column in inspect(connection).get_columns("onboarding_vendors")}
        assert "enc_key_id" not in columns and "phone" in columns
    finally:
        command.upgrade(alembic_config, "head")
        with test_engine.begin() as connection:
            connection.execute(text("DELETE FROM onboarding_vendors WHERE id = :id"), {"id": vendor_id})
            connection.execute(text("DELETE FROM onboarding_airports WHERE id = :id"), {"id": airport_id})
    with test_engine.connect() as connection:
        _assert_full_schema(connection)
