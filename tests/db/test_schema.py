"""Schema tests (PRD database §14.2 ``test_schema.py``), core part (§7); phase 3 adds the onboarding part."""

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, String, event, inspect, text
from sqlalchemy.dialects import mysql
from sqlalchemy.exc import DBAPIError, StatementError
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ids import new_id
from pyservices.core.models import Base
from pyservices.core.models.core import (
    CoreAdminPermission,
    CoreJobRun,
    CorePermissionDefault,
    CoreSetting,
)

VERSION_TABLE = "alembic_version_pyservices"

# Every constraint and index name of §7, per table (PRIMARY KEY excluded).
CORE_CONSTRAINTS = {
    "core_settings": {"uq_core_settings_module_key"},
    "core_permission_defaults": {"uq_core_permission_defaults_module_key", "ck_cpd_view_always_on"},
    "core_admin_permissions": {
        "uq_core_admin_permissions_module_user_key",
        "ix_core_admin_permissions_user",
        "ck_cap_view_always_on",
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
}
CORE_TABLES = set(CORE_CONSTRAINTS)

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
        is_text = r.COLUMN_TYPE.startswith(("char", "varchar"))
        columns[r.COLUMN_NAME] = {
            "type": r.COLUMN_TYPE,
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


# --- Tables, columns, constraints ----------------------------------------------------------------


def test_core_tables_exist(test_engine: Engine):
    with test_engine.connect() as connection:
        tables = _db_tables(connection)
    assert tables >= CORE_TABLES
    assert tables - {VERSION_TABLE} == set(Base.metadata.tables)


@pytest.mark.parametrize("table", sorted(CORE_TABLES))
def test_columns_equal_the_model(test_engine: Engine, table: str):
    with test_engine.connect() as connection:
        db_columns = _db_columns(connection, table)
    model_columns = {c.name: _model_column(c) for c in Base.metadata.tables[table].columns}
    assert list(db_columns) == list(model_columns)  # same names, same order
    assert db_columns == model_columns


@pytest.mark.parametrize("table", sorted(CORE_TABLES))
def test_constraint_names(test_engine: Engine, table: str):
    with test_engine.connect() as connection:
        db_names = _db_constraint_names(connection, table)
    assert db_names == CORE_CONSTRAINTS[table]
    assert _model_constraint_names(table) == CORE_CONSTRAINTS[table]


def test_downgrade_base_leaves_no_table_and_upgrade_restores(test_engine: Engine, alembic_config: Config):
    command.downgrade(alembic_config, "base")
    try:
        with test_engine.connect() as connection:
            assert _db_tables(connection) - {VERSION_TABLE} == set()
            assert connection.execute(text(f"SELECT COUNT(*) FROM {VERSION_TABLE}")).scalar_one() == 0
            triggers = "SELECT COUNT(*) FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = DATABASE()"
            assert connection.execute(text(triggers)).scalar_one() == 0
    finally:
        command.upgrade(alembic_config, "head")
    with test_engine.connect() as connection:
        assert _db_tables(connection) >= CORE_TABLES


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


# --- Refusals (core part) -------------------------------------------------------------------------


def _assert_refused(session: Session, row: object, constraint: str) -> None:
    with pytest.raises(DBAPIError) as excinfo, session.begin_nested():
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


def test_view_permission_stored_as_false_refused(db_session: Session):
    view = {"module": "onboarding", "permission_key": "onboarding.view"}
    _assert_refused(db_session, CorePermissionDefault(id=new_id(), allowed=False, **view), "ck_cpd_view_always_on")
    admin_row = CoreAdminPermission(id=new_id(), admin_user_id="7", allowed=False, **view)
    _assert_refused(db_session, admin_row, "ck_cap_view_always_on")
    db_session.add(CorePermissionDefault(id=new_id(), allowed=True, **view))
    db_session.add(CoreAdminPermission(id=new_id(), admin_user_id="7", allowed=True, **view))
    db_session.flush()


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
