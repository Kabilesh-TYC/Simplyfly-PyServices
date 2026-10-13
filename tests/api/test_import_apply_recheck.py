"""B55 (PRD API §19.5): import apply locks the update / conflict airports in id order and checks the preview again.

The concurrent admin action is made through a second session in the window between the ``applying`` commit and the
apply transaction (``_apply`` is wrapped so the action runs, and commits, right before the real one). The second
session shares the test's connection: the import's rows hold a foreign-key lock on the airport for the whole test
transaction, so an action on another connection would wait for the test to end (DB §14.1: nothing is committed).
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.models.core import CoreChangeSet
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingImport
from pyservices.modules.onboarding.schemas.airports import AirportUpdate
from pyservices.modules.onboarding.services import airports as airport_service
from pyservices.modules.onboarding.services import imports as import_service

from .conftest import bearer
from .factory import Data
from .test_imports import IMPORTS, apply, row_for, uploaded
from .workbooks import Row, workbook

pytestmark = pytest.mark.usefixtures("blob_store")

ADMIN_NAME = "Admin Name"
FILE_NAME = "Excel Name"


@pytest.fixture
def other_session(db_session: Session) -> Iterator[Session]:
    """A second session on the test's connection; its commits are savepoints of the test transaction."""
    session = Session(bind=db_session.get_bind(), join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()


def admin_recorder(session: Session, user_id: str, airport_id: str) -> ChangeRecorder:
    actor = Actor(type="admin", user_id=user_id, name="Asha Rao", role="admin")
    return ChangeRecorder(
        session, module="onboarding", actor=actor, source="admin_edit", timeline=("airport", airport_id)
    )


def before_apply(monkeypatch: pytest.MonkeyPatch, action: Callable[[], None]) -> None:
    """Runs ``action`` once, right before the first apply transaction (after the ``applying`` commit). The action
    must not touch objects of the request's session: they are expired by that commit, and loading one would begin the
    request's transaction around the action, whose rollback would then undo it."""
    real = import_service._apply
    pending = [action]

    def wrapped(session: Session, import_id: str, **kwargs: Any) -> None:
        if pending:
            pending.pop()()
        real(session, import_id, **kwargs)

    monkeypatch.setattr(import_service, "_apply", wrapped)


@pytest.fixture
def update_import(client: TestClient, boss: str, data: Data) -> tuple[OnboardingAirport, dict]:
    """``VXUA`` gets an ``update`` row (the file's name, ``use_excel``) and ``VXNA`` an ``add`` row."""
    airport = data.airport(icao_code="VXUA", name="Old Name", iata_code=None)
    data.recipient(airport, email="apd.vxua@example.com")
    record = uploaded(client, boss, workbook([Row("VXUA", name=FILE_NAME), Row("VXNA")]))
    row = row_for(client, boss, record["id"], "VXUA")
    assert row["action"] == "update"
    assert [(d["field"], d["decision"]) for d in row["diffs"]] == [("name", "use_excel")]
    return airport, record


def airport_named(session: Session, icao: str) -> OnboardingAirport | None:
    session.expire_all()
    return session.scalars(select(OnboardingAirport).where(OnboardingAirport.icao_code == icao)).one_or_none()


def assert_back_to_preview_ready(
    client: TestClient, boss: str, db_session: Session, import_id: str, response: Any
) -> dict:
    assert response.status_code == 409, response.text
    body = response.json()
    assert (body["code"], body["message"]) == ("data_changed", import_service.MSG_DATA_CHANGED)
    record = client.get(f"{IMPORTS}/{import_id}", headers=bearer(boss)).json()
    assert record["status"] == "preview_ready"
    assert record["error"] is None
    assert airport_named(db_session, "VXNA") is None  # nothing of steps 1-5 was written
    excel = db_session.scalars(select(CoreChangeSet.id).where(CoreChangeSet.source == "excel_import")).all()
    assert excel == []
    return record


def test_an_admin_edit_in_the_window_is_kept_and_answered_409(
    client: TestClient,
    boss: str,
    admin: str,
    db_session: Session,
    other_session: Session,
    update_import: tuple[OnboardingAirport, dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    airport, record = update_import
    airport_id = airport.id  # a plain id: the action must not load the request session's objects

    def admin_edits() -> None:
        current = other_session.get(OnboardingAirport, airport_id, populate_existing=True)
        body = AirportUpdate(lock_version=current.lock_version, name=ADMIN_NAME)
        airport_service.update_airport(
            other_session, airport_id, body, admin_recorder(other_session, admin, airport_id)
        )
        other_session.commit()

    before_apply(monkeypatch, admin_edits)
    record = assert_back_to_preview_ready(client, boss, db_session, record["id"], apply(client, boss, record))
    assert airport_named(db_session, "VXUA").name == ADMIN_NAME
    stored = db_session.get(OnboardingImport, record["id"], populate_existing=True)
    assert stored.updated_by == boss

    rebuilt = client.post(f"{IMPORTS}/{record['id']}/preview", headers=bearer(boss))
    assert rebuilt.status_code == 200, rebuilt.text
    response = apply(client, boss, rebuilt.json())
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied"
    assert airport_named(db_session, "VXNA") is not None


def test_a_delete_in_the_window_is_answered_409_not_failed(
    client: TestClient,
    boss: str,
    admin: str,
    db_session: Session,
    other_session: Session,
    update_import: tuple[OnboardingAirport, dict],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    airport, record = update_import
    airport_id = airport.id  # a plain id: the action must not load the request session's objects

    def admin_deletes() -> None:
        current = other_session.get(OnboardingAirport, airport_id, populate_existing=True)
        recorder = admin_recorder(other_session, admin, airport_id)
        airport_service.delete_airport(other_session, airport_id, current.lock_version, recorder, clock.utcnow())
        other_session.commit()

    before_apply(monkeypatch, admin_deletes)
    assert_back_to_preview_ready(client, boss, db_session, record["id"], apply(client, boss, record))
    assert airport_named(db_session, "VXUA").deleted_at is not None


def test_the_airports_are_locked_up_front_in_id_order(
    client: TestClient, boss: str, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    airports = [data.airport(icao_code=icao, name="Old Name", iata_code=None) for icao in ("VXUB", "VXUC", "VXUD")]
    ids = sorted(airport.id for airport in airports)
    # The file lists them in the reverse of their id order (ids are UUIDv7, so creation order).
    record = uploaded(client, boss, workbook([Row(a.icao_code, name=FILE_NAME) for a in reversed(airports)]))
    calls: list[tuple[str, bool]] = []
    real = import_service.lock_airport

    def spy(session: Session, airport_id: str, **kwargs: Any) -> OnboardingAirport:
        calls.append((airport_id, kwargs.get("deleted_ok", False)))
        return real(session, airport_id, **kwargs)

    monkeypatch.setattr(import_service, "lock_airport", spy)
    response = apply(client, boss, record)
    assert response.status_code == 200 and response.json()["status"] == "applied", response.text
    assert calls[:3] == [(airport_id, True) for airport_id in ids]
    assert [airport_id for airport_id, _ in calls[3:]] == [a.id for a in reversed(airports)]  # the loop's re-locks
    assert {airport_named(db_session, a.icao_code).name for a in airports} == {FILE_NAME}


def test_a_normal_apply_is_unchanged(
    client: TestClient, boss: str, db_session: Session, update_import: tuple[OnboardingAirport, dict]
) -> None:
    _, record = update_import
    response = apply(client, boss, record)
    assert response.status_code == 200 and response.json()["status"] == "applied", response.text
    assert airport_named(db_session, "VXUA").name == FILE_NAME
    assert airport_named(db_session, "VXNA") is not None


def test_the_first_check_still_runs_before_the_applying_commit(
    client: TestClient, boss: str, data: Data, db_session: Session, update_import: tuple[OnboardingAirport, dict]
) -> None:
    airport, record = update_import
    airport.name = ADMIN_NAME
    data.commit()
    response = apply(client, boss, record)
    assert response.status_code == 409 and response.json()["code"] == "data_changed", response.text
    assert client.get(f"{IMPORTS}/{record['id']}", headers=bearer(boss)).json()["lockVersion"] == record["lockVersion"]
