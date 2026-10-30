"""The onboarding access gate (PRD API §3.2, §5.3, §16; DB §12; B44): every logged-in onboarding route needs `view`,
enforced once on the module router. `view` is off by default, so no test here uses the shared `view` default row."""

import re
import uuid
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ids import new_id
from pyservices.core.models.core import CorePermissionDefault
from pyservices.core.node_admins import NodeAdminDirectory

from .conftest import bearer
from .test_airports import assert_error
from .test_bank import FakeVerifier, fake, post_webhook  # noqa: F401 - fixture
from .test_public_form import NOW, form  # noqa: F401 - fixture

pytestmark = pytest.mark.without_view_default

BASE = "/api/v1/onboarding"
MISSING = str(uuid.uuid4())

# One route per gated router file: (router, path, the admin's own permission besides `view`, status with `view`).
# jobs and permissions are for confirmed superadmins only, so an admin gets 403 there even with `view`.
SAMPLES = [
    ("dashboard", "/dashboard", None, 200),
    ("airports", "/airports", None, 200),
    ("recipients", f"/airports/{MISSING}/recipients", None, 404),
    ("mailing", f"/airports/{MISSING}/mailing", None, 404),
    ("history", "/history", "history.view", 200),
    ("imports", "/imports", "import.upload", 200),
    ("emails", "/emails", None, 200),
    ("answers", "/answer-sets", None, 200),
    ("bank", "/bank-notices", None, 200),
    ("files", f"/attachments/{MISSING}", None, 404),
    ("replies", "/replies", None, 200),
    ("jobs", "/jobs", None, 403),
    ("permissions", "/permissions/catalog", None, 403),
    ("settings", "/settings", "mailing.toggle", 200),
    ("usage", "/ai/usage", "ai_spend.view", 200),
    ("exports", "/exports/airports?format=csv", "data.export", 200),
]
SAMPLE_IDS = [sample[0] for sample in SAMPLES]

# Module routes without the gate: /my-permissions and /meta (platform.router; /meta has its own require("view")),
# the bank webhook and the public form (no login).
UNGATED = {
    ("GET", "/my-permissions"),
    ("GET", "/meta"),
    ("POST", "/webhooks/bank-validation/{provider}"),
    ("POST", "/webhooks/zoho-forms"),  # B73: the shared secret is the check
    ("GET", "/public/forms/{token}"),
    ("GET", "/public/forms/{token}/data"),
    ("POST", "/public/forms/{token}/files"),
    ("POST", "/public/forms/{token}"),
    # B89: a person's entry; no login, its link's person is checked for view and answers.review on every request
    ("GET", "/public/manual-entries/{token}"),
    ("POST", "/public/manual-entries/{token}/files"),
    ("GET", "/public/manual-entries/{token}/files/{file_id}"),
    ("GET", "/public/manual-entries/{token}/reply-files/{attachment_id}"),
    ("POST", "/public/manual-entries/{token}"),
    ("GET", "/public/static/{name}"),
}


def view_default(db_session: Session, allowed: bool) -> None:
    db_session.add(
        CorePermissionDefault(id=new_id(), module="onboarding", permission_key="onboarding.view", allowed=allowed)
    )
    db_session.commit()


def _operations(app: FastAPI) -> list[tuple[str, str, str | None]]:
    """(method, path under BASE, request content type) of every module operation in the OpenAPI schema."""
    operations = []
    for path, item in app.openapi()["paths"].items():
        if not path.startswith(f"{BASE}/"):
            continue
        for method, operation in item.items():
            content = operation.get("requestBody", {}).get("content", {})
            operations.append((method.upper(), path.removeprefix(BASE), next(iter(content), None)))
    return operations


def test_every_logged_in_route_is_gated(db_app: FastAPI, client: TestClient, admin: str) -> None:
    """Every module operation except the ungated ones answers 403 to an admin without `view`, before its body."""
    operations = _operations(db_app)
    assert {(method, path) for method, path, _ in operations} >= UNGATED and len(operations) > 100
    for method, path, content_type in operations:
        if (method, path) in UNGATED:
            continue
        url = BASE + re.sub(r"\{[^}]+\}", MISSING, path)
        if content_type == "multipart/form-data":
            response = client.request(method, url, files={"file": ("a.xlsx", b"x")}, headers=bearer(admin))
        elif content_type is not None:
            response = client.request(method, url, json={}, headers=bearer(admin))
        else:
            response = client.request(method, url, headers=bearer(admin))
        assert (response.status_code, response.json().get("code")) == (403, "forbidden"), (method, path)


@pytest.mark.parametrize(("router", "path", "own", "status"), SAMPLES, ids=SAMPLE_IDS)
def test_admin_without_view_is_403(
    client: TestClient, admin: str, grant: Callable[..., None], router: str, path: str, own: str | None, status: int
) -> None:
    if own:
        grant(admin, f"onboarding.{own}")  # the route's own permission is not enough
    assert_error(client.get(f"{BASE}{path}", headers=bearer(admin)), 403, "forbidden")


@pytest.mark.parametrize(("router", "path", "own", "status"), SAMPLES, ids=SAMPLE_IDS)
def test_admin_with_view_override_reaches_the_route(
    client: TestClient,
    admin: str,
    grant: Callable[..., None],
    db_session: Session,
    router: str,
    path: str,
    own: str | None,
    status: int,
) -> None:
    view_default(db_session, False)  # an override beats the default (DB §10.9)
    grant(admin, "onboarding.view")
    if own:
        grant(admin, f"onboarding.{own}")
    response = client.get(f"{BASE}{path}", headers=bearer(admin))
    assert response.status_code == status, response.text


@pytest.mark.parametrize(("router", "path", "own", "status"), SAMPLES, ids=SAMPLE_IDS)
def test_confirmed_superadmin_not_affected(
    client: TestClient, boss: str, grant: Callable[..., None], db_session: Session, router: str, path: str, own, status
) -> None:
    view_default(db_session, False)
    grant(boss, "onboarding.view", allowed=False)  # ignored: a confirmed superadmin has every permission
    response = client.get(f"{BASE}{path}", headers=bearer(boss))
    assert response.status_code == (404 if status == 404 else 200), response.text


def test_unconfirmed_node_superadmin_is_gated(client: TestClient, node_admins: Callable[..., str]) -> None:
    user_id = node_admins(role="superadmin")  # treated as admin (§3.2)
    assert_error(client.get(f"{BASE}/dashboard", headers=bearer(user_id)), 403, "forbidden")


def test_meta_needs_view(client: TestClient, admin: str, grant: Callable[..., None]) -> None:
    assert_error(client.get(f"{BASE}/meta", headers=bearer(admin)), 403, "forbidden")
    grant(admin, "onboarding.view")
    assert client.get(f"{BASE}/meta", headers=bearer(admin)).status_code == 200


def test_my_permissions_without_view(client: TestClient, admin: str, grant: Callable[..., None]) -> None:
    """Not gated (§5.3): 200 with an empty list, though the admin has other keys."""
    grant(admin, "onboarding.bank.reveal")
    response = client.get(f"{BASE}/my-permissions", headers=bearer(admin))
    assert response.status_code == 200
    assert response.json() == {"permissions": [], "superadminCapabilities": []}


def test_public_form_works_without_view(
    client: TestClient,
    form: Callable,  # noqa: F811 - the imported fixture
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)
    view_default(db_session, False)
    _, token = form()
    assert client.get(f"{BASE}/public/forms/{token}/data").status_code == 200
    assert client.get(f"{BASE}/public/forms/{token}").status_code == 200


def test_bank_webhook_works_without_view(client: TestClient, fake: FakeVerifier, db_session: Session) -> None:  # noqa: F811
    view_default(db_session, False)
    response = post_webhook(client, {"reference": "ref-unknown-5151", "status": "valid"})
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ignored"}


def test_expired_token_on_a_gated_route_is_401(client: TestClient, admin: str) -> None:
    response = client.get(f"{BASE}/dashboard", headers=bearer(admin, expires_in=-1))
    assert response.status_code == 401 and response.json() == {"error": "expired token"}


def test_gate_resolves_the_user_once(
    client: TestClient,
    admin: str,
    grant: Callable[..., None],
    stand_in_directory: NodeAdminDirectory,
    session_calls: list[int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The gate and the route's own permission share the request's current_user (FastAPI's per-request cache) and
    session: one Node lookup and one session per request."""
    grant(admin, "onboarding.view")
    grant(admin, "onboarding.ai_spend.view")
    lookups: list[str] = []
    lookup = stand_in_directory.lookup_live
    monkeypatch.setattr(stand_in_directory, "lookup_live", lambda user_id: lookups.append(user_id) or lookup(user_id))
    session_calls.clear()
    assert client.get(f"{BASE}/ai/usage", headers=bearer(admin)).status_code == 200
    assert lookups == [admin] and len(session_calls) == 1


# --- §16: `view` may be false (no more 422) ---------------------------------------------------------------------------


def _body(*changes: dict) -> dict:
    return {"changes": list(changes), "reason": "Onboarding access"}


def test_view_default_false_and_true(client: TestClient, boss: str, admin: str) -> None:
    url = f"{BASE}/permissions/defaults"
    response = client.patch(
        url, json=_body({"key": "view", "allowed": True, "lockVersion": None}), headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    view = {item["key"]: item for item in response.json()["items"]}["view"]
    assert view == {"key": "view", "allowed": True, "source": "database", "lockVersion": 1}
    assert client.get(f"{BASE}/dashboard", headers=bearer(admin)).status_code == 200
    response = client.patch(url, json=_body({"key": "view", "allowed": False, "lockVersion": 1}), headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert {item["key"]: item for item in response.json()["items"]}["view"]["allowed"] is False
    assert_error(client.get(f"{BASE}/dashboard", headers=bearer(admin)), 403, "forbidden")


def test_view_override_false_and_true(client: TestClient, boss: str, admin: str, db_session: Session) -> None:
    view_default(db_session, True)
    url = f"{BASE}/admins/{admin}/permissions"
    response = client.patch(
        url, json=_body({"key": "view", "allowed": False, "lockVersion": None}), headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    view = {item["key"]: item for item in response.json()["items"]}["view"]
    assert view == {"key": "view", "allowed": False, "source": "admin", "lockVersion": 1}
    assert_error(client.get(f"{BASE}/dashboard", headers=bearer(admin)), 403, "forbidden")
    response = client.patch(url, json=_body({"key": "view", "allowed": True, "lockVersion": 1}), headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert client.get(f"{BASE}/dashboard", headers=bearer(admin)).status_code == 200
