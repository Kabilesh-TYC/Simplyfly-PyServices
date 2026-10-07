"""The ``pyservices`` command (PRD database §10.13, §14.2 ``test_cli.py``).

The CLI runs on the test session (its commits are savepoints, rolled back after the test) and the stand-in Node
table, never Node's real database. ``setup_logging`` is stubbed so pytest's log capture stays attached.
"""

import io
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from pyservices.core import cli
from pyservices.core.logging import JsonFormatter
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreSuperadmin
from pyservices.core.node_admins import NodeAdminDirectory

AddAdmin = Callable[..., str]


@pytest.fixture(autouse=True)
def _no_logging_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "setup_logging", lambda: None)


@pytest.fixture
def log_lines() -> Iterator[io.StringIO]:
    """The CLI logger's lines, through the production JSON formatter."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    logger = logging.getLogger(cli.__name__)
    logger.addHandler(handler)
    try:
        yield stream
    finally:
        logger.removeHandler(handler)


@pytest.fixture
def run(db_session: Session, test_engine: Engine, node_db_name: str) -> Callable[..., int]:
    directory = NodeAdminDirectory(test_engine, node_db_name)

    def run(*argv: str) -> int:
        return cli.main(list(argv), session=db_session, directory=directory)

    return run


def _row(session: Session, user_id: str) -> CoreSuperadmin | None:
    return session.scalar(select(CoreSuperadmin).where(CoreSuperadmin.admin_user_id == user_id))


def _history(session: Session, row: CoreSuperadmin) -> list[tuple[CoreChangeSet, CoreFieldChange]]:
    query = (
        select(CoreChangeSet, CoreFieldChange)
        .join(CoreFieldChange, CoreFieldChange.change_set_id == CoreChangeSet.id)
        .where(CoreFieldChange.entity_id == row.id)
        .order_by(CoreFieldChange.id)
    )
    return [tuple(pair) for pair in session.execute(query)]


@pytest.mark.parametrize(
    "make",
    [
        pytest.param(lambda add: add(role="admin"), id="not-superadmin"),
        pytest.param(lambda add: add(role="superadmin", deleted_at=datetime(2026, 1, 1, tzinfo=UTC)), id="deleted"),
        pytest.param(lambda add: add(add(role="superadmin"), role="superadmin"), id="duplicate"),
        pytest.param(lambda add: "node-nobody", id="unknown"),
    ],
)
def test_confirm_refuses(run, db_session: Session, node_admins: AddAdmin, capsys: pytest.CaptureFixture, make):
    user_id = make(node_admins)
    assert run("superadmins", "confirm", user_id, "--reason", "first superadmin") == 1
    assert "not a live Node superadmin" in capsys.readouterr().err
    assert _row(db_session, user_id) is None


def test_confirm_writes_row_and_history(run, db_session: Session, node_admins: AddAdmin, capsys):
    user_id = node_admins(role="superadmin")
    assert run("superadmins", "confirm", user_id, "--reason", "first superadmin") == 0
    assert capsys.readouterr().out.strip() == "confirmed"
    row = _row(db_session, user_id)
    assert (row.active, row.reason, row.lock_version) == (True, "first superadmin", 1)
    [(change_set, change)] = _history(db_session, row)
    assert (change_set.module, change_set.source, change_set.actor_type, change_set.actor_name) == (
        "core",
        "superadmins",
        "system",
        "cli",
    )
    assert change_set.reason == "first superadmin"
    assert (change.entity_type, change.field, change.action, change.old_value, change.new_value) == (
        "core_superadmins",
        "active",
        "changed",
        None,
        True,
    )
    assert run("superadmins", "confirm", user_id, "--reason", "again") == 0  # already active: nothing changes
    assert "nothing changed" in capsys.readouterr().out
    assert len(_history(db_session, row)) == 1


def test_revoke_and_confirm_again(run, db_session: Session, node_admins: AddAdmin, capsys):
    user_id = node_admins(role="superadmin")
    assert run("superadmins", "revoke", user_id, "--reason", "left") == 1  # no row yet
    assert "not an active superadmin" in capsys.readouterr().err

    run("superadmins", "confirm", user_id, "--reason", "first superadmin")
    assert run("superadmins", "revoke", user_id, "--reason", "left the team") == 0
    row = _row(db_session, user_id)
    assert (row.active, row.reason, row.lock_version) == (False, "left the team", 2)
    assert run("superadmins", "revoke", user_id, "--reason", "again") == 1  # not active

    assert run("superadmins", "confirm", user_id, "--reason", "back") == 0
    assert (row.active, row.lock_version) == (True, 3)
    assert [(c.old_value, c.new_value) for _, c in _history(db_session, row)] == [
        (None, True),
        (True, False),
        (False, True),
    ]


def test_list_output_contains_no_email_addresses(run, node_admins: AddAdmin, capsys):
    user_id = node_admins(role="superadmin", email="live.super@example.org")
    run("superadmins", "confirm", user_id, "--reason", "ops lead")
    capsys.readouterr()
    assert run("superadmins", "list") == 0
    out = capsys.readouterr().out
    assert "@" not in out and "example.org" not in out
    lines = {line.split("	")[0]: line.split("	") for line in out.splitlines()}
    assert lines["userId"] == ["userId", "active", "reason", "updated_at", "live_node_superadmin"]
    assert lines[user_id][1:3] == ["yes", "ops lead"] and lines[user_id][3].endswith("Z")
    assert lines[user_id][4] == "yes"


def test_list_marks_a_user_who_is_no_longer_a_live_node_superadmin(run, db_session: Session, capsys):
    db_session.add(
        CoreSuperadmin(id="0192f0c4-4444-7000-8000-000000000001", admin_user_id="node-gone", active=True, reason="old")
    )
    db_session.flush()
    assert run("superadmins", "list") == 0
    lines = {line.split("	")[0]: line.split("	") for line in capsys.readouterr().out.splitlines()}
    assert lines["node-gone"][1] == "yes" and lines["node-gone"][4] == "no"


@pytest.mark.parametrize(
    "argv",
    [
        ["superadmins", "confirm", "u1"],
        ["superadmins", "confirm", "u1", "--reason", "   "],
        ["superadmins", "confirm", "u1", "--reason", "x" * 501],
        ["superadmins", "promote", "u1"],
        [],
    ],
)
def test_usage_errors_exit_2(run, argv: list[str], capsys):
    assert run(*argv) == 2


def test_duplicate_key_error_prints_no_value(
    run, db_session: Session, node_admins: AddAdmin, capsys, log_lines: io.StringIO, monkeypatch: pytest.MonkeyPatch
):
    """A row inserted between the CLI's SELECT and INSERT: MySQL's 1062 message repeats the user id."""
    sentinel = "dup-sentinel@example.org"
    node_admins(sentinel, role="superadmin")
    db_session.add(
        CoreSuperadmin(id="0192f0c4-5555-7000-8000-000000000001", admin_user_id=sentinel, active=False, reason="r")
    )
    db_session.flush()
    monkeypatch.setattr(cli, "_superadmin_row", lambda session, user_id: None)  # the race: SELECT sees nothing

    assert run("superadmins", "confirm", sentinel, "--reason", "first superadmin") == 1
    captured = capsys.readouterr()
    logged = log_lines.getvalue()
    assert "database error: IntegrityError (MySQL 1062, uq_core_superadmins_user)" in captured.err
    assert '"msg": "cli_database_error"' in logged and "uq_core_superadmins_user" in logged
    for text in (captured.out, captured.err, logged):
        assert sentinel not in text


def test_confirm_stores_node_spelling_of_the_user_id(run, db_session: Session, node_admins: AddAdmin, capsys):
    node_admins("probe-abc", role="superadmin")
    assert run("superadmins", "confirm", "PROBE-ABC", "--reason", "case") == 0  # Admins.userId ignores case
    assert db_session.scalars(select(CoreSuperadmin.admin_user_id)).all() == ["probe-abc"]
