"""Airport-scoped history reads (PRD API §15.1-§15.3, B48): ``actionCounts``, the ``actions`` filter and the airport
scope of the timeline, ``GET /history?airportId=`` and ``GET /change-sets/{id}?airportId=``."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.ids import new_id

from .conftest import bearer
from .factory import Data, recorder
from .test_airports import assert_error
from .test_queueing import statements_of

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
NO_ACTIONS = {"added": 0, "changed": 0, "removed": 0, "viewed": 0, "exported": 0}


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Callable[[datetime], None]:
    """Sets the clock (change sets take ``occurred_at`` from it)."""

    def set_now(value: datetime) -> None:
        monkeypatch.setattr(clock, "utcnow", lambda: value)

    set_now(NOW)
    return set_now


def admin_actor(user_id: str) -> Actor:
    return Actor(type="admin", user_id=user_id, name="Asha Rao", email="asha.rao@example.org", role="admin")


def items(response) -> list[dict]:
    assert response.status_code == 200, response.text
    return response.json()["items"]


def counts(**values: int) -> dict[str, int]:
    return NO_ACTIONS | values


def import_like(db_session: Session, data: Data) -> tuple[ChangeRecorder, dict]:
    """One change set without a timeline (like the Excel import) touching two airports; returns it and the rows."""
    first = data.airport(icao_code="VABB")
    second = data.airport(icao_code="VOMM")
    recipient = data.recipient(first)
    imported = ChangeRecorder(db_session, module="onboarding", actor=SYSTEM, source="excel_import")
    imported.changed("onboarding_airports", first.id, "VABB", "city", "Bombay", "Mumbai")
    imported.added("onboarding_recipients", recipient.id, "VABB: recipient", {"designation": "apd", "mail_role": "to"})
    imported.changed("onboarding_airports", second.id, "VOMM", "city", "Madras", "Chennai")
    mailing = data.mailing(second)
    imported.changed("onboarding_airport_mailing", mailing.id, "VOMM: mailing", "auto_mailing_enabled", True, False)
    data.commit()
    return imported, {"first": first, "second": second, "recipient": recipient}


def test_import_change_set_on_each_timeline_with_its_own_rows(
    client: TestClient, admin: str, data: Data, db_session: Session, now
) -> None:
    imported, rows = import_like(db_session, data)
    first, second = rows["first"], rows["second"]
    # A change set on the first airport's timeline keeps all its rows, also those of other records.
    now(NOW + timedelta(minutes=1))
    own = recorder(db_session, admin_actor(admin), first.id)
    own.changed("onboarding_airports", first.id, "VABB", "state", "MH", "Maharashtra")
    own.changed("onboarding_answer_sets", new_id(), "VABB: answers v1", "answers.ppr_mandatory", True, False)
    data.commit()

    timeline = items(client.get(f"{BASE}/airports/{first.id}/timeline", headers=bearer(admin)))
    assert [item["id"] for item in timeline] == [own.change_set_id, imported.change_set_id]
    assert (timeline[0]["fieldChangeCount"], timeline[0]["actionCounts"]) == (2, counts(changed=2))
    assert timeline[1]["fieldChangeCount"] == 3
    assert timeline[1]["actionCounts"] == counts(added=2, changed=1)
    assert timeline[1]["summary"] == [
        "VABB: city Bombay → Mumbai",
        "VABB: recipient: designation — → apd",
        "VABB: recipient: mail_role — → to",
    ]
    by_query = items(client.get(f"{BASE}/history", params={"airportId": first.id}, headers=bearer(admin)))
    assert by_query == timeline

    [other] = items(client.get(f"{BASE}/airports/{second.id}/timeline", headers=bearer(admin)))
    assert other["id"] == imported.change_set_id
    assert (other["fieldChangeCount"], other["actionCounts"]) == (2, counts(changed=2))
    assert other["summary"] == ["VOMM: city Madras → Chennai", "VOMM: mailing: auto_mailing_enabled true → false"]


def test_action_counts_on_the_plain_list(client: TestClient, admin: str, data: Data, db_session: Session, now) -> None:
    imported, _ = import_like(db_session, data)
    [item] = items(client.get(f"{BASE}/history", headers=bearer(admin)))  # no airport: the whole change set
    assert item["id"] == imported.change_set_id
    assert (item["fieldChangeCount"], item["actionCounts"]) == (5, counts(added=2, changed=3))
    assert len(item["summary"]) == 5

    airport = data.airport(icao_code="VIDP")
    recipient = data.recipient(airport)
    now(NOW + timedelta(minutes=1))
    mixed = recorder(db_session, admin_actor(admin), airport.id)
    mixed.changed("onboarding_airports", airport.id, "VIDP", "city", "a", "b")
    mixed.removed("onboarding_recipients", recipient.id, "VIDP: recipient", {"designation": "apd"})
    mixed.viewed("onboarding_recipients", recipient.id, "VIDP: recipient", "email")
    mixed.exported("export", new_id(), "airports", {"rowCount": 3})
    data.commit()
    newest = items(client.get(f"{BASE}/history", headers=bearer(admin)))[0]
    assert newest["id"] == mixed.change_set_id
    assert newest["actionCounts"] == counts(changed=1, removed=1, viewed=1, exported=1)
    assert newest["fieldChangeCount"] == 4


def test_actions_filter(client: TestClient, admin: str, data: Data, db_session: Session, now) -> None:
    airport = data.airport(icao_code="VABB")
    other = data.airport(icao_code="VOMM")
    recipient = data.recipient(airport)
    created = recorder(db_session, admin_actor(admin), airport.id)
    created.added("onboarding_recipients", recipient.id, "VABB: recipient", {"designation": "apd"})
    now(NOW + timedelta(minutes=1))
    edited = recorder(db_session, admin_actor(admin), airport.id)
    edited.changed("onboarding_airports", airport.id, "VABB", "city", "a", "b")
    now(NOW + timedelta(minutes=2))
    # Adds to the first airport, changes the second: "changed" only in the second airport's scope.
    imported = ChangeRecorder(db_session, module="onboarding", actor=SYSTEM, source="excel_import")
    imported.added("onboarding_recipients", recipient.id, "VABB: recipient", {"mail_role": "to"})
    imported.changed("onboarding_airports", other.id, "VOMM", "city", "c", "d")
    data.commit()

    def ids(url: str, **params) -> list[str]:
        return [item["id"] for item in items(client.get(url, params=params, headers=bearer(admin)))]

    history = f"{BASE}/history"
    assert ids(history, actions="changed,removed") == [imported.change_set_id, edited.change_set_id]
    assert ids(history, actions="added") == [imported.change_set_id, created.change_set_id]
    timeline = f"{BASE}/airports/{airport.id}/timeline"
    assert ids(timeline) == [imported.change_set_id, edited.change_set_id, created.change_set_id]
    assert ids(timeline, actions="changed,removed") == [edited.change_set_id]
    assert ids(history, airportId=airport.id, actions="changed,removed") == [edited.change_set_id]
    assert ids(f"{BASE}/airports/{other.id}/timeline", actions="changed") == [imported.change_set_id]
    body = assert_error(
        client.get(history, params={"actions": "changed,moved"}, headers=bearer(admin)), 422, "validation_failed"
    )
    assert [detail["field"] for detail in body["details"]] == ["actions"]


def test_change_set_detail_scoped_to_an_airport(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, now
) -> None:
    imported, rows = import_like(db_session, data)
    first, second = rows["first"], rows["second"]
    untouched = data.airport(icao_code="VIDP")
    url = f"{BASE}/change-sets/{imported.change_set_id}"

    whole = client.get(url, headers=bearer(admin)).json()  # without airportId: unchanged
    assert len(whole["fieldChanges"]) == 5 and whole["fieldChangeCount"] == 5

    scoped = client.get(url, params={"airportId": first.id}, headers=bearer(admin))
    assert scoped.status_code == 200, scoped.text
    body = scoped.json()
    assert [(c["entityType"], c["entityId"]) for c in body["fieldChanges"]] == [
        ("onboarding_airports", first.id),
        ("onboarding_recipients", rows["recipient"].id),
        ("onboarding_recipients", rows["recipient"].id),
    ]
    assert (body["fieldChangeCount"], body["actionCounts"]) == (3, counts(added=2, changed=1))
    assert len(body["summary"]) == 3
    second_body = client.get(url, params={"airportId": second.id}, headers=bearer(admin)).json()
    assert {c["entityType"] for c in second_body["fieldChanges"]} == {
        "onboarding_airports",
        "onboarding_airport_mailing",
    }
    assert second_body["fieldChanges"][0]["restorable"] is True  # restorable is unchanged by the scope

    assert_error(client.get(url, params={"airportId": untouched.id}, headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(url, params={"airportId": MISSING_ID}, headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(url, params={"airportId": "abc"}, headers=bearer(admin)), 422, "validation_failed")
    first.deleted_at, first.deleted_by = NOW, boss
    data.commit()
    assert_error(client.get(url, params={"airportId": first.id}, headers=bearer(admin)), 404, "not_found")
    deleted = client.get(url, params={"airportId": first.id}, headers=bearer(boss))  # records.delete
    assert deleted.status_code == 200 and len(deleted.json()["fieldChanges"]) == 3


def test_timeline_queries_do_not_grow_with_the_change_sets(
    client: TestClient, admin: str, data: Data, db_session: Session, now
) -> None:
    airport = data.airport(icao_code="VABB")
    url = f"{BASE}/airports/{airport.id}/timeline"

    def add_change_sets(count: int) -> None:
        for _ in range(count):
            changes = recorder(db_session, admin_actor(admin), airport.id)
            changes.changed("onboarding_airports", airport.id, "VABB", "city", "a", "b")
            changes.changed("onboarding_airports", airport.id, "VABB", "state", "c", "d")
        data.commit()

    def statements() -> list[str]:
        response: list = []
        captured = statements_of(db_session, lambda: response.append(client.get(url, headers=bearer(admin))))
        assert len(items(response[0])) > 0
        return captured

    add_change_sets(1)
    one = statements()
    add_change_sets(6)
    seven = statements()
    assert len(seven) == len(one)
