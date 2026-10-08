import importlib.metadata
from dataclasses import replace

import pytest
from fastapi import APIRouter
from fastapi.testclient import TestClient

import pyservices.modules.onboarding as onboarding
from pyservices.core.config import Settings
from pyservices.main import create_app


def _client(**settings) -> TestClient:
    # _env_file=None: never read the developer's PyServices/.env in tests.
    return TestClient(create_app(Settings(_env_file=None, **settings)))


@pytest.fixture
def probe_route(monkeypatch):
    """Give the onboarding module a route so mounting is observable (its real router is empty)."""
    router = APIRouter()
    router.add_api_route("/probe", lambda: {"ok": True})
    monkeypatch.setattr(onboarding, "module", replace(onboarding.module, router=router))


def test_health_without_database_fails():
    # §5.1: without DATABASE_URL / NODE_DB_NAME every check fails (503, never 500); the body is the same shape.
    response = _client().get("/api/v1/health")
    assert response.status_code == 503
    assert response.json() == {
        "status": "fail",
        "version": importlib.metadata.version("pyservices"),
        "checks": {"database": "fail", "nodeAdmins": "fail", "worker": "fail"},
    }


def test_onboarding_mounted_when_enabled(probe_route):
    client = _client(enabled_modules="onboarding")
    assert list(client.app.state.modules) == ["onboarding"]
    response = client.get("/api/v1/onboarding/probe")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_onboarding_absent_when_excluded(probe_route):
    client = _client(enabled_modules="")
    assert client.app.state.modules == {}
    assert client.get("/api/v1/onboarding/probe").status_code == 404
    assert client.get("/api/v1/health").status_code == 503  # §5.1: no database in this test


def test_unknown_module_rejected():
    with pytest.raises(ValueError, match="Unknown module"):
        create_app(Settings(_env_file=None, enabled_modules="does_not_exist"))
