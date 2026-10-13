"""B54 (PRD API §3.6, DB §10.10): Node ``Admins`` lookups made during a request run on the request's own connection.

These tests use the real ``get_node_admins`` (no override) with the real ``NodeAdminDirectory`` on the stand-in
``Admins`` table (``TEST_NODE_DB_NAME``), its cache cleared. The test engine's checked-out connections are counted with
the pool's ``checkout`` / ``checkin`` events: the test session holds one for the whole test, so a request that never
takes a second one peaks at exactly 1.
"""

from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from pyservices import main
from pyservices.core.auth import get_node_admins
from pyservices.core.node_admins import NodeAdminDirectory

from .conftest import bearer
from .factory import Data

BASE = "/api/v1/onboarding"


class Meter:
    """The test engine's checked-out connections (current and peak) and its statements on the ``Admins`` table."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.current = engine.pool.checkedout()  # type: ignore[attr-defined]
        self.peak = self.current
        self.admins_queries = 0

    def reset(self) -> None:
        self.peak = self.current
        self.admins_queries = 0

    def checkout(self, *args: Any) -> None:
        self.current += 1
        self.peak = max(self.peak, self.current)

    def checkin(self, *args: Any) -> None:
        self.current -= 1

    def statement(self, conn: Any, cursor: Any, statement: str, *args: Any) -> None:
        if "`Admins`" in statement:
            self.admins_queries += 1


@pytest.fixture
def meter(test_engine: Engine) -> Iterator[Meter]:
    counter = Meter(test_engine)
    listeners: list[tuple[Any, str, Callable[..., None]]] = [
        (test_engine.pool, "checkout", counter.checkout),
        (test_engine.pool, "checkin", counter.checkin),
        (test_engine, "before_cursor_execute", counter.statement),
    ]
    for target, name, listener in listeners:
        event.listen(target, name, listener)
    try:
        yield counter
    finally:
        for target, name, listener in listeners:
            event.remove(target, name, listener)


@pytest.fixture
def directory(stand_in_directory: NodeAdminDirectory) -> NodeAdminDirectory:
    stand_in_directory.clear_cache()
    return stand_in_directory


@pytest.fixture
def real_app(make_db_app: Callable[..., FastAPI], directory: NodeAdminDirectory) -> FastAPI:
    """The real ``get_node_admins``: the app's directory (the stand-in one) bound to the request's session."""
    app = make_db_app()
    del app.dependency_overrides[get_node_admins]
    app.state.node_admins = directory  # what app_node_admins returns
    return app


@pytest.fixture
def api(real_app: FastAPI) -> TestClient:
    return TestClient(real_app)


def measured(meter: Meter, call: Callable[[], Any]) -> Any:
    meter.reset()
    response = call()
    assert response.status_code == 200, response.text
    return response


def assert_one_connection(meter: Meter) -> None:
    assert meter.admins_queries > 0  # the lookups ran (cache cleared) ...
    assert meter.peak == 1  # ... on the request's connection, never on a second one


def test_the_baseline_is_the_test_sessions_connection(meter: Meter, db_session: Session) -> None:
    db_session.connection()
    assert meter.current == 1


def test_bound_shares_the_cache_and_uses_the_sessions_connection(
    directory: NodeAdminDirectory, db_session: Session, admin: str, meter: Meter
) -> None:
    db_session.connection()
    meter.reset()
    bound = directory.bound(db_session)
    assert bound.lookup_live(admin).display_name == "Asha Rao"
    assert bound.lookup_any(admin).display_name == "Asha Rao"
    assert [item.user_id for item in bound.list_live() if item.user_id == admin] == [admin]
    assert (meter.peak, meter.admins_queries) == (1, 3)

    meter.reset()
    assert directory.lookup_live(admin).display_name == "Asha Rao"  # the unbound directory: the same cache
    assert directory.lookup_any(admin).display_name == "Asha Rao"
    assert meter.admins_queries == 0


def test_patch_airport(api: TestClient, data: Data, boss: str, meter: Meter) -> None:
    airport = data.airport()
    body = {"lockVersion": airport.lock_version, "name": "Edited Name"}
    response = measured(meter, lambda: api.patch(f"{BASE}/airports/{airport.id}", json=body, headers=bearer(boss)))
    assert response.json()["updatedBy"] == {"userId": boss, "name": "Mira Sen"}
    assert_one_connection(meter)


def test_a_second_call_within_the_ttl_uses_the_cache(api: TestClient, data: Data, boss: str, meter: Meter) -> None:
    airport = data.airport()
    first = measured(
        meter,
        lambda: api.patch(
            f"{BASE}/airports/{airport.id}",
            json={"lockVersion": airport.lock_version, "name": "One"},
            headers=bearer(boss),
        ),
    )
    assert meter.admins_queries > 0
    body = {"lockVersion": first.json()["lockVersion"], "name": "Two"}
    measured(meter, lambda: api.patch(f"{BASE}/airports/{airport.id}", json=body, headers=bearer(boss)))
    assert (meter.admins_queries, meter.peak) == (0, 1)


def test_superadmin_confirm(api: TestClient, boss: str, node_admins: Callable[..., str], meter: Meter) -> None:
    target = node_admins(role="superadmin", first_name="Tara", last_name="Iyer")
    body = {"reason": "Confirmed for the connection test"}
    response = measured(
        meter, lambda: api.post(f"{BASE}/superadmins/{target}/confirm", json=body, headers=bearer(boss))
    )
    assert response.json()["name"] == "Tara Iyer"
    assert_one_connection(meter)


def test_superadmin_revoke(
    api: TestClient,
    boss: str,
    node_admins: Callable[..., str],
    confirm_superadmin: Callable[..., None],
    meter: Meter,
) -> None:
    target = node_admins(role="superadmin", first_name="Tara", last_name="Iyer")
    confirm_superadmin(target)
    listed = api.get(f"{BASE}/superadmins", headers=bearer(boss)).json()["items"]
    lock_version = next(item["lockVersion"] for item in listed if item["userId"] == target)
    api.app.state.node_admins.clear_cache()  # type: ignore[attr-defined]
    body = {"reason": "Revoked for the connection test", "lockVersion": lock_version}
    response = measured(meter, lambda: api.post(f"{BASE}/superadmins/{target}/revoke", json=body, headers=bearer(boss)))
    assert response.json()["active"] is False
    assert_one_connection(meter)


def test_superadmins_list(api: TestClient, boss: str, meter: Meter) -> None:
    response = measured(meter, lambda: api.get(f"{BASE}/superadmins", headers=bearer(boss)))
    assert [item["name"] for item in response.json()["items"] if item["userId"] == boss] == ["Mira Sen"]
    assert_one_connection(meter)


def test_admins_list(api: TestClient, boss: str, admin: str, meter: Meter) -> None:
    response = measured(meter, lambda: api.get(f"{BASE}/admins", headers=bearer(boss)))
    assert admin in {item["userId"] for item in response.json()["items"]}
    assert_one_connection(meter)


def test_dashboard_as_a_confirmed_superadmin(api: TestClient, boss: str, meter: Meter) -> None:
    measured(meter, lambda: api.get(f"{BASE}/dashboard", headers=bearer(boss)))
    assert_one_connection(meter)


def test_health_keeps_the_unbound_directory(
    real_app: FastAPI, test_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """/health has no request session: its Node check runs ``check_schema`` on the engine, never through ``bound``."""
    monkeypatch.setattr(main, "get_engine", lambda: test_engine)
    bound_calls: list[Session] = []
    original = NodeAdminDirectory.bound

    def spy(self: NodeAdminDirectory, session: Session) -> NodeAdminDirectory:
        bound_calls.append(session)
        return original(self, session)

    monkeypatch.setattr(NodeAdminDirectory, "bound", spy)
    response = TestClient(real_app).get("/api/v1/health")
    assert response.json()["checks"]["nodeAdmins"] == "ok"
    assert bound_calls == []
