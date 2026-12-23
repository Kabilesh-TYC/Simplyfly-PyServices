"""Bank details of third-party vendors (PRD vendor bank details, B118). Fake values only."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import crypto as crypto_module
from pyservices.core.crypto import Crypto, token_hash
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingVendor

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_sensitive_only_in_secrets, history
from .test_vendors import BASE, MISSING_ID, NOW, row, save, saved, url

BANK = {
    "accountHolder": "Example Handling Pvt Ltd",
    "bankBranch": "Example Bank, Test Branch",
    "accountNumber": "0001 1122-2333",
    "ifsc": "abcd0123456",
}
MASKED = {
    "accountHolder": "E•••• H•••• P•••• L••••",
    "bankBranch": "Example Bank, Test Branch",
    "accountNumber": "••••2333",
    "ifsc": "ABCD0••••••",
}
BANK_FIELDS = {"account_holder", "bank_branch", "account_number", "ifsc"}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture(autouse=True)
def _keys(crypto: Crypto) -> None:
    """A generated key (see ``conftest.crypto``)."""


@pytest.fixture
def editor(admin: str, grant: Callable[..., None]) -> str:
    grant(admin, "onboarding.airports.edit")
    grant(admin, "onboarding.bank.reveal")
    return admin


def with_bank(client: TestClient, user: str, airport: OnboardingAirport) -> dict:
    [vendor] = saved(client, user, airport, [row(bank=BANK)])
    return vendor


def existing(vendor: dict, **values) -> dict:
    return {**row(), "id": vendor["id"], "lockVersion": vendor["lockVersion"], **values}


def reveal(client: TestClient, user: str, airport: OnboardingAirport, vendor_id: str, field: str = "accountNumber"):
    return client.post(f"{url(airport)}/{vendor_id}/reveal", json={"field": field}, headers=bearer(user))


def last_changes(session: Session, airport: OnboardingAirport) -> list:
    return history(session, airport.id)[-1][1]


def test_add_with_a_new_vendor(client: TestClient, editor: str, data: Data, db_session: Session, crypto) -> None:
    airport = data.airport()
    vendor = with_bank(client, editor, airport)
    assert vendor["bank"] == MASKED
    assert client.get(url(airport), headers=bearer(editor)).json()["items"][0]["bank"] == MASKED
    stored = db_session.get(OnboardingVendor, vendor["id"])
    assert stored.enc_key_id == "t1"
    assert crypto.decrypt_text(stored.account_number_enc) == "000111222333"  # cleaned, leading zeros kept
    assert crypto.decrypt_text(stored.ifsc_enc) == "ABCD0123456"
    changes = last_changes(db_session, airport)
    assert {c.field for c in changes if c.is_sensitive} >= BANK_FIELDS
    assert_sensitive_only_in_secrets(db_session, crypto, changes)


def test_add_replace_leave_and_remove(client: TestClient, editor: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    [vendor] = saved(client, editor, airport, [row()])
    assert vendor["bank"] is None
    [vendor] = saved(client, editor, airport, [existing(vendor, bank=BANK)])
    assert (vendor["bank"], vendor["lockVersion"]) == (MASKED, 2)
    [same] = saved(client, editor, airport, [existing(vendor, bank=BANK)])
    assert same["lockVersion"] == 2  # nothing changed

    [vendor] = saved(client, editor, airport, [existing(vendor, contactPerson="New Person")])  # left out: kept
    assert vendor["bank"] == MASKED
    assert {c.field for c in last_changes(db_session, airport)} == {"contact_person"}

    other = {"accountHolder": BANK["accountHolder"], "accountNumber": "999888777", "ifsc": BANK["ifsc"]}
    [vendor] = saved(client, editor, airport, [existing(vendor, contactPerson="New Person", bank=other)])
    assert vendor["bank"] == {**MASKED, "accountNumber": "••••8777", "bankBranch": None}
    assert {c.field for c in last_changes(db_session, airport)} == {"account_number", "bank_branch"}

    [vendor] = saved(client, editor, airport, [existing(vendor, contactPerson="New Person", bank=None)])
    assert vendor["bank"] is None
    db_session.expire_all()
    stored = db_session.get(OnboardingVendor, vendor["id"])
    assert stored.enc_key_id is None and stored.account_number_enc is None


def test_removing_the_vendor_records_them(client: TestClient, editor: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    vendor = with_bank(client, editor, airport)
    assert saved(client, editor, airport, removed=[{"id": vendor["id"], "lockVersion": 1}]) == []
    assert {c.field for c in last_changes(db_session, airport)} >= BANK_FIELDS


@pytest.mark.parametrize(
    "bank",
    [
        {**BANK, "accountHolder": " "},
        {**BANK, "accountNumber": None},
        {**BANK, "accountNumber": "SECRET#1234"},
        {**BANK, "accountNumber": "1" * 21},
        {**BANK, "ifsc": "SECRET12345"},
        {**BANK, "bankBranch": "x" * 201},
        {**BANK, "billingEmail": "a@example.com"},
        {},
    ],
)
def test_invalid(client: TestClient, editor: str, data: Data, bank: dict) -> None:
    response = save(client, editor, data.airport(), [row(bank=bank)])
    assert_error(response, 422, "validation_failed")
    assert "SECRET" not in response.text and "1111" not in response.text


def test_stale(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    vendor = with_bank(client, editor, airport)
    saved(client, editor, airport, [existing(vendor, contactPerson="A")])
    assert_error(save(client, editor, airport, [existing(vendor, contactPerson="A", bank=None)]), 409, "stale")


def test_permissions(client: TestClient, boss: str, admin: str, data: Data, grant: Callable[..., None]) -> None:
    """Without ``bank.reveal``: masked, the contact can be changed, the bank details and the vendor cannot."""
    airport = data.airport()
    vendor = with_bank(client, boss, airport)
    grant(admin, "onboarding.airports.edit")
    assert client.get(url(airport), headers=bearer(admin)).json()["items"][0]["bank"] == MASKED
    for bank in (BANK, None):
        assert_error(save(client, admin, airport, [existing(vendor, bank=bank)]), 403, "forbidden")
    assert_error(save(client, admin, airport, removed=[{"id": vendor["id"], "lockVersion": 1}]), 403, "forbidden")
    assert_error(reveal(client, admin, airport, vendor["id"]), 403, "forbidden")
    [changed] = saved(client, admin, airport, [existing(vendor, contactPerson="New Person")])
    assert (changed["contactPerson"], changed["bank"]) == ("New Person", MASKED)


def test_reveal(client: TestClient, editor: str, data: Data, db_session: Session, grant: Callable[..., None]) -> None:
    airport = data.airport(icao_code="VAVN")
    vendor = with_bank(client, editor, airport)
    for field, value in {
        "accountNumber": "000111222333",
        "ifsc": "ABCD0123456",
        "accountHolder": BANK["accountHolder"],
    }.items():
        response = reveal(client, editor, airport, vendor["id"], field)
        assert response.status_code == 200, response.text
        assert response.json() == {"field": field, "value": value, "hideAfterSeconds": 30}
    [change] = last_changes(db_session, airport)
    assert (change.entity_type, change.entity_id, change.action, change.field) == (
        "onboarding_vendors",
        vendor["id"],
        "viewed",
        "account_holder",
    )
    grant(editor, "onboarding.bank_access_log.view")
    items = client.get(f"{BASE}/history/bank-access", headers=bearer(editor)).json()["items"]
    assert {(item["what"], item["entityId"]) for item in items} == {("bank_reveal", vendor["id"])}
    assert len(items) == 3


def test_reveal_errors(client: TestClient, editor: str, data: Data) -> None:
    airport, other = data.airport(), data.airport()
    vendor = with_bank(client, editor, airport)
    [plain] = saved(client, editor, other, [row()])
    assert reveal(client, editor, other, plain["id"]).json()["value"] is None
    assert_error(reveal(client, editor, other, vendor["id"]), 404, "not_found")
    assert_error(reveal(client, editor, airport, MISSING_ID), 404, "not_found")
    assert_error(reveal(client, editor, airport, vendor["id"], "bankBranch"), 422, "validation_failed")
    airport.deleted_at, airport.deleted_by = NOW, editor
    data.commit()
    assert_error(reveal(client, editor, airport, vendor["id"]), 404, "not_found")


def test_never_in_the_airports_form(client: TestClient, editor: str, data: Data) -> None:
    airport = data.airport()
    with_bank(client, editor, airport)
    email = data.email(
        airport, data.cycle(airport), status="sent", sent_at=NOW, link_expires_at=NOW + timedelta(days=30)
    )
    token = crypto_module.get_hmac().email_token(email.id, "form")
    email.form_token_hash = token_hash(token)
    data.commit()
    for path in (f"{BASE}/public/forms/{token}", f"{BASE}/public/forms/{token}/data"):
        response = client.get(path)
        assert response.status_code == 200, response.text
        assert "2333" not in response.text and "Example Bank" not in response.text
