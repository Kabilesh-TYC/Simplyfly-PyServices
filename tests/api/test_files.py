"""Group 9 — Files (PRD API §13, §4.8, §25): attachment detail, download (bank questions need ``bank.reveal``,
``inline``, 409 ``infected``, 410 ``content_deleted``, the access change set) and assign."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreFile
from pyservices.modules.onboarding.models import OnboardingAttachment, OnboardingInboundEmail

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, history

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
PDF = b"%PDF-1.4\n% test file\n"
ATTACHMENT_KEYS = {
    "id",
    "originalFilename",
    "contentType",
    "sizeBytes",
    "scanStatus",
    "source",
    "questionKey",
    "bankPosition",  # B78
    "answerSetId",
    "inboundEmailId",
    "deleteAfter",
    "contentDeleted",
    "createdAt",
    "lockVersion",
}

pytestmark = pytest.mark.usefixtures("blob_store")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def inbound(data: Data, airport=None, **values) -> OnboardingInboundEmail:
    defaults = {
        "id": new_id(),
        "received_via": "imap",
        "message_id": f"<{new_id()}@mail.example.org>",
        "kind": "reply",
        "from_address": "director@example.org",
        "to_addresses": ["desk@example.com"],
        "received_at": NOW,
        "fetched_at": NOW,
        "match_status": "matched" if airport is not None else "unmatched",
        "matched_by": "sender" if airport is not None else None,
        "matched_airport_id": airport.id if airport is not None else None,
        "processing_status": "received",
    }
    row = OnboardingInboundEmail(**(defaults | values))
    data.session.add(row)
    data.commit()
    return row


def attach(data: Data, file: CoreFile, *, reply=None, answer_set=None, question_key: str | None = None):
    row = OnboardingAttachment(
        id=new_id(),
        file_id=file.id,
        inbound_email_id=reply.id if reply is not None else None,
        answer_set_id=answer_set.id if answer_set is not None else None,
        source="email_attachment" if reply is not None else "form_upload",
        question_key=question_key,
    )
    data.session.add(row)
    data.commit()
    return row


@pytest.fixture
def reply_file(data: Data, store: Callable):
    """An airport, a matched reply and its PDF attachment."""
    airport = data.airport()
    reply = inbound(data, airport)
    return airport, reply, attach(data, store(), reply=reply)


# --- GET /attachments/{id} (§13.1) ----------------------------------------------------------------------------------


def test_attachment_detail(client: TestClient, admin: str, reply_file) -> None:
    _, reply, attachment = reply_file
    response = client.get(f"{BASE}/attachments/{attachment.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == ATTACHMENT_KEYS
    assert body == {
        "id": attachment.id,
        "originalFilename": "slots.pdf",
        "contentType": "application/pdf",
        "sizeBytes": len(PDF),
        "scanStatus": "not_scanned",
        "source": "email_attachment",
        "questionKey": None,
        "bankPosition": None,
        "answerSetId": None,
        "inboundEmailId": reply.id,
        "deleteAfter": "2027-04-05T06:30:00.000Z",
        "contentDeleted": False,
        "createdAt": "2026-10-07T06:30:00.000Z",
        "lockVersion": 1,
    }


def test_attachment_auth_and_not_found(client: TestClient, admin: str, boss: str, data: Data, store) -> None:
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    hidden = attach(data, store(), reply=inbound(data, deleted))
    assert_error(client.get(f"{BASE}/attachments/{hidden.id}"), 403, "forbidden")
    expired = client.get(f"{BASE}/attachments/{hidden.id}", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    assert_error(client.get(f"{BASE}/attachments/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/attachments/not-an-id", headers=bearer(admin)), 400, "bad_request")
    assert_error(client.get(f"{BASE}/attachments/{hidden.id}", headers=bearer(admin)), 404, "not_found")
    assert client.get(f"{BASE}/attachments/{hidden.id}", headers=bearer(boss)).status_code == 200  # records.delete


# --- GET /attachments/{id}/download (§13.2) ------------------------------------------------------------------------


def test_download(client: TestClient, admin: str, db_session: Session, reply_file) -> None:
    airport, _, attachment = reply_file
    response = client.get(f"{BASE}/attachments/{attachment.id}/download", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.content == PDF
    assert response.headers["Content-Type"] == "application/pdf"
    assert response.headers["Content-Disposition"] == "attachment; filename*=UTF-8''slots.pdf"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert "Content-Security-Policy" not in response.headers
    [(change_set, [row])] = history(db_session, airport.id)
    assert (change_set.source, change_set.actor_user_id) == ("access", admin)
    assert (row.entity_type, row.entity_id, row.action, row.field) == (
        "onboarding_attachments",
        attachment.id,
        "viewed",
        "download",
    )


def test_download_inline(client: TestClient, admin: str, data: Data, store) -> None:
    attachment = attach(data, store(filename="Slot format ✈.pdf"), reply=inbound(data))  # unmatched: no timeline
    response = client.get(f"{BASE}/attachments/{attachment.id}/download?inline=true", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert response.headers["Content-Disposition"] == "inline; filename*=UTF-8''Slot%20format%20%E2%9C%88.pdf"
    assert response.headers["Content-Security-Policy"] == "sandbox"
    other = attach(data, store(data=b"GIF89a....", filename="map.gif"), reply=inbound(data))
    body = assert_error(
        client.get(f"{BASE}/attachments/{other.id}/download?inline=true", headers=bearer(admin)),
        422,
        "validation_failed",
    )
    assert body["details"] == [{"field": "inline", "message": "inline is allowed only for PDF, PNG and JPEG files"}]
    assert client.get(f"{BASE}/attachments/{other.id}/download", headers=bearer(admin)).status_code == 200
    assert_error(
        client.get(f"{BASE}/attachments/{other.id}/download?inline=maybe", headers=bearer(admin)),
        422,
        "validation_failed",
    )


def test_bank_question_download_needs_bank_reveal(
    client: TestClient, admin: str, grant: Callable, data: Data, store
) -> None:
    attachment = attach(data, store(), reply=inbound(data, data.airport()), question_key="bank_aai_ans")
    path = f"{BASE}/attachments/{attachment.id}/download"
    assert_error(client.get(path, headers=bearer(admin)), 403, "forbidden")
    assert client.get(f"{BASE}/attachments/{attachment.id}", headers=bearer(admin)).status_code == 200  # detail: view
    grant(admin, "onboarding.bank.reveal")
    assert client.get(path, headers=bearer(admin)).status_code == 200


def test_download_infected_and_deleted(client: TestClient, admin: str, db_session: Session, reply_file) -> None:
    airport, _, attachment = reply_file
    file = db_session.get(CoreFile, attachment.file_id)
    file.scan_status = "infected"
    db_session.commit()
    path = f"{BASE}/attachments/{attachment.id}/download"
    assert_error(client.get(path, headers=bearer(admin)), 409, "infected")
    file.scan_status, file.content_deleted_at = "clean", NOW
    db_session.commit()
    assert_error(client.get(path, headers=bearer(admin)), 410, "content_deleted")
    assert history(db_session, airport.id) == []  # nothing was shown
    assert_error(client.get(f"{BASE}/attachments/{MISSING_ID}/download", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(path), 403, "forbidden")


# --- POST /attachments/{id}/assign (§13.3) --------------------------------------------------------------------------


def assign(client: TestClient, user: str, attachment_id: str, **body):
    return client.post(f"{BASE}/attachments/{attachment_id}/assign", json=body, headers=bearer(user))


def test_assign(client: TestClient, admin: str, data: Data, db_session: Session, reply_file) -> None:
    airport, reply, attachment = reply_file
    answer_set = data.answer_set(airport, inbound_email_id=reply.id)
    file = db_session.get(CoreFile, attachment.file_id)
    response = assign(
        client,
        admin,
        attachment.id,
        answerSetId=answer_set.id,
        questionKey="slot_format",
        lockVersion=1,
        reason="Slots",
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == ATTACHMENT_KEYS
    assert (body["answerSetId"], body["questionKey"], body["lockVersion"], body["deleteAfter"]) == (
        answer_set.id,
        "slot_format",
        2,
        None,
    )
    db_session.refresh(file)
    assert file.delete_after is None
    [(change_set, rows)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason, change_set.actor_user_id) == ("admin_edit", "Slots", admin)
    assert [(row.field, row.old_value, row.new_value) for row in rows] == [
        ("answer_set_id", None, answer_set.id),
        ("question_key", None, "slot_format"),
    ]
    again = assign(client, admin, attachment.id, answerSetId=answer_set.id, questionKey=None, lockVersion=2)
    assert again.status_code == 200 and again.json()["questionKey"] is None


def test_assign_bank_position(client: TestClient, admin: str, data: Data, db_session: Session, reply_file) -> None:
    """B78: a reply's cheque assigned to an account; only with a bank question and a valid position."""
    airport, reply, attachment = reply_file
    answer_set = data.answer_set(airport, inbound_email_id=reply.id)
    ok = {"answerSetId": answer_set.id, "questionKey": "other_agency_fees", "lockVersion": 1}
    for wrong in (
        {"questionKey": "slot_format", "bankPosition": 1},
        {"questionKey": None, "bankPosition": 1},
        {"questionKey": "bank_aai_ans", "bankPosition": 4},
    ):
        body = assert_error(assign(client, admin, attachment.id, **(ok | wrong)), 422, "validation_failed")
        assert [detail["field"] for detail in body["details"]] == ["bankPosition"], wrong
    assert_error(assign(client, admin, attachment.id, **(ok | {"bankPosition": 11})), 422, "validation_failed")
    response = assign(client, admin, attachment.id, **(ok | {"bankPosition": 7}))
    assert response.status_code == 200, response.text
    assert (response.json()["questionKey"], response.json()["bankPosition"]) == ("other_agency_fees", 7)
    [(_, rows)] = history(db_session, airport.id)
    assert ("bank_position", None, 7) in [(row.field, row.old_value, row.new_value) for row in rows]
    again = assign(client, admin, attachment.id, answerSetId=answer_set.id, questionKey="slot_format", lockVersion=2)
    assert again.status_code == 200 and again.json()["bankPosition"] is None  # left out: cleared


def test_assign_errors(client: TestClient, admin: str, grant: Callable, data: Data, store, reply_file) -> None:
    airport, reply, attachment = reply_file
    answer_set = data.answer_set(airport, inbound_email_id=reply.id)
    other_reply_set = data.answer_set(airport, inbound_email_id=inbound(data, airport).id)
    confirmed = data.answer_set(airport, inbound_email_id=reply.id, status="confirmed", version_number=1)
    ok = {"answerSetId": answer_set.id, "questionKey": "slot_format", "lockVersion": 1}
    assert_error(assign(client, admin, MISSING_ID, **ok), 404, "not_found")
    assert_error(assign(client, admin, attachment.id, **(ok | {"answerSetId": MISSING_ID})), 404, "not_found")
    body = assert_error(
        assign(client, admin, attachment.id, **(ok | {"questionKey": "slot_request_emails"})), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "questionKey", "message": "not a question that takes attachments"}]
    assert_error(
        assign(client, admin, attachment.id, **(ok | {"answerSetId": other_reply_set.id})), 422, "validation_failed"
    )
    assert_error(assign(client, admin, attachment.id, **(ok | {"extra": 1})), 422, "validation_failed")
    assert_error(
        assign(client, admin, attachment.id, **{"answerSetId": answer_set.id, "lockVersion": 1}),
        422,
        "validation_failed",
    )
    assert_error(assign(client, admin, attachment.id, **(ok | {"answerSetId": confirmed.id})), 409, "wrong_state")
    assert_error(assign(client, admin, attachment.id, **(ok | {"lockVersion": 7})), 409, "stale")
    # A form upload belongs to its own set only.
    form_set = data.answer_set(airport, channel="hosted_form", parse_method="form")
    upload = attach(data, store(), answer_set=form_set)
    assert assign(client, admin, upload.id, **(ok | {"answerSetId": form_set.id})).status_code == 200
    assert_error(
        assign(client, admin, upload.id, **(ok | {"answerSetId": answer_set.id, "lockVersion": 2})),
        422,
        "validation_failed",
    )
    grant(admin, "onboarding.answers.review", allowed=False)
    assert_error(assign(client, admin, attachment.id, **ok), 403, "forbidden")
