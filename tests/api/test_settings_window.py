"""B63 (PRD API §17, DB §10.8): a PATCH that sets a mailing-window key stores both window keys (the missing one with
its effective value, ``window_start`` inserted first), so two concurrent window edits collide on
``uq_core_settings_module_key`` (409 ``conflict``) instead of storing an inverted window."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert
from sqlalchemy.orm import Session

from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreSetting
from pyservices.core.settings_registry import SettingsService

from .test_airports import assert_error
from .test_settings import patch, rows_of, settings_change_sets, stored

START, END = "mailing.window_start", "mailing.window_end"


def values(db_session: Session) -> tuple:
    rows = [stored(db_session, key) for key in (START, END)]
    return tuple(None if row is None else (row.value, row.lock_version) for row in rows)


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"key": END, "value": "16:00", "lockVersion": None}, (("10:00", 1), ("16:00", 1))),
        ({"key": START, "value": "09:00", "lockVersion": None}, (("09:00", 1), ("17:00", 1))),
        # the default value is stored too
        ({"key": START, "value": "10:00", "lockVersion": None}, (("10:00", 1), ("17:00", 1))),
    ],
)
def test_a_window_edit_with_no_rows_stores_both(
    client: TestClient, boss: str, db_session: Session, change: dict, expected: tuple
) -> None:
    assert patch(client, boss, change).status_code == 200
    assert values(db_session) == expected


def test_both_are_recorded_added_window_start_first(client: TestClient, boss: str, db_session: Session) -> None:
    assert patch(client, boss, {"key": END, "value": "16:00", "lockVersion": None}).status_code == 200
    [change_set] = settings_change_sets(db_session)
    assert [(field, action, new) for _, field, action, _, new in rows_of(db_session, change_set)] == [
        (START, "added", "10:00"),
        (END, "added", "16:00"),
    ]


def test_a_second_edit_with_the_other_key_validates_against_the_stored_rows(
    client: TestClient, boss: str, db_session: Session
) -> None:
    assert patch(client, boss, {"key": END, "value": "12:00", "lockVersion": None}).status_code == 200
    response = patch(client, boss, {"key": START, "value": "13:00", "lockVersion": 1})
    assert_error(response, 422, "invalid_settings")
    assert values(db_session) == (("10:00", 1), ("12:00", 1))


def test_a_reset_stores_nothing_else(client: TestClient, boss: str, db_session: Session) -> None:
    assert patch(client, boss, {"key": END, "reset": True, "lockVersion": None}).status_code == 200
    assert values(db_session) == (None, None)


def test_the_duplicate_insert_answers_409_conflict(
    client: TestClient, boss: str, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A competing request inserted ``window_start`` after this one read the rows (simulated in a savepoint right
    before this request's insert)."""
    real = SettingsService._insert

    def competing(self: SettingsService, key: str, value: Any, recorder: ChangeRecorder) -> None:
        if key == START:
            with self._session.begin_nested():
                row = {"id": new_id(), "module": "onboarding", "setting_key": START, "value": "16:00"}
                self._session.execute(insert(CoreSetting).values(**row, created_by="other", updated_by="other"))
        real(self, key, value, recorder)

    monkeypatch.setattr(SettingsService, "_insert", competing)
    assert_error(patch(client, boss, {"key": END, "value": "12:00", "lockVersion": None}), 409, "conflict")
