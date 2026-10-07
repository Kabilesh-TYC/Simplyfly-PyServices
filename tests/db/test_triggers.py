"""History triggers (PRD database §9.1, §14.2 ``test_triggers.py``).

Each refused statement runs directly in the test transaction (MySQL rolls back only the failed statement), so the
SQLSTATE can be read with ``GET DIAGNOSTICS`` before anything else runs.
"""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pyservices.core.models.core import CoreFieldChangeSecret

TRIGGERS = {
    "trg_core_change_sets_no_update",
    "trg_core_change_sets_no_delete",
    "trg_core_field_changes_no_update",
    "trg_core_field_changes_no_delete",
    "trg_core_field_change_secrets_no_delete",
    "trg_core_field_change_secrets_keep_link",
}


def _assert_signal(session: Session, statement: str, params: dict, message: str) -> None:
    """The statement fails with SQLSTATE 45000 and the trigger's message."""
    with pytest.raises(OperationalError) as excinfo:
        session.execute(text(statement), params)
    session.execute(text("GET DIAGNOSTICS CONDITION 1 @sqlstate = RETURNED_SQLSTATE, @message = MESSAGE_TEXT"))
    sqlstate, message_text = session.execute(text("SELECT @sqlstate, @message")).one()
    assert (sqlstate, message_text) == ("45000", message)
    assert excinfo.value.orig.args == (1644, message)  # ER_SIGNAL_EXCEPTION


@pytest.fixture
def history(db_session: Session, new_change_set, new_field_change) -> dict[str, str]:
    """A change set with two sensitive field changes, the first with a secrets row."""
    change_set = new_change_set()
    db_session.add(change_set)
    db_session.flush()
    field_changes = [new_field_change(change_set.id), new_field_change(change_set.id)]
    db_session.add_all(field_changes)
    db_session.flush()
    db_session.add(
        CoreFieldChangeSecret(
            field_change_id=field_changes[0].id, old_value_enc=b"old", new_value_enc=b"new", enc_key_id="k1"
        )
    )
    db_session.flush()
    return {"change_set": change_set.id, "field_change": field_changes[0].id, "other": field_changes[1].id}


def test_six_triggers_exist(test_engine: Engine):
    with test_engine.connect() as connection:
        names = connection.execute(
            text("SELECT TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA = DATABASE()")
        ).scalars()
        assert set(names) == TRIGGERS


def test_change_sets_are_append_only(db_session: Session, history: dict[str, str]):
    params = {"id": history["change_set"]}
    message = "core_change_sets is append-only"
    _assert_signal(db_session, "UPDATE core_change_sets SET reason = 'x' WHERE id = :id", params, message)
    _assert_signal(db_session, "DELETE FROM core_change_sets WHERE id = :id", params, message)
    row = db_session.execute(text("SELECT reason FROM core_change_sets WHERE id = :id"), params).one()
    assert row.reason is None


def test_field_changes_are_append_only(db_session: Session, history: dict[str, str]):
    params = {"id": history["field_change"]}
    message = "core_field_changes is append-only"
    _assert_signal(db_session, "UPDATE core_field_changes SET field = 'phone' WHERE id = :id", params, message)
    _assert_signal(db_session, "DELETE FROM core_field_changes WHERE id = :id", params, message)
    row = db_session.execute(text("SELECT field FROM core_field_changes WHERE id = :id"), params).one()
    assert row.field == "email"


def test_secrets_values_and_key_id_can_be_reencrypted(db_session: Session, history: dict[str, str]):
    params = {"id": history["field_change"]}
    db_session.execute(
        text(
            "UPDATE core_field_change_secrets SET old_value_enc = 'old2', new_value_enc = 'new2', enc_key_id = 'k2' "
            "WHERE field_change_id = :id"
        ),
        params,
    )
    row = db_session.execute(
        text(
            "SELECT old_value_enc, new_value_enc, enc_key_id FROM core_field_change_secrets WHERE field_change_id = :id"
        ),
        params,
    ).one()
    assert tuple(row) == (b"old2", b"new2", "k2")


def test_secrets_link_cannot_change(db_session: Session, history: dict[str, str]):
    _assert_signal(
        db_session,
        "UPDATE core_field_change_secrets SET field_change_id = :other WHERE field_change_id = :id",
        {"id": history["field_change"], "other": history["other"]},
        "core_field_change_secrets.field_change_id cannot change",
    )


def test_secrets_are_never_deleted(db_session: Session, history: dict[str, str]):
    _assert_signal(
        db_session,
        "DELETE FROM core_field_change_secrets WHERE field_change_id = :id",
        {"id": history["field_change"]},
        "core_field_change_secrets rows are never deleted",
    )
    count = "SELECT COUNT(*) FROM core_field_change_secrets WHERE field_change_id = :id"
    assert db_session.execute(text(count), {"id": history["field_change"]}).scalar_one() == 1
