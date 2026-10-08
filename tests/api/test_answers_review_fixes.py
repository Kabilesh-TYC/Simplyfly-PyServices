"""MS6 review fixes (PRD API v2.3.12 B35, v2.3.13 B36): admin edit keeps or takes a mismatch acknowledgement for a
changed account; confirming ends the system's "no response" pause; carried parts are refreshed from the current set.
Invented values only (example.com addresses, fake bank numbers)."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.modules.onboarding.models import (
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
)
from pyservices.modules.onboarding.services.answers import BankValue, ContactValue

from .answer_data import NOW, accounts_of, give_status, make_set, submission, validations_of
from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_sensitive_only_in_secrets
from .test_answers import BASE, change_sets, confirm, decrypt, ok, rows_of
from .test_files import inbound

CARRIED = {"source": "carried", "confidence": "high"}
RULES = {"source": "rules", "confidence": "high"}

pytestmark = pytest.mark.usefixtures("blob_store")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def edit(client: TestClient, user: str, airport_id: str, based_on: str, **body):
    payload = {"basedOnAnswerSetId": based_on, "reason": "Staff correction"} | body
    return client.post(f"{BASE}/airports/{airport_id}/answer-sets", json=payload, headers=bearer(user))


# --- B35 --------------------------------------------------------------------------------------------------------------


def test_b35_an_acknowledged_mismatch_account_can_be_edited(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    based = make_set(db_session, airport)
    [account] = accounts_of(db_session, based.id)
    give_status(db_session, account, "name_mismatch")
    ok(confirm(client, boss, db_session, based.id, bankMismatchAcks=[{"bankAccountId": account.id, "reason": "Known"}]))
    billing = [{"purpose": "bank_aai_ans", "position": 1, "billingEmail": "accounts@example.com"}]

    # The probe: only the billing email changes; the acknowledgement is kept (number, IFSC, holder unchanged).
    body = ok(edit(client, boss, airport.id, based.id, bankAccounts=billing), 201)
    [new] = accounts_of(db_session, body["id"])
    assert (new.validation_status, new.mismatch_ack_reason, new.mismatch_ack_by_user_id) == (
        "name_mismatch",
        "Known",
        boss,
    )
    assert decrypt(crypto, new.billing_email_enc) == "accounts@example.com"

    # Without an earlier ack, 409 names the based-on account, and an ack with that id is accepted and stored.
    new.mismatch_ack_at = new.mismatch_ack_by_user_id = new.mismatch_ack_reason = None
    data.commit()
    second = [{"purpose": "bank_aai_ans", "position": 1, "billingEmail": "ledger@example.com"}]
    conflict = assert_error(
        edit(client, boss, airport.id, body["id"], bankAccounts=second), 409, "mismatch_ack_required"
    )
    assert conflict["details"] == [{"bankAccountId": new.id}]
    acked = ok(
        edit(
            client,
            boss,
            airport.id,
            body["id"],
            bankAccounts=second,
            bankMismatchAcks=[{"bankAccountId": new.id, "reason": "Checked again"}],
        ),
        201,
    )
    [stored] = accounts_of(db_session, acked["id"])
    assert (stored.mismatch_ack_reason, stored.mismatch_ack_by_user_id) == ("Checked again", boss)
    assert acked["bankAccounts"][0]["validation"]["mismatchAck"]["reason"] == "Checked again"

    # An id in removeBankAccountIds cannot be acknowledged.
    removed = assert_error(
        edit(
            client,
            boss,
            airport.id,
            acked["id"],
            removeBankAccountIds=[stored.id],
            bankMismatchAcks=[{"bankAccountId": stored.id, "reason": "x"}],
        ),
        422,
        "validation_failed",
    )
    assert removed["details"][0]["field"] == "bankMismatchAcks.0.bankAccountId"

    # A changed holder name does not keep the old acknowledgement (the name decides name_mismatch, B14).
    holder = [{"purpose": "bank_aai_ans", "position": 1, "accountHolder": "Another Holder Trust"}]
    renamed = ok(edit(client, boss, airport.id, acked["id"], bankAccounts=holder), 201)
    [fresh] = accounts_of(db_session, renamed["id"])
    assert (fresh.mismatch_ack_at, fresh.mismatch_ack_reason) == (None, None)
    assert fresh.validation_status == "queued"


# --- B36: the "no response" pause ------------------------------------------------------------------------------------


def test_b36_confirming_ends_the_no_response_pause(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    data.cycle(airport, status="no_response")
    mailing = data.mailing(airport)
    mailing.pause_code, mailing.pause_source, mailing.pause_reason = (
        "no_response",
        "system",
        "No response after reminders",
    )
    lock = mailing.lock_version
    data.commit()
    late = make_set(db_session, airport)
    ok(confirm(client, admin, db_session, late.id))
    db_session.expire_all()
    mailing = data.mailing(airport)
    assert (mailing.pause_code, mailing.pause_source, mailing.pause_reason, mailing.paused_until) == (None,) * 4
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=180), "request")
    assert mailing.lock_version == lock  # not a person's edit of the mailing row
    [change_set] = change_sets(db_session, airport.id, "review_confirmed")
    rows = {
        r.field: (r.old_value, r.new_value)
        for r in rows_of(db_session, change_set)
        if r.entity_type == "onboarding_airport_mailing"
    }
    assert rows == {
        "pause_code": ("no_response", None),
        "pause_source": ("system", None),
        "pause_reason": ("No response after reminders", None),
    }


def test_b36_a_manual_pause_survives_a_confirm(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    mailing = data.mailing(airport)
    mailing.pause_code, mailing.pause_source, mailing.pause_reason = "admin", "admin", "Airport asked us to wait"
    data.commit()
    ok(confirm(client, admin, db_session, make_set(db_session, airport).id))
    db_session.expire_all()
    assert (data.mailing(airport).pause_code, data.mailing(airport).pause_source) == ("admin", "admin")


# --- B36: carried parts ----------------------------------------------------------------------------------------------


def _carried_reply(db_session: Session, airport, v1_id: str) -> OnboardingAnswerSet:
    """A reply that answered only 1.4; 2.1, 3.1 and 4.1 were carried over from v1 (as §23.5 does)."""
    [v1_account] = accounts_of(db_session, v1_id)
    v1_contacts = {
        row.category: [ContactValue(row.organization_name, row.contact_person, row.email, row.phone)]
        for row in db_session.scalars(
            select(OnboardingAnswerContact).where(OnboardingAnswerContact.answer_set_id == v1_id)
        )
    }
    return make_set(
        db_session,
        airport,
        submission(
            answers={"ppr_mandatory": True},
            contacts={"aocc": v1_contacts["aocc"], "gha": v1_contacts["gha"]},
            accounts=[BankValue("bank_aai_ans", 1, copy_of=v1_account)],
            field_meta={
                "ppr_mandatory": dict(RULES),
                "contacts.aocc": dict(CARRIED),
                "contacts.gha": dict(CARRIED),
                "bank.bank_aai_ans.1": dict(CARRIED),
            },
        ),
    )


def test_b36_carried_parts_are_refreshed_from_the_current_set(
    client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport)
    ok(confirm(client, boss, db_session, v1.id))
    reply = _carried_reply(db_session, airport, v1.id)
    [carried_account] = accounts_of(db_session, reply.id)

    # Staff correct 2.1, remove the GHAs and change the billing email (v2).
    v2 = ok(
        edit(
            client,
            boss,
            airport.id,
            v1.id,
            contacts={
                "aocc": [{"organizationName": "AOCC", "email": "aocc@example.com", "phone": "+91 22 0000 1111"}],
                "gha": [],
            },
            bankAccounts=[{"purpose": "bank_aai_ans", "position": 1, "billingEmail": "accounts@example.com"}],
        ),
        201,
    )
    [v2_account] = accounts_of(db_session, v2["id"])
    give_status(db_session, v2_account, "valid")

    # The data_changed 409 stays; with the acknowledgement the carried questions take v2's values.
    assert_error(confirm(client, boss, db_session, reply.id), 409, "data_changed")
    body = ok(confirm(client, boss, db_session, reply.id, acknowledgeDataChanged=True))
    assert body["versionNumber"] == 3
    db_session.expire_all()
    contacts = db_session.scalars(
        select(OnboardingAnswerContact).where(OnboardingAnswerContact.answer_set_id == reply.id)
    ).all()
    assert [(c.category, c.phone) for c in contacts] == [("aocc", "+91 22 0000 1111")]  # GHA absent → empty
    assert db_session.get(OnboardingAnswer, reply.id).ppr_mandatory is True  # answered by the airport: kept
    stored = db_session.get(OnboardingAnswerSet, reply.id)
    assert stored.field_meta == {
        # 1.1 and 2.2 have no entry in this reply: refreshed too (B37), with v2's (unchanged) values.
        "slot_format": CARRIED,
        "landing_parking_restrictions": CARRIED,
        "ppr_mandatory": RULES,
        "contacts.aocc": CARRIED,
        "bank.bank_aai_ans.1": CARRIED,
    }
    assert db_session.get(OnboardingAnswerBankAccount, carried_account.id).removed_at == NOW
    [account] = accounts_of(db_session, reply.id)
    assert (account.billing_email_enc, account.account_hmac) == (v2_account.billing_email_enc, v2_account.account_hmac)
    [validation] = validations_of(db_session, account.id)
    assert (validation.method, validation.status, account.validation_status) == ("carry_over", "valid", "valid")

    change_set = change_sets(db_session, airport.id, "review_confirmed")[-1]
    rows = rows_of(db_session, change_set)
    refreshed = {(r.field, r.action) for r in rows if r.entity_label == f"{airport.icao_code}: answer set"}
    assert ("contacts.aocc.1.phone", "changed") in refreshed
    assert ("contacts.gha.1.email", "changed") in refreshed
    assert ("bank.bank_aai_ans.1.account_number", "removed") in refreshed
    assert ("bank.bank_aai_ans.1.billing_email", "added") in refreshed
    assert ("bank_status.bank_aai_ans.1", "changed") in refreshed
    # The confirmed set equals v2 except what the airport answered: one difference, 1.4.
    differences = {r.field for r in rows if r.entity_label == f"{airport.icao_code}: answers v3"}
    assert differences == {"answers.ppr_mandatory"}
    assert_sensitive_only_in_secrets(db_session, crypto, rows)


def test_b36_nothing_is_refreshed_when_based_on_is_current(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport)
    ok(confirm(client, boss, db_session, v1.id))
    reply = _carried_reply(db_session, airport, v1.id)
    [account] = accounts_of(db_session, reply.id)
    ok(confirm(client, boss, db_session, reply.id))
    assert [a.id for a in accounts_of(db_session, reply.id)] == [account.id]
    change_set = change_sets(db_session, airport.id, "review_confirmed")[-1]
    assert not [r for r in rows_of(db_session, change_set) if r.action in ("removed", "added")]


def test_b36_a_carried_question_with_a_reviewer_correction_is_kept(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport)
    ok(confirm(client, boss, db_session, v1.id))
    reply = _carried_reply(db_session, airport, v1.id)
    lock = db_session.get(OnboardingAnswerSet, reply.id).lock_version
    contacts = {"aocc": [{"organizationName": "AOCC", "email": "desk@example.com"}]}
    response = client.patch(
        f"{BASE}/answer-sets/{reply.id}", json={"lockVersion": lock, "contacts": contacts}, headers=bearer(boss)
    )
    ok(response)
    ok(
        edit(
            client,
            boss,
            airport.id,
            v1.id,
            contacts={"aocc": [{"organizationName": "AOCC", "email": "new@example.com"}]},
        ),
        201,
    )
    ok(confirm(client, boss, db_session, reply.id, acknowledgeDataChanged=True))
    db_session.expire_all()
    emails = db_session.scalars(
        select(OnboardingAnswerContact.email).where(
            OnboardingAnswerContact.answer_set_id == reply.id, OnboardingAnswerContact.category == "aocc"
        )
    ).all()
    assert emails == ["desk@example.com"]  # the reviewer's value stays


def test_b36_bounced_recipients_of_deleted_airports_are_not_counted(client: TestClient, admin: str, data: Data) -> None:
    data.recipient(data.airport(), bounced_at=NOW)
    data.recipient(data.airport(deleted_at=NOW), bounced_at=NOW)
    response = client.get(f"{BASE}/dashboard", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert response.json()["mailing"]["bouncedRecipients"] == 1


# --- B37: a question the reply left empty ----------------------------------------------------------------------------


def _gha(db_session: Session, answer_set_id: str) -> list[str]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(OnboardingAnswerContact.email).where(
                OnboardingAnswerContact.answer_set_id == answer_set_id, OnboardingAnswerContact.category == "gha"
            )
        )
    )


AOCC = {"aocc": [ContactValue("AOCC", None, "aocc@example.com", None)]}
ADD_GHA = {"gha": [{"organizationName": "Test Handling Ltd", "email": "gha@example.com"}]}


def test_b37_an_empty_question_of_a_reply_takes_the_staff_addition(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport, submission(contacts=dict(AOCC), accounts=[]))  # no GHA
    ok(confirm(client, boss, db_session, v1.id))
    # The reply answers only 2.1; 3.1 is empty in the reply and in v1, so it has no field_meta entry.
    reply = make_set(
        db_session, airport, submission(contacts=dict(AOCC), accounts=[], field_meta={"contacts.aocc": dict(RULES)})
    )
    ok(edit(client, boss, airport.id, v1.id, contacts=ADD_GHA), 201)  # v2: staff add a GHA
    ok(confirm(client, boss, db_session, reply.id, acknowledgeDataChanged=True))
    assert _gha(db_session, reply.id) == ["gha@example.com"]
    meta = db_session.get(OnboardingAnswerSet, reply.id).field_meta
    assert (meta["contacts.gha"], meta["contacts.aocc"]) == (CARRIED, RULES)


def test_b37_a_question_the_reviewer_cleared_is_kept(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport, submission(contacts=dict(AOCC), accounts=[]))
    ok(confirm(client, boss, db_session, v1.id))
    reply = make_set(
        db_session,
        airport,
        submission(
            contacts=dict(AOCC) | {"gha": [ContactValue("Wrong Handling", None, "wrong@example.com", None)]},
            accounts=[],
            field_meta={"contacts.aocc": dict(RULES), "contacts.gha": dict(RULES)},
        ),
    )
    lock = db_session.get(OnboardingAnswerSet, reply.id).lock_version
    cleared = client.patch(
        f"{BASE}/answer-sets/{reply.id}", json={"lockVersion": lock, "contacts": {"gha": []}}, headers=bearer(boss)
    )
    ok(cleared)
    ok(edit(client, boss, airport.id, v1.id, contacts=ADD_GHA), 201)
    ok(confirm(client, boss, db_session, reply.id, acknowledgeDataChanged=True))
    assert _gha(db_session, reply.id) == []  # the reviewer's clearing (admin entry) stays


def test_b37_an_empty_question_of_a_form_set_is_kept(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport, submission(contacts=dict(AOCC), accounts=[]))
    ok(confirm(client, boss, db_session, v1.id))
    form = make_set(
        db_session, airport, submission(contacts=dict(AOCC), accounts=[], field_meta={}), channel="hosted_form"
    )
    ok(edit(client, boss, airport.id, v1.id, contacts=ADD_GHA), 201)
    ok(confirm(client, boss, db_session, form.id, acknowledgeDataChanged=True))
    assert _gha(db_session, form.id) == []  # an empty form question is the airport's answer


# --- B38: the preview matches the confirm ----------------------------------------------------------------------------


def _detail(client: TestClient, user: str, answer_set_id: str) -> dict:
    return ok(client.get(f"{BASE}/answer-sets/{answer_set_id}", headers=bearer(user)))


def test_b38_refresh_on_confirm_lists_what_confirm_takes(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport, submission(contacts=dict(AOCC), accounts=[]))
    ok(confirm(client, boss, db_session, v1.id))
    assert _detail(client, boss, v1.id)["comparison"]["refreshOnConfirm"] == []  # a confirmed set
    meta = {key: dict(RULES) for key in ("slot_format", "ppr_mandatory", "landing_parking_restrictions")}
    reply = make_set(
        db_session,
        airport,
        submission(contacts=dict(AOCC), accounts=[], field_meta=meta | {"contacts.aocc": dict(RULES)}),
    )
    assert _detail(client, boss, reply.id)["comparison"]["refreshOnConfirm"] == []  # based on the current set
    v2 = ok(edit(client, boss, airport.id, v1.id, contacts=ADD_GHA), 201)

    # The questions the reply did not answer, §4.6 order, whatever compareTo is.
    expected = [
        "slot_request_emails",
        "slot_followup",
        "atc_satco_contacts",
        "security_team_required",
        "gha_contacts",
        "catering_contacts",
        "mro_contacts",
        "bank_aai_ans",
        "bank_landing_parking_housing",
        "other_agency_fees",
    ]
    preview = _detail(client, boss, reply.id)["comparison"]
    assert preview["refreshOnConfirm"] == expected
    gha = next(item for item in preview["contacts"] if item["category"] == "gha")
    assert (gha["received"], gha["changed"]) == ([], True)  # as stored; refreshOnConfirm tells the reviewer why
    for compare_to in ("previous", v1.id):
        refresh = ok(client.get(f"{BASE}/answer-sets/{reply.id}?compareTo={compare_to}", headers=bearer(boss)))
        assert refresh["comparison"]["refreshOnConfirm"] == expected

    # The confirmed set matches the preview: every listed question equals v2, every other one is the reply's.
    ok(confirm(client, boss, db_session, reply.id, acknowledgeDataChanged=True))
    after = _detail(client, boss, reply.id)
    current = ok(client.get(f"{BASE}/answer-sets/{reply.id}?compareTo={v2['id']}", headers=bearer(boss)))
    assert after["comparison"]["refreshOnConfirm"] == []
    assert _gha(db_session, reply.id) == ["gha@example.com"]
    assert not any(item["changed"] for item in current["comparison"]["contacts"])


def test_b38_bank_account_meta(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    v1 = make_set(db_session, airport)
    ok(confirm(client, boss, db_session, v1.id))
    carried = _carried_reply(db_session, airport, v1.id)
    assert _detail(client, boss, carried.id)["bankAccounts"][0]["meta"] == CARRIED
    low = make_set(
        db_session, airport, submission(field_meta={"bank.bank_aai_ans.1": {"source": "rules", "confidence": "low"}})
    )
    assert _detail(client, boss, low.id)["bankAccounts"][0]["meta"] == {"source": "rules", "confidence": "low"}
    plain = make_set(db_session, airport, submission(field_meta={}))
    assert _detail(client, boss, plain.id)["bankAccounts"][0]["meta"] is None


# --- B39: alsoUsedBy -------------------------------------------------------------------------------------------------


def test_b39_also_used_by_ignores_rejected_sets_and_deleted_airports(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    wrong, right = data.airport(), data.airport()
    reply = inbound(data, wrong)
    misplaced = make_set(db_session, wrong, inbound=reply)
    # §14.5: the reply is moved to the right airport; the wrong airport's set is rejected.
    moved = client.post(
        f"{BASE}/replies/{reply.id}/assign",
        json={"airportId": right.id, "emailId": None, "reason": "Wrong airport", "lockVersion": reply.lock_version},
        headers=bearer(boss),
    )
    assert moved.status_code == 202, moved.text
    db_session.expire_all()
    assert db_session.get(OnboardingAnswerSet, misplaced.id).status == "rejected"
    placed = make_set(db_session, right, inbound=db_session.get(type(reply), reply.id))
    assert _detail(client, boss, placed.id)["bankAccounts"][0]["alsoUsedBy"] == []

    # needs_review and confirmed sets of other live airports count; a deleted airport's set does not.
    waiting_airport, confirmed_airport = data.airport(), data.airport()
    waiting = make_set(db_session, waiting_airport)
    confirmed = make_set(db_session, confirmed_airport)
    ok(confirm(client, boss, db_session, confirmed.id))
    make_set(db_session, data.airport(deleted_at=NOW))
    shown = _detail(client, boss, placed.id)["bankAccounts"][0]["alsoUsedBy"]
    assert sorted((item["airportId"], item["answerSetId"]) for item in shown) == sorted(
        [(waiting_airport.id, waiting.id), (confirmed_airport.id, confirmed.id)]
    )
