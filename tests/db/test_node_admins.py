"""Node Admins lookup (PRD database §10.10, §14.2 ``test_node_admins.py``).

Uses only the stand-in ``Admins`` table of §14.1 (``TEST_NODE_DB_NAME``), never Node's real database. Its rows are
committed (the lookup reads them on its own connections) and removed by the ``node_admins`` fixture.
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, event, text

from pyservices.core import node_admins as node_admins_module
from pyservices.core.node_admins import NodeAdmin, NodeAdminDirectory

AddAdmin = Callable[..., str]


def _directory(engine: Engine, node_db_name: str) -> NodeAdminDirectory:
    return NodeAdminDirectory(engine, node_db_name)


def test_live_admin_found(test_engine: Engine, node_db_name: str, node_admins: AddAdmin):
    user_id = node_admins(role="superadmin", first_name="Ravi", last_name="Kumar", email="ravi@example.org")
    admin = _directory(test_engine, node_db_name).lookup_live(user_id)
    assert (admin.user_id, admin.first_name, admin.last_name, admin.email, admin.role, admin.deleted) == (
        user_id,
        "Ravi",
        "Kumar",
        "ravi@example.org",
        "superadmin",
        False,
    )
    assert admin.display_name == "Ravi Kumar"


def test_display_name_falls_back_to_email(test_engine: Engine, node_db_name: str, node_admins: AddAdmin):
    """B106: a nameless account shows its email, not a long id."""
    user_id = node_admins(first_name=None, last_name=None, email="nameless@example.org")
    assert _directory(test_engine, node_db_name).lookup_live(user_id).display_name == "nameless@example.org"


def test_display_name_falls_back_to_user_id_without_email():
    admin = NodeAdmin("u-1", None, None, None, "admin", False)
    assert admin.display_name == "u-1"


def test_deleted_admin_is_none(test_engine: Engine, node_db_name: str, node_admins: AddAdmin):
    user_id = node_admins(deleted_at=datetime(2026, 1, 1, tzinfo=UTC))
    directory = _directory(test_engine, node_db_name)
    assert directory.lookup_live(user_id) is None
    assert directory.lookup_live("node-nobody") is None


def test_lookup_any_prefers_the_live_row_then_the_latest_deleted(
    test_engine: Engine, node_db_name: str, node_admins: AddAdmin
):
    user_id = node_admins(first_name="Old", deleted_at=datetime(2025, 1, 1, tzinfo=UTC))
    node_admins(user_id, first_name="Newer", deleted_at=datetime(2026, 1, 1, tzinfo=UTC))
    directory = _directory(test_engine, node_db_name)
    admin = directory.lookup_any(user_id)
    assert (admin.first_name, admin.deleted) == ("Newer", True)

    node_admins(user_id, first_name="Live")
    directory.clear_cache()
    admin = directory.lookup_any(user_id)
    assert (admin.first_name, admin.deleted) == ("Live", False)
    assert directory.lookup_any("node-nobody") is None


def test_duplicate_user_id_is_none_and_logged(
    test_engine: Engine, node_db_name: str, node_admins: AddAdmin, caplog: pytest.LogCaptureFixture
):
    user_id = node_admins(email="first@example.org")
    node_admins(user_id, email="second@example.org")
    with caplog.at_level(logging.WARNING, logger=node_admins_module.__name__):
        assert _directory(test_engine, node_db_name).lookup_live(user_id) is None
    [record] = [r for r in caplog.records if r.getMessage() == "node_admin_duplicate_user_id"]
    assert record.user_id == user_id
    assert "example.org" not in caplog.text


def test_user_role_is_returned_but_refused_by_the_auth_rule(
    test_engine: Engine, node_db_name: str, node_admins: AddAdmin
):
    user_id = node_admins(role="user")
    admin = _directory(test_engine, node_db_name).lookup_live(user_id)
    assert admin is not None and admin.role == "user"
    assert admin.role not in ("admin", "superadmin")  # the auth dependency's rule (API §3.2): 403


def test_cache_hit_within_ttl(
    test_engine: Engine, node_db_name: str, node_admins: AddAdmin, monkeypatch: pytest.MonkeyPatch
):
    user_id = node_admins()
    queries: list[str] = []

    def count(conn, cursor, statement, parameters, context, executemany):
        if "Admins" in statement:
            queries.append(statement)

    now = [1000.0]
    monkeypatch.setattr(node_admins_module.time, "monotonic", lambda: now[0])
    directory = _directory(test_engine, node_db_name)
    event.listen(test_engine, "before_cursor_execute", count)
    try:
        assert directory.lookup_live(user_id) is not None
        assert directory.lookup_live("node-nobody") is None
        assert len(queries) == 2
        now[0] += 59
        assert directory.lookup_live(user_id) is not None  # cached
        assert directory.lookup_live("node-nobody") is None  # negative results are cached too
        assert len(queries) == 2
        now[0] += 2  # past the 60 s TTL
        directory.lookup_live(user_id)
        assert len(queries) == 3
    finally:
        event.remove(test_engine, "before_cursor_execute", count)


def test_list_live(test_engine: Engine, node_db_name: str, node_admins: AddAdmin):
    b = node_admins(role="superadmin", first_name="Zz-b", last_name="B")
    a = node_admins(role="admin", first_name="Zz-a", last_name="A")
    node_admins(role="user", first_name="Zz-c")
    node_admins(role="admin", first_name="Zz-d", deleted_at=datetime(2026, 1, 1, tzinfo=UTC))
    listed = [
        admin.user_id for admin in _directory(test_engine, node_db_name).list_live() if admin.first_name[:3] == "Zz-"
    ]
    assert listed == [a, b]


def test_check_schema(test_engine: Engine, node_db_name: str, caplog: pytest.LogCaptureFixture):
    directory = _directory(test_engine, node_db_name)
    assert directory.check_schema() is True
    table = f"`{node_db_name}`.`Admins`"
    with test_engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} RENAME COLUMN email TO email_renamed"))
    try:
        with caplog.at_level(logging.WARNING, logger=node_admins_module.__name__):
            assert directory.check_schema() is False
        assert "email_renamed" not in caplog.text and "Unknown column" not in caplog.text
    finally:
        with test_engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE {table} RENAME COLUMN email_renamed TO email"))
    assert directory.check_schema() is True


@pytest.mark.parametrize("name", ["", "bad-name", "db`; DROP TABLE x", "x" * 65])
def test_invalid_node_db_name(test_engine: Engine, name: str):
    with pytest.raises(ValueError, match="^NODE_DB_NAME is malformed$"):
        NodeAdminDirectory(test_engine, name)
