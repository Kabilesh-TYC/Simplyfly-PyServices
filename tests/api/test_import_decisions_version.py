"""B60 (PRD API §19.3): a row decision and decide-all bump the import's ``lockVersion`` and set its ``updated_by``, so
an apply sent with the version loaded before someone else's decision gets 409 ``stale``."""

from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.models import OnboardingImport

from .conftest import bearer
from .test_airports import assert_error
from .test_imports import IMPORTS, apply, conflict_import, reloaded, row_for  # noqa: F401 (the fixture)

pytestmark = pytest.mark.usefixtures("blob_store")


def decide_row(client: TestClient, user: str, record: dict):
    row = row_for(client, user, record["id"], "VXCF")
    url = f"{IMPORTS}/{record['id']}/rows/{row['id']}"
    return client.patch(url, json={"decisions": {"city": "use_excel"}}, headers=bearer(user))


def decide_all(client: TestClient, user: str, record: dict):
    return client.post(f"{IMPORTS}/{record['id']}/decide-all", json={"decision": "use_excel"}, headers=bearer(user))


DECISIONS = {"decide-row": decide_row, "decide-all": decide_all}


@pytest.mark.parametrize("decide", DECISIONS.values(), ids=DECISIONS.keys())
def test_a_decision_bumps_the_lock_version(
    client: TestClient,
    boss: str,
    conflict_import: dict,  # noqa: F811 - the imported fixture
    decide: Callable,
) -> None:
    response = decide(client, boss, conflict_import)
    assert response.status_code == 200, response.text
    assert reloaded(client, boss, conflict_import)["lockVersion"] == conflict_import["lockVersion"] + 1


@pytest.mark.parametrize("decide", DECISIONS.values(), ids=DECISIONS.keys())
def test_a_decision_sets_updated_by(
    client: TestClient,
    boss: str,
    admin: str,
    grant: Callable,
    db_session: Session,
    conflict_import: dict,  # noqa: F811 - the imported fixture
    decide: Callable,
) -> None:
    grant(admin, "onboarding.import.upload")
    assert decide(client, admin, conflict_import).status_code == 200
    assert db_session.get(OnboardingImport, conflict_import["id"], populate_existing=True).updated_by == admin


@pytest.mark.parametrize("decide", DECISIONS.values(), ids=DECISIONS.keys())
def test_an_apply_with_the_earlier_version_is_stale(
    client: TestClient,
    boss: str,
    conflict_import: dict,  # noqa: F811 - the imported fixture
    decide: Callable,
) -> None:
    assert decide(client, boss, conflict_import).status_code == 200
    assert_error(apply(client, boss, conflict_import), 409, "stale")


def test_an_apply_with_the_reloaded_version_applies(
    client: TestClient,
    boss: str,
    conflict_import: dict,  # noqa: F811 - the imported fixture
) -> None:
    assert decide_row(client, boss, conflict_import).status_code == 200
    response = apply(client, boss, reloaded(client, boss, conflict_import))
    assert (response.status_code, response.json()["status"]) == (200, "applied")
