"""Third-party vendors of an airport (B107): list, save as changes (add, change, remove), the stale rule, validation,
permissions, the change history, and that nothing of them reaches the airport's form. Fake values only."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.crypto import Crypto, token_hash
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingVendor
from pyservices.modules.onboarding.schemas.vendors import VENDOR_CATEGORIES

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, assert_sensitive_only_in_secrets, history
from .test_meta_options import check_values

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 12, 18, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
VENDOR_KEYS = {
    "id",
    "airportId",
    "category",
    "organizationName",
    "contactPerson",
    "email",
    "phone",
    "bank",
    "createdAt",
    "updatedAt",
    "lockVersion",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def editor(admin: str, grant: Callable[..., None]) -> str:
    grant(admin, "onboarding.airports.edit")
    return admin


def url(airport: OnboardingAirport) -> str:
    return f"{BASE}/airports/{airport.id}/vendors"


def row(category: str = "gha", name: str = "Example Handling Pvt Ltd", **values) -> dict:
    return {
        "category": category,
        "organizationName": name,
        "contactPerson": "Test Person",
        "email": "ops@example.com",
        "phone": "+91 90000 00000",
        **values,
    }


def save(client: TestClient, user: str, airport: OnboardingAirport, rows=(), removed=()):
    return client.patch(url(airport), json={"rows": list(rows), "removed": list(removed)}, headers=bearer(user))


def saved(client: TestClient, user: str, airport: OnboardingAirport, rows=(), removed=()) -> list[dict]:
    response = save(client, user, airport, rows, removed)
    assert response.status_code == 200, response.text
    return response.json()["items"]


def test_categories_equal_the_check() -> None:
    assert check_values(OnboardingVendor.__table__, "ck_ove_category", "category") == VENDOR_CATEGORIES


# --- Reading and adding ---------------------------------------------------------------------------------------------


def test_add_and_list_in_category_order(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    assert client.get(url(airport), headers=bearer(editor)).json() == {"items": []}
    items = saved(
        client,
        editor,
        airport,
        [row("mro", "Example MRO"), row("gha", "Example GHA"), row("catering", "Example Catering", email=None)],
    )
    assert [(item["category"], item["organizationName"]) for item in items] == [
        ("gha", "Example GHA"),
        ("catering", "Example Catering"),
        ("mro", "Example MRO"),
    ]
    assert set(items[0]) == VENDOR_KEYS
    assert items[0]["lockVersion"] == 1 and items[0]["airportId"] == airport.id
    assert items[1]["email"] is None
    response = client.get(url(airport), headers=bearer(editor))
    assert_headers(response)
    assert response.json()["items"] == items


def test_another_airports_vendors_are_not_listed(client: TestClient, editor: str, data: Data) -> None:
    first, second = data.airport(), data.airport()
    saved(client, editor, first, [row()])
    assert client.get(url(second), headers=bearer(editor)).json() == {"items": []}


# --- Changing and removing ------------------------------------------------------------------------------------------


def test_change_bumps_only_changed_rows(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    first, second = saved(client, editor, airport, [row(name="First"), row(name="Second")])
    rows = [
        {**row(name="First renamed"), "id": first["id"], "lockVersion": 1},
        {**row(name="Second"), "id": second["id"], "lockVersion": 1},  # unchanged: left alone
    ]
    items = {item["id"]: item for item in saved(client, editor, airport, rows)}
    assert items[first["id"]]["organizationName"] == "First renamed"
    assert items[first["id"]]["lockVersion"] == 2
    assert items[second["id"]]["lockVersion"] == 1


def test_remove(client: TestClient, editor: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    first, second = saved(client, editor, airport, [row(name="First"), row(name="Second")])
    items = saved(client, editor, airport, removed=[{"id": first["id"], "lockVersion": 1}])
    assert [item["id"] for item in items] == [second["id"]]
    assert db_session.get(OnboardingVendor, first["id"]) is None


def test_stale_change_and_removal_are_refused(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    [vendor] = saved(client, editor, airport, [row()])
    saved(client, editor, airport, [{**row(name="Changed by A"), "id": vendor["id"], "lockVersion": 1}])
    assert_error(
        save(client, editor, airport, [{**row(name="Changed by B"), "id": vendor["id"], "lockVersion": 1}]),
        409,
        "stale",
    )
    assert_error(save(client, editor, airport, removed=[{"id": vendor["id"], "lockVersion": 1}]), 409, "stale")
    [item] = client.get(url(airport), headers=bearer(editor)).json()["items"]
    assert item["organizationName"] == "Changed by A"


def test_rows_not_named_are_kept(client: TestClient, editor: str, data: Data) -> None:
    """B opened the card before A added a vendor; B's save names only what B saw, so A's vendor stays."""
    airport = data.airport()
    [seen] = saved(client, editor, airport, [row(name="Seen by B")])
    [_, added_by_a] = saved(client, editor, airport, [row(name="Added by A")])
    items = saved(client, editor, airport, [{**row(name="Changed by B"), "id": seen["id"], "lockVersion": 1}])
    assert {item["organizationName"] for item in items} == {"Changed by B", added_by_a["organizationName"]}


def test_a_failed_save_changes_nothing(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    [vendor] = saved(client, editor, airport, [row()])
    response = save(
        client,
        editor,
        airport,
        [row(name="New"), {**row(name="Stale"), "id": vendor["id"], "lockVersion": 7}],
    )
    assert_error(response, 409, "stale")
    assert [item["id"] for item in client.get(url(airport), headers=bearer(editor)).json()["items"]] == [vendor["id"]]


# --- Validation -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"rows": [row(category="security_org")]},
        {"rows": [row(name="  ")]},
        {"rows": [row(name="x" * 201)]},
        {"rows": [row(email=None, phone=None)]},
        {"rows": [row(email="not-an-email")]},
        {"rows": [row(phone="call me")]},
        {"rows": [{**row(), "id": MISSING_ID}]},  # id without lockVersion
        {"rows": [{**row(), "lockVersion": 1}]},  # lockVersion without id
        {"rows": [{**row(), "position": 1}]},  # unknown field
    ],
)
def test_invalid_rows(client: TestClient, editor: str, data: Data, body: dict) -> None:
    airport = data.airport()
    assert_error(client.patch(url(airport), json=body, headers=bearer(editor)), 422, "validation_failed")


def test_ids_must_be_this_airports(client: TestClient, editor: str, data: Data) -> None:
    first, second = data.airport(), data.airport()
    [vendor] = saved(client, editor, first, [row()])
    other = {**row(), "id": vendor["id"], "lockVersion": 1}
    assert_error(save(client, editor, second, [other]), 422, "validation_failed")
    assert_error(
        save(client, editor, second, removed=[{"id": vendor["id"], "lockVersion": 1}]), 422, "validation_failed"
    )
    assert_error(
        save(client, editor, first, [other], removed=[{"id": vendor["id"], "lockVersion": 1}]), 422, "validation_failed"
    )


def test_at_most_ten_per_category(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    saved(client, editor, airport, [row(name=f"GHA {index}") for index in range(10)])
    assert_error(save(client, editor, airport, [row(name="GHA 11")]), 422, "validation_failed")
    saved(client, editor, airport, [row("mro", "MRO 1")])  # another category still has room


# --- Permissions and airports ---------------------------------------------------------------------------------------


def test_permissions(client: TestClient, admin: str, data: Data, grant: Callable[..., None]) -> None:
    airport = data.airport()
    assert_error(client.get(url(airport)), 403, "forbidden")
    assert client.get(url(airport), headers=bearer(admin)).status_code == 200  # view
    assert_error(save(client, admin, airport, [row()]), 403, "forbidden")  # no airports.edit
    grant(admin, "onboarding.airports.edit")
    assert save(client, admin, airport, [row()]).status_code == 200


def test_unknown_and_deleted_airports(client: TestClient, editor: str, data: Data, grant: Callable[..., None]) -> None:
    gone = data.airport(deleted_at=NOW - timedelta(days=1), deleted_by=editor)
    assert_error(client.get(f"{BASE}/airports/{MISSING_ID}/vendors", headers=bearer(editor)), 404, "not_found")
    assert_error(client.get(url(gone), headers=bearer(editor)), 404, "not_found")
    assert_error(save(client, editor, gone, [row()]), 404, "not_found")
    grant(editor, "onboarding.records.delete")
    assert client.get(url(gone), headers=bearer(editor)).status_code == 200  # readable, still not writable
    assert_error(save(client, editor, gone, [row()]), 404, "not_found")


# --- History --------------------------------------------------------------------------------------------------------


def test_history_one_change_set_per_save_with_sensitive_values_encrypted(
    client: TestClient, editor: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport(icao_code="VAVN")
    [kept, gone] = saved(client, editor, airport, [row(name="Kept"), row(name="Gone")])
    saved(
        client,
        editor,
        airport,
        [{**row(name="Kept", contactPerson="New Person"), "id": kept["id"], "lockVersion": 1}],
        [{"id": gone["id"], "lockVersion": 1}],
    )
    sets = [(change_set, changes) for change_set, changes in history(db_session, airport.id) if changes]
    assert len(sets) == 2
    (first, added), (second, changes) = sets
    assert first.source == "admin_edit" and first.actor_user_id == editor
    assert {(c.entity_type, c.action) for c in added} == {("onboarding_vendors", "added")}
    assert {c.entity_label for c in added + changes} == {"VAVN: third-party vendor"}
    assert {(c.entity_id, c.action, c.field) for c in changes} >= {
        (kept["id"], "changed", "contact_person"),
        (gone["id"], "removed", "organization_name"),
    }
    sensitive = {c.field for c in added + changes if c.is_sensitive}
    assert sensitive == {"organization_name", "contact_person", "email", "phone"}
    assert_sensitive_only_in_secrets(db_session, crypto, added + changes)


# --- Kept out of the airport's form (B107) --------------------------------------------------------------------------


def test_vendors_never_reach_the_airport_form(client: TestClient, editor: str, data: Data, db_session: Session) -> None:
    airport = data.airport(name="Vendor Guard Airport")
    saved(client, editor, airport, [row(name="Hidden Vendor Org", email="hidden-vendor@example.com")])
    cycle = data.cycle(airport)
    email = data.email(airport, cycle, status="sent", sent_at=NOW, link_expires_at=NOW + timedelta(days=30))
    token = crypto.get_hmac().email_token(email.id, "form")
    email.form_token_hash = token_hash(token)
    data.commit()
    for path in (f"{BASE}/public/forms/{token}", f"{BASE}/public/forms/{token}/data"):
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert "Hidden Vendor Org" not in response.text
        assert "hidden-vendor@example.com" not in response.text
        assert "third-party" not in response.text.lower()
    assert db_session.scalar(select(OnboardingVendor.id).where(OnboardingVendor.airport_id == airport.id))
