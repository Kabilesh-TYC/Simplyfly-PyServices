"""Zoho Forms (PRD API §21a, B73): the field mapping, the webhook (secret, storage, matching by ``ref``, re-push,
files, carry-over, failures), the admin list and assign, and the Zoho link in queued emails. Invented values only:
example.com addresses, fake bank numbers, a test secret."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto, token_hash
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFile
from pyservices.core.storage import FileService, LocalBlobStore, get_file_service
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingZohoSubmission,
)
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.services import zoho_forms as service
from pyservices.modules.onboarding.services.mailing import load_settings

from .answer_data import HOLDER, IFSC, NUMBER, make_set, submission
from .conftest import COMPANY, PDF, bearer
from .factory import Data
from .test_airports import assert_error, assert_headers
from .test_files import inbound

BASE = "/api/v1/onboarding"
URL = f"{BASE}/webhooks/zoho-forms"
NOW = datetime(2026, 10, 16, 8, 30, tzinfo=UTC)
ZOHO_SECRET = "zoho-test-secret-" + "0123456789abcdef" * 2  # for tests only
REF = "0123456789abcdef0123"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
ZOHO_URL = "https://forms.zohopublic.in/example/form/Test/formperma/abc"


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def blobs(tmp_path) -> LocalBlobStore:
    return LocalBlobStore(tmp_path / "blobs")


@pytest.fixture
def zoho_app(make_db_app: Callable[..., FastAPI], db_session: Session, crypto: Crypto, blobs) -> FastAPI:
    app = make_db_app(zoho_forms_webhook_secret=ZOHO_SECRET)
    app.dependency_overrides[get_file_service] = lambda: FileService(db_session, blobs, crypto, "local", "")
    return app


@pytest.fixture
def zclient(zoho_app: FastAPI) -> TestClient:
    return TestClient(zoho_app)


def fields(ref: str | None = REF, **values: str) -> dict[str, str]:
    """A delivery's text fields under the names configured in Zoho (the captured payload of 2026-10-16), with valid
    invented values; empty strings for the fields left blank."""
    base = {
        "zoho_added_time": "16-Oct-2026 13:56:26",
        "submitted_by_email": "apd@example.com",
        "slot_format": "Yes",
        "slot_request_email_1": "slots@example.com",
        "slot_request_email_2": "",
        "slot_request_email_3": "",
        "slot_followup": "Yes",
        "slot_followup_phone_1": "9876543204",
        "slot_followup_phone_2": "",
        "ppr_mandatory": "No",
        "aocc_1_email": "aocc@example.com",
        "aocc_1_phone": "9876543208",
        "aocc_2_email": "",
        "aocc_2_phone": "",
        "landing_parking_restrictions": "Maximum parking 48 hours.",
        "atc_email": "atc@example.com",
        "atc_phone": "",
        "satco_email": "",
        "satco_phone": "9876543214",
        "security_team_required": "Yes",
        "security_1_name": "Test Security Ltd",
        "security_1_email": "security@example.com",
        "security_1_phone": "",
        "security_2_name": "",
        "security_2_email": "",
        "security_2_phone": "",
        "gha_1_name": "Test Handling Ltd",
        "gha_1_email": "gha@example.com",
        "gha_1_phone": "9876543223",
        "gha_2_name": "Second Handling Ltd",
        "gha_2_email": "",
        "gha_2_phone": "9876543226",
        "catering_1_name": "",
        "catering_1_email": "",
        "catering_1_phone": "",
        "mro_1_name": "",
        "mro_1_email": "",
        "mro_1_phone": "",
        "bank_aai_ans_account_name": HOLDER,
        "bank_aai_ans_bank_name": "Test Bank, Main Branch",
        "bank_aai_ans_account_number": NUMBER,
        "bank_aai_ans_ifsc": IFSC,
        "bank_aai_ans_billing_email": "billing@example.com",
        "bank_landing_parking_housing_account_name": "",
        "bank_landing_parking_housing_bank_name": "",
        "bank_landing_parking_housing_account_number": "",
        "bank_landing_parking_housing_ifsc": "",
        "bank_landing_parking_housing_billing_email": "",
        "other_agency_fees_1_account_name": "",
        "other_agency_fees_1_bank_name": "",
        "other_agency_fees_1_account_number": "",
        "other_agency_fees_1_ifsc": "",
        "other_agency_fees_1_billing_email": "",
    }
    if ref is not None:
        base["ref"] = ref
    return base | values


def deliver(
    client: TestClient,
    text: dict[str, str],
    files: list[tuple[str, str, bytes]] = (),
    *,
    secret: str | None = ZOHO_SECRET,
):
    """A multipart POST as Zoho sends it (every field a part, files with their names)."""
    parts = [(name, (None, value)) for name, value in text.items()]
    parts += [(name, (filename, data, "application/pdf")) for name, filename, data in files]
    headers = {} if secret is None else {"X-Zoho-Secret": secret}
    return client.post(URL, files=parts, headers=headers)


@pytest.fixture
def sent_email(data: Data, db_session: Session) -> Callable[..., OnboardingEmail]:
    """A sent request whose reply token is ``REF``."""

    def make(airport: OnboardingAirport | None = None, **values) -> OnboardingEmail:
        airport = airport or data.airport(name="Zoho Test Airport")
        cycle = data.cycle(airport)
        defaults = {"status": "sent", "sent_at": NOW, "reply_token_hash": token_hash(REF)}
        email = data.email(airport, cycle, **(defaults | values))
        data.commit()
        return email

    return make


def rows(db_session: Session) -> list[OnboardingZohoSubmission]:
    db_session.expire_all()
    return list(db_session.scalars(select(OnboardingZohoSubmission).order_by(OnboardingZohoSubmission.id)))


# --- Mapping (pure) ------------------------------------------------------------------------------------------------


def test_mapping_of_the_configured_fields() -> None:
    mapped = service.map_fields(fields())
    result = mapped.submission
    assert (mapped.warnings, mapped.unknown_fields) == ([], [])
    assert result.answers["slot_format"] is True and result.answers["slot_followup"] is True
    assert result.answers["ppr_mandatory"] is False and result.answers["security_team_required"] is True
    assert result.answers["landing_parking_restrictions"] == "Maximum parking 48 hours."
    assert result.answers["gha_none_available"] is None  # not on the Zoho form
    contacts = {category: [vars(c) for c in values] for category, values in result.contacts.items()}
    assert contacts["slot_request"] == [
        {"organization_name": None, "contact_person": None, "email": "slots@example.com", "phone": None}
    ]
    assert [c["phone"] for c in contacts["slot_followup"]] == ["9876543204"]
    assert [(c["email"], c["phone"]) for c in contacts["aocc"]] == [("aocc@example.com", "9876543208")]
    assert [(c["email"], c["phone"]) for c in contacts["atc"]] == [("atc@example.com", None)]
    assert [(c["email"], c["phone"]) for c in contacts["satco"]] == [(None, "9876543214")]
    assert [c["organization_name"] for c in contacts["security_org"]] == ["Test Security Ltd"]
    assert [(c["organization_name"], c["email"], c["phone"]) for c in contacts["gha"]] == [
        ("Test Handling Ltd", "gha@example.com", "9876543223"),
        ("Second Handling Ltd", None, "9876543226"),
    ]
    assert "catering" not in contacts and "mro" not in contacts
    [account] = result.bank_accounts
    assert (account.purpose, account.position, account.account_holder, account.account_number, account.ifsc) == (
        "bank_aai_ans",
        1,
        HOLDER,
        NUMBER,
        IFSC,
    )
    assert account.bank_branch == "Test Bank, Main Branch" and account.billing_email == "billing@example.com"
    assert set(result.field_meta) == {
        "slot_format",
        "slot_followup",
        "ppr_mandatory",
        "landing_parking_restrictions",
        "security_team_required",
        "contacts.slot_request",
        "contacts.slot_followup",
        "contacts.aocc",
        "contacts.atc",
        "contacts.satco",
        "contacts.security_org",
        "contacts.gha",
        "bank.bank_aai_ans.1",
    }
    assert all(meta == {"source": "form", "confidence": "high"} for meta in result.field_meta.values())
    assert mapped.found == 10  # of 14 questions: catering, MRO, 4.2 and 4.3 left blank


def test_mapping_extra_slots_need_no_code() -> None:
    """Numbered slots added in Zoho later (``gha_3_*``, ``slot_request_email_4``, a third 4.3 account) are read."""
    mapped = service.map_fields(
        fields(
            gha_3_name="Third Handling",
            gha_3_email="third@example.com",
            slot_request_email_4="more@example.com",
            other_agency_fees_3_account_name="Fees Holder",
            other_agency_fees_3_ifsc="ABCD0654321",
            other_agency_fees_3_fee_description="Fuel throughput fee",
            mro_1_person="Ravi",
            mro_1_phone="+91 98765 43299",
        )
    )
    contacts = mapped.submission.contacts
    assert [c.organization_name for c in contacts["gha"]][-1] == "Third Handling"
    assert [c.email for c in contacts["slot_request"]] == ["slots@example.com", "more@example.com"]
    assert [(c.contact_person, c.phone) for c in contacts["mro"]] == [("Ravi", "+91 98765 43299")]
    [aai, fees] = mapped.submission.bank_accounts
    assert (fees.purpose, fees.position, fees.account_holder, fees.fee_description) == (
        "other_agency_fees",
        1,  # positions are numbered from 1 in slot order
        "Fees Holder",
        "Fuel throughput fee",
    )
    assert mapped.warnings == [] and mapped.unknown_fields == []


def test_mapping_invalid_values_are_left_empty_and_low() -> None:
    mapped = service.map_fields(
        fields(
            slot_format="Maybe",
            aocc_1_email="not-an-address",
            gha_2_phone="call us",
            gha_2_name="Name Only Handling",
            bank_aai_ans_ifsc="Dummy SingleLine6",
            bank_aai_ans_account_number="12-34",
            bank_aai_ans_billing_email="billing at example",
            landing_parking_restrictions="x" * 501,
        )
    )
    result = mapped.submission
    assert result.answers["slot_format"] is None and result.answers["landing_parking_restrictions"] is None
    assert [(c.email, c.phone) for c in result.contacts["aocc"]] == [(None, "9876543208")]
    assert [c.organization_name for c in result.contacts["gha"]] == ["Test Handling Ltd"]  # name only: dropped
    [account] = result.bank_accounts
    assert (account.ifsc, account.account_number, account.billing_email) == (None, "1234", None)
    for key in ("slot_format", "landing_parking_restrictions", "contacts.aocc", "contacts.gha", "bank.bank_aai_ans.1"):
        assert result.field_meta[key] == {"source": "form", "confidence": "low"}, key
    assert mapped.warnings == [
        "yes_no_unrecognised",
        "text_too_long",
        "email_dropped",
        "phone_dropped",
        "contact_dropped",
        "bank_value_dropped",
    ]
    text = json.dumps(mapped.warnings)
    assert "not-an-address" not in text and "Dummy" not in text  # codes only


def test_mapping_limits_and_unknown_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(service.answer_service, "MAX_CONTACTS", 10)
    extra = {f"gha_{n}_email": f"gha{n}@example.com" for n in range(3, 13)}  # 2 + 10 = 12 GHAs
    extra |= {f"bank_aai_ans_{n}_account_number": f"99999999{n:02d}" for n in range(2, 5)}  # 4 accounts for 4.1
    mapped = service.map_fields(fields(**extra, favourite_colour="blue", bank_aai_ans_fee_description="x", ref="z"))
    assert len(mapped.submission.contacts["gha"]) == 10
    assert len([a for a in mapped.submission.bank_accounts if a.purpose == "bank_aai_ans"]) == 3
    assert mapped.submission.field_meta["contacts.gha"]["confidence"] == "low"
    assert {"contact_limit", "account_limit", "unknown_fields"} <= set(mapped.warnings)
    assert mapped.unknown_fields == ["bank_aai_ans_fee_description", "favourite_colour"]  # names only
    assert service.file_question("bank_aai_ans_file") == "bank_aai_ans"
    assert service.file_question("slot_format_file_2") == "slot_format"
    assert service.file_question("ppr_mandatory_file") is None  # 1.4 takes no attachments
    # B78: the account of a bank question's file.
    assert service.file_bank_position("other_agency_fees_file") == 1
    assert service.file_bank_position("other_agency_fees_file_2") == 2
    assert service.file_bank_position("other_agency_fees_file_10") == 10
    assert service.file_bank_position("bank_aai_ans_file_3") == 3
    assert service.file_bank_position("bank_aai_ans_file_4") is None  # AAI has 3 accounts at most
    assert service.file_bank_position("slot_format_file_2") is None  # not a bank question


# --- §21a.1 the webhook ---------------------------------------------------------------------------------------------


def test_secret_not_configured_is_404(client: TestClient, db_session: Session) -> None:
    assert_error(deliver(client, fields()), 404, "not_found")
    assert rows(db_session) == []


def test_wrong_or_missing_secret_is_403_and_writes_nothing(zclient: TestClient, db_session: Session) -> None:
    for secret in (None, "", "wrong-" + ZOHO_SECRET[6:], ZOHO_SECRET + "x"):
        assert_error(deliver(zclient, fields(), secret=secret), 403, "forbidden")
    assert rows(db_session) == []


def test_not_multipart_is_422(zclient: TestClient) -> None:
    headers = {"X-Zoho-Secret": ZOHO_SECRET}
    assert_error(zclient.post(URL, json={"ref": REF}, headers=headers), 422, "validation_failed")
    assert_error(zclient.post(URL, data={"ref": REF}, headers=headers), 422, "validation_failed")


def test_matched_delivery_creates_the_answer_set(
    zclient: TestClient, sent_email: Callable, data: Data, db_session: Session, blobs, crypto: Crypto
) -> None:
    email = sent_email()
    files = [
        ("slot_format_file", "slots.pdf", PDF),
        ("bank_aai_ans_file", "cheque.png", PNG),
        ("bank_landing_parking_housing_file", "notes.txt", b"plain text"),  # refused: not PDF / PNG / JPEG
    ]
    response = deliver(zclient, fields(), files)
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {"status": "answer_set_created"}

    [row] = rows(db_session)
    answer_set = db_session.get(OnboardingAnswerSet, row.answer_set_id)
    assert (row.status, row.matched_by, row.airport_id, row.email_id, row.error) == (
        "answer_set_created",
        "ref",
        email.airport_id,
        email.id,
        None,
    )
    assert row.payload_enc is None and row.payload_deleted_at == NOW  # the payload lives on the answer set now
    assert row.warnings == ["file_type_refused"] and row.submitted_by_email == "apd@example.com"
    assert (answer_set.channel, answer_set.parse_method, answer_set.status) == ("zoho_form", "form", "needs_review")
    assert (answer_set.email_id, answer_set.cycle_id) == (email.id, email.cycle_id)
    assert answer_set.submitted_by_email == "apd@example.com" and answer_set.submitted_at == NOW
    raw = json.loads(crypto.decrypt_text(answer_set.raw_payload_enc))
    assert raw["fields"]["ref"] == REF and [f["field"] for f in raw["files"]] == [name for name, _, _ in files]
    assert answer_set.raw_payload_delete_after == NOW + timedelta(days=180)
    answers = db_session.get(OnboardingAnswer, answer_set.id)
    assert (answers.slot_format, answers.ppr_mandatory) == (True, False)
    gha = db_session.scalars(
        select(OnboardingAnswerContact).where(
            OnboardingAnswerContact.answer_set_id == answer_set.id, OnboardingAnswerContact.category == "gha"
        )
    ).all()
    assert sorted(c.position for c in gha) == [1, 2]
    [account] = db_session.scalars(
        select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == answer_set.id)
    ).all()
    assert crypto.decrypt_text(account.ifsc_enc) == IFSC and account.account_hmac is not None
    assert db_session.get(OnboardingCycle, email.cycle_id).status == "answer_received"
    attachments = db_session.scalars(
        select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == answer_set.id)
    ).all()
    assert sorted((a.source, a.question_key, a.bank_position or 0) for a in attachments) == [
        ("zoho_upload", "bank_aai_ans", 1),  # B78: no number in the field name = the first account
        ("zoho_upload", "slot_format", 0),
    ]
    for attachment in attachments:
        file = db_session.get(CoreFile, attachment.file_id)
        assert file.delete_after is None and file.storage_key.startswith(f"onboarding/zoho-submissions/{row.id}/")
        assert blobs.get(file.storage_key) != PDF  # encrypted at rest
    [change_set] = data.change_sets(email.airport_id)
    assert (change_set.actor_type, change_set.actor_email, change_set.actor_name, change_set.source) == (
        "airport",
        None,
        None,
        "airport_submission",
    )
    assert (change_set.related_type, change_set.related_id) == ("answer_set", answer_set.id)


def test_repush_is_a_duplicate(zclient: TestClient, sent_email: Callable, db_session: Session) -> None:
    sent_email()
    files = [("slot_format_file", "slots.pdf", PDF)]
    assert deliver(zclient, fields(), files).json() == {"status": "answer_set_created"}
    response = deliver(zclient, fields(), files)
    assert response.status_code == 200 and response.json() == {"status": "duplicate"}
    assert len(rows(db_session)) == 1
    assert len(db_session.scalars(select(OnboardingAnswerSet)).all()) == 1
    # A changed answer is a new entry.
    assert deliver(zclient, fields(ppr_mandatory="Yes"), files).json() == {"status": "answer_set_created"}
    assert len(rows(db_session)) == 2


def test_newer_delivery_replaces_the_pending_one_and_keeps_others(
    zclient: TestClient, sent_email: Callable, data: Data, db_session: Session
) -> None:
    email = sent_email()
    airport = db_session.get(OnboardingAirport, email.airport_id)
    reply_set = data.answer_set(airport)  # an email reply in review: not replaced
    deliver(zclient, fields())
    first = rows(db_session)[0].answer_set_id
    deliver(zclient, fields(ppr_mandatory="Yes"))
    db_session.expire_all()
    replaced = db_session.get(OnboardingAnswerSet, first)
    assert (replaced.status, replaced.review_note, replaced.reviewed_by_user_id) == (
        "rejected",
        "replaced by a newer submission",
        None,
    )
    assert db_session.get(OnboardingAnswerSet, reply_set.id).status == "needs_review"


def test_unanswered_questions_are_carried_over(zclient: TestClient, sent_email: Callable, db_session: Session) -> None:
    email = sent_email()
    airport = db_session.get(OnboardingAirport, email.airport_id)
    current = make_set(db_session, airport, submission())
    current.status, current.version_number, current.reviewed_at = "confirmed", 1, NOW
    airport.current_answer_set_id = current.id
    db_session.commit()
    blank = {name: "" for name in fields() if name not in ("ref", "submitted_by_email", "zoho_added_time")}
    deliver(zclient, fields(**(blank | {"ppr_mandatory": "Yes"})))  # only 1.4 answered
    answer_set = db_session.get(OnboardingAnswerSet, rows(db_session)[0].answer_set_id)
    answers = db_session.get(OnboardingAnswer, answer_set.id)
    assert answers.ppr_mandatory is True  # the airport's answer
    assert answers.slot_format is True and answers.landing_parking_restrictions == "Maximum parking 48 hours."
    assert answer_set.field_meta["ppr_mandatory"] == {"source": "form", "confidence": "high"}
    assert answer_set.field_meta["slot_format"] == {"source": "carried", "confidence": "high"}
    assert answer_set.field_meta["bank.bank_aai_ans.1"] == {"source": "carried", "confidence": "high"}


@pytest.mark.parametrize(
    ("ref", "error"),
    [(None, "ref_missing"), ("", "ref_missing"), ("not-a-token", "ref_unknown"), ("f" * 20, "ref_unknown")],
)
def test_unmatched_delivery_is_kept(
    zclient: TestClient, sent_email: Callable, db_session: Session, ref: str | None, error: str
) -> None:
    sent_email()
    response = deliver(zclient, fields(ref=ref), [("other_agency_fees_file_2", "fees.pdf", PDF)])
    assert response.json() == {"status": "unmatched"}
    [row] = rows(db_session)
    assert (row.status, row.error, row.airport_id, row.answer_set_id) == ("unmatched", error, None, None)
    assert row.payload_enc is not None and row.payload_delete_after == NOW + timedelta(days=180)
    [file_ref] = row.files
    assert (file_ref["questionKey"], file_ref["bankPosition"]) == ("other_agency_fees", 2)  # B78
    assert db_session.get(CoreFile, file_ref["fileId"]).delete_after == NOW + timedelta(days=180)
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []


def test_ref_of_an_unsent_email_or_deleted_airport_is_unmatched(
    zclient: TestClient, sent_email: Callable, db_session: Session
) -> None:
    email = sent_email(status="queued")
    assert deliver(zclient, fields()).json() == {"status": "unmatched"}
    assert rows(db_session)[0].error == "ref_unknown"
    email.status = "sent"
    db_session.get(OnboardingAirport, email.airport_id).deleted_at = NOW
    db_session.commit()
    assert deliver(zclient, fields(ppr_mandatory="Yes")).json() == {"status": "unmatched"}
    assert rows(db_session)[1].error == "airport_deleted"


def test_empty_delivery_is_no_answers(zclient: TestClient, sent_email: Callable, db_session: Session) -> None:
    sent_email()
    blank = {name: "" for name in fields() if name != "ref"}
    assert deliver(zclient, fields(**blank)).json() == {"status": "no_answers"}
    [row] = rows(db_session)
    assert (row.status, row.answer_set_id, row.airport_id) == ("no_answers", None, row.email_id and row.airport_id)


def test_error_while_creating_leaves_the_delivery_failed(
    zclient: TestClient, sent_email: Callable, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent_email()

    def broken(*args, **kwargs):
        raise RuntimeError("boom with a value that must not be stored")

    monkeypatch.setattr(service.answer_service, "create_answer_set", broken)
    response = deliver(zclient, fields(), [("slot_format_file", "slots.pdf", PDF)])
    assert response.status_code == 200 and response.json() == {"status": "failed"}
    [row] = rows(db_session)
    assert (row.status, row.error, row.answer_set_id, row.matched_by) == ("failed", "RuntimeError", None, None)
    assert row.payload_enc is not None and len(row.files) == 1
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []


# --- §21a.2-§21a.4 admin ------------------------------------------------------------------------------------------


def test_list_and_detail(zclient: TestClient, admin: str, sent_email: Callable, db_session: Session) -> None:
    sent_email()
    deliver(zclient, fields())  # created
    deliver(zclient, fields(ref="", ppr_mandatory="Yes", favourite_colour="blue"))  # unmatched
    response = zclient.get(f"{BASE}/zoho-submissions", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (1, 1, 50, 1)
    [item] = body["items"]
    assert (item["status"], item["error"], item["airport"], item["answerSetId"]) == (
        "unmatched",
        "ref_missing",
        None,
        None,
    )
    assert (item["unknownFields"], item["warnings"], item["payloadDeleted"]) == (
        ["favourite_colour"],
        ["unknown_fields"],
        False,
    )
    assert item["submittedByEmail"] == "apd@example.com" and item["lockVersion"] == 1
    every = zclient.get(f"{BASE}/zoho-submissions?status=answer_set_created,unmatched", headers=bearer(admin)).json()
    assert every["total"] == 2
    assert_error(zclient.get(f"{BASE}/zoho-submissions?status=nope", headers=bearer(admin)), 422, "validation_failed")
    detail = zclient.get(f"{BASE}/zoho-submissions/{item['id']}", headers=bearer(admin))
    assert detail.status_code == 200 and detail.json() == item
    assert_error(zclient.get(f"{BASE}/zoho-submissions/{item['id']}"), 403, "forbidden")


def test_forms_in_the_replies_list(
    zclient: TestClient, admin: str, sent_email: Callable, data: Data, db_session: Session
) -> None:
    """B88: hosted form sets and Zoho deliveries are rows of GET /replies beside the emails; a delivery to assign is
    under "to match" (and counted on the dashboard), the others are matched; email-only filters leave forms out."""
    email = sent_email()
    airport = db_session.get(OnboardingAirport, email.airport_id)
    deliver(zclient, fields())  # created, then replaced by the next one (A33)
    deliver(zclient, fields(ppr_mandatory="Yes"))
    deliver(zclient, fields(ref="", ppr_mandatory="No"))  # unmatched
    first, second, unmatched = rows(db_session)
    web = data.answer_set(
        airport,
        channel="hosted_form",
        parse_method="form",
        submitted_at=NOW - timedelta(days=1),
        submitted_by_email="Form@Example.com",
    )
    data.answer_set(airport)  # an email reply's set: listed as its email, not as a row of its own
    data.commit()

    def get(query: str = "") -> dict:
        response = zclient.get(f"{BASE}/replies?{query}", headers=bearer(admin))
        assert response.status_code == 200, response.text
        return response.json()

    def ids(query: str = "") -> list[str]:
        return [item["id"] for item in get(query)["items"]]

    [item] = get()["items"]  # default: to match
    assert (item["id"], item["source"], item["matchStatus"], item["zohoStatus"], item["zohoError"]) == (
        unmatched.id,
        "zoho_form",
        "unmatched",
        "unmatched",
        "ref_missing",
    )
    assert (item["fromAddress"], item["kind"], item["processingStatus"], item["airport"], item["subject"]) == (
        "apd@example.com",
        None,
        None,
        None,
        None,
    )
    matched = get("matchStatus=matched")
    assert matched["total"] == 3
    assert [item["id"] for item in matched["items"]] == [first.id, second.id, web.id]  # newest first, then id
    old, new, form = matched["items"]
    assert (old["replaced"], old["answerSetId"], old["airport"]["id"]) == (True, first.answer_set_id, airport.id)
    assert (new["replaced"], new["matchedBy"], new["matchedEmailId"]) == (False, "ref", email.id)
    assert (form["source"], form["answerSetId"], form["fromAddress"], form["matchedBy"], form["replaced"]) == (
        "web_form",
        web.id,
        "Form@Example.com",
        "token",
        False,
    )
    assert ids("matchStatus=matched&source=web_form") == [web.id]
    assert ids("matchStatus=matched,unmatched&source=zoho_form") == [first.id, second.id, unmatched.id]
    assert ids("matchStatus=matched&from=%20form@example.com") == [web.id]
    assert ids(f"matchStatus=matched,unmatched&airportId={airport.id}") == [first.id, second.id, web.id]
    assert ids("matchStatus=matched&receivedTo=2026-10-15") == [web.id]
    assert ids("matchStatus=matched,unmatched&kind=reply") == []  # email-only filters
    assert ids("matchStatus=matched,unmatched&processingStatus=parsed") == []
    assert ids("matchStatus=ignored") == []
    assert_error(zclient.get(f"{BASE}/replies?source=fax", headers=bearer(admin)), 422, "validation_failed")
    assert zclient.get(f"{BASE}/dashboard", headers=bearer(admin)).json()["replies"] == {"unmatched": 1}

    zclient.post(
        f"{BASE}/zoho-submissions/{unmatched.id}/assign",
        json={"airportId": airport.id, "reason": "the airport's entry", "lockVersion": 1},
        headers=bearer(admin),
    )
    assert ids() == []  # assigned: matched now
    assert zclient.get(f"{BASE}/dashboard", headers=bearer(admin)).json()["replies"] == {"unmatched": 0}


def test_assign_creates_the_answer_set(zclient: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    data.commit()
    deliver(zclient, fields(ref=None), [("bank_aai_ans_file", "cheque.pdf", PDF)])
    [row] = rows(db_session)
    body = {"airportId": airport.id, "reason": "Their APD sent it", "lockVersion": 1}
    response = zclient.post(f"{BASE}/zoho-submissions/{row.id}/assign", json=body, headers=bearer(admin))
    assert response.status_code == 200, response.text
    item = response.json()
    assert (item["status"], item["matchedBy"], item["airport"]["id"], item["lockVersion"]) == (
        "answer_set_created",
        "admin",
        airport.id,
        2,
    )
    assert item["matchedByUser"]["userId"] == admin and item["payloadDeleted"] is True
    answer_set = db_session.get(OnboardingAnswerSet, item["answerSetId"])
    assert (answer_set.channel, answer_set.cycle_id, answer_set.email_id) == ("zoho_form", cycle.id, None)
    [attachment] = db_session.scalars(
        select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == answer_set.id)
    ).all()
    assert attachment.question_key == "bank_aai_ans" and attachment.created_by == admin
    assert db_session.get(CoreFile, attachment.file_id).delete_after is None
    [change_set] = data.change_sets(airport.id)
    assert (change_set.actor_type, change_set.source, change_set.reason) == ("admin", "admin_edit", "Their APD sent it")
    changes = db_session.scalars(
        select(CoreFieldChange).where(
            CoreFieldChange.change_set_id == change_set.id,
            CoreFieldChange.entity_type == "onboarding_zoho_submissions",
        )
    ).all()
    assert {c.field for c in changes} == {"status", "matched_by", "airport_id", "answer_set_id", "error"}
    # Assigned once: not again.
    again = zclient.post(
        f"{BASE}/zoho-submissions/{row.id}/assign", json=body | {"lockVersion": 2}, headers=bearer(admin)
    )
    assert_error(again, 409, "wrong_state")


def test_assign_errors(zclient: TestClient, admin: str, grant: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport()
    deleted = data.airport(deleted_at=NOW)
    data.commit()
    deliver(zclient, fields(ref=None))
    [row] = rows(db_session)
    url = f"{BASE}/zoho-submissions/{row.id}/assign"

    def post(user: str = admin, **values):
        body = {"airportId": airport.id, "reason": "x", "lockVersion": 1} | values
        return zclient.post(url, json=body, headers=bearer(user))

    assert_error(post(lockVersion=7), 409, "stale")
    assert_error(post(airportId=deleted.id), 404, "not_found")
    assert_error(post(reason=""), 422, "validation_failed")
    assert_error(
        zclient.post(
            f"{BASE}/zoho-submissions/{airport.id}/assign",
            json={"airportId": airport.id, "reason": "x", "lockVersion": 1},
            headers=bearer(admin),
        ),
        404,
        "not_found",
    )
    grant(admin, "onboarding.replies.match", False)
    assert_error(post(), 403, "forbidden")
    db_session.expire_all()
    assert db_session.get(OnboardingZohoSubmission, row.id).status == "unmatched"


def test_assign_after_retention_is_410(zclient: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.commit()
    deliver(zclient, fields(ref=None))
    [row] = rows(db_session)
    row.payload_enc, row.enc_key_id, row.payload_deleted_at = None, None, NOW
    db_session.commit()
    body = {"airportId": airport.id, "reason": "x", "lockVersion": 1}
    response = zclient.post(f"{BASE}/zoho-submissions/{row.id}/assign", json=body, headers=bearer(admin))
    assert_error(response, 410, "content_deleted")


# --- The Zoho link in emails (§24.2, §24.3) ------------------------------------------------------------------------


def _queue(db_session: Session, data: Data) -> OnboardingEmail:
    airport = data.airport(name="Link Test Airport")
    data.recipient(airport)
    cycle = data.cycle(airport)
    data.commit()
    return email_service.queue_email(
        db_session,
        kind="request",
        airport=airport,
        cycle=cycle,
        triggered_by="system",
        user_id=None,
        ignore_window=False,
        settings=load_settings(db_session),
        company=COMPANY,
        now=NOW,
    )


HOSTED = "https://example.com/f"
REPLY_TO = "desk+onb-x@example.com"


def test_zoho_template_buttons_open_the_zoho_form(db_session: Session, data: Data) -> None:
    """B74: the third template; every button opens the Zoho link with the email's reference."""
    data.setting("zoho_forms.form_url", ZOHO_URL + "?lang=en")
    data.setting("template.active", "zoho")
    email = _queue(db_session, data)
    assert (email.template_key, email.template_version) == ("zoho", "2")  # B93 (1: B74)
    assert email.render_context["zohoFormUrl"] == ZOHO_URL + "?lang=en"  # no token in render_context
    rendered = email_service.render_stored(email, form_url=HOSTED, reply_to=REPLY_TO, zoho_ref=REF)
    # the top and the bottom button, and B103's link written out under the buttons (its href and its text)
    assert rendered.html.count(f"{ZOHO_URL}?lang=en&amp;ref={REF}") == 4
    assert HOSTED not in rendered.html
    mailtos = re.findall(r'href="mailto:([^"?]+)', rendered.html.split("signature-meta")[0])
    # B101: only Forward to a Colleague, no reply draft; B103: and the forward address written out under the buttons
    assert mailtos == [REPLY_TO.replace("@", "-fwd@")] * 2
    assert "Submit Airport Details" in rendered.html
    preview = email_service.render_stored(email, preview=True)
    assert REF not in preview.html and ZOHO_URL not in preview.html and "https://••••" in preview.html
    with pytest.raises(ValueError):
        email_service.render_stored(email, form_url=HOSTED, reply_to=REPLY_TO)  # the reference is required


@pytest.mark.parametrize(("template", "version", "button"), [("reply", "4", "mailto:"), ("link", "3", HOSTED)])
def test_reply_and_link_templates_have_no_zoho_link(
    db_session: Session, data: Data, template: str, version: str, button: str
) -> None:
    """B74: only the zoho template links to Zoho, even with zoho_forms.form_url set."""
    data.setting("zoho_forms.form_url", ZOHO_URL)
    data.setting("template.active", template)
    email = _queue(db_session, data)
    assert (email.template_key, email.template_version) == (template, version)
    assert "zohoFormUrl" not in email.render_context
    rendered = email_service.render_stored(email, form_url=HOSTED, reply_to=REPLY_TO, zoho_ref=REF)
    html = rendered.html
    assert ZOHO_URL not in html and "Fill in the Online Form" not in html and "Prefer a web form?" not in html
    assert button in html


def test_version_settings_offer_every_released_version() -> None:
    """B94: each template.version.* setting offers `latest` and exactly the versions of TEMPLATES."""
    from pyservices.modules.onboarding.settings_defs import ONBOARDING_SETTINGS

    versions = {d.key.removeprefix("template.version."): d for d in ONBOARDING_SETTINGS if "template.version." in d.key}
    assert set(versions) == {"reply", "link", "zoho", "forward"}
    for key, definition in versions.items():
        assert definition.default == "latest"
        assert definition.choices == ("latest", *sorted(email_service.TEMPLATES[key], key=int)), key


@pytest.mark.parametrize(
    ("template", "chosen", "version"),
    [("link", "latest", "3"), ("link", "2", "2"), ("link", "1", "1"), ("zoho", "1", "1"), ("reply", "2", "2")],
)
def test_version_setting_rolls_new_emails_back(
    db_session: Session, data: Data, template: str, chosen: str, version: str
) -> None:
    """B94: template.version.<key> picks the version new emails use (`latest` = the newest); it is in the snapshot."""
    data.setting("zoho_forms.form_url", ZOHO_URL)
    data.setting("template.active", template)
    data.setting(f"template.version.{template}", chosen)
    email = _queue(db_session, data)
    assert (email.template_key, email.template_version) == (template, version)
    assert email.settings_snapshot[f"template.version.{template}"] == chosen
    rendered = email_service.render_stored(email, form_url=HOSTED, reply_to=REPLY_TO, zoho_ref=REF)
    assert ("Information Required" in rendered.html) == (version != "3" or template == "reply")  # B93: link 3


def test_version_setting_applies_to_new_emails_only(db_session: Session, data: Data) -> None:
    """B94: an email keeps the version it was queued with after the setting changes."""
    data.setting("template.active", "link")
    data.setting("template.version.link", "2")
    first = _queue(db_session, data)
    data.setting("template.version.link", "latest")
    second = _queue(db_session, data)
    assert (first.template_version, second.template_version) == ("2", "3")
    assert "Information Required" in email_service.render_stored(first, form_url=HOSTED, reply_to=REPLY_TO).html


def test_zoho_template_needs_the_url(
    client: TestClient, boss: str, data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """B74: refused before anything is created (409, the value never shown), as missing company details (O19)."""
    from .test_company_details import _counts
    from .test_queueing import mailable, start

    data.setting("mailing.enabled", True)
    data.setting("template.active", "zoho")
    airport = mailable(data, mailing={"next_send_due_at": NOW, "next_send_kind": "request"})
    before = _counts(db_session)
    assert_error(start(client, boss, airport, {"reason": "Ask now"}), 409, "zoho_form_url_missing")
    data.setting("zoho_forms.form_url", "http://not-https.example.com/form")
    response = start(client, boss, airport, {"reason": "Ask now"})
    assert_error(response, 409, "zoho_form_url_missing")
    assert "not-https" not in response.text and "not-https" not in caplog.text
    assert _counts(db_session) == before  # no cycle, no email
    with pytest.raises(ValueError):
        _queue(db_session, data)
    data.setting("zoho_forms.form_url", ZOHO_URL)
    assert start(client, boss, airport, {"reason": "Ask now"}).status_code == 202


def test_zoho_form_link_replaces_an_existing_ref() -> None:
    assert email_service.zoho_form_link(ZOHO_URL + "?ref=old&x=1", REF) == f"{ZOHO_URL}?x=1&ref={REF}"


# --- Re-encryption and retention ------------------------------------------------------------------------------------


def test_retention_deletes_old_payloads(zclient: TestClient, db_session: Session, monkeypatch) -> None:
    from pyservices.modules.onboarding.jobs import retention

    deliver(zclient, fields(ref=None))
    [row] = rows(db_session)

    class Ctx:
        session = db_session
        summary: dict = {}

    later = NOW + timedelta(days=181)
    worker = retention.Retention(Ctx(), None, later)  # files are not touched by this step
    assert worker.zoho_payloads() == 1
    db_session.expire_all()
    row = db_session.get(OnboardingZohoSubmission, row.id)
    assert (row.payload_enc, row.enc_key_id, row.payload_deleted_at) == (None, None, later)
    assert worker.zoho_payloads() == 0


def test_change_sets_have_no_personal_data(zclient: TestClient, sent_email: Callable, db_session: Session) -> None:
    email = sent_email()
    deliver(zclient, fields())
    change_sets = db_session.scalars(select(CoreChangeSet).where(CoreChangeSet.timeline_id == email.airport_id)).all()
    assert all(c.actor_email is None and c.actor_name is None for c in change_sets)


def test_a_forward_ref_creates_the_answer_set(zclient: TestClient, data: Data, db_session: Session) -> None:
    """B101: a Zoho entry from the Zoho forward sent to a colleague (its own reply token in ``ref``) is matched to that
    forward; the set belongs to the airport's cycle and waits for review."""
    airport = data.airport()
    cycle = data.cycle(airport)
    request = inbound(data, airport, kind="forward_request")
    colleague = data.recipient(
        airport, email="ops.manager@example.org", mail_role="cc", source="forwarded", source_inbound_email_id=request.id
    )
    forward = data.email(
        airport,
        cycle,
        kind="forward",
        template_key="forward_zoho",
        forward_recipient_id=colleague.id,
        forward_inbound_email_id=request.id,
        status="sent",
        sent_at=NOW,
        reply_token_hash=token_hash(REF),
    )
    data.commit()
    response = deliver(zclient, fields())
    assert response.json() == {"status": "answer_set_created"}
    [row] = rows(db_session)
    answer_set = db_session.get(OnboardingAnswerSet, row.answer_set_id)
    assert (row.email_id, answer_set.email_id, answer_set.cycle_id) == (forward.id, forward.id, cycle.id)
    assert (answer_set.channel, answer_set.status) == ("zoho_form", "needs_review")


def test_a_followup_ref_creates_the_answer_set(zclient: TestClient, data: Data, db_session: Session) -> None:
    """B75: a Zoho entry from a follow-up's link (its reply token in ``ref``) is matched to the follow-up; the
    follow-up has no cycle and the airport no open one, so the set has none either (D14)."""
    airport = data.airport()
    current = make_set(db_session, airport)
    current.status, current.version_number = "confirmed", 1
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = current.id
    data.commit()
    followup = data.email(
        airport,
        None,
        kind="answers_followup",
        template_key="answers_followup",
        answer_set_id=current.id,
        status="sent",
        sent_at=NOW,
        reply_token_hash=token_hash(REF),
    )
    response = deliver(zclient, fields())
    assert response.json() == {"status": "answer_set_created"}
    [row] = rows(db_session)
    answer_set = db_session.get(OnboardingAnswerSet, row.answer_set_id)
    assert (row.email_id, answer_set.email_id, answer_set.cycle_id) == (followup.id, followup.id, None)
    assert (answer_set.channel, answer_set.status) == ("zoho_form", "needs_review")
