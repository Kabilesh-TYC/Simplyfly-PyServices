"""B59 (PRD API §15.1, §15.3, §20.1): the deleted-airport rule of §7.3 in every history read. A user without
``records.delete`` (``admin``) never sees a deleted airport's timeline: ``GET /history?airportId=`` 404, its change
sets left out of the unfiltered list and the history export, and their detail 404; a change set with no timeline (an
import apply) stays listed. With ``records.delete`` everything is visible."""

import csv
import io
from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder

from .conftest import bearer
from .factory import Data, recorder
from .test_airports import assert_error

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def timelines(db_session: Session, data: Data, admin: str, grant: Callable) -> dict[str, str]:
    """A change set on a live airport's timeline and one on an airport deleted since; ``admin`` may export."""
    actor = Actor(type="admin", user_id=admin, name="Asha Rao", role="admin")
    ids: dict[str, str] = {}
    for name, icao in (("live", "VALV"), ("deleted", "VADL")):
        airport = data.airport(icao_code=icao)
        changes = recorder(db_session, actor, airport.id)
        changes.changed("onboarding_airports", airport.id, icao, "city", "Old City", "New City")
        data.commit()
        ids[name], ids[f"{name}Airport"] = changes.change_set_id, airport.id
        if name == "deleted":
            airport.deleted_at, airport.deleted_by = NOW, admin
            data.commit()
    grant(admin, "onboarding.data.export")
    return ids


def listed(client: TestClient, user: str, **params: str) -> list[str]:
    response = client.get(f"{BASE}/history", params=params, headers=bearer(user))
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


def exported(client: TestClient, user: str) -> list[str]:
    response = client.get(f"{BASE}/exports/history?format=csv", headers=bearer(user))
    assert response.status_code == 200, response.text
    _, *rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))
    return [row[0] for row in rows]


def test_filtered_by_a_deleted_airport_is_404(client: TestClient, admin: str, timelines: dict) -> None:
    response = client.get(f"{BASE}/history", params={"airportId": timelines["deletedAirport"]}, headers=bearer(admin))
    assert_error(response, 404, "not_found")


def test_the_unfiltered_list_leaves_its_change_sets_out(client: TestClient, admin: str, timelines: dict) -> None:
    assert listed(client, admin) == [timelines["live"]]


def test_the_unfiltered_total_counts_only_what_is_shown(client: TestClient, admin: str, timelines: dict) -> None:
    response = client.get(f"{BASE}/history", headers=bearer(admin))
    assert response.json()["total"] == 1


def test_the_change_set_detail_is_404(client: TestClient, admin: str, timelines: dict) -> None:
    assert_error(client.get(f"{BASE}/change-sets/{timelines['deleted']}", headers=bearer(admin)), 404, "not_found")


def test_the_live_change_set_detail_is_shown(client: TestClient, admin: str, timelines: dict) -> None:
    response = client.get(f"{BASE}/change-sets/{timelines['live']}", headers=bearer(admin))
    assert response.status_code == 200, response.text


def test_the_history_export_leaves_them_out(client: TestClient, admin: str, timelines: dict) -> None:
    assert exported(client, admin) == [timelines["live"]]


def test_with_records_delete_everything_is_visible(
    client: TestClient, admin: str, grant: Callable, timelines: dict
) -> None:
    grant(admin, "onboarding.records.delete")
    both = [timelines["deleted"], timelines["live"]]
    assert sorted(listed(client, admin)) == sorted(both)
    assert listed(client, admin, airportId=timelines["deletedAirport"]) == [timelines["deleted"]]
    assert client.get(f"{BASE}/change-sets/{timelines['deleted']}", headers=bearer(admin)).status_code == 200
    assert sorted(exported(client, admin)) == sorted(both)


@pytest.fixture
def without_timeline(db_session: Session, data: Data, timelines: dict) -> str:
    """A change set with no timeline (like an import apply) on the live airport, recorded while another airport is
    deleted; returns its id."""
    changes = ChangeRecorder(db_session, module="onboarding", actor=SYSTEM, source="excel_import")
    changes.changed("onboarding_airports", timelines["liveAirport"], "VALV", "state", "Old State", "New State")
    data.commit()
    return changes.change_set_id


def test_a_change_set_without_a_timeline_stays_listed(
    client: TestClient, admin: str, timelines: dict, without_timeline: str
) -> None:
    assert sorted(listed(client, admin)) == sorted([timelines["live"], without_timeline])


def test_a_change_set_without_a_timeline_is_counted(
    client: TestClient, admin: str, timelines: dict, without_timeline: str
) -> None:
    assert client.get(f"{BASE}/history", headers=bearer(admin)).json()["total"] == 2


def test_a_change_set_without_a_timeline_stays_exported(
    client: TestClient, admin: str, timelines: dict, without_timeline: str
) -> None:
    assert sorted(exported(client, admin)) == sorted([timelines["live"], without_timeline])
