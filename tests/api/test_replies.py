"""Group 10 — Replies (PRD API §14, §4.8, §25): list, detail, body (nh3 + CSP), raw, assign, ignore, reprocess and
the inbox state, with their history rows. Fixture values are invented (example.com addresses, no real reply)."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fakes import add_mail_account
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.core.ids import new_id
from pyservices.core.storage import FileService, LocalBlobStore
from pyservices.modules.onboarding.models import (
    OnboardingAnswerSet,
    OnboardingCycle,
    OnboardingInboundEmail,
    OnboardingInboxState,
)

from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers, history
from .test_files import ATTACHMENT_KEYS, attach, inbound

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
TOKEN_ADDRESS = "desk+onb-0123456789abcdef0123@example.com"
ITEM_KEYS = {
    "id",
    "source",
    "receivedAt",
    "kind",
    "fromAddress",
    "fromName",
    "subject",
    "matchStatus",
    "matchedBy",
    "airport",
    "matchedEmailId",
    "processingStatus",
    "answerSetId",
    "attachmentCount",
    "contentDeleted",
    "zohoStatus",
    "zohoError",
    "replaced",
    "answerSetStatus",
    "possibleAirports",
    "possibleAirportCount",
}
DETAIL_KEYS = ITEM_KEYS | {
    "toAddresses",
    "ccAddresses",
    "messageId",
    "inReplyTo",
    "folder",
    "matchedByUser",
    "processingError",
    "parseMethod",
    "rulesFieldsFound",
    "aiCall",
    "attachments",
    "skippedAttachments",
    "answerSets",
    "forwardResult",
    "ignored",
    "lockVersion",
}
BODY_CSP = "sandbox; default-src 'none'; style-src 'unsafe-inline'"

pytestmark = pytest.mark.usefixtures("blob_store")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def ids(response) -> list[str]:
    assert response.status_code == 200, response.text
    return [item["id"] for item in response.json()["items"]]


@pytest.fixture
def with_body(db_session: Session, crypto: Crypto, blob_store: LocalBlobStore) -> Callable:
    """Gives a reply encrypted bodies and a raw ``.eml`` file."""

    def add(row: OnboardingInboundEmail, *, text: str | None = None, html: str | None = None) -> OnboardingInboundEmail:
        if text is not None:
            row.text_body_enc = crypto.encrypt_text(text, 5 * 1024 * 1024)
        if html is not None:
            row.html_body_enc = crypto.encrypt_text(html, 5 * 1024 * 1024)
        row.enc_key_id = crypto.current_key_id
        files = FileService(db_session, blob_store, crypto, "local", "")
        raw = files.save(module="onboarding", purpose="raw_email", filename="message.eml", data=b"Subject: x\r\n\r\nhi")
        row.raw_file_id = raw.id
        db_session.commit()
        return row

    return add


# --- GET /replies (§14.1) -------------------------------------------------------------------------------------------


def test_list_replies(client: TestClient, admin: str, data: Data, store) -> None:
    airport = data.airport(name="Reply Test Airport")
    unmatched = inbound(data, received_at=NOW - timedelta(days=2), subject="first", from_address="Someone@Example.org")
    ambiguous = inbound(data, match_status="ambiguous", received_at=NOW - timedelta(days=1), kind="other")
    matched = inbound(data, airport, received_at=NOW, processing_status="answer_set_created")
    ignored = inbound(data, match_status="ignored", processing_status="ignored")
    attach(data, store(), reply=unmatched)
    old_set = data.answer_set(airport, inbound_email_id=matched.id, created_at=NOW - timedelta(hours=1))
    new_set = data.answer_set(airport, inbound_email_id=matched.id, created_at=NOW)
    response = client.get(f"{BASE}/replies", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (2, 1, 50, 1)
    assert [item["id"] for item in body["items"]] == [ambiguous.id, unmatched.id]  # default: unmatched,ambiguous
    item = body["items"][1]
    assert set(item) == ITEM_KEYS
    assert (item["source"], item["zohoStatus"], item["zohoError"], item["replaced"]) == ("email", None, None, False)
    assert (item["fromAddress"], item["subject"], item["attachmentCount"], item["airport"]) == (
        "Someone@Example.org",
        "first",
        1,
        None,
    )
    get = lambda query: ids(client.get(f"{BASE}/replies?{query}", headers=bearer(admin)))  # noqa: E731
    assert get("matchStatus=matched") == [matched.id]
    [matched_item] = client.get(f"{BASE}/replies?matchStatus=matched", headers=bearer(admin)).json()["items"]
    assert matched_item["answerSetId"] == new_set.id != old_set.id  # F15: the newest set
    assert matched_item["airport"] == {"id": airport.id, "icaoCode": airport.icao_code, "name": "Reply Test Airport"}
    assert set(get("matchStatus=matched,ignored")) == {matched.id, ignored.id}
    assert get("matchStatus=unmatched,ambiguous,matched&processingStatus=answer_set_created") == [matched.id]
    assert get("kind=other") == [ambiguous.id]
    assert get(f"matchStatus=matched&airportId={airport.id}") == [matched.id]
    assert get("from=%20someone@example.ORG%20") == [unmatched.id]  # compared normalised
    assert get("receivedFrom=2026-10-06&receivedTo=2026-10-06") == [ambiguous.id]  # local days
    assert get("sort=receivedAt") == [unmatched.id, ambiguous.id]
    assert get("limit=1&page=2") == [unmatched.id]
    assert_error(client.get(f"{BASE}/replies?matchStatus=lost", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/replies?sort=subject", headers=bearer(admin)), 422, "validation_failed")
    assert_error(client.get(f"{BASE}/replies"), 403, "forbidden")
    expired = client.get(f"{BASE}/replies", headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


def test_list_names_the_senders_airports_and_the_answers_status(
    client: TestClient, admin: str, boss: str, data: Data
) -> None:
    """B124: a row to match names the live airports its sender is a contact of; a matched one, its answers' status."""
    airports = [data.airport(name=f"Shared {number}") for number in range(6)]
    for airport in airports:
        data.recipient(airport, email="shared@example.org")
    data.recipient(data.airport(), email="shared@example.org", deleted_at=NOW, deleted_by=boss)
    data.recipient(data.airport(deleted_at=NOW, deleted_by=boss), email="shared@example.org")
    several = inbound(data, match_status="ambiguous", from_address="Shared@Example.org", received_at=NOW)
    stranger = inbound(data, from_address="stranger@example.org", received_at=NOW - timedelta(hours=1))
    matched = inbound(data, airports[0], from_address="shared@example.org", received_at=NOW - timedelta(hours=2))
    data.answer_set(airports[0], inbound_email_id=matched.id)
    response = client.get(f"{BASE}/replies?matchStatus=unmatched,ambiguous,matched", headers=bearer(admin))
    rows = {item["id"]: item for item in response.json()["items"]}
    codes = sorted(airport.icao_code for airport in airports)
    assert [airport["icaoCode"] for airport in rows[several.id]["possibleAirports"]] == codes[:5]
    assert rows[several.id]["possibleAirportCount"] == 6
    assert (rows[stranger.id]["possibleAirports"], rows[stranger.id]["possibleAirportCount"]) == ([], 0)
    assert (rows[matched.id]["possibleAirports"], rows[matched.id]["answerSetStatus"]) == ([], "needs_review")


def test_replies_of_deleted_airports_need_records_delete(client: TestClient, admin: str, boss: str, data: Data) -> None:
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    hidden = inbound(data, deleted)
    assert ids(client.get(f"{BASE}/replies?matchStatus=matched", headers=bearer(admin))) == []
    assert ids(client.get(f"{BASE}/replies?matchStatus=matched", headers=bearer(boss))) == [hidden.id]
    assert_error(client.get(f"{BASE}/replies/{hidden.id}", headers=bearer(admin)), 404, "not_found")
    assert client.get(f"{BASE}/replies/{hidden.id}", headers=bearer(boss)).status_code == 200


# --- GET /replies/{id} (§14.2) --------------------------------------------------------------------------------------


def test_reply_detail(client: TestClient, admin: str, data: Data, store) -> None:
    airport = data.airport()
    email = data.email(airport, data.cycle(airport), status="sent")
    row = inbound(
        data,
        airport,
        to_addresses=[TOKEN_ADDRESS, "other@example.org"],
        cc_addresses=["Desk+ONB-0123456789ABCDEF0123@example.com"],
        matched_by="admin",
        matched_by_user_id=admin,
        matched_email_id=email.id,
        in_reply_to=email.message_id,
        folder="[Gmail]/All Mail",
        skipped_attachments=[{"filename": "tool.exe", "sizeBytes": 4, "reason": "type"}],
        processing_status="answer_set_created",
        parse_method="rules",
        rules_fields_found=9,
    )
    attachment = attach(data, store(), reply=row)
    answer_set = data.answer_set(airport, inbound_email_id=row.id)
    response = client.get(f"{BASE}/replies/{row.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["toAddresses"] == ["desk+onb-••••@example.com", "other@example.org"]
    assert body["ccAddresses"] == ["Desk+ONB-••••@example.com"]
    assert "0123456789abcdef0123" not in response.text
    assert body["matchedByUser"] == {"userId": admin, "name": "Asha Rao"}
    assert body["ignored"] is None
    assert (body["matchedEmailId"], body["inReplyTo"], body["folder"]) == (
        email.id,
        email.message_id,
        "[Gmail]/All Mail",
    )
    assert (body["parseMethod"], body["rulesFieldsFound"], body["aiCall"], body["processingError"]) == (
        "rules",
        9,
        None,
        None,
    )
    assert [a["id"] for a in body["attachments"]] == [attachment.id] and set(body["attachments"][0]) == ATTACHMENT_KEYS
    assert body["skippedAttachments"] == [{"filename": "tool.exe", "sizeBytes": 4, "reason": "type"}]
    assert body["answerSets"] == [
        {"id": answer_set.id, "status": "needs_review", "createdAt": "2026-10-07T06:30:00.000Z"}
    ]
    assert body["lockVersion"] == 1
    assert_error(client.get(f"{BASE}/replies/{MISSING_ID}", headers=bearer(admin)), 404, "not_found")
    assert_error(client.get(f"{BASE}/replies/{row.id}"), 403, "forbidden")


# --- GET /replies/{id}/body and /raw (§14.3, §14.4) -----------------------------------------------------------------


def test_reply_body_text(client: TestClient, admin: str, data: Data, db_session: Session, with_body) -> None:
    airport = data.airport()
    row = with_body(inbound(data, airport), text="1.4 PPR mandatory: Yes\n")
    response = client.get(f"{BASE}/replies/{row.id}/body", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert response.text == "1.4 PPR mandatory: Yes\n"
    [(change_set, [field])] = history(db_session, airport.id)
    assert (change_set.source, field.entity_type, field.entity_id, field.action, field.field) == (
        "access",
        "onboarding_inbound_emails",
        row.id,
        "viewed",
        "body",
    )
    html_only = with_body(inbound(data, airport), html="<p>2.2 Restrictions: <b>none</b></p>")
    assert client.get(f"{BASE}/replies/{html_only.id}/body", headers=bearer(admin)).text.strip() == (
        "2.2 Restrictions: none"
    )


def test_reply_body_html_is_sanitised(client: TestClient, admin: str, data: Data, with_body) -> None:
    html = (
        '<p onclick="steal()">Hello <script>alert(1)</script><img src="https://tracker.example.net/p.gif">'
        '<a href="https://example.com/form">form</a></p>'
    )
    row = with_body(inbound(data, data.airport()), html=html, text="Hello")
    response = client.get(f"{BASE}/replies/{row.id}/body?format=html", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert response.headers["Content-Type"] == "text/html; charset=utf-8"
    assert response.headers["Content-Security-Policy"] == BODY_CSP
    content = response.text
    assert "script" not in content and "onclick" not in content and "<img" not in content and "tracker" not in content
    assert 'href="https://example.com/form"' in content and 'rel="noopener noreferrer"' in content
    text_only = with_body(inbound(data), text="<b>plain</b>")
    response = client.get(f"{BASE}/replies/{text_only.id}/body?format=html", headers=bearer(admin))
    assert response.text == "<pre>&lt;b&gt;plain&lt;/b&gt;</pre>"


def test_reply_body_errors(
    client: TestClient, admin: str, grant: Callable, data: Data, db_session: Session, with_body
) -> None:
    airport = data.airport()
    row = with_body(inbound(data, airport), text="hi")
    assert_error(
        client.get(f"{BASE}/replies/{row.id}/body?format=pdf", headers=bearer(admin)), 422, "validation_failed"
    )
    assert_error(client.get(f"{BASE}/replies/{MISSING_ID}/body", headers=bearer(admin)), 404, "not_found")
    row.content_deleted_at, row.text_body_enc = NOW, None
    db_session.commit()
    assert_error(client.get(f"{BASE}/replies/{row.id}/body", headers=bearer(admin)), 410, "content_deleted")
    assert_error(client.get(f"{BASE}/replies/{row.id}/raw", headers=bearer(admin)), 410, "content_deleted")
    assert history(db_session, airport.id) == []
    grant(admin, "onboarding.answers.review", allowed=False)
    assert_error(client.get(f"{BASE}/replies/{row.id}/body", headers=bearer(admin)), 403, "forbidden")
    assert_error(client.get(f"{BASE}/replies/{row.id}/raw", headers=bearer(admin)), 403, "forbidden")


def test_reply_raw(client: TestClient, admin: str, data: Data, db_session: Session, with_body) -> None:
    airport = data.airport()
    row = with_body(inbound(data, airport), text="hi")
    response = client.get(f"{BASE}/replies/{row.id}/raw", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.content == b"Subject: x\r\n\r\nhi"
    assert response.headers["Content-Type"] == "message/rfc822"
    assert response.headers["Content-Disposition"] == f"attachment; filename*=UTF-8''reply-{row.id}.eml"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    [(change_set, [field])] = history(db_session, airport.id)
    assert (change_set.source, field.field, field.action) == ("access", "raw", "viewed")
    assert_error(client.get(f"{BASE}/replies/{MISSING_ID}/raw", headers=bearer(admin)), 404, "not_found")


# --- POST /replies/{id}/assign (§14.5) ------------------------------------------------------------------------------


def post(client: TestClient, user: str, path: str, **body):
    return client.post(f"{BASE}/replies/{path}", json=body, headers=bearer(user))


def test_assign_moves_a_reply(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    old_airport = data.airport()
    cycle = data.cycle(old_airport, status="answer_received")
    row = inbound(data, old_airport, kind="other", processing_status="failed", processing_error="NotFound")
    pending = data.answer_set(old_airport, inbound_email_id=row.id, cycle_id=cycle.id)
    new_airport = data.airport()
    email = data.email(new_airport, data.cycle(new_airport), status="sent")
    response = post(
        client,
        admin,
        f"{row.id}/assign",
        airportId=new_airport.id,
        emailId=email.id,
        reason="Their reply",
        lockVersion=1,
    )
    assert response.status_code == 202, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS  # no warnings key
    assert (body["matchStatus"], body["matchedBy"], body["matchedEmailId"], body["kind"]) == (
        "matched",
        "admin",
        email.id,
        "reply",
    )
    assert (body["processingStatus"], body["processingError"], body["lockVersion"]) == ("received", None, 2)
    assert body["airport"]["id"] == new_airport.id and body["matchedByUser"]["userId"] == admin
    db_session.expire_all()
    pending = db_session.get(OnboardingAnswerSet, pending.id)
    assert (pending.status, pending.review_note, pending.reviewed_by_user_id) == (
        "rejected",
        f"reply moved to {new_airport.icao_code}",
        admin,
    )
    assert db_session.get(OnboardingCycle, cycle.id).status == "awaiting_answer"
    [(change_set, rows)] = history(db_session, new_airport.id)
    assert (change_set.source, change_set.reason, change_set.related_type, change_set.related_id) == (
        "admin_edit",
        "Their reply",
        "inbound_email",
        row.id,
    )
    fields = [(r.entity_type, r.field) for r in rows]
    assert ("onboarding_answer_sets", "status") in fields and ("onboarding_cycles", "status") in fields
    reply_fields = [field for entity, field in fields if entity == "onboarding_inbound_emails"]
    assert reply_fields == [  # match_status was "matched" already: no row
        "matched_by",
        "matched_by_user_id",
        "matched_airport_id",
        "matched_email_id",
        "kind",
        "processing_status",
        "processing_error",
    ]


def test_assign_keeps_a_confirmed_set_with_a_warning(client: TestClient, admin: str, data: Data) -> None:
    old_airport, new_airport = data.airport(), data.airport()
    row = inbound(data, old_airport, processing_status="answer_set_created")
    confirmed = data.answer_set(old_airport, inbound_email_id=row.id, status="confirmed")
    response = post(
        client, admin, f"{row.id}/assign", airportId=new_airport.id, emailId=None, reason="x", lockVersion=1
    )
    assert response.status_code == 202, response.text
    assert response.json()["warnings"] == [
        {"code": "confirmed_answer_set_stays", "airportId": old_airport.id, "answerSetId": confirmed.id}
    ]
    assert response.json()["matchedEmailId"] is None


def test_assign_errors(client: TestClient, admin: str, boss: str, grant: Callable, data: Data) -> None:
    airport, other = data.airport(), data.airport()
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    row = inbound(data)
    bounce = inbound(data, kind="bounce", processing_status="ignored")
    other_email = data.email(other, data.cycle(other))
    ok = {"airportId": airport.id, "emailId": None, "reason": "x", "lockVersion": 1}
    assert_error(post(client, admin, f"{MISSING_ID}/assign", **ok), 404, "not_found")
    assert_error(post(client, admin, f"{row.id}/assign", **(ok | {"airportId": MISSING_ID})), 404, "not_found")
    assert_error(post(client, admin, f"{row.id}/assign", **(ok | {"airportId": deleted.id})), 404, "not_found")
    body = assert_error(
        post(client, admin, f"{row.id}/assign", **(ok | {"emailId": other_email.id})), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "emailId", "message": "the email does not belong to the airport"}]
    assert_error(post(client, admin, f"{row.id}/assign", **(ok | {"reason": " "})), 422, "validation_failed")
    assert_error(post(client, admin, f"{bounce.id}/assign", **ok), 409, "wrong_state")
    assert_error(post(client, admin, f"{row.id}/assign", **(ok | {"lockVersion": 5})), 409, "stale")
    grant(admin, "onboarding.replies.match", allowed=False)
    assert_error(post(client, admin, f"{row.id}/assign", **ok), 403, "forbidden")


# --- POST /replies/{id}/ignore and /reprocess (§14.6, §14.7) --------------------------------------------------------


def test_ignore(client: TestClient, admin: str, grant: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport()
    row = inbound(data, airport)
    waiting = data.answer_set(airport, inbound_email_id=row.id)
    assert_error(post(client, admin, f"{row.id}/ignore", reason="Spam", lockVersion=1), 409, "answer_set_exists")
    waiting.status, waiting.review_note = "rejected", "no"
    data.commit()
    response = post(client, admin, f"{row.id}/ignore", reason="Spam", lockVersion=1)
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert set(response.json()) == DETAIL_KEYS
    assert (response.json()["matchStatus"], response.json()["processingStatus"]) == ("ignored", "ignored")
    ignored = response.json()["ignored"]
    assert (ignored["reason"], ignored["by"]) == ("Spam", {"userId": admin, "name": "Asha Rao"})
    assert ignored["at"].endswith("Z")
    assert client.get(f"{BASE}/replies/{row.id}", headers=bearer(admin)).json()["ignored"] == ignored
    [(change_set, rows)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Spam")
    assert [(r.field, r.old_value, r.new_value) for r in rows] == [
        ("match_status", "matched", "ignored"),
        ("processing_status", "received", "ignored"),
    ]
    assert_error(post(client, admin, f"{row.id}/ignore", reason="Spam", lockVersion=1), 409, "stale")
    assert_error(post(client, admin, f"{MISSING_ID}/ignore", reason="Spam", lockVersion=1), 404, "not_found")
    assert_error(post(client, admin, f"{row.id}/ignore", lockVersion=2), 422, "validation_failed")
    grant(admin, "onboarding.replies.match", allowed=False)
    assert_error(post(client, admin, f"{row.id}/ignore", reason="Spam", lockVersion=2), 403, "forbidden")


def test_reprocess(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    row = inbound(data, airport, kind="auto_reply", processing_status="ignored")
    response = post(client, admin, f"{row.id}/reprocess", kind="reply", reason="A real answer", lockVersion=1)
    assert response.status_code == 202, response.text
    assert_headers(response)
    assert (response.json()["kind"], response.json()["processingStatus"]) == ("reply", "received")
    [(change_set, rows)] = history(db_session, airport.id)
    assert [(r.field, r.new_value) for r in rows] == [("kind", "reply"), ("processing_status", "received")]
    again = post(client, admin, f"{row.id}/reprocess", reason="Again", lockVersion=2)
    assert again.status_code == 202 and again.json()["kind"] == "reply"


def test_reprocess_errors(client: TestClient, admin: str, grant: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport()
    row = inbound(data, airport, processing_status="answer_set_created")
    waiting = data.answer_set(airport, inbound_email_id=row.id)
    body = {"reason": "x", "lockVersion": 1}
    assert_error(post(client, admin, f"{row.id}/reprocess", **body), 409, "answer_set_exists")
    waiting.status, waiting.review_note = "rejected", "no"
    row.content_deleted_at = NOW
    data.commit()
    assert_error(post(client, admin, f"{row.id}/reprocess", **body), 410, "content_deleted")
    unmatched = inbound(data)
    assert_error(post(client, admin, f"{unmatched.id}/reprocess", **body), 409, "wrong_state")
    assert_error(
        post(client, admin, f"{unmatched.id}/reprocess", **(body | {"kind": "bounce"})), 422, "validation_failed"
    )
    assert_error(post(client, admin, f"{MISSING_ID}/reprocess", **body), 404, "not_found")
    grant(admin, "onboarding.replies.match", allowed=False)
    assert_error(post(client, admin, f"{unmatched.id}/reprocess", **body), 403, "forbidden")


# --- GET /inbox (§14.8) ---------------------------------------------------------------------------------------------


def test_inbox(make_db_app: Callable[..., FastAPI], admin: str, data: Data, crypto: Crypto) -> None:
    add_mail_account(data.session, crypto, address="desk@example.com")  # the mailbox read now (B108, B111)
    client = TestClient(make_db_app())
    for mailbox, folder, failures in (
        ("desk@example.com", "[Gmail]/Spam", 2),
        ("desk@example.com", "[Gmail]/All Mail", 0),
        ("old@example.com", "[Gmail]/All Mail", 4),  # an earlier mailbox: not listed
        ("desk@example.com", "Archive", 1),  # no longer read: not listed
    ):
        data.session.add(
            OnboardingInboxState(
                id=new_id(),
                mailbox=mailbox,
                folder=folder,
                last_checked_at=NOW,
                last_success_at=None if failures else NOW,
                consecutive_failures=failures,
                last_error="abort" if failures else None,
            )
        )
    data.commit()
    response = client.get(f"{BASE}/inbox", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {
        "items": [
            {
                "mailbox": "desk@example.com",
                "folder": "[Gmail]/All Mail",
                "lastCheckedAt": "2026-10-07T06:30:00.000Z",
                "lastSuccessAt": "2026-10-07T06:30:00.000Z",
                "consecutiveFailures": 0,
                "lastError": None,
            },
            {
                "mailbox": "desk@example.com",
                "folder": "[Gmail]/Spam",
                "lastCheckedAt": "2026-10-07T06:30:00.000Z",
                "lastSuccessAt": None,
                "consecutiveFailures": 2,
                "lastError": "abort",
            },
        ]
    }
    assert_error(client.get(f"{BASE}/inbox"), 403, "forbidden")
