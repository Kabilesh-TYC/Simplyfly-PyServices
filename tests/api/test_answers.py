"""Group 7 — Answers and review (PRD API §11, §4.5, §4.7, §25): the queue, an answer set with its comparison,
corrections (B34), confirm (B5), reject (B17, B34), an airport's current answers and sets, and admin edit (B34),
with their history rows. Fixture values are invented (example.com addresses, fake bank numbers)."""

import json
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreAiCall, CoreChangeSet, CoreFieldChange, CoreFile
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingCycle,
)
from pyservices.modules.onboarding.services.answers import ContactValue

from .answer_data import (
    HOLDER,
    IFSC,
    NOW,
    NUMBER,
    accounts_of,
    bank,
    give_status,
    make_set,
    submission,
    validations_of,
)
from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, assert_sensitive_only_in_secrets
from .test_files import ATTACHMENT_KEYS, inbound

BASE = "/api/v1/onboarding"
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
ITEM_KEYS = {
    "id",
    "airport",
    "status",
    "channel",
    "parseMethod",
    "versionNumber",
    "submittedAt",
    "submittedByEmail",
    "cycleId",
    "reviewedAt",
    "reviewedBy",
    "flags",
    "createdAt",
}
SET_KEYS = ITEM_KEYS | {
    "questionnaireVersion",
    "emailId",
    "inboundEmailId",
    "basedOnAnswerSetId",
    "answers",
    "contacts",
    "contactMeta",
    "bankAccounts",
    "extraAnswers",
    "attachments",
    "earlierAttachments",  # B78
    "reviewNote",
    "updatedAt",
    "lockVersion",
}
FLAG_KEYS = {
    "bankWarnings",
    "lowConfidenceFields",
    "dataChangedSinceArrival",
    "bankValidationPending",
    "bankNoticeAwaitingApproval",
    "aiSkippedBudget",
    "submittedByUnknown",
}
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
VALIDATION_KEYS = {
    "status",
    "method",
    "nameMatchScore",
    "ifscBank",
    "ifscBranch",
    "validatedAt",
    "carriedOver",
    "mismatchAck",
}
ANSWER_KEYS = [
    "slot_format",
    "slot_followup",
    "ppr_mandatory",
    "landing_parking_restrictions",
    "atc_satco_not_applicable",
    "security_team_required",
    "gha_none_available",
    "catering_none_available",
    "mro_none_available",
]
ADMIN_META = {"source": "admin", "confidence": "high"}

pytestmark = pytest.mark.usefixtures("blob_store")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


# --- Helpers -------------------------------------------------------------------------------------------------------


def lock_of(session: Session, answer_set_id: str) -> int:
    session.expire_all()
    return session.get(OnboardingAnswerSet, answer_set_id).lock_version


def confirm(client: TestClient, user: str, session: Session, answer_set_id: str, **body):
    payload = {"lockVersion": lock_of(session, answer_set_id)} | body
    return client.post(f"{BASE}/answer-sets/{answer_set_id}/confirm", json=payload, headers=bearer(user))


def patch(client: TestClient, user: str, session: Session, answer_set_id: str, **body):
    payload = {"lockVersion": lock_of(session, answer_set_id)} | body
    return client.patch(f"{BASE}/answer-sets/{answer_set_id}", json=payload, headers=bearer(user))


def ok(response, status: int = 200) -> dict:
    assert response.status_code == status, response.text
    assert_headers(response)
    return response.json()


def ids(response) -> list[str]:
    return [item["id"] for item in ok(response)["items"]]


def change_sets(session: Session, airport_id: str, source: str | None = None) -> list[CoreChangeSet]:
    session.flush()
    query = select(CoreChangeSet).where(
        CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id
    )
    if source is not None:
        query = query.where(CoreChangeSet.source == source)
    return list(session.scalars(query.order_by(CoreChangeSet.id)))


def rows_of(session: Session, change_set: CoreChangeSet) -> list[CoreFieldChange]:
    return list(
        session.scalars(
            select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set.id).order_by(CoreFieldChange.id)
        )
    )


def secret_values(session: Session, crypto: Crypto, row: CoreFieldChange) -> tuple:
    from pyservices.core.models.core import CoreFieldChangeSecret

    secret = session.get(CoreFieldChangeSecret, row.id)

    def value(token):
        return None if token is None else json.loads(crypto.decrypt_bytes(token))

    return value(secret.old_value_enc), value(secret.new_value_enc)


def decrypt(crypto: Crypto, token: bytes | None) -> str | None:
    return None if token is None else crypto.decrypt_text(token)


def confirmed_set(client: TestClient, user: str, session: Session, airport, content=None, **values):
    """A set confirmed through §11.5 (the airport's current set afterwards)."""
    answer_set = make_set(session, airport, content, **values)
    ok(confirm(client, user, session, answer_set.id))
    session.expire_all()
    return session.get(OnboardingAnswerSet, answer_set.id)


# --- GET /answer-sets (§11.2) ---------------------------------------------------------------------------------------


def test_queue_success_filters_and_sorts(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport(name="Queue Airport")
    other = data.airport()
    oldest = make_set(db_session, airport, submitted_at=NOW - timedelta(days=2))
    warned = make_set(db_session, other, submitted_at=NOW - timedelta(days=1))
    give_status(db_session, accounts_of(db_session, warned.id)[0], "invalid")
    low = make_set(
        db_session,
        airport,
        submission(field_meta={"ppr_mandatory": {"source": "rules", "confidence": "low"}}),
        submitted_at=NOW - timedelta(hours=1),
    )
    form = make_set(db_session, other, submission(field_meta={}), channel="hosted_form", submitted_at=NOW)
    call = CoreAiCall(
        id=new_id(),
        module="onboarding",
        purpose="reply_parse",
        provider="anthropic",
        model="claude-haiku-4-5",
        status="skipped_budget",
    )
    db_session.add(call)
    db_session.commit()
    reply = inbound(data, airport, ai_call_id=call.id)
    skipped = make_set(db_session, airport, submission(field_meta={}), inbound=reply, submitted_at=NOW)
    confirmed = data.answer_set(airport, status="confirmed", submitted_at=NOW - timedelta(days=5))
    rejected = data.answer_set(airport, status="rejected")
    gone = data.airport(deleted_at=NOW)
    make_set(db_session, gone, submitted_at=NOW - timedelta(days=9))  # deleted airports are excluded
    for minutes, row in enumerate((oldest, warned, low, form, skipped), start=1):  # created in the other order
        row.created_at = NOW - timedelta(minutes=minutes)
    data.commit()

    response = client.get(f"{BASE}/answer-sets", headers=bearer(admin))
    body = ok(response)
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (5, 1, 50, 1)
    # Default: needs_review, oldest submitted first (tie-breaker id).
    expected = [oldest.id, warned.id, low.id, *sorted([form.id, skipped.id])]
    assert [item["id"] for item in body["items"]] == expected
    item = body["items"][0]
    assert set(item) == ITEM_KEYS and set(item["flags"]) == FLAG_KEYS
    assert item["airport"] == {"id": airport.id, "icaoCode": airport.icao_code, "name": "Queue Airport"}
    assert (item["status"], item["channel"], item["parseMethod"], item["versionNumber"]) == (
        "needs_review",
        "email_reply",
        "rules",
        None,
    )
    assert item["flags"] == {
        "bankWarnings": 0,
        "lowConfidenceFields": 0,
        "dataChangedSinceArrival": False,
        "bankValidationPending": 1,  # ifsc_lookup queued on arrival
        "bankNoticeAwaitingApproval": False,
        "aiSkippedBudget": False,
        "submittedByUnknown": True,  # B102: director@example.org is no contact of this airport
    }
    by_id = {entry["id"]: entry for entry in body["items"]}
    assert by_id[warned.id]["flags"]["bankWarnings"] == 1
    assert by_id[low.id]["flags"]["lowConfidenceFields"] == 1
    assert by_id[skipped.id]["flags"]["aiSkippedBudget"] is True

    def get(query: str) -> list[str]:
        return ids(client.get(f"{BASE}/answer-sets?{query}", headers=bearer(admin)))

    assert get("status=confirmed") == [confirmed.id]
    assert set(get("status=confirmed,rejected")) == {confirmed.id, rejected.id}
    assert get(f"airportId={other.id}") == [warned.id, form.id]
    assert get("channel=hosted_form") == [form.id]
    assert get("parseMethod=form") == [form.id]
    assert get("hasBankWarnings=true") == [warned.id]
    assert warned.id not in get("hasBankWarnings=false")
    assert get("hasLowConfidence=true") == [low.id]
    assert low.id not in get("hasLowConfidence=false")
    assert get("aiSkippedBudget=true") == [skipped.id]
    assert skipped.id not in get("aiSkippedBudget=false")
    assert get("submittedFrom=2026-10-06&submittedTo=2026-10-06") == [warned.id]  # local days (Asia/Kolkata)
    assert get("sort=-submittedAt")[-2:] == [warned.id, oldest.id]
    assert get("sort=createdAt") == [skipped.id, form.id, low.id, warned.id, oldest.id]
    assert get("sort=-createdAt") == [oldest.id, warned.id, low.id, form.id, skipped.id]
    assert get("limit=2&page=2") == [low.id, expected[3]]

    assert_error(client.get(f"{BASE}/answer-sets?status=lost", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/answer-sets?sort=status", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/answer-sets"), 403, "forbidden")
    expired = client.get(f"{BASE}/answer-sets", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


# --- GET /answer-sets/{id} (§11.3) ----------------------------------------------------------------------------------


def test_detail_shape_masked_bank_and_no_raw_payload(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, store: Callable
) -> None:
    airport = data.airport()
    answer_set = make_set(
        db_session,
        airport,
        submission(
            accounts=[bank(), bank("other_agency_fees", 2, fee_description="Fuel throughput fee")],
            extra_answers={"note": "kept"},
        ),
    )
    data.attachment(answer_set)
    elsewhere = data.airport()
    seen = make_set(db_session, elsewhere)  # the same account on another airport
    response = client.get(f"{BASE}/answer-sets/{answer_set.id}", headers=bearer(admin))
    body = ok(response)
    assert set(body) == SET_KEYS | {"comparison"}
    assert "the reply text" not in response.text and "rawPayload" not in body  # never the raw payload
    assert (body["questionnaireVersion"], body["basedOnAnswerSetId"], body["lockVersion"]) == ("v3", None, 1)
    assert [item["questionKey"] for item in body["answers"]] == ANSWER_KEYS
    assert body["answers"][0] == {"questionKey": "slot_format", "value": True, "source": "rules", "confidence": "high"}
    assert body["answers"][3] == {
        "questionKey": "landing_parking_restrictions",
        "value": "Maximum parking 48 hours.",
        "source": None,
        "confidence": None,
    }
    assert [(c["category"], c["position"]) for c in body["contacts"]] == [("aocc", 1), ("gha", 1)]
    assert body["contacts"][0] == {
        "category": "aocc",
        "position": 1,
        "organizationName": "AOCC",
        "contactPerson": None,
        "email": "aocc@example.com",
        "phone": "044 1234 5678",
    }
    assert body["contactMeta"] == {"aocc": {"source": "rules", "confidence": "high"}}
    assert body["extraAnswers"] == {"note": "kept"}
    [attachment] = body["attachments"]
    assert set(attachment) == ATTACHMENT_KEYS
    first, fee = body["bankAccounts"]
    assert set(first) == BANK_KEYS and set(first["validation"]) == VALIDATION_KEYS
    assert (first["purpose"], first["position"], fee["purpose"], fee["position"]) == (
        "bank_aai_ans",
        1,
        "other_agency_fees",
        2,
    )
    assert first["accountNumber"] == "••••7890"
    assert first["ifsc"] == "ABCD0••••••"
    assert first["accountHolder"] == "T•••• A•••• A••••"
    assert first["billingEmail"] == "b•••@example.com"
    assert first["bankBranch"] == "Test Bank, Main Branch"  # bank / branch in full
    assert fee["feeDescription"] == "Fuel throughput fee"
    assert NUMBER not in response.text and IFSC not in response.text and HOLDER not in response.text
    assert first["validation"] == {
        "status": "queued",
        "method": "ifsc_lookup",
        "nameMatchScore": None,
        "ifscBank": None,
        "ifscBranch": None,
        "validatedAt": None,
        "carriedOver": False,
        "mismatchAck": None,
    }
    assert first["alsoUsedBy"] == [{"airportId": elsewhere.id, "icaoCode": elsewhere.icao_code, "answerSetId": seen.id}]

    assert_error(client.get(f"{BASE}/answer-sets/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/answer-sets/not-an-id", headers=bearer(admin)), 400, "bad_request")
    assert_error(
        client.get(f"{BASE}/answer-sets/{answer_set.id}?compareTo=x", headers=bearer(admin)), 422, "validation_failed"
    )
    assert_error(client.get(f"{BASE}/answer-sets/{answer_set.id}"), 403, "forbidden")
    # A deleted airport's set: 404 without records.delete.
    db_session.get(OnboardingAirport, airport.id).deleted_at = NOW
    data.commit()
    assert_error(client.get(f"{BASE}/answer-sets/{answer_set.id}", headers=bearer(admin)), 404, "not_found")
    ok(client.get(f"{BASE}/answer-sets/{answer_set.id}", headers=bearer(boss)))


def test_detail_comparison_against_current_previous_and_a_set(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    first = confirmed_set(client, boss, db_session, airport)
    received = make_set(
        db_session,
        airport,
        submission(
            answers={"ppr_mandatory": True, "landing_parking_restrictions": "  Maximum parking 48 hours.  "},
            contacts={
                "aocc": [ContactValue("AOCC ", None, "AOCC@Example.com", "044-1234-5678")],  # normalised: same
                "gha": [ContactValue("Other Handling Ltd", None, "other@example.com", None)],
            },
            accounts=[bank(account_number="9999888877")],
        ),
    )

    def comparison(query: str = "") -> dict:
        return ok(client.get(f"{BASE}/answer-sets/{received.id}{query}", headers=bearer(boss)))["comparison"]

    current = comparison()
    assert (current["against"], current["againstAnswerSetId"]) == ("current", first.id)
    answers = {item["questionKey"]: item for item in current["answers"]}
    assert answers["ppr_mandatory"] == {
        "questionKey": "ppr_mandatory",
        "current": False,
        "received": True,
        "changed": True,
    }
    assert answers["landing_parking_restrictions"]["changed"] is False  # trimmed strings
    assert answers["slot_format"]["changed"] is False
    contacts = {item["category"]: item for item in current["contacts"]}
    assert [item["category"] for item in current["contacts"]][:3] == ["slot_request", "slot_followup", "aocc"]
    assert contacts["aocc"]["changed"] is False  # lowercased emails, digits-only phones, trimmed strings
    assert contacts["gha"]["changed"] is True
    assert contacts["gha"]["current"][0]["email"] == "gha@example.com"
    assert contacts["gha"]["received"][0]["email"] == "other@example.com"
    assert current["bankAccounts"] == [
        {"purpose": "bank_aai_ans", "position": 1, "sameAccount": False, "changedFields": ["accountNumber"]}
    ]
    assert comparison("?compareTo=previous")["againstAnswerSetId"] == first.id  # based_on for an unconfirmed set
    against_set = comparison(f"?compareTo={first.id}")
    assert (against_set["against"], against_set["againstAnswerSetId"]) == ("answer_set", first.id)
    other_airport_set = make_set(db_session, data.airport())
    assert_error(
        client.get(f"{BASE}/answer-sets/{received.id}?compareTo={other_airport_set.id}", headers=bearer(boss)),
        404,
        "not_found",
    )

    # A confirmed set version N against version N - 1; version 1 has nothing to compare with.
    ok(confirm(client, boss, db_session, received.id))
    previous = ok(client.get(f"{BASE}/answer-sets/{received.id}?compareTo=previous", headers=bearer(boss)))
    assert previous["comparison"]["againstAnswerSetId"] == first.id
    alone = ok(client.get(f"{BASE}/answer-sets/{first.id}?compareTo=previous", headers=bearer(boss)))["comparison"]
    assert alone["againstAnswerSetId"] is None
    assert all(item["current"] is None for item in alone["answers"])
    assert all(item["current"] == [] for item in alone["contacts"])
    assert alone["bankAccounts"] == [
        {
            "purpose": "bank_aai_ans",
            "position": 1,
            "sameAccount": None,
            "changedFields": ["accountHolder", "bankBranch", "accountNumber", "ifsc", "billingEmail"],
        }
    ]


# --- PATCH /answer-sets/{id} (§11.4) --------------------------------------------------------------------------------


def test_correct_answers_and_replace_a_contact_category(
    client: TestClient, admin: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    answer_set = make_set(
        db_session,
        airport,
        submission(
            contacts={
                "aocc": [
                    ContactValue("AOCC", None, "aocc@example.com", None),
                    ContactValue("AOCC", None, "duty@example.com", None),
                ],
                "gha": [ContactValue("Test Handling Ltd", None, "gha@example.com", None)],
            }
        ),
    )
    response = patch(
        client,
        admin,
        db_session,
        answer_set.id,
        answers=[{"questionKey": "ppr_mandatory", "value": True}, {"questionKey": "slot_format", "value": True}],
        contacts={"aocc": [{"organizationName": "AOCC", "email": "ops@example.com"}]},
        extraAnswers={"remark": "checked"},
        reason="Corrected from the reply",
    )
    body = ok(response)
    assert set(body) == SET_KEYS  # no comparison
    assert body["lockVersion"] == 2
    answers = {item["questionKey"]: item for item in body["answers"]}
    assert answers["ppr_mandatory"] == {"questionKey": "ppr_mandatory", "value": True, **ADMIN_META}
    assert answers["slot_format"]["source"] == "rules"  # unchanged value: its field_meta stays
    assert [(c["category"], c["email"]) for c in body["contacts"]] == [
        ("aocc", "ops@example.com"),
        ("gha", "gha@example.com"),
    ]
    assert body["contactMeta"]["aocc"] == ADMIN_META
    assert body["extraAnswers"] == {"remark": "checked"}

    [change_set] = change_sets(db_session, airport.id, "admin_edit")
    assert (change_set.reason, change_set.related_type, change_set.related_id) == (
        "Corrected from the reply",
        "answer_set",
        answer_set.id,
    )
    rows = {row.field: row for row in rows_of(db_session, change_set)}
    assert set(rows) == {
        "answers.ppr_mandatory",
        "contacts.aocc.1.email",
        "contacts.aocc.2.organization_name",
        "contacts.aocc.2.email",
        "extra_answers.remark",
    }
    answer_row = rows["answers.ppr_mandatory"]
    assert (answer_row.action, answer_row.old_value, answer_row.new_value, answer_row.is_sensitive) == (
        "changed",
        False,
        True,
        False,
    )
    assert rows["contacts.aocc.1.email"].is_sensitive
    assert secret_values(db_session, crypto, rows["contacts.aocc.1.email"]) == ("aocc@example.com", "ops@example.com")
    assert secret_values(db_session, crypto, rows["contacts.aocc.2.email"]) == ("duty@example.com", None)
    assert_sensitive_only_in_secrets(db_session, crypto, list(rows.values()))


def test_bank_corrections_in_place_and_step_one(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    answer_set = make_set(
        db_session, airport, submission(accounts=[bank(), bank(position=2, account_number="555566667777")])
    )
    first, second = accounts_of(db_session, answer_set.id)
    [queued] = validations_of(db_session, first.id)
    assert (queued.method, queued.status) == ("ifsc_lookup", "queued")

    # A partial correction changes the row in place and keeps the fields not sent; no new check.
    body = ok(
        patch(
            client,
            boss,
            db_session,
            answer_set.id,
            bankAccounts=[{"purpose": "bank_aai_ans", "position": 1, "billingEmail": "accounts@example.com"}],
        )
    )
    row = db_session.get(OnboardingAnswerBankAccount, first.id)
    assert (row.removed_at, decrypt(crypto, row.account_number_enc), decrypt(crypto, row.ifsc_enc)) == (
        None,
        NUMBER,
        IFSC,
    )
    assert decrypt(crypto, row.billing_email_enc) == "accounts@example.com"
    assert decrypt(crypto, row.account_holder_enc) == HOLDER
    assert [v.id for v in validations_of(db_session, first.id)] == [queued.id]
    assert body["bankAccounts"][0]["id"] == first.id and body["bankAccounts"][0]["billingEmail"] == "a•••@example.com"
    meta = db_session.get(OnboardingAnswerSet, answer_set.id).field_meta
    assert meta["bank.bank_aai_ans.1"] == ADMIN_META

    # A new holder name re-runs step 1 (B14) and supersedes the queued check.
    ok(
        patch(
            client,
            boss,
            db_session,
            answer_set.id,
            bankAccounts=[{"purpose": "bank_aai_ans", "position": 1, "accountHolder": "New Holder Trust"}],
        )
    )
    old, new = validations_of(db_session, first.id)
    assert (old.id, old.status, old.error_code, old.completed_at) == (queued.id, "error", "superseded", NOW)
    assert (new.method, new.status) == ("ifsc_lookup", "queued")
    row = db_session.get(OnboardingAnswerBankAccount, first.id)
    assert (row.latest_validation_id, row.validation_status) == (new.id, "queued")

    # Remove one account and fill its position again in the same call; the removed row keeps its validations.
    response = patch(
        client,
        boss,
        db_session,
        answer_set.id,
        removeBankAccountIds=[second.id],
        bankAccounts=[
            {"purpose": "bank_aai_ans", "position": 2, "accountNumber": "4444 3333 22", "ifsc": "wxyz0654321"}
        ],
        reason="Account replaced",
    )
    body = ok(response)
    removed = db_session.get(OnboardingAnswerBankAccount, second.id)
    assert (removed.removed_at, removed.removed_by_user_id) == (NOW, boss)
    assert len(validations_of(db_session, second.id)) == 1
    live = accounts_of(db_session, answer_set.id)
    assert [a.position for a in live] == [1, 2] and live[1].id != second.id
    assert decrypt(crypto, live[1].ifsc_enc) == "WXYZ0654321" and live[1].account_holder_enc is None  # empty
    assert [a["id"] for a in body["bankAccounts"]] == [first.id, live[1].id]
    [change_set] = change_sets(db_session, airport.id, "admin_edit")[-1:]
    rows = rows_of(db_session, change_set)
    removed_rows = [r for r in rows if r.action == "removed"]
    assert {r.field for r in removed_rows} == {
        f"bank.bank_aai_ans.2.{name}"
        for name in ("account_holder", "bank_branch", "account_number", "ifsc", "billing_email")
    }
    assert secret_values(db_session, crypto, next(r for r in removed_rows if r.field.endswith("account_number"))) == (
        "555566667777",
        None,
    )
    added = {r.field: r for r in rows if r.action == "changed"}
    assert set(added) == {"bank.bank_aai_ans.2.account_number", "bank.bank_aai_ans.2.ifsc"}
    assert secret_values(db_session, crypto, added["bank.bank_aai_ans.2.ifsc"]) == (None, "WXYZ0654321")
    assert_sensitive_only_in_secrets(db_session, crypto, rows)


def test_correction_errors_and_permissions(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport = data.airport()
    answer_set = make_set(db_session, airport)
    other = make_set(db_session, data.airport())
    [other_account] = accounts_of(db_session, other.id)
    url = f"{BASE}/answer-sets/{answer_set.id}"
    lock = lock_of(db_session, answer_set.id)
    bank_entry = {"purpose": "bank_aai_ans", "position": 1, "billingEmail": "x@example.com"}
    # bank.reveal too when bankAccounts is sent.
    assert_error(
        client.patch(url, json={"lockVersion": lock, "bankAccounts": [bank_entry]}, headers=bearer(admin)),
        403,
        "forbidden",
    )
    assert_error(client.patch(url, json={"lockVersion": lock}), 403, "forbidden")
    assert_error(
        client.patch(f"{BASE}/answer-sets/{MISSING_ID}", json={"lockVersion": 1}, headers=bearer(boss)),
        404,
        "not_found",
    )
    invalid = assert_error(
        client.patch(
            url,
            json={
                "lockVersion": lock,
                "bankAccounts": [{"purpose": "bank_aai_ans", "position": 1, "accountNumber": "12@34"}],
            },
            headers=bearer(boss),
        ),
        422,
        "validation_failed",
    )
    assert invalid["details"] == [{"field": "bankAccounts.0.accountNumber", "message": "invalid account number"}]
    assert "12@34" not in json.dumps(invalid)
    for entry, field in (
        ({"purpose": "bank_aai_ans", "position": 4}, "bankAccounts.0.position"),
        ({"purpose": "bank_aai_ans", "position": 1, "feeDescription": "x"}, "bankAccounts.0.feeDescription"),
        ({"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True, "ifsc": IFSC}, "bankAccounts.0.keepCurrent"),
        ({"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}, "bankAccounts.0.keepCurrent"),  # no current
    ):
        body = assert_error(
            client.patch(url, json={"lockVersion": lock, "bankAccounts": [entry]}, headers=bearer(boss)),
            422,
            "validation_failed",
        )
        assert body["details"][0]["field"] == field
    body = assert_error(
        client.patch(url, json={"lockVersion": lock, "removeBankAccountIds": [other_account.id]}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert body["details"][0]["field"] == "removeBankAccountIds.0"
    body = assert_error(
        client.patch(
            url,
            json={"lockVersion": lock, "contacts": {"slot_request": [{"phone": "+91 98765 43210"}]}},
            headers=bearer(boss),
        ),
        422,
        "validation_failed",
    )
    assert body["details"] == [{"field": "contacts.slot_request.0", "message": "email required"}]
    assert_error(
        client.patch(
            url,
            json={"lockVersion": lock, "answers": [{"questionKey": "ppr_mandatory", "value": "yes"}]},
            headers=bearer(boss),
        ),
        422,
        "validation_failed",
    )
    assert_error(client.patch(url, json={"lockVersion": lock + 5}, headers=bearer(boss)), 409, "stale")
    assert lock_of(db_session, answer_set.id) == lock  # nothing written
    ok(confirm(client, boss, db_session, answer_set.id))
    assert_error(patch(client, boss, db_session, answer_set.id, answers=[]), 409, "wrong_state")
    # Without answers.review.
    grant(admin, "onboarding.answers.review", False)
    second = make_set(db_session, data.airport())
    assert_error(patch(client, admin, db_session, second.id), 403, "forbidden")


# --- POST /answer-sets/{id}/confirm (§11.5) ---------------------------------------------------------------------------


def test_confirm_error_order_and_acks(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    # Based on nothing; as the parser does, every part the reply gave has a field_meta entry (B37).
    rules = {"source": "rules", "confidence": "high"}
    meta = {key: dict(rules) for key in ("slot_format", "ppr_mandatory", "landing_parking_restrictions")}
    meta |= {key: dict(rules) for key in ("contacts.aocc", "contacts.gha", "bank.bank_aai_ans.1")}
    waiting = make_set(db_session, airport, submission(field_meta=meta))
    [account] = accounts_of(db_session, waiting.id)
    give_status(db_session, account, "name_mismatch", name_match_score=40)
    current = confirmed_set(client, boss, db_session, airport, submission(accounts=[]))
    url = f"{BASE}/answer-sets/{waiting.id}/confirm"
    lock = lock_of(db_session, waiting.id)

    # wrong_state, then stale, then mismatch_ack_required, then data_changed.
    assert_error(
        client.post(f"{BASE}/answer-sets/{current.id}/confirm", json={"lockVersion": 99}, headers=bearer(boss)),
        409,
        "wrong_state",
    )
    assert_error(client.post(url, json={"lockVersion": lock + 1}, headers=bearer(boss)), 409, "stale")
    body = assert_error(
        client.post(url, json={"lockVersion": lock}, headers=bearer(boss)), 409, "mismatch_ack_required"
    )
    assert body["details"] == [{"bankAccountId": account.id}]
    ack = [{"bankAccountId": account.id, "reason": "Holder name checked by phone"}]
    assert_error(
        client.post(url, json={"lockVersion": lock, "bankMismatchAcks": ack}, headers=bearer(boss)), 409, "data_changed"
    )
    assert lock_of(db_session, waiting.id) == lock  # nothing written
    body = assert_error(
        client.post(
            url,
            json={"lockVersion": lock, "bankMismatchAcks": [{"bankAccountId": MISSING_ID, "reason": "x"}]},
            headers=bearer(boss),
        ),
        422,
        "validation_failed",
    )
    assert body["details"][0]["field"] == "bankMismatchAcks.0.bankAccountId"
    confirmed = ok(
        client.post(
            url,
            json={"lockVersion": lock, "bankMismatchAcks": ack, "acknowledgeDataChanged": True, "reason": "Late reply"},
            headers=bearer(boss),
        )
    )
    assert (confirmed["status"], confirmed["versionNumber"], confirmed["lockVersion"]) == ("confirmed", 2, lock + 1)
    mismatch_ack = confirmed["bankAccounts"][0]["validation"]["mismatchAck"]
    assert mismatch_ack == {
        "by": {"userId": boss, "name": "Mira Sen"},
        "at": "2026-10-07T06:30:00.000Z",
        "reason": "Holder name checked by phone",
    }
    assert db_session.get(OnboardingAirport, airport.id).current_answer_set_id == waiting.id
    assert_error(confirm(client, boss, db_session, waiting.id), 409, "wrong_state")
    assert_error(confirm(client, boss, db_session, current.id), 409, "wrong_state")

    # An acknowledgement stored earlier counts.
    later = make_set(db_session, airport)
    [later_account] = accounts_of(db_session, later.id)
    give_status(db_session, later_account, "name_mismatch")
    later_account.mismatch_ack_by_user_id, later_account.mismatch_ack_at = boss, NOW
    later_account.mismatch_ack_reason = "Checked earlier"
    db_session.commit()
    assert ok(confirm(client, boss, db_session, later.id))["versionNumber"] == 3

    assert_error(
        client.post(f"{BASE}/answer-sets/{MISSING_ID}/confirm", json={"lockVersion": 1}, headers=bearer(boss)),
        404,
        "not_found",
    )
    assert_error(client.post(url, json={}, headers=bearer(boss)), 422, "validation_failed")


def test_confirm_versions_cycles_mailing_attachments_and_history(
    client: TestClient, admin: str, data: Data, db_session: Session, crypto: Crypto, grant: Callable
) -> None:
    airport = data.airport()
    data.recipient(airport)
    cycle = data.cycle(airport)
    first = make_set(db_session, airport, cycle=cycle)
    assert db_session.get(OnboardingCycle, cycle.id).status == "answer_received"
    file = data.attachment(first, delete_after=NOW + timedelta(days=180))
    body = ok(confirm(client, admin, db_session, first.id, reason="Looks right"))
    assert (body["status"], body["versionNumber"], body["reviewedBy"], body["reviewedAt"]) == (
        "confirmed",
        1,
        {"userId": admin, "name": "Asha Rao"},
        "2026-10-07T06:30:00.000Z",
    )
    db_session.expire_all()
    stored_airport = db_session.get(OnboardingAirport, airport.id)
    assert (stored_airport.current_answer_set_id, stored_airport.last_confirmed_at) == (first.id, NOW)
    closed = db_session.get(OnboardingCycle, cycle.id)
    assert (closed.status, closed.closed_at, closed.closing_answer_set_id) == ("closed", NOW, first.id)
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=60), "request")
    assert db_session.get(CoreFile, file.id).delete_after is None  # kept once confirmed

    # The first confirmation: added rows of every non-null path (no previous current set).
    [change_set] = change_sets(db_session, airport.id, "review_confirmed")
    assert (change_set.reason, change_set.related_type, change_set.related_id, change_set.actor_user_id) == (
        "Looks right",
        "answer_set",
        first.id,
        admin,
    )
    rows = rows_of(db_session, change_set)
    changed = {(r.entity_type, r.field): (r.old_value, r.new_value) for r in rows if r.action == "changed"}
    assert changed[("onboarding_answer_sets", "status")] == ("needs_review", "confirmed")
    assert changed[("onboarding_answer_sets", "version_number")] == (None, 1)
    assert changed[("onboarding_airports", "current_answer_set_id")] == (None, first.id)
    assert changed[("onboarding_cycles", "status")] == ("answer_received", "closed")
    added = {r.field: r for r in rows if r.action == "added"}
    assert added["answers.ppr_mandatory"].new_value is False
    assert added["answers.ppr_mandatory"].entity_label == f"{airport.icao_code}: answers v1"
    assert "answers.slot_followup" not in added  # null paths are not added
    assert secret_values(db_session, crypto, added["bank.bank_aai_ans.1.account_number"]) == (None, NUMBER)
    assert added["contacts.aocc.1.email"].is_sensitive
    assert_sensitive_only_in_secrets(db_session, crypto, rows)

    # A late answer: a set of the closed cycle 1 confirmed while cycle 2 is open closes cycle 2.
    second_cycle = data.cycle(airport)
    late = make_set(
        db_session,
        airport,
        submission(
            answers={"ppr_mandatory": True},
            contacts={"aocc": [ContactValue("AOCC", None, "ops@example.com", None)]},
            accounts=[bank(billing_email="accounts@example.com")],
        ),
        cycle=cycle,
    )
    assert ok(confirm(client, admin, db_session, late.id))["versionNumber"] == 2
    db_session.expire_all()
    assert db_session.get(OnboardingCycle, cycle.id).closing_answer_set_id == first.id  # left unchanged
    reopened = db_session.get(OnboardingCycle, second_cycle.id)
    assert (reopened.status, reopened.closing_answer_set_id) == ("closed", late.id)
    # The differences to the previous current set: changed rows only for what differs, old → new.
    change_set = change_sets(db_session, airport.id, "review_confirmed")[-1]
    rows = rows_of(db_session, change_set)
    differences = {r.field: r for r in rows if r.entity_label == f"{airport.icao_code}: answers v2"}
    assert set(differences) == {
        "answers.ppr_mandatory",
        "contacts.aocc.1.email",
        "contacts.aocc.1.phone",
        "contacts.gha.1.organization_name",
        "contacts.gha.1.email",
        "bank.bank_aai_ans.1.billing_email",
    }
    assert all(r.action == "changed" for r in differences.values())
    ppr = differences["answers.ppr_mandatory"]
    assert (ppr.old_value, ppr.new_value, ppr.is_sensitive) == (False, True, False)
    assert secret_values(db_session, crypto, differences["contacts.aocc.1.email"]) == (
        "aocc@example.com",
        "ops@example.com",
    )
    assert secret_values(db_session, crypto, differences["contacts.gha.1.email"]) == ("gha@example.com", None)
    assert secret_values(db_session, crypto, differences["bank.bank_aai_ans.1.billing_email"]) == (
        "billing@example.com",
        "accounts@example.com",
    )
    assert_sensitive_only_in_secrets(db_session, crypto, rows)
    # The submission's added rows stay as they were.
    submission_rows = [
        r for cs in change_sets(db_session, airport.id, "airport_submission") for r in rows_of(db_session, cs)
    ]
    assert all(r.action in ("added", "changed") for r in submission_rows)

    third = make_set(db_session, airport, submission(answers={"ppr_mandatory": True}))
    assert ok(confirm(client, admin, db_session, third.id))["versionNumber"] == 3

    grant(admin, "onboarding.answers.review", False)
    fourth = make_set(db_session, airport)
    assert_error(confirm(client, admin, db_session, fourth.id), 403, "forbidden")


# --- POST /answer-sets/{id}/reject (§11.6) --------------------------------------------------------------------------


def test_reject(client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable) -> None:
    airport = data.airport()
    data.recipient(airport)
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="sent", sent_at=NOW - timedelta(days=2))
    answer_set = make_set(db_session, airport, cycle=cycle)
    file = data.attachment(answer_set)
    data.mailing(airport).next_send_due_at = None
    data.commit()
    url = f"{BASE}/answer-sets/{answer_set.id}/reject"
    lock = lock_of(db_session, answer_set.id)
    assert_error(client.post(url, json={"lockVersion": lock}, headers=bearer(admin)), 422, "validation_failed")
    assert_error(
        client.post(url, json={"lockVersion": lock + 1, "reviewNote": "x"}, headers=bearer(admin)), 409, "stale"
    )
    assert_error(
        client.post(
            f"{BASE}/answer-sets/{MISSING_ID}/reject", json={"lockVersion": 1, "reviewNote": "x"}, headers=bearer(admin)
        ),
        404,
        "not_found",
    )
    body = ok(
        client.post(url, json={"lockVersion": lock, "reviewNote": "Not this airport's answers"}, headers=bearer(admin))
    )
    assert set(body) == SET_KEYS
    assert (body["status"], body["reviewNote"], body["reviewedBy"]["userId"], body["lockVersion"]) == (
        "rejected",
        "Not this airport's answers",
        admin,
        lock + 1,
    )
    db_session.expire_all()
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"
    assert db_session.get(CoreFile, file.id).delete_after == NOW + timedelta(days=180)
    mailing = data.mailing(airport)  # reminders resume: the newest send + reminders.interval_days
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=5), "reminder")
    [change_set] = change_sets(db_session, airport.id, "review_rejected")
    rows = {(r.entity_type, r.field): (r.old_value, r.new_value) for r in rows_of(db_session, change_set)}
    assert rows == {
        ("onboarding_answer_sets", "status"): ("needs_review", "rejected"),
        ("onboarding_answer_sets", "review_note"): (None, "Not this airport's answers"),
        ("onboarding_answer_sets", "reviewed_by_user_id"): (None, admin),
        ("onboarding_cycles", "status"): ("answer_received", "awaiting_answer"),
    }
    assert change_set.related_id == answer_set.id
    assert_error(
        client.post(url, json={"lockVersion": lock + 1, "reviewNote": "again"}, headers=bearer(admin)),
        409,
        "wrong_state",
    )

    # B17: not while another needs_review set of the cycle waits.
    other_cycle = data.cycle(data.airport())
    one = make_set(db_session, db_session.get(OnboardingAirport, other_cycle.airport_id), cycle=other_cycle)
    two = make_set(db_session, db_session.get(OnboardingAirport, other_cycle.airport_id), cycle=other_cycle)
    ok(
        client.post(
            f"{BASE}/answer-sets/{one.id}/reject",
            json={"lockVersion": 1, "reviewNote": "duplicate"},
            headers=bearer(admin),
        )
    )
    db_session.expire_all()
    assert db_session.get(OnboardingCycle, other_cycle.id).status == "answer_received"
    assert db_session.get(OnboardingAnswerSet, two.id).status == "needs_review"

    grant(admin, "onboarding.answers.review", False)
    assert_error(
        client.post(
            f"{BASE}/answer-sets/{two.id}/reject", json={"lockVersion": 1, "reviewNote": "x"}, headers=bearer(admin)
        ),
        403,
        "forbidden",
    )


# --- GET /airports/{id}/answers and /answer-sets (§11.7, §11.8) ------------------------------------------------------


def test_current_answers_and_airport_sets(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    assert_error(client.get(f"{BASE}/airports/{airport.id}/answers", headers=bearer(admin)), 404, "no_current_answers")
    first = confirmed_set(client, admin, db_session, airport)
    waiting = make_set(db_session, airport)
    waiting.created_at = NOW + timedelta(minutes=1)
    data.commit()
    body = ok(client.get(f"{BASE}/airports/{airport.id}/answers", headers=bearer(admin)))
    assert set(body) == SET_KEYS and body["id"] == first.id and body["versionNumber"] == 1
    listed = ok(client.get(f"{BASE}/airports/{airport.id}/answer-sets", headers=bearer(admin)))
    assert [item["id"] for item in listed["items"]] == [waiting.id, first.id]  # newest first, all statuses
    assert set(listed["items"][0]) == ITEM_KEYS
    for path in ("answers", "answer-sets"):
        assert_error(client.get(f"{BASE}/airports/{MISSING_ID}/{path}", headers=bearer(admin)), 404, "not_found")
        assert_error(client.get(f"{BASE}/airports/{airport.id}/{path}"), 403, "forbidden")
    db_session.get(OnboardingAirport, airport.id).deleted_at = NOW
    data.commit()
    assert_error(client.get(f"{BASE}/airports/{airport.id}/answers", headers=bearer(admin)), 404, "not_found")
    ok(client.get(f"{BASE}/airports/{airport.id}/answers", headers=bearer(boss)))


# --- POST /airports/{id}/answer-sets (§11.9) --------------------------------------------------------------------------


def test_admin_edit_without_current_answers(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    payload = {
        "basedOnAnswerSetId": None,
        "answers": [{"questionKey": "ppr_mandatory", "value": True}],
        "contacts": {"aocc": [{"organizationName": "AOCC", "email": "aocc@example.com"}]},
        "bankAccounts": [
            {"purpose": "bank_aai_ans", "position": 1, "accountHolder": HOLDER, "accountNumber": NUMBER, "ifsc": IFSC}
        ],
        "reason": "Answers taken by phone",
    }
    response = client.post(f"{BASE}/airports/{airport.id}/answer-sets", json=payload, headers=bearer(boss))
    body = ok(response, 201)
    assert set(body) == SET_KEYS
    assert (body["status"], body["versionNumber"], body["channel"], body["parseMethod"], body["cycleId"]) == (
        "confirmed",
        1,
        "admin_edit",
        "manual",
        None,
    )
    answer_set = db_session.get(OnboardingAnswerSet, body["id"])
    assert json.loads(crypto.decrypt_text(answer_set.raw_payload_enc)) == payload  # the body as received
    assert answer_set.field_meta == {
        "ppr_mandatory": ADMIN_META,
        "contacts.aocc": ADMIN_META,
        "bank.bank_aai_ans.1": ADMIN_META,
    }
    db_session.expire_all()
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"  # never moved without closeOpenCycle
    assert db_session.get(OnboardingAirport, airport.id).current_answer_set_id == body["id"]
    [change_set] = change_sets(db_session, airport.id)
    assert (change_set.source, change_set.reason, change_set.related_id) == (
        "admin_edit",
        "Answers taken by phone",
        body["id"],
    )
    rows = rows_of(db_session, change_set)
    assert {r.field for r in rows if r.action == "added"} >= {"answers.ppr_mandatory", "bank.bank_aai_ans.1.ifsc"}
    assert {(r.entity_type, r.field) for r in rows if r.action == "changed"} == {
        ("onboarding_answer_sets", "status"),
        ("onboarding_answer_sets", "version_number"),
        ("onboarding_airports", "current_answer_set_id"),
    }
    assert_sensitive_only_in_secrets(db_session, crypto, rows)


def test_admin_edit_copies_the_based_on_set(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    based = make_set(
        db_session,
        airport,
        submission(accounts=[bank(), bank(position=2, account_number="555566667777")], extra_answers={"note": "a"}),
    )
    first, second = accounts_of(db_session, based.id)
    give_status(db_session, first, "name_mismatch")
    ack = [{"bankAccountId": first.id, "reason": "Checked"}]
    ok(confirm(client, boss, db_session, based.id, bankMismatchAcks=ack))
    cycle = data.cycle(airport)
    url = f"{BASE}/airports/{airport.id}/answer-sets"
    edit = {"basedOnAnswerSetId": based.id, "reason": "Phone call"}

    assert_error(client.post(url, json=edit | {"basedOnAnswerSetId": None}, headers=bearer(boss)), 409, "stale")
    assert_error(client.post(url, json=edit | {"basedOnAnswerSetId": MISSING_ID}, headers=bearer(boss)), 409, "stale")
    body = assert_error(
        client.post(url, json=edit | {"removeBankAccountIds": [MISSING_ID]}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert body["details"][0]["field"] == "removeBankAccountIds.0"
    body = assert_error(
        client.post(
            url,
            json=edit
            | {"bankMismatchAcks": [{"bankAccountId": second.id, "reason": "x"}], "removeBankAccountIds": [second.id]},
            headers=bearer(boss),
        ),
        422,
        "validation_failed",
    )
    assert body["details"][0]["field"] == "bankMismatchAcks.0.bankAccountId"

    body = ok(
        client.post(
            url,
            json=edit
            | {"answers": [{"questionKey": "ppr_mandatory", "value": True}], "removeBankAccountIds": [second.id]},
            headers=bearer(boss),
        ),
        201,
    )
    new_set = db_session.get(OnboardingAnswerSet, body["id"])
    assert (new_set.based_on_answer_set_id, new_set.version_number, new_set.extra_answers) == (
        based.id,
        2,
        {"note": "a"},
    )
    answers = db_session.get(OnboardingAnswer, new_set.id)
    assert (answers.ppr_mandatory, answers.slot_format, answers.landing_parking_restrictions) == (
        True,
        True,
        "Maximum parking 48 hours.",
    )
    assert new_set.field_meta == {
        "slot_format": {"source": "rules", "confidence": "high"},
        "ppr_mandatory": ADMIN_META,
        "contacts.aocc": {"source": "rules", "confidence": "high"},
    }
    contacts = db_session.scalars(
        select(OnboardingAnswerContact).where(OnboardingAnswerContact.answer_set_id == new_set.id)
    ).all()
    assert sorted(c.email for c in contacts) == ["aocc@example.com", "gha@example.com"]
    [copy] = accounts_of(db_session, new_set.id)  # the removed account is not copied
    original = db_session.get(OnboardingAnswerBankAccount, first.id)
    assert copy.id != first.id
    assert (copy.account_number_enc, copy.account_hmac, copy.hmac_key_id) == (
        original.account_number_enc,
        original.account_hmac,
        original.hmac_key_id,
    )
    assert (copy.mismatch_ack_reason, copy.mismatch_ack_by_user_id) == ("Checked", boss)  # the ack is copied
    assert (copy.validation_status, validations_of(db_session, copy.id)[0].method) == ("name_mismatch", "carry_over")
    db_session.expire_all()
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"

    # One change set: the set's added rows, the confirmation rows and the differences to the based-on set.
    change_set = change_sets(db_session, airport.id)[-1]
    assert change_set.source == "admin_edit"
    rows = rows_of(db_session, change_set)
    label = f"{airport.icao_code}: answers v2"
    differences = {r.field: r for r in rows if r.entity_label == label}
    assert set(differences) == {
        f"bank.bank_aai_ans.2.{name}"
        for name in ("account_holder", "bank_branch", "account_number", "ifsc", "billing_email")
    } | {"answers.ppr_mandatory"}
    assert (differences["answers.ppr_mandatory"].old_value, differences["answers.ppr_mandatory"].new_value) == (
        False,
        True,
    )
    assert secret_values(db_session, crypto, differences["bank.bank_aai_ans.2.account_number"]) == (
        "555566667777",
        None,
    )
    assert {r.field for r in rows if r.action == "added"} >= {
        "answers.ppr_mandatory",
        "bank.bank_aai_ans.1.account_number",
    }
    assert ("onboarding_answer_sets", "status") in {(r.entity_type, r.field) for r in rows}
    assert "bank_status.bank_aai_ans.1" in {r.field for r in rows}  # the carry-over of the copied account
    assert_sensitive_only_in_secrets(db_session, crypto, rows)

    # closeOpenCycle closes the open cycle; a copied account in name_mismatch needs its ack copied or sent.
    new_set_account = accounts_of(db_session, new_set.id)[0]
    new_set_account.mismatch_ack_at = new_set_account.mismatch_ack_by_user_id = new_set_account.mismatch_ack_reason = (
        None
    )
    data.commit()
    third_edit = {"basedOnAnswerSetId": new_set.id, "reason": "Close it", "closeOpenCycle": True}
    body = assert_error(client.post(url, json=third_edit, headers=bearer(boss)), 409, "mismatch_ack_required")
    assert body["details"] == [{"bankAccountId": new_set_account.id}]
    third = ok(
        client.post(
            url,
            json=third_edit | {"bankMismatchAcks": [{"bankAccountId": new_set_account.id, "reason": "Again"}]},
            headers=bearer(boss),
        ),
        201,
    )
    db_session.expire_all()
    closed = db_session.get(OnboardingCycle, cycle.id)
    assert (closed.status, closed.closing_answer_set_id) == ("closed", third["id"])
    assert third["bankAccounts"][0]["validation"]["mismatchAck"]["reason"] == "Again"


def test_admin_edit_bank_entries_permissions_and_404(
    client: TestClient, admin: str, boss: str, data: Data, db_session: Session, crypto: Crypto, grant: Callable
) -> None:
    airport = data.airport()
    based = confirmed_set(client, boss, db_session, airport)
    url = f"{BASE}/airports/{airport.id}/answer-sets"
    entry = {"purpose": "bank_aai_ans", "position": 1, "billingEmail": "accounts@example.com"}
    edit = {"basedOnAnswerSetId": based.id, "reason": "Billing address", "bankAccounts": [entry]}
    assert_error(client.post(url, json=edit, headers=bearer(admin)), 403, "forbidden")  # answers.edit
    grant(admin, "onboarding.answers.edit")
    assert_error(client.post(url, json=edit, headers=bearer(admin)), 403, "forbidden")  # + bank.reveal
    grant(admin, "onboarding.bank.reveal")
    body = ok(client.post(url, json=edit, headers=bearer(admin)), 201)
    [account] = accounts_of(db_session, body["id"])  # fields not sent are copied from the based-on account
    assert (decrypt(crypto, account.account_number_enc), decrypt(crypto, account.billing_email_enc)) == (
        NUMBER,
        "accounts@example.com",
    )
    keep = {
        "basedOnAnswerSetId": body["id"],
        "reason": "Keep",
        "bankAccounts": [{"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}],
    }
    kept = ok(client.post(url, json=keep, headers=bearer(admin)), 201)
    [copy] = accounts_of(db_session, kept["id"])
    assert copy.billing_email_enc == account.billing_email_enc
    assert_error(
        client.post(url, json={"basedOnAnswerSetId": kept["id"]}, headers=bearer(admin)), 422, "validation_failed"
    )
    assert_error(
        client.post(
            f"{BASE}/airports/{MISSING_ID}/answer-sets",
            json={"basedOnAnswerSetId": None, "reason": "x"},
            headers=bearer(boss),
        ),
        404,
        "not_found",
    )
    gone = data.airport(deleted_at=NOW)
    assert_error(
        client.post(
            f"{BASE}/airports/{gone.id}/answer-sets",
            json={"basedOnAnswerSetId": None, "reason": "x"},
            headers=bearer(boss),
        ),
        404,
        "not_found",
    )
    assert_error(client.post(url, json=keep), 403, "forbidden")
    db_session.expire_all()
    mailing = data.mailing(airport)
    assert mailing.next_send_due_at == NOW + timedelta(days=60)  # recalculated on every confirmation


def test_submitted_by_unknown(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    """B102: flagged while the sender is no live contact of the airport (e.g. a colleague the email was forwarded to
    with the mail app's Forward); adding the address as a contact clears it; any case; no address, no flag."""
    airport = data.airport()
    answer_set = make_set(db_session, airport)  # sent by director@example.org

    def flag() -> bool:
        detail = ok(client.get(f"{BASE}/answer-sets/{answer_set.id}", headers=bearer(admin)))
        return detail["flags"]["submittedByUnknown"]

    assert flag() is True
    data.recipient(data.airport(), email="director@example.org")  # a contact of another airport does not count
    assert flag() is True
    contact = data.recipient(airport, email="Director@Example.org")
    data.commit()
    assert flag() is False
    contact.deleted_at = clock.utcnow()
    data.commit()
    assert flag() is True
    answer_set.submitted_by_email = None
    data.commit()
    assert flag() is False
