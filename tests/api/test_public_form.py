"""Group 17 — Public form (PRD API §21, B3, B23, §25): the token lookup, the page (headers, verbatim labels and intros,
no bank value), the data, uploads and the submission (earlier form sets rejected, the new set, files, one airport
change set without personal data, the reference). No login anywhere. Fake values and example.com addresses only."""

import html
import io
import json
import logging
import re
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.crypto import Crypto, token_hash
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFile
from pyservices.core.storage import LocalBlobStore
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
)
from pyservices.modules.onboarding.routers.platform import build_meta
from pyservices.modules.onboarding.services import public_form as service
from pyservices.modules.onboarding.services.answers import ContactValue

from .answer_data import bank, make_set, submission
from .conftest import PDF
from .factory import Data
from .test_airports import assert_error, assert_headers
from .test_files import inbound

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
)


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def form(data: Data, db_session: Session) -> Callable[..., tuple[OnboardingEmail, str]]:
    """A sent request with a live form link; returns the email and its form token."""

    def make(airport: OnboardingAirport | None = None, **values) -> tuple[OnboardingEmail, str]:
        airport = airport or data.airport(name="Form Test Airport")
        cycle = data.cycle(airport)
        email = data.email(airport, cycle, status="sent", sent_at=NOW, link_expires_at=NOW + timedelta(days=30))
        token = crypto.get_hmac().email_token(email.id, "form")
        email.form_token_hash = token_hash(token)
        for key, value in values.items():
            setattr(email, key, value)
        data.commit()
        return email, token

    return make


def current_set(db_session: Session, airport: OnboardingAirport, content=None) -> OnboardingAnswerSet:
    answer_set = make_set(db_session, airport, content)
    answer_set.status, answer_set.version_number, answer_set.reviewed_at = "confirmed", 1, NOW
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = answer_set.id
    db_session.commit()
    return answer_set


def upload(client: TestClient, token: str, data: bytes = PDF, name: str = "slots.pdf"):
    return client.post(f"{BASE}/public/forms/{token}/files", files={"file": (name, data, "application/pdf")})


# --- Token lookup (§21, B23) ---------------------------------------------------------------------------------------


def test_token_shape_is_checked_before_hashing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_hashing(token: str) -> bytes:
        raise AssertionError("hashed a malformed token")

    monkeypatch.setattr(service, "token_hash", no_hashing)
    for token in ("short", "x" * 44, "é" * 43, "a" * 42 + "!"):
        page = client.get(f"{BASE}/public/forms/{token}")
        assert page.status_code == 404 and "Form not found" in page.text
        assert_error(client.get(f"{BASE}/public/forms/{token}/data"), 404, "not_found")


def test_unknown_expired_deleted_and_unsent(
    client: TestClient, form: Callable, data: Data, db_session: Session
) -> None:
    assert_error(client.get(f"{BASE}/public/forms/{'A' * 43}/data"), 404, "not_found")
    email, token = form(link_expires_at=NOW)  # expires_at <= now
    body = assert_error(client.get(f"{BASE}/public/forms/{token}/data"), 410, "link_expired")
    assert body["message"] == "This link has expired."
    page = client.get(f"{BASE}/public/forms/{token}")
    assert page.status_code == 410 and "This link has expired" in page.text
    assert page.headers["Content-Security-Policy"] == CSP
    assert_error(upload(client, token), 410, "link_expired")
    assert_error(client.post(f"{BASE}/public/forms/{token}", json={}), 410, "link_expired")

    email, token = form()
    db_session.get(OnboardingAirport, email.airport_id).deleted_at = NOW
    data.commit()
    assert_error(client.get(f"{BASE}/public/forms/{token}/data"), 404, "not_found")

    for status in ("queued", "failed"):
        email, token = form(status=status)
        assert_error(client.get(f"{BASE}/public/forms/{token}/data"), 404, "not_found")
    email, token = form(status="unknown")  # an email that may have gone out still has a live form
    assert client.get(f"{BASE}/public/forms/{token}/data").status_code == 200


# --- §21.1 The page -------------------------------------------------------------------------------------------------


def test_page(client: TestClient, form: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VAPF", name="Page Test Airport")
    current_set(db_session, airport)
    _, token = form(airport)
    response = client.get(f"{BASE}/public/forms/{token}")
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.headers["Content-Type"].startswith("text/html")
    assert response.headers["Content-Security-Policy"] == CSP
    assert response.headers["Referrer-Policy"] == "no-referrer"
    page = response.text
    assert "Page Test Airport (VAPF)" in page
    for question in questions.CURRENT.QUESTIONNAIRE.questions:
        assert html.escape(question.label) in page  # verbatim
    for section in questions.CURRENT.QUESTIONNAIRE.sections:
        if section.intro:
            assert html.escape(section.intro) in page
    assert "aocc@example.com" in page  # existing contacts pre-filled
    assert "Account ending 7890 — keep / replace" in page
    for value in ("1234567890", "ABCD0123456", "billing@example.com", "Test Airport Authority"):
        assert value not in page  # no bank value
    assert 'src="/api/v1/onboarding/public/static/form.js"' in page and "<style" not in page
    assert 'type="file"' in page and "onclick" not in page and 'style="' not in page
    # B78: contacts and files shown on Yes; "none" flags as checkboxes; a cheque input per account; keep / replace /
    # remove for an existing account; the inputs of each contact category.
    for marker in (
        'data-reveal-of="slot_format"',
        'data-reveal-of="slot_followup"',
        'data-reveal-of="security_team_required"',
        'data-answer="gha_none_available" data-type="flag"',
        'data-none-of="atc_satco_not_applicable"',
        'data-files="bank_aai_ans" data-account-file',
        'value="remove" data-drop',
        'data-category="slot_request" data-max="10"',
        'data-category="aocc" data-max="4"',
        'data-category="gha" data-max="10"',
        "+ Add organization",
        "+ Add person",
        "+ Add email / phone",
        'Cancelled cheque <span class="optional">Optional</span>',
    ):
        assert marker in page, marker
    assert 'data-answer="gha_none_available" data-type="yes_no"' not in page
    # The saved organisation name of an AOCC contact (no such input for AOCC) is sent back unchanged.
    assert '<input type="hidden" data-field="organizationName" value="AOCC">' in page


def cards_of(page: str, category: str, card: str) -> list[str]:
    """The page's HTML of each saved ``card`` (``organization``, ``person``) of a category."""
    part = page[page.index(f'data-category="{category}"') :]
    part = part[: part.index(f'<template><div class="{card}">')]  # the empty card its "+ Add" adds
    return part.split(f'<div class="{card}">')[1:]


def name_of(card: str, field: str) -> str:
    return re.search(rf'data-field="{field}" maxlength="\d+" value="([^"]*)"', card)[1]


def test_contacts_by_organisation_and_person(
    client: TestClient, form: Callable, data: Data, db_session: Session
) -> None:
    """B129: an organisation's people, and a person's emails and phones, are shown under the name, typed once."""
    airport = data.airport()
    content = submission()
    rows = [("ABC", "Ravi"), (None, None), ("XYZ", None), ("ABC", "Asha"), ("ABC", "Ravi"), (None, None)]
    content.contacts["gha"] = [
        ContactValue(organization_name=organization, contact_person=person, email=f"gha{index}@example.com")
        for index, (organization, person) in enumerate(rows)
    ]
    content.contacts["aocc"] = [
        ContactValue(contact_person=person, email=f"aocc{index}@example.com")
        for index, person in enumerate(("Duty manager", None, "Duty manager"))
    ]
    current_set(db_session, airport, content)
    _, token = form(airport)
    page = client.get(f"{BASE}/public/forms/{token}").text
    shown = []
    for card in cards_of(page, "gha", "organization"):
        people = card[: card.index('<template><div class="person">')].split('<div class="person">')[1:]
        shown.append(
            (
                name_of(card, "organizationName"),
                [(name_of(person, "contactPerson"), re.findall(r"gha(\d)@", person)) for person in people],
            )
        )
    assert shown == [
        ("ABC", [("Ravi", ["0", "4"]), ("Asha", ["3"])]),
        ("", [("", ["1"])]),
        ("XYZ", [("", ["2"])]),
        ("", [("", ["5"])]),
    ]
    people = cards_of(page, "aocc", "person")
    assert [(name_of(card, "contactPerson"), re.findall(r"aocc(\d)@", card)) for card in people] == [
        ("Duty manager", ["0", "2"]),
        ("", ["1"]),
    ]


def test_contact_limit(client: TestClient, form: Callable) -> None:
    """B129: 10 organisations with 4 people of 4 lines each."""
    _, token = form()
    many = [{"organizationName": f"Org {n // 16}", "email": f"c{n}@example.com"} for n in range(161)]
    path = f"{BASE}/public/forms/{token}"
    assert_error(client.post(path, json={"affirmed": True, "contacts": {"gha": many}}), 422, "validation_failed")
    assert client.post(path, json={"affirmed": True, "contacts": {"gha": many[:160]}}).status_code == 201


def test_word_file_for_the_slot_format_not_for_a_cheque(client: TestClient, form: Callable) -> None:
    """B129."""
    _, token = form()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "x")
        archive.writestr("word/document.xml", "x")
    file_id = upload(client, token, buffer.getvalue(), "slots.docx").json()["fileId"]
    account = {"purpose": "bank_aai_ans", "position": 1, "accountHolder": "Test Airport"}
    body = {"affirmed": True, "bankAccounts": [account]}
    cheque = {"fileId": file_id, "questionKey": "bank_aai_ans", "position": 1}
    path = f"{BASE}/public/forms/{token}"
    response = assert_error(client.post(path, json=body | {"files": [cheque]}), 422, "validation_failed")
    assert response["details"][0]["field"] == "files.0.fileId"
    slots = {"fileId": file_id, "questionKey": "slot_format"}
    assert client.post(path, json=body | {"files": [slots]}).status_code == 201


def test_full_strength_token_only(client: TestClient, form: Callable, monkeypatch: pytest.MonkeyPatch) -> None:
    """F3 / B9: the form token is the whole 256-bit HMAC (43 characters); a shorter one, e.g. its first 22 characters,
    is refused before hashing, at the short address /f/ too (B115: the path is short, never the token)."""
    _, token = form()
    assert len(token) == 43
    assert client.get(f"{BASE}/public/forms/{token}").status_code == 200

    def no_hashing(value: str) -> bytes:
        raise AssertionError("hashed a malformed token")

    monkeypatch.setattr(service, "token_hash", no_hashing)
    assert client.get(f"{BASE}/public/forms/{token[:22]}").status_code == 404
    assert client.get(f"/f/{token[:22]}").status_code == 404


def test_static_files(client: TestClient) -> None:
    script = client.get(f"{BASE}/public/static/form.js")
    assert script.status_code == 200 and script.headers["Content-Type"].startswith("text/javascript")
    assert "fetch(base" in script.text and script.headers["X-Content-Type-Options"] == "nosniff"
    style = client.get(f"{BASE}/public/static/form.css")
    assert style.status_code == 200 and style.headers["Content-Type"].startswith("text/css")
    logo = client.get(f"{BASE}/public/static/logo.png")
    assert logo.status_code == 200 and logo.headers["Content-Type"] == "image/png"
    assert logo.content.startswith(b"\x89PNG")
    assert_error(client.get(f"{BASE}/public/static/other.js"), 404, "not_found")


# --- §21.2 Data -----------------------------------------------------------------------------------------------------


def test_data(client: TestClient, form: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VAPD", name="Data Test Airport")
    current_set(db_session, airport, submission(accounts=[bank(), bank(position=2, account_number="123")]))
    email, token = form(airport)
    response = client.get(f"{BASE}/public/forms/{token}/data")
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {
        "airport",
        "questionnaireVersion",
        "questions",
        "prefill",
        "bankAccounts",
        "prefilledFrom",
        "expiresAt",
    }
    assert body["airport"] == {"name": "Data Test Airport", "icaoCode": "VAPD"}
    assert body["questionnaireVersion"] == "v3"
    assert body["questions"] == build_meta().model_dump(by_alias=True)["questions"]
    answers = {item["questionKey"]: item["value"] for item in body["prefill"]["answers"]}
    assert len(answers) == 9 and answers["slot_format"] is True
    assert {(c["category"], c["email"]) for c in body["prefill"]["contacts"]} == {
        ("aocc", "aocc@example.com"),
        ("gha", "gha@example.com"),
    }
    assert body["bankAccounts"] == [
        {"purpose": "bank_aai_ans", "position": 1, "accountEnding": "7890"},
        {"purpose": "bank_aai_ans", "position": 2, "accountEnding": None},  # too short to show an ending
    ]
    assert body["expiresAt"] == clock.iso_z(email.link_expires_at)
    assert "1234567890" not in response.text


# --- §21.3 Files ----------------------------------------------------------------------------------------------------


def test_files(
    client: TestClient, form: Callable, blob_store: LocalBlobStore, db_session: Session, crypto: Crypto
) -> None:
    email, token = form()
    response = upload(client, token, PNG, "photo.pdf")  # the type comes from the content, not the name
    assert response.status_code == 201, response.text
    assert_headers(response)
    file = db_session.get(CoreFile, response.json()["fileId"])
    assert file.storage_key == f"onboarding/form-uploads/{email.id}/{file.id}"
    assert (file.content_type, file.purpose, file.delete_after) == ("image/png", "attachment", NOW + timedelta(days=1))
    assert crypto.decrypt_bytes(blob_store.get(file.storage_key)) == PNG
    body = assert_error(upload(client, token, b"plain text", "notes.pdf"), 422, "validation_failed")
    message = "only PDF, Word, Excel, PNG or JPEG files, without macros or a password"
    assert body["details"] == [{"field": "file", "message": message}]
    assert_error(upload(client, token, PDF + b"x" * (5 * 1024 * 1024)), 413, "file_too_large")
    for _ in range(19):
        assert upload(client, token).status_code == 201
    body = assert_error(upload(client, token), 422, "validation_failed")
    assert body["details"] == [{"field": "file", "message": "at most 20 files per form"}]
    assert_error(client.post(f"{BASE}/public/forms/{token}/files"), 422, "validation_failed")  # no file field


# --- §21.4 Submit ---------------------------------------------------------------------------------------------------

BODY = {
    "answers": [
        {"questionKey": "slot_format", "value": False},
        {"questionKey": "landing_parking_restrictions", "value": "Parking up to 24 hours."},
    ],
    "contacts": {"aocc": [{"organizationName": "AOCC", "email": "new-aocc@example.com", "phone": "+91 44 1234 5678"}]},
    "bankAccounts": [
        {"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True},
        {
            "purpose": "other_agency_fees",
            "position": 1,
            "accountHolder": "Test Fuel Agency",
            "accountNumber": "5555 6666 7777",
            "ifsc": "abcd0654321",
            "feeDescription": "Fuel throughput fee",
        },
    ],
    "submittedByEmail": "director@example.org",
    "affirmed": True,
}


def test_submit(
    client: TestClient,
    form: Callable,
    data: Data,
    db_session: Session,
    blob_store: LocalBlobStore,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    airport = data.airport(icao_code="VAPS")
    current = current_set(db_session, airport)
    [current_account] = db_session.scalars(
        select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == current.id)
    ).all()
    earlier = make_set(db_session, airport, channel="hosted_form")  # an earlier form set, still in review
    email, token = form(airport)
    file_id = upload(client, token).json()["fileId"]
    body = BODY | {"files": [{"fileId": file_id, "questionKey": "bank_aai_ans"}]}
    response = client.post(f"{BASE}/public/forms/{token}", json=body)  # no login
    assert response.status_code == 201, response.text
    assert_headers(response)
    reply = response.json()
    assert reply["receivedAt"] == clock.iso_z(NOW)

    db_session.expire_all()
    new = db_session.scalars(
        select(OnboardingAnswerSet).where(
            OnboardingAnswerSet.airport_id == airport.id, OnboardingAnswerSet.email_id == email.id
        )
    ).one()
    assert reply["reference"] == new.id[:8].upper()
    assert (new.status, new.channel, new.parse_method, new.cycle_id) == (
        "needs_review",
        "hosted_form",
        "form",
        email.cycle_id,
    )
    assert (new.submitted_by_email, new.based_on_answer_set_id, new.submitted_at) == (
        "director@example.org",
        current.id,
        NOW,
    )
    assert json.loads(crypto.get_crypto().decrypt_text(new.raw_payload_enc)) == body  # the request JSON
    assert new.field_meta["slot_format"] == new.field_meta["contacts.aocc"] == {"source": "form", "confidence": "high"}
    assert new.field_meta["bank.other_agency_fees.1"]["source"] == "form"
    answers = db_session.get(OnboardingAnswer, new.id)
    assert (answers.slot_format, answers.landing_parking_restrictions, answers.ppr_mandatory) == (
        False,
        "Parking up to 24 hours.",
        None,
    )
    accounts = {
        (a.purpose, a.position): a
        for a in db_session.scalars(
            select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == new.id)
        )
    }
    kept = accounts[("bank_aai_ans", 1)]
    assert (kept.account_number_enc, kept.account_hmac) == (
        current_account.account_number_enc,
        current_account.account_hmac,
    )
    agency = accounts[("other_agency_fees", 1)]
    assert crypto.get_crypto().decrypt_text(agency.ifsc_enc) == "ABCD0654321"
    assert db_session.get(OnboardingCycle, email.cycle_id).status == "answer_received"

    # Files linked and kept.
    [attachment] = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == new.id))
    assert (attachment.file_id, attachment.source, attachment.question_key) == (file_id, "form_upload", "bank_aai_ans")
    assert db_session.get(CoreFile, file_id).delete_after is None

    # The earlier form set: rejected by the system with the fixed note.
    earlier = db_session.get(OnboardingAnswerSet, earlier.id)
    assert (earlier.status, earlier.review_note, earlier.reviewed_by_user_id) == (
        "rejected",
        "replaced by a newer submission",
        None,
    )

    # One change set: an airport actor without personal data (B3).
    [change_set] = db_session.scalars(
        select(CoreChangeSet).where(CoreChangeSet.related_type == "answer_set", CoreChangeSet.related_id == new.id)
    ).all()
    assert (change_set.source, change_set.actor_type, change_set.timeline_id) == (
        "airport_submission",
        "airport",
        airport.id,
    )
    assert (change_set.actor_user_id, change_set.actor_name, change_set.actor_email) == (None, None, None)
    rows = db_session.scalars(select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set.id)).all()
    assert {(row.entity_id, row.field) for row in rows} >= {(earlier.id, "status"), (new.id, "answers.slot_format")}
    assert all(row.old_value is None and row.new_value is None for row in rows if row.is_sensitive)
    timeline = client.get(f"{BASE}/airports/{airport.id}/timeline", headers={})  # needs a login
    assert timeline.status_code == 403

    # The access log shows the route template, never the token.
    access = [r for r in caplog.records if r.name == "pyservices.access"]
    assert {getattr(r, "route", None) for r in access} >= {"/api/v1/onboarding/public/forms/{token}"}
    app_records = [r for r in caplog.records if not r.name.startswith("httpx")]  # the test client logs its URLs
    assert all(token not in r.getMessage() and token not in str(r.__dict__) for r in app_records)


def test_files_per_account_and_earlier_cheques(
    client: TestClient, form: Callable, data: Data, db_session: Session, blob_store: LocalBlobStore
) -> None:
    """B78: a bank question's file names its account; a kept account shows the cheque of the set it came with."""
    airport = data.airport(icao_code="VAPC")
    current = current_set(db_session, airport)  # one AAI account at position 1
    old_cheque = data.attachment(current, question_key="bank_aai_ans", bank_position=1)
    email, token = form(airport)
    slot, first, second = (upload(client, token).json()["fileId"] for _ in range(3))
    body = {
        "bankAccounts": [
            {"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True},
            {"purpose": "other_agency_fees", "position": 1, "accountHolder": "Test Fuel Agency"},
            {"purpose": "other_agency_fees", "position": 2, "accountHolder": "Test Ground Agency"},
        ],
        "files": [
            {"fileId": slot, "questionKey": "slot_format"},
            {"fileId": first, "questionKey": "other_agency_fees", "position": 1},
            {"fileId": second, "questionKey": "other_agency_fees", "position": 2},
        ],
        "affirmed": True,
    }
    response = client.post(f"{BASE}/public/forms/{token}", json=body)
    assert response.status_code == 201, response.text
    db_session.expire_all()
    new = db_session.scalars(select(OnboardingAnswerSet).where(OnboardingAnswerSet.email_id == email.id)).one()
    rows = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == new.id)).all()
    assert {(row.file_id, row.question_key, row.bank_position) for row in rows} == {
        (slot, "slot_format", None),
        (first, "other_agency_fees", 1),
        (second, "other_agency_fees", 2),
    }
    # The kept AAI account (values and HMAC copied) has no cheque of its own: the old one is shown.
    [earlier] = service.answer_service.earlier_attachments(db_session, new)
    assert (earlier.file_id, earlier.bank_position) == (old_cheque.id, 1)
    view = service.answer_service.answer_set_view(db_session, new, lambda user_id: None)
    assert [item.id for item in view.earlier_attachments] == [earlier.id]
    assert {(item.question_key, item.bank_position) for item in view.attachments} == {
        ("slot_format", None),
        ("other_agency_fees", 1),
        ("other_agency_fees", 2),
    }


def test_file_positions_refused(client: TestClient, form: Callable, blob_store: LocalBlobStore) -> None:
    """B78: a position only for a bank question, only of an account in the submission, 1-10."""
    _, token = form()
    own = upload(client, token).json()["fileId"]
    account = {"bankAccounts": [{"purpose": "bank_aai_ans", "position": 1, "accountHolder": "Test Holder"}]}
    cases = [
        ({"files": [{"fileId": own, "questionKey": "slot_format", "position": 1}]}, "files.0.position"),
        (account | {"files": [{"fileId": own, "questionKey": "bank_aai_ans", "position": 2}]}, "files.0.position"),
        ({"files": [{"fileId": own, "questionKey": "other_agency_fees", "position": 1}]}, "files.0.position"),
        ({"files": [{"fileId": own, "questionKey": "other_agency_fees", "position": 11}]}, "files.0.position"),
    ]
    for body, field in cases:
        sent = body | {"affirmed": True}  # past the confirmation (B91)
        response = assert_error(client.post(f"{BASE}/public/forms/{token}", json=sent), 422, "validation_failed")
        assert [detail["field"] for detail in response["details"]] == [field], body
    body = account | {"files": [{"fileId": own, "questionKey": "bank_aai_ans", "position": 1}], "affirmed": True}
    assert client.post(f"{BASE}/public/forms/{token}", json=body).status_code == 201


def test_affirmation_required(client: TestClient, form: Callable, db_session: Session) -> None:
    """B91: the sender confirms the answers in the form's dialog; without it, nothing is saved."""
    _, token = form()
    page = client.get(f"{BASE}/public/forms/{token}").text
    assert 'id="affirm-dialog"' in page and "correct and complete to the best of my knowledge" in page
    assert 'id="thanks"' in page and "Thank you" in page  # B92: shown once the answers are received
    body = {"answers": [{"questionKey": "ppr_mandatory", "value": True}]}
    for sent in (body, body | {"affirmed": False}):
        response = assert_error(client.post(f"{BASE}/public/forms/{token}", json=sent), 422, "validation_failed")
        assert [detail["field"] for detail in response["details"]] == ["affirmed"]
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []
    assert client.post(f"{BASE}/public/forms/{token}", json=body | {"affirmed": True}).status_code == 201


def test_nothing_answered_refused(client: TestClient, form: Callable, db_session: Session) -> None:
    """B128: one answer is enough (a No too); a form with nothing in it is refused."""
    _, token = form()
    path = f"{BASE}/public/forms/{token}"
    assert "data-unanswered" in client.get(path).text
    blank = {"affirmed": True, "answers": [{"questionKey": "ppr_mandatory", "value": None}], "contacts": {"aocc": []}}
    empty_account = {"affirmed": True, "bankAccounts": [{"purpose": "bank_aai_ans", "position": 1, "ifsc": None}]}
    for sent in ({"affirmed": True}, blank, empty_account):
        response = assert_error(client.post(path, json=sent), 422, "validation_failed")
        assert response["message"] == "Please answer at least one question."
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []
    answer = {"affirmed": True, "answers": [{"questionKey": "ppr_mandatory", "value": False}]}
    assert client.post(path, json=answer).status_code == 201


def test_a_file_alone_is_an_answer(client: TestClient, form: Callable, blob_store: LocalBlobStore) -> None:
    _, token = form()
    file = {"fileId": upload(client, token).json()["fileId"], "questionKey": "slot_format"}
    assert client.post(f"{BASE}/public/forms/{token}", json={"affirmed": True, "files": [file]}).status_code == 201


def test_earlier_cheque_not_shown_for_a_changed_account(
    client: TestClient, form: Callable, data: Data, db_session: Session, blob_store: LocalBlobStore
) -> None:
    airport = data.airport(icao_code="VAPN")
    current = current_set(db_session, airport)
    data.attachment(current, question_key="bank_aai_ans", bank_position=1)
    email, token = form(airport)
    account = {"purpose": "bank_aai_ans", "position": 1, "accountNumber": "999988887777", "ifsc": "ABCD0123456"}
    assert (
        client.post(f"{BASE}/public/forms/{token}", json={"bankAccounts": [account], "affirmed": True}).status_code
        == 201
    )
    db_session.expire_all()
    new = db_session.scalars(select(OnboardingAnswerSet).where(OnboardingAnswerSet.email_id == email.id)).one()
    [row] = db_session.scalars(
        select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == new.id)
    ).all()
    assert row.account_hmac is not None  # a different account (another HMAC): its old cheque does not apply
    assert service.answer_service.earlier_attachments(db_session, new) == []


def test_submit_without_a_current_set_and_files_refused(
    client: TestClient, form: Callable, blob_store: LocalBlobStore, db_session: Session
) -> None:
    email, token = form()
    other_email, other_token = form()
    other_file = upload(client, other_token).json()["fileId"]
    own_file = upload(client, token).json()["fileId"]
    cases = [
        ({"files": [{"fileId": other_file, "questionKey": "slot_format"}]}, "files.0.fileId"),
        ({"files": [{"fileId": own_file, "questionKey": "ppr_mandatory"}]}, "files.0.questionKey"),
        (
            {
                "files": [
                    {"fileId": own_file, "questionKey": "slot_format"},
                    {"fileId": own_file, "questionKey": "slot_format"},
                ]
            },
            "files.1.fileId",
        ),
        (
            {"bankAccounts": [{"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}]},
            "bankAccounts.0.keepCurrent",
        ),
        ({"contacts": {"aocc": [{"organizationName": "No email or phone"}]}}, "contacts.aocc.0"),
        (
            {"bankAccounts": [{"purpose": "bank_aai_ans", "position": 4, "accountHolder": "x"}]},
            "bankAccounts.0.position",
        ),
        ({"submittedByEmail": "not an address"}, "submittedByEmail"),
        ({"unknown": 1}, "unknown"),
    ]
    for body, field in cases:
        sent = body | {"affirmed": True}  # past the confirmation (B91)
        response = assert_error(client.post(f"{BASE}/public/forms/{token}", json=sent), 422, "validation_failed")
        assert [detail["field"] for detail in response["details"]] == [field], body
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []

    # Used once, a file cannot be used again.
    response = client.post(
        f"{BASE}/public/forms/{token}",
        json={"files": [{"fileId": own_file, "questionKey": "slot_format"}], "affirmed": True},
    )
    assert response.status_code == 201, response.text
    again = client.post(
        f"{BASE}/public/forms/{token}",
        json={"files": [{"fileId": own_file, "questionKey": "slot_format"}], "affirmed": True},
    )
    assert [detail["field"] for detail in assert_error(again, 422, "validation_failed")["details"]] == [
        "files.0.fileId"
    ]


def test_a_colleague_submits_the_form_of_a_forward(
    client: TestClient, data: Data, db_session: Session, blob_store: LocalBlobStore
) -> None:
    """B101: the web form forward sent to a colleague opens their own form; what they submit is an answer set of the
    airport's cycle, linked to the forward email, waiting for review like any other."""
    airport = data.airport(name="Forward Test Airport")
    current_set(db_session, airport)  # its confirmed answers (the body keeps the current bank account)
    cycle = data.cycle(airport)
    colleague = data.recipient(
        airport,
        email="ops.manager@example.org",
        mail_role="cc",
        source="forwarded",
        source_inbound_email_id=inbound(data, airport, kind="forward_request").id,
    )
    forward = data.email(
        airport,
        cycle,
        kind="forward",
        template_key="forward_link",
        forward_recipient_id=colleague.id,
        forward_inbound_email_id=colleague.source_inbound_email_id,
        status="sent",
        sent_at=NOW,
        link_expires_at=NOW + timedelta(days=30),
    )
    token = crypto.get_hmac().email_token(forward.id, "form")
    forward.form_token_hash = token_hash(token)
    data.commit()
    assert client.get(f"{BASE}/public/forms/{token}").status_code == 200
    response = client.post(f"{BASE}/public/forms/{token}", json=BODY)
    assert response.status_code == 201, response.text
    db_session.expire_all()
    answer_set = db_session.scalars(select(OnboardingAnswerSet).where(OnboardingAnswerSet.email_id == forward.id)).one()
    assert (answer_set.airport_id, answer_set.cycle_id) == (airport.id, cycle.id)
    assert (answer_set.channel, answer_set.status) == ("hosted_form", "needs_review")


# --- B115: the short address /f/{token} -----------------------------------------------------------------------------


def test_short_link_opens_and_submits_the_form(
    client: TestClient, form: Callable, data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    """The page, an upload and the submission at the address in the email, as the page's script calls them (relative
    to where it was opened); the same form at the longer address; the log never holds the token."""
    caplog.set_level(logging.INFO)
    airport = data.airport(icao_code="VASL")
    current_set(db_session, airport)
    email, token = form(airport)
    page = client.get(f"/f/{token}")
    assert page.status_code == 200, page.text
    assert_headers(page)
    assert (page.headers["Content-Security-Policy"], page.headers["Referrer-Policy"]) == (CSP, "no-referrer")
    assert page.text == client.get(f"{BASE}/public/forms/{token}").text
    assert client.get(f"/f/{token}/data").json() == client.get(f"{BASE}/public/forms/{token}/data").json()
    uploaded = client.post(f"/f/{token}/files", files={"file": ("slots.pdf", PDF, "application/pdf")})
    assert uploaded.status_code == 201, uploaded.text
    body = BODY | {"files": [{"fileId": uploaded.json()["fileId"], "questionKey": "bank_aai_ans"}]}
    submitted = client.post(f"/f/{token}", json=body)
    assert submitted.status_code == 201, submitted.text
    stored = db_session.scalars(select(OnboardingAnswerSet).where(OnboardingAnswerSet.email_id == email.id)).one()
    assert stored.channel == "hosted_form"

    routes = {getattr(r, "route", None) for r in caplog.records if r.name == "pyservices.access"}
    assert routes >= {"/f/{token}", "/f/{token}/data", "/f/{token}/files"}
    app_records = [r for r in caplog.records if not r.name.startswith("httpx")]  # the test client logs its URLs
    assert all(token not in r.getMessage() and token not in str(r.__dict__) for r in app_records)


def test_short_link_unknown_and_expired(client: TestClient, form: Callable) -> None:
    unknown = client.get(f"/f/{'A' * 43}")
    assert unknown.status_code == 404 and "Form not found" in unknown.text
    _, token = form(link_expires_at=NOW)
    assert client.get(f"/f/{token}").status_code == 410
    assert_error(client.post(f"/f/{token}", json=BODY), 410, "link_expired")


def test_only_the_form_is_outside_the_api_prefix(db_app: FastAPI) -> None:
    """The access-gate test covers /api/v1/onboarding only, so nothing else may be mounted at the root."""
    outside = {path for path in db_app.openapi()["paths"] if not path.startswith("/api/v1/")}
    assert outside == {"/f/{token}", "/f/{token}/data", "/f/{token}/files"}


# --- B126: the form opens with the answers still waiting for review ---------------------------------------------------

KEEP = {"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}
WAITING_NUMBER = "9999000011112222"  # the account sent with the form that waits; the current set's ends in 7890


@pytest.fixture
def waiting(data: Data, db_session: Session) -> Callable[..., OnboardingAnswerSet]:
    """The airport's form waiting for review: PPR Yes, a new account with its cheque, and a slot format document."""

    def make(airport: OnboardingAirport, number: str = WAITING_NUMBER) -> OnboardingAnswerSet:
        content = submission(answers={"ppr_mandatory": True}, accounts=[bank(account_number=number)])
        answer_set = make_set(db_session, airport, content, channel="hosted_form")
        data.attachment(answer_set, question_key="bank_aai_ans", bank_position=1)
        data.attachment(answer_set, question_key="slot_format")
        data.commit()
        return answer_set

    return make


def number_of(db_session: Session, answer_set: OnboardingAnswerSet) -> str:
    [account] = service.live_accounts_of(db_session, answer_set.id)
    return crypto.get_crypto().decrypt_text(account.account_number_enc)


def files_of(db_session: Session, answer_set: OnboardingAnswerSet) -> set[tuple[str, int | None]]:
    query = select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == answer_set.id)
    return {(row.question_key, row.bank_position) for row in db_session.scalars(query)}


def send(client: TestClient, db_session: Session, email: OnboardingEmail, token: str, **body) -> OnboardingAnswerSet:
    """Submits the form and returns the new set."""
    known = set(db_session.scalars(select(OnboardingAnswerSet.id)))
    response = client.post(f"{BASE}/public/forms/{token}", json={"affirmed": True} | body)
    assert response.status_code == 201, response.text
    db_session.expire_all()
    [new] = db_session.scalars(select(OnboardingAnswerSet).where(OnboardingAnswerSet.id.not_in(known)))
    assert new.email_id == email.id
    return new


def test_form_shows_the_answers_waiting_for_review(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable
) -> None:
    airport = data.airport(icao_code="VAWA")
    current = current_set(db_session, airport)
    _, token = form(airport)
    url = f"{BASE}/public/forms/{token}"
    page, body = client.get(url).text, client.get(f"{url}/data").json()
    assert "waiting for our review" not in page and "Account ending 7890" in page
    assert body["prefilledFrom"] == current.id and f'data-prefilled-from="{current.id}"' in page

    sent = waiting(airport)
    page, body = client.get(url).text, client.get(f"{url}/data").json()
    assert "These are the answers sent on 7 Oct 2026, 12:00 pm. They are waiting for our review." in page
    assert f'data-prefilled-from="{sent.id}"' in page and body["prefilledFrom"] == sent.id
    assert "Account ending 2222 — keep / replace" in page and "7890" not in page
    assert WAITING_NUMBER not in page and WAITING_NUMBER not in json.dumps(body)  # never a bank value
    assert {item["questionKey"]: item["value"] for item in body["prefill"]["answers"]}["ppr_mandatory"] is True

    # Rejected by staff: the confirmed answers again.
    sent.status, sent.review_note, sent.reviewed_at = "rejected", "Not right.", NOW
    db_session.commit()
    page = client.get(url).text
    assert "waiting for our review" not in page and "Account ending 7890" in page


def test_form_does_not_show_an_email_reply_waiting(
    client: TestClient, form: Callable, data: Data, db_session: Session
) -> None:
    """A form does not replace a reply, so a reply waiting for review is not shown."""
    airport = data.airport(icao_code="VAWB")
    current = current_set(db_session, airport)
    make_set(db_session, airport, submission(accounts=[bank(account_number=WAITING_NUMBER)]))
    _, token = form(airport)
    page = client.get(f"{BASE}/public/forms/{token}").text
    assert f'data-prefilled-from="{current.id}"' in page and "Account ending 7890" in page


def test_correction_keeps_the_waiting_account_and_files(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable
) -> None:
    airport = data.airport(icao_code="VAWC")
    current_set(db_session, airport)
    email, token = form(airport)
    sent = waiting(airport)
    answers = [{"questionKey": "slot_format", "value": True}, {"questionKey": "ppr_mandatory", "value": True}]
    new = send(client, db_session, email, token, answers=answers, bankAccounts=[KEEP], prefilledFrom=sent.id)
    assert number_of(db_session, new) == WAITING_NUMBER
    assert files_of(db_session, new) == {("bank_aai_ans", 1), ("slot_format", None)}
    assert db_session.get(OnboardingAnswer, new.id).ppr_mandatory is True
    old = db_session.get(OnboardingAnswerSet, sent.id)
    assert (old.status, old.review_note, files_of(db_session, old)) == ("rejected", service.REPLACED_NOTE, set())
    kept = db_session.scalars(
        select(CoreFile).join(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == new.id)
    )
    assert all(file.delete_after is None for file in kept)  # not deleted with the replaced form


def test_replaced_or_removed_account_leaves_its_cheque(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable, blob_store: LocalBlobStore
) -> None:
    airport = data.airport(icao_code="VAWD")
    current_set(db_session, airport)
    email, token = form(airport)
    sent = waiting(airport)
    other = {"purpose": "bank_aai_ans", "position": 1, "accountHolder": "Test Airport Two"}
    replaced = send(client, db_session, email, token, bankAccounts=[other], prefilledFrom=sent.id)
    assert files_of(db_session, replaced) == set()  # the old account's cheque does not prove the new one
    answers = [{"questionKey": "ppr_mandatory", "value": True}]  # a blank form is refused (B128)
    removed = send(client, db_session, email, token, bankAccounts=[], answers=answers, prefilledFrom=replaced.id)
    assert service.live_accounts_of(db_session, removed.id) == []

    # Kept with a new cheque: only the new one.
    sent = waiting(airport)
    file_id = upload(client, token).json()["fileId"]
    files = [{"fileId": file_id, "questionKey": "bank_aai_ans", "position": 1}]
    new = send(client, db_session, email, token, bankAccounts=[KEEP], files=files, prefilledFrom=sent.id)
    rows = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == new.id)).all()
    assert [row.file_id for row in rows] == [file_id]


def test_keep_means_the_account_the_page_showed(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable
) -> None:
    airport = data.airport(icao_code="VAWE")
    current = current_set(db_session, airport)
    email, token = form(airport)
    first = waiting(airport)
    colleague = send(
        client,
        db_session,
        email,
        token,
        bankAccounts=[
            {"purpose": "bank_aai_ans", "position": 1, "accountNumber": "5555666677778888", "ifsc": "ABCD0123456"}
        ],
        prefilledFrom=first.id,
    )
    # A page opened before the colleague's form: its own account and cheque, not the colleague's.
    new = send(client, db_session, email, token, bankAccounts=[KEEP], prefilledFrom=first.id)
    assert number_of(db_session, new) == WAITING_NUMBER and files_of(db_session, new) == {("bank_aai_ans", 1)}
    assert db_session.get(OnboardingAnswerSet, colleague.id).status == "rejected"
    # A page that showed the confirmed answers, or an older page that does not say: the current account.
    for body in ({"prefilledFrom": current.id}, {}):
        new = send(client, db_session, email, token, bankAccounts=[KEEP], **body)
        assert number_of(db_session, new) == "1234567890"


def test_files_follow_when_the_shown_form_was_replaced_or_rejected(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable
) -> None:
    """The page's account and files, wherever they went while it was open."""
    airport = data.airport(icao_code="VAWJ")
    current_set(db_session, airport)
    email, token = form(airport)
    first = waiting(airport)
    body = {"answers": [{"questionKey": "slot_format", "value": True}], "bankAccounts": [KEEP]}
    both = {("bank_aai_ans", 1), ("slot_format", None)}
    # A colleague's form kept the same account, so its files moved there; an older page still gets them.
    colleague = send(client, db_session, email, token, **body, prefilledFrom=first.id)
    assert files_of(db_session, colleague) == both
    new = send(client, db_session, email, token, **body, prefilledFrom=first.id)
    assert files_of(db_session, new) == both and files_of(db_session, colleague) == set()
    # Staff rejected the form while the page was open.
    new.status, new.review_note, new.reviewed_at = "rejected", "Not right.", NOW
    db_session.commit()
    last = send(client, db_session, email, token, **body, prefilledFrom=new.id)
    assert files_of(db_session, last) == both


def test_keep_after_the_shown_form_was_confirmed(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable
) -> None:
    """The current account, with any correction made since; a confirmed version keeps its files."""
    airport = data.airport(icao_code="VAWF")
    email, token = form(airport)
    sent = waiting(airport)
    sent.status, sent.version_number, sent.reviewed_at = "confirmed", 1, NOW
    later = make_set(db_session, airport, submission(accounts=[bank(account_number="4444333322221111")]))
    later.status, later.version_number, later.reviewed_at = "confirmed", 2, NOW
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = later.id
    db_session.commit()
    new = send(client, db_session, email, token, bankAccounts=[KEEP], prefilledFrom=sent.id)
    assert number_of(db_session, new) == "4444333322221111"
    assert files_of(db_session, sent) == {("bank_aai_ans", 1), ("slot_format", None)}


def test_prefilled_from_another_airport_refused(
    client: TestClient, form: Callable, data: Data, db_session: Session, waiting: Callable
) -> None:
    airport = data.airport(icao_code="VAWG")
    _, token = form(airport)
    other = waiting(data.airport(icao_code="VAWH"))
    body = {"affirmed": True, "bankAccounts": [KEEP], "prefilledFrom": other.id}
    error = assert_error(client.post(f"{BASE}/public/forms/{token}", json=body), 422, "validation_failed")
    assert [detail["field"] for detail in error["details"]] == ["prefilledFrom"]
