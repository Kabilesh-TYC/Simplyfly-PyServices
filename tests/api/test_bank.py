"""Group 8 — Bank (PRD API §12, §4.7, §25): masked accounts and their checks, reveals, validate (B40), manual results
(B37, B40), bank notices and the provider webhook (B40), with their history rows. Fixture values are invented
(example.com addresses, fake bank numbers); no test prints a bank value."""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import crypto as core_crypto
from pyservices.core.crypto import Crypto
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange
from pyservices.modules.onboarding.bank.fake import FakeVerifier, sign
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingEmail,
)
from pyservices.modules.onboarding.routers.bank import get_verifiers

from .answer_data import HOLDER, IFSC, NOW, NUMBER, accounts_of, bank, give_status, make_set, submission, validations_of
from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, assert_sensitive_only_in_secrets
from .test_mailing import EMAIL_ITEM_KEYS

BASE = "/api/v1/onboarding"
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
WEBHOOK_SECRET = b"bank-webhook-tests-only"  # for tests only
BANK_KEYS = {
    "id",
    "purpose",
    "position",
    "accountHolder",
    "bankBranch",
    "accountNumber",
    "ifsc",
    "billingEmail",
    "feeDescription",
    "validation",
    "alsoUsedBy",
    "meta",
}
VALIDATION_ITEM_KEYS = {
    "id",
    "method",
    "provider",
    "status",
    "nameAtBank",
    "nameMatchScore",
    "ifscBank",
    "ifscBranch",
    "providerReference",
    "errorCode",
    "costInr",
    "triggeredBy",
    "requestedAt",
    "completedAt",
}
DETAIL_KEYS = EMAIL_ITEM_KEYS | {
    "addresses",
    "approvedBy",
    "approvedAt",
    "discardedBy",
    "discardedAt",
    "discardReason",
    "messageId",
    "linkExpiresAt",
    "sendingStartedAt",
    "lastError",
    "htmlSizeBytes",
    "settingsSnapshot",
    "forward",
    "lockVersion",
}

pytestmark = pytest.mark.usefixtures("blob_store")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def fake(db_app: FastAPI) -> FakeVerifier:
    """The provider registry of the app: the fake verifier with a test secret (the webhook's signature)."""
    verifier = FakeVerifier(WEBHOOK_SECRET)
    db_app.dependency_overrides[get_verifiers] = lambda: {"fake": verifier}
    return verifier


# --- Helpers -------------------------------------------------------------------------------------------------------


def new_account(data: Data, db_session: Session, **values) -> tuple[OnboardingAirport, OnboardingAnswerBankAccount]:
    """An airport with a ``needs_review`` reply set holding one account (its §23.7 step 1 check ``queued``)."""
    airport = data.airport()
    answer_set = make_set(db_session, airport, submission(accounts=[bank(**values)]))
    return airport, accounts_of(db_session, answer_set.id)[0]


def settle(db_session: Session, account: OnboardingAnswerBankAccount, status: str = "valid") -> None:
    """Ends the account's open checks and gives it a finished latest validation."""
    for validation in validations_of(db_session, account.id):
        if validation.status in ("queued", "pending"):
            validation.status, validation.error_code, validation.completed_at = "error", "superseded", NOW
    db_session.commit()
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, account.id), status)


def reload(db_session: Session, row):
    db_session.expire_all()
    return db_session.get(type(row), row.id)


def change_sets(db_session: Session, airport_id: str) -> list[CoreChangeSet]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(CoreChangeSet)
            .where(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id)
            .order_by(CoreChangeSet.id)
        )
    )


def field_changes(db_session: Session, change_set_id: str) -> list[CoreFieldChange]:
    return list(
        db_session.scalars(
            select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set_id).order_by(CoreFieldChange.id)
        )
    )


def new_change_sets(db_session: Session, airport_id: str, before: int) -> list[CoreChangeSet]:
    return change_sets(db_session, airport_id)[before:]


def provider_check(
    db_session: Session, account: OnboardingAnswerBankAccount, reference: str | None, **values
) -> OnboardingBankValidation:
    """A ``provider`` check sent to the fake provider, ``pending``, as the account's latest."""
    cipher = core_crypto.get_crypto()
    validation = OnboardingBankValidation(
        id=new_id(),
        bank_account_id=account.id,
        method="provider",
        provider="fake",
        status="pending",
        provider_reference_enc=None if reference is None else cipher.encrypt_text(reference, core_crypto.LIMIT_EMAIL),
        enc_key_id=cipher.current_key_id,
        cost_inr=Decimal("10.00"),
        triggered_by="system",
        requested_at=NOW,
        **values,
    )
    db_session.add(validation)
    db_session.flush()
    row = db_session.get(OnboardingAnswerBankAccount, account.id)
    row.validation_status, row.latest_validation_id, row.validated_at = "pending", validation.id, None
    db_session.commit()
    return validation


def notice(data: Data, airport: OnboardingAirport, answer_set_id: str, **values) -> OnboardingEmail:
    accounts = values.pop(
        "accounts",
        [
            {
                "bankAccountId": new_id(),
                "purpose": "bank_aai_ans",
                "purposeLabel": "AAI & ANS charges",
                "position": 1,
                "problem": "invalid",
                "accountEnding": "7890",
                "ifscMasked": "ABCD0••••••",
            }
        ],
    )
    context = {
        "questionnaireVersion": "v3",
        "airportName": airport.name,
        "icaoCode": airport.icao_code,
        "recipientName": "Airport Director",
        "senderName": "Test Sender",
        "contactEmail": "onboarding@example.com",
        "contactPhone": "+91 00000 00000",
        "accounts": accounts,
    }
    defaults = {
        "kind": "bank_validation_notice",
        "answer_set_id": answer_set_id,
        "status": "awaiting_approval",
        "queued_at": None,
        "render_context": context,
        "subject": f"Please check your bank account details – {airport.name}",
    }
    return data.email(airport, **(defaults | values))


# --- §12.1 GET /bank-accounts/{id} -------------------------------------------------------------------------------


def test_account_success_masked_with_meta(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    content = submission(accounts=[bank()])
    content.field_meta["bank.bank_aai_ans.1"] = {"source": "rules", "confidence": "low"}
    answer_set = make_set(db_session, airport, content)
    account = accounts_of(db_session, answer_set.id)[0]
    response = client.get(f"{BASE}/bank-accounts/{account.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == BANK_KEYS
    assert body["accountNumber"] == "••••" + NUMBER[-4:] and NUMBER not in response.text
    assert body["ifsc"] == "ABCD0••••••" and IFSC not in response.text
    assert body["accountHolder"] == "T•••• A•••• A••••" and HOLDER not in response.text
    assert body["billingEmail"] == "b•••@example.com"
    assert body["bankBranch"] == "Test Bank, Main Branch"
    assert body["validation"]["status"] == "queued" and body["validation"]["method"] == "ifsc_lookup"
    assert body["meta"] == {"source": "rules", "confidence": "low"}  # B38


def test_account_errors(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport, account = new_account(data, db_session)
    assert_error(client.get(f"{BASE}/bank-accounts/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/bank-accounts/not-an-id", headers=bearer(admin)), 400, "bad_request")
    assert_error(client.get(f"{BASE}/bank-accounts/{account.id}"), 403, "forbidden")
    expired = client.get(f"{BASE}/bank-accounts/{account.id}", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    row = db_session.get(OnboardingAirport, airport.id)
    row.deleted_at = NOW
    data.commit()
    assert_error(client.get(f"{BASE}/bank-accounts/{account.id}", headers=bearer(admin)), 404, "not_found")
    assert client.get(f"{BASE}/bank-accounts/{account.id}", headers=bearer(boss)).status_code == 200  # records.delete


# --- §12.2 POST /bank-accounts/{id}/reveal -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("field", "column", "value"),
    [
        ("accountNumber", "account_number", NUMBER),
        ("ifsc", "ifsc", IFSC),
        ("accountHolder", "account_holder", HOLDER),
        ("billingEmail", "billing_email", "billing@example.com"),
    ],
)
def test_reveal_account_field(
    client: TestClient,
    admin: str,
    data: Data,
    db_session: Session,
    grant: Callable,
    field: str,
    column: str,
    value: str,
) -> None:
    airport, account = new_account(data, db_session)
    grant(admin, "onboarding.bank.reveal")
    before = len(change_sets(db_session, airport.id))
    response = client.post(f"{BASE}/bank-accounts/{account.id}/reveal", json={"field": field}, headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {"field": field, "value": value, "hideAfterSeconds": 30}
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert (change_set.source, change_set.actor_user_id) == ("access", admin)
    [change] = field_changes(db_session, change_set.id)
    assert (change.entity_type, change.entity_id, change.field, change.action) == (
        "onboarding_answer_bank_accounts",
        account.id,
        column,
        "viewed",
    )


def test_reveal_account_missing_value_and_errors(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session
) -> None:
    _, account = new_account(data, db_session, billing_email=None)
    url = f"{BASE}/bank-accounts/{account.id}/reveal"
    response = client.post(url, json={"field": "billingEmail"}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert response.json()["value"] is None
    assert_error(client.post(url, json={"field": "accountNumber"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json={"field": "iban"}, headers=bearer(boss)), 422, "validation_failed")
    missing = f"{BASE}/bank-accounts/{MISSING_ID}/reveal"
    assert_error(client.post(missing, json={"field": "ifsc"}, headers=bearer(boss)), 404, "not_found")


# --- §12.3 GET /bank-accounts/{id}/validations, §12.4 POST /bank-validations/{id}/reveal -------------------------


def test_validations_newest_first_masked(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)
    [first] = validations_of(db_session, account.id)
    later = provider_check(db_session, account, "ref-123456", name_at_bank_enc=None)
    row = db_session.get(OnboardingBankValidation, later.id)
    row.name_at_bank_enc = core_crypto.get_crypto().encrypt_text("Test Airport Authority", core_crypto.LIMIT_NAME)
    data.commit()
    response = client.get(f"{BASE}/bank-accounts/{account.id}/validations", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    items = response.json()["items"]
    assert [item["id"] for item in items] == [later.id, first.id]
    assert all(set(item) == VALIDATION_ITEM_KEYS for item in items)
    assert items[0]["nameAtBank"] == "T•••• A•••• A••••" and items[0]["providerReference"] == "••••"
    assert items[0]["costInr"] == 10.0 and items[0]["provider"] == "fake"
    assert items[0]["triggeredBy"] == {"type": "system", "user": None}
    assert items[1]["providerReference"] is None and items[1]["nameAtBank"] is None
    assert "ref-123456" not in response.text
    assert_error(client.get(f"{BASE}/bank-accounts/{MISSING_ID}/validations", headers=bearer(admin)), 404, "not_found")


@pytest.mark.parametrize(
    ("field", "column", "value"),
    [("nameAtBank", "name_at_bank", "SOMEONE ELSE"), ("providerReference", "provider_reference", "ref-123456")],
)
def test_reveal_validation_field(
    client: TestClient, boss: str, data: Data, db_session: Session, field: str, column: str, value: str
) -> None:
    airport, account = new_account(data, db_session)
    validation = provider_check(db_session, account, "ref-123456")
    row = db_session.get(OnboardingBankValidation, validation.id)
    row.name_at_bank_enc = core_crypto.get_crypto().encrypt_text("SOMEONE ELSE", core_crypto.LIMIT_NAME)
    data.commit()
    before = len(change_sets(db_session, airport.id))
    url = f"{BASE}/bank-validations/{validation.id}/reveal"
    response = client.post(url, json={"field": field}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {"field": field, "value": value, "hideAfterSeconds": 30}
    [change_set] = new_change_sets(db_session, airport.id, before)
    [change] = field_changes(db_session, change_set.id)
    assert change_set.source == "access"
    assert (change.entity_type, change.entity_id, change.field, change.action) == (
        "onboarding_bank_validations",
        validation.id,
        column,
        "viewed",
    )


def test_reveal_validation_missing_value_and_errors(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session
) -> None:
    _, account = new_account(data, db_session)
    [validation] = validations_of(db_session, account.id)
    url = f"{BASE}/bank-validations/{validation.id}/reveal"
    response = client.post(url, json={"field": "nameAtBank"}, headers=bearer(boss))
    assert response.status_code == 200 and response.json()["value"] is None
    assert_error(client.post(url, json={"field": "nameAtBank"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json={"field": "costInr"}, headers=bearer(boss)), 422, "validation_failed")
    missing = f"{BASE}/bank-validations/{MISSING_ID}/reveal"
    assert_error(client.post(missing, json={"field": "nameAtBank"}, headers=bearer(boss)), 404, "not_found")


# --- §12.5 POST /bank-accounts/{id}/validate ---------------------------------------------------------------------


def validate(client: TestClient, user: str, account_id: str, method: str = "ifsc_lookup"):
    body = {"method": method, "reason": "Check again"}
    return client.post(f"{BASE}/bank-accounts/{account_id}/validate", json=body, headers=bearer(user))


def test_validate_success_and_history(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport, account = new_account(data, db_session)
    settle(db_session, account, "invalid")
    before = len(change_sets(db_session, airport.id))
    response = validate(client, boss, account.id)
    assert response.status_code == 202, response.text
    assert_headers(response)
    validation_id = response.json()["validationId"]
    assert set(response.json()) == {"validationId"}
    row = reload(db_session, account)
    validation = db_session.get(OnboardingBankValidation, validation_id)
    assert (validation.method, validation.status, validation.provider) == ("ifsc_lookup", "queued", None)
    assert (validation.triggered_by, validation.triggered_by_user_id, validation.requested_at) == ("admin", boss, NOW)
    assert (row.validation_status, row.latest_validation_id) == ("queued", validation_id)
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Check again")
    assert (change_set.related_type, change_set.related_id) == ("bank_validation", validation_id)
    [change] = field_changes(db_session, change_set.id)
    assert (change.field, change.old_value, change.new_value, change.is_sensitive) == (
        "bank_status.bank_aai_ans.1",
        "invalid",
        "queued",
        False,
    )


def test_validate_provider_on_a_confirmed_set(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    answer_set = db_session.get(OnboardingAnswerSet, account.answer_set_id)
    answer_set.status, answer_set.version_number = "confirmed", 1
    data.setting("bank_validation.provider", "fake")
    data.setting("bank_validation.price_per_check_inr", 10)
    data.setting("bank_validation.monthly_budget_inr", 100)
    response = validate(client, boss, account.id, "provider")
    assert response.status_code == 202, response.text
    validation = db_session.get(OnboardingBankValidation, response.json()["validationId"])
    assert (validation.method, validation.provider, validation.status) == ("provider", "fake", "queued")


def test_validate_permission_404_422(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session
) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    assert_error(validate(client, admin, account.id), 403, "forbidden")  # bank.validate is off by default
    assert_error(validate(client, boss, MISSING_ID), 404, "not_found")
    assert_error(validate(client, boss, account.id, "manual"), 422, "validation_failed")
    url = f"{BASE}/bank-accounts/{account.id}/validate"
    assert_error(client.post(url, json={"method": "ifsc_lookup"}, headers=bearer(boss)), 422, "validation_failed")


def test_validate_needs_number_and_ifsc(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session, account_number=None)
    body = assert_error(validate(client, boss, account.id), 422, "validation_failed")
    assert body["details"] == [{"field": "accountNumber", "message": "the bank account has no account number"}]


def test_validate_removed_account_first(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)  # its check is still queued: removed is checked first (B40)
    row = db_session.get(OnboardingAnswerBankAccount, account.id)
    row.removed_at, row.removed_by_user_id = NOW, boss
    data.commit()
    body = assert_error(validate(client, boss, account.id), 409, "wrong_state")
    assert body["message"] == "the bank account was removed"


@pytest.mark.parametrize(
    ("settings", "method"),
    [
        ({"bank_validation.enabled": False}, "ifsc_lookup"),
        ({"bank_validation.enabled": False}, "provider"),
        ({"bank_validation.ifsc_lookup": False}, "ifsc_lookup"),
    ],
)
def test_validate_switched_off(
    client: TestClient, boss: str, data: Data, db_session: Session, settings: dict, method: str
) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    for key, value in settings.items():
        data.setting(key, value)
    body = assert_error(validate(client, boss, account.id, method), 409, "wrong_state")
    assert body["message"] == "bank validation is switched off"


@pytest.mark.parametrize("open_check", ["queued", "provider_pending", "manual_pending"])
def test_validate_pending(client: TestClient, boss: str, data: Data, db_session: Session, open_check: str) -> None:
    _, account = new_account(data, db_session)
    if open_check != "queued":
        settle(db_session, account)
        if open_check == "provider_pending":
            provider_check(db_session, account, "ref-1")
        else:
            give_status(db_session, db_session.get(OnboardingAnswerBankAccount, account.id), "pending")
            reload(db_session, account)
            [*_, manual] = validations_of(db_session, account.id)
            manual.completed_at = None
            data.commit()
    assert_error(validate(client, boss, account.id), 409, "validation_pending")


def test_validate_no_provider(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    assert_error(validate(client, boss, account.id, "provider"), 409, "no_provider")


def test_validate_budget(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    data.setting("bank_validation.provider", "fake")
    assert_error(validate(client, boss, account.id, "provider"), 409, "budget_reached")  # price null
    data.setting("bank_validation.price_per_check_inr", 10)
    data.setting("bank_validation.monthly_budget_inr", 100)
    paid = provider_check(db_session, account, None)
    row = db_session.get(OnboardingBankValidation, paid.id)
    # 2026-09-30 20:00 UTC is 2026-10-01 01:30 in Asia/Kolkata: this month's spend in the local month (B40).
    row.status, row.cost_inr, row.requested_at = "valid", Decimal("95"), datetime(2026, 9, 30, 20, 0, tzinfo=UTC)
    data.commit()
    settle(db_session, account)
    assert_error(validate(client, boss, account.id, "provider"), 409, "budget_reached")  # 95 + 10 > 100
    row = db_session.get(OnboardingBankValidation, paid.id)
    row.requested_at = datetime(2026, 9, 30, 6, 0, tzinfo=UTC)  # 11:30 on 30 September locally: last month
    data.commit()
    response = validate(client, boss, account.id, "provider")
    assert response.status_code == 202, response.text


# --- §12.6 POST /bank-accounts/{id}/manual-validation -----------------------------------------------------------


def manual(client: TestClient, user: str, account_id: str, status: str = "valid"):
    body = {"status": status, "reason": "Checked with the bank by phone"}
    return client.post(f"{BASE}/bank-accounts/{account_id}/manual-validation", json=body, headers=bearer(user))


def test_manual_completes_the_manual_verifier_row(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    data.setting("bank_validation.ifsc_lookup", False)  # provider none: step 1 writes the ManualVerifier row (V1)
    airport, account = new_account(data, db_session)
    [pending] = validations_of(db_session, account.id)
    assert (pending.method, pending.status, pending.triggered_by) == ("manual", "pending", "system")
    before = len(change_sets(db_session, airport.id))
    response = manual(client, boss, account.id)
    assert response.status_code == 201, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == VALIDATION_ITEM_KEYS
    assert (body["id"], body["status"], body["method"], body["completedAt"]) == (
        pending.id,
        "valid",
        "manual",
        clock.iso_z(NOW),
    )
    row = reload(db_session, account)
    assert (row.validation_status, row.latest_validation_id, row.validated_at) == ("valid", pending.id, NOW)
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert (change_set.source, change_set.related_type, change_set.related_id) == (
        "admin_edit",
        "bank_validation",
        pending.id,
    )
    assert [(c.field, c.old_value, c.new_value) for c in field_changes(db_session, change_set.id)] == [
        ("bank_status.bank_aai_ans.1", "pending", "valid")
    ]


def test_manual_new_row_supersedes_queued_and_clears_ack(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport, account = new_account(data, db_session)
    [queued] = validations_of(db_session, account.id)
    row = db_session.get(OnboardingAnswerBankAccount, account.id)
    row.mismatch_ack_by_user_id, row.mismatch_ack_at, row.mismatch_ack_reason = boss, NOW, "Known trading name"
    data.commit()
    before = len(change_sets(db_session, airport.id))
    response = manual(client, boss, account.id, "name_mismatch")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"] != queued.id and body["triggeredBy"]["type"] == "admin"
    assert body["triggeredBy"]["user"]["userId"] == boss
    queued = reload(db_session, queued)
    assert (queued.status, queued.error_code, queued.completed_at) == ("error", "superseded", NOW)
    row = reload(db_session, account)
    assert (row.validation_status, row.latest_validation_id) == ("name_mismatch", body["id"])
    assert (row.mismatch_ack_at, row.mismatch_ack_by_user_id, row.mismatch_ack_reason) == (None, None, None)
    [change_set] = new_change_sets(db_session, airport.id, before)
    changes = field_changes(db_session, change_set.id)
    assert [c.field for c in changes] == [
        "bank_status.bank_aai_ans.1",
        "bank.bank_aai_ans.1.mismatch_ack_by_user_id",
        "bank.bank_aai_ans.1.mismatch_ack_at",
        "bank.bank_aai_ans.1.mismatch_ack_reason",
    ]
    assert_sensitive_only_in_secrets(db_session, crypto, changes)
    # name_mismatch drafts a notice (default notice_on), its row is this change set's bank_status row (no second one)
    [drafted] = db_session.scalars(
        select(OnboardingEmail).where(OnboardingEmail.answer_set_id == account.answer_set_id)
    ).all()
    assert (drafted.kind, drafted.status, drafted.triggered_by, drafted.triggered_by_user_id) == (
        "bank_validation_notice",
        "awaiting_approval",
        "admin",
        boss,
    )


def test_manual_invalid_drafts_a_notice(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport, account = new_account(data, db_session)
    response = manual(client, boss, account.id, "invalid")
    assert response.status_code == 201, response.text
    db_session.expire_all()
    [drafted] = db_session.scalars(
        select(OnboardingEmail).where(OnboardingEmail.answer_set_id == account.answer_set_id)
    ).all()
    assert drafted.cycle_id is None and drafted.queued_at is None and drafted.template_key == "bank_notice"
    assert drafted.subject == f"Please check your bank account details – {airport.name}"
    [entry] = drafted.render_context["accounts"]
    assert entry == {
        "bankAccountId": account.id,
        "purpose": "bank_aai_ans",
        "purposeLabel": "AAI & ANS charges",
        "position": 1,
        "problem": "invalid",
        "accountEnding": NUMBER[-4:],
        "ifscMasked": "ABCD0••••••",
    }
    assert NUMBER not in json.dumps(drafted.render_context) and IFSC not in json.dumps(drafted.render_context)
    # valid drafts nothing
    _, other = new_account(data, db_session)
    assert manual(client, boss, other.id, "valid").status_code == 201
    assert not db_session.scalars(
        select(OnboardingEmail).where(OnboardingEmail.answer_set_id == other.answer_set_id)
    ).all()


def test_manual_errors(client: TestClient, admin: str, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)
    assert_error(manual(client, admin, account.id), 403, "forbidden")
    assert_error(manual(client, boss, MISSING_ID), 404, "not_found")
    assert_error(manual(client, boss, account.id, "pending"), 422, "validation_failed")
    row = db_session.get(OnboardingAnswerBankAccount, account.id)
    row.removed_at, row.removed_by_user_id = NOW, boss
    data.commit()
    body = assert_error(manual(client, boss, account.id), 409, "wrong_state")
    assert body["message"] == "the bank account was removed"


# --- §12.7 GET /bank-notices --------------------------------------------------------------------------------------


def test_notices_list_filters_sorts_purposes(
    client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable
) -> None:
    first = data.airport()
    second = data.airport()
    set_one = make_set(db_session, first)
    set_two = make_set(db_session, second)
    entry = {"bankAccountId": new_id(), "purposeLabel": "x", "position": 1, "problem": "invalid"}
    older = notice(
        data,
        first,
        set_one.id,
        created_at=NOW - timedelta(hours=1),
        accounts=[
            entry | {"purpose": "bank_aai_ans", "accountEnding": "1", "ifscMasked": "x"},
            entry | {"purpose": "other_agency_fees", "accountEnding": "2", "ifscMasked": "x"},
            entry | {"purpose": "bank_aai_ans", "accountEnding": "3", "ifscMasked": "x"},
        ],
    )
    newer = notice(data, second, set_two.id)
    sent = notice(data, first, set_one.id, status="sent", sent_at=NOW)
    data.email(first, data.cycle(first))  # a request: never listed
    response = client.get(f"{BASE}/bank-notices", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (2, 1, 50, 1)
    assert [item["id"] for item in body["items"]] == [newer.id, older.id]  # -createdAt
    assert set(body["items"][0]) == EMAIL_ITEM_KEYS | {"purposes"}
    assert body["items"][1]["purposes"] == ["bank_aai_ans", "other_agency_fees"]
    assert body["items"][1]["answerSetId"] == set_one.id

    def ids(query: str) -> list[str]:
        result = client.get(f"{BASE}/bank-notices?{query}", headers=bearer(admin))
        assert result.status_code == 200, result.text
        return [item["id"] for item in result.json()["items"]]

    assert ids("status=sent") == [sent.id]
    assert ids("status=awaiting_approval,sent&sort=createdAt") == [older.id, newer.id, sent.id]
    assert ids(f"airportId={second.id}") == [newer.id]
    assert_error(client.get(f"{BASE}/bank-notices?status=lost", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/bank-notices"), 403, "forbidden")  # view is always on: only without a token


# --- §12.8 approve, §12.9 discard ---------------------------------------------------------------------------------


def approve(client: TestClient, user: str, email: OnboardingEmail, lock_version: int | None = None):
    body = {"lockVersion": email.lock_version if lock_version is None else lock_version}
    return client.post(f"{BASE}/bank-notices/{email.id}/approve", json=body, headers=bearer(user))


def test_approve_success_and_history(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport)
    drafted = notice(data, airport, make_set(db_session, airport).id, settings_snapshot={"ignoreWindow": False})
    before, lock = len(change_sets(db_session, airport.id)), drafted.lock_version
    response = approve(client, admin, drafted)  # bank_notices.approve is on by default
    assert response.status_code == 202, response.text
    assert_headers(response)
    assert response.json() == {"emailId": drafted.id}
    row = reload(db_session, drafted)
    assert (row.status, row.queued_at, row.approved_by_user_id, row.approved_at) == ("queued", NOW, admin, NOW)
    assert row.settings_snapshot["ignoreWindow"] is True and row.lock_version == lock + 1
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert change_set.source == "admin_edit"
    assert [(c.entity_type, c.field) for c in field_changes(db_session, change_set.id)] == [
        ("onboarding_emails", "status"),
        ("onboarding_emails", "queued_at"),
        ("onboarding_emails", "approved_by_user_id"),
        ("onboarding_emails", "approved_at"),
    ]


def test_approve_stale_after_an_account_was_added(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session
) -> None:
    """B41: an account added to a notice awaiting approval bumps its lock_version, so an approver who loaded it before
    gets 409 stale and sees the added account."""
    airport = data.airport()
    data.recipient(airport)
    answer_set = make_set(db_session, airport, submission(accounts=[bank(), bank("other_agency_fees", 1)]))
    first, second = accounts_of(db_session, answer_set.id)
    assert manual(client, boss, first.id, "invalid").status_code == 201  # drafts the notice
    [drafted] = db_session.scalars(select(OnboardingEmail).where(OnboardingEmail.answer_set_id == answer_set.id)).all()
    loaded = drafted.lock_version
    assert manual(client, boss, second.id, "invalid").status_code == 201  # added to it
    row = reload(db_session, drafted)
    assert [entry["bankAccountId"] for entry in row.render_context["accounts"]] == [first.id, second.id]
    assert row.lock_version == loaded + 1
    assert_error(approve(client, admin, row, loaded), 409, "stale")
    assert reload(db_session, drafted).status == "awaiting_approval"
    assert approve(client, admin, row, loaded + 1).status_code == 202


def test_approve_errors(client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable) -> None:
    airport = data.airport()
    data.recipient(airport)
    answer_set = make_set(db_session, airport)
    drafted = notice(data, airport, answer_set.id)
    request = data.email(airport, data.cycle(airport))
    assert_error(approve(client, admin, request), 404, "not_found")  # not a notice
    missing = client.post(f"{BASE}/bank-notices/{MISSING_ID}/approve", json={"lockVersion": 0}, headers=bearer(admin))
    assert_error(missing, 404, "not_found")
    assert_error(approve(client, admin, drafted, lock_version=7), 409, "stale")
    queued = notice(data, airport, answer_set.id, status="queued", queued_at=NOW)
    assert_error(approve(client, admin, queued), 409, "wrong_state")
    bad = client.post(f"{BASE}/bank-notices/{drafted.id}/approve", json={}, headers=bearer(admin))
    assert_error(bad, 422, "validation_failed")
    grant(admin, "onboarding.bank_notices.approve", False)
    assert_error(approve(client, admin, drafted), 403, "forbidden")


@pytest.mark.parametrize("case", ["deleted", "inactive", "not_contactable", "no_to"])
def test_approve_not_mailable(client: TestClient, admin: str, data: Data, db_session: Session, case: str) -> None:
    airport = data.airport()
    data.recipient(airport, designation="terminal_manager")  # a usable CC only
    if case != "no_to":
        data.recipient(airport)
    drafted = notice(data, airport, make_set(db_session, airport).id)
    row = db_session.get(OnboardingAirport, airport.id)
    if case == "deleted":
        row.deleted_at = NOW
    elif case == "inactive":
        row.is_active = False
    elif case == "not_contactable":
        row.email_contactable, row.not_contactable_reason = False, "Mailbox closed"
    data.commit()
    assert_error(approve(client, admin, drafted), 409, "not_mailable")
    assert reload(db_session, drafted).status == "awaiting_approval"


def test_approve_cc_is_enough_with_use_cc(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    data.setting("bounce.no_to_action", "use_cc")
    airport = data.airport()
    data.recipient(airport, designation="terminal_manager")
    drafted = notice(data, airport, make_set(db_session, airport).id)
    assert approve(client, admin, drafted).status_code == 202


def discard(client: TestClient, user: str, email: OnboardingEmail, reason: str = "Account fixed by phone", **body):
    payload = {"reason": reason, "lockVersion": email.lock_version} | body
    return client.post(f"{BASE}/bank-notices/{email.id}/discard", json=payload, headers=bearer(user))


def test_discard_success_and_history(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    drafted = notice(data, airport, make_set(db_session, airport).id)
    before = len(change_sets(db_session, airport.id))
    response = discard(client, admin, drafted)
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert (body["status"], body["discardReason"], body["discardedAt"]) == (
        "discarded",
        "Account fixed by phone",
        clock.iso_z(NOW),
    )
    assert body["discardedBy"]["userId"] == admin
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert change_set.reason == "Account fixed by phone"
    assert [c.field for c in field_changes(db_session, change_set.id)] == [
        "status",
        "discarded_by_user_id",
        "discarded_at",
        "discard_reason",
    ]


def test_discard_errors(client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable) -> None:
    airport = data.airport()
    answer_set = make_set(db_session, airport)
    drafted = notice(data, airport, answer_set.id)
    assert_error(discard(client, admin, drafted, reason="x" * 501), 422, "validation_failed")
    assert discard(client, admin, drafted, reason="x" * 500).status_code == 200
    queued = notice(data, airport, answer_set.id, status="queued", queued_at=NOW)
    assert_error(discard(client, admin, queued), 409, "wrong_state")
    other = notice(data, airport, answer_set.id)
    assert_error(discard(client, admin, other, lockVersion=5), 409, "stale")
    assert_error(discard(client, admin, data.email(airport, data.cycle(airport))), 404, "not_found")
    grant(admin, "onboarding.bank_notices.approve", False)
    assert_error(discard(client, admin, other), 403, "forbidden")


# --- §10.3 preview of a notice -------------------------------------------------------------------------------------


def test_notice_preview_masked(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    _, account = new_account(data, db_session)
    assert manual(client, boss, account.id, "invalid").status_code == 201
    db_session.expire_all()
    [drafted] = db_session.scalars(
        select(OnboardingEmail).where(OnboardingEmail.answer_set_id == account.answer_set_id)
    ).all()
    html = client.get(f"{BASE}/emails/{drafted.id}/preview", headers=bearer(boss))
    text = client.get(f"{BASE}/emails/{drafted.id}/preview?format=text", headers=bearer(boss))
    assert html.status_code == 200 and text.status_code == 200, html.text
    assert html.headers["Content-Type"] == "text/html; charset=utf-8"
    for page in (html.text, text.text):
        assert f"account ending {NUMBER[-4:]}, IFSC ABCD0••••••" in page
        assert NUMBER not in page and IFSC not in page and HOLDER not in page


# --- §12.10 POST /webhooks/bank-validation/{provider} -----------------------------------------------------------


def post_webhook(client: TestClient, payload: dict, *, provider: str = "fake", secret: bytes = WEBHOOK_SECRET):
    raw = json.dumps(payload).encode()
    headers = {"X-Fake-Signature": sign(secret, raw), "Content-Type": "application/json"}
    return client.post(f"{BASE}/webhooks/bank-validation/{provider}", content=raw, headers=headers)


def test_webhook_unknown_provider(client: TestClient, fake: FakeVerifier) -> None:
    assert_error(post_webhook(client, {"reference": "r", "status": "valid"}, provider="other"), 404, "not_found")
    assert_error(post_webhook(client, {"reference": "r", "status": "valid"}, provider="manual"), 404, "not_found")


def test_webhook_bad_signature_writes_nothing(
    client: TestClient, fake: FakeVerifier, data: Data, db_session: Session
) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    validation = provider_check(db_session, account, "ref-777")
    response = post_webhook(client, {"reference": "ref-777", "status": "invalid"}, secret=b"wrong")
    assert_error(response, 403, "forbidden")
    assert reload(db_session, validation).status == "pending"
    assert reload(db_session, account).validation_status == "pending"


def test_webhook_unknown_reference_ignored(
    client: TestClient, fake: FakeVerifier, data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.WARNING)
    _, account = new_account(data, db_session)
    settle(db_session, account)
    validation = provider_check(db_session, account, "ref-777")
    response = post_webhook(client, {"reference": "ref-unknown-4242", "status": "valid"})
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {"status": "ignored"}
    assert reload(db_session, validation).status == "pending"
    [record] = [r for r in caplog.records if r.getMessage() == "bank_webhook_unknown_reference"]
    assert record.levelno == logging.WARNING
    assert all(
        "ref-unknown-4242" not in r.getMessage() and "ref-unknown-4242" not in str(r.__dict__) for r in caplog.records
    )


def test_webhook_match_written_as_step_5(
    client: TestClient, fake: FakeVerifier, data: Data, db_session: Session
) -> None:
    airport, account = new_account(data, db_session)
    settle(db_session, account)
    row = db_session.get(OnboardingAnswerBankAccount, account.id)
    row.mismatch_ack_by_user_id, row.mismatch_ack_at, row.mismatch_ack_reason = "someone", NOW, "older ack"
    data.commit()
    validation = provider_check(db_session, account, "ref-777")
    before = len(change_sets(db_session, airport.id))
    response = post_webhook(client, {"reference": "ref-777", "status": "valid", "nameAtBank": "SOMEONE ELSE"})
    assert response.status_code == 200, response.text
    assert response.json() == {"status": "ok"}
    validation = reload(db_session, validation)
    assert (validation.status, validation.completed_at) == ("name_mismatch", NOW)
    assert validation.name_match_score < 80
    assert core_crypto.get_crypto().decrypt_text(validation.name_at_bank_enc) == "SOMEONE ELSE"
    row = reload(db_session, account)
    assert (row.validation_status, row.validated_at, row.mismatch_ack_at) == ("name_mismatch", NOW, None)
    assert new_change_sets(db_session, airport.id, before) == []  # no history; the notice is the worker's (step 6)
    assert not db_session.scalars(
        select(OnboardingEmail).where(OnboardingEmail.answer_set_id == account.answer_set_id)
    ).all()


def test_webhook_match_no_longer_latest(
    client: TestClient, fake: FakeVerifier, boss: str, data: Data, db_session: Session
) -> None:
    _, account = new_account(data, db_session)
    settle(db_session, account)
    validation = provider_check(db_session, account, "ref-777")
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, account.id), "valid")  # a newer result
    response = post_webhook(client, {"reference": "ref-777", "status": "invalid"})
    assert response.status_code == 200 and response.json() == {"status": "ok"}
    assert reload(db_session, validation).status == "invalid"  # kept on its own row (B11)
    assert reload(db_session, account).validation_status == "valid"
