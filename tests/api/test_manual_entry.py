"""B89 — answers entered by a person on the hosted form (PRD API §21b): the link (§21b.1), the page in the admin app's
frame (§21b.2), uploads and previews (§21b.3) and the submission confirmed at once (§21b.4): the person checked again
on every request, the affirmation, the stale check, the reply's sets replaced and its files moved, bank details only
with ``bank.reveal``, name mismatches kept or given a reason; B90: the cycle awaiting the airport's answer offered,
answered and closed, and left open by answers not from an email. Fake values and example.com addresses only."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.models.core import CoreChangeSet, CoreFile
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingInboundEmail,
    OnboardingManualEntry,
)
from pyservices.modules.onboarding.services import manual_entry as service

from .answer_data import accounts_of, bank, give_status, make_set, submission
from .conftest import PDF, bearer
from .factory import Data
from .test_airports import assert_error
from .test_files import attach, inbound
from .test_public_form import current_set

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
FRAMED_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
    "form-action 'self'; frame-ancestors http://localhost:5174; base-uri 'none'"
)

pytestmark = pytest.mark.usefixtures("blob_store")


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def link(client: TestClient, admin: str) -> Callable[..., str]:
    """Opens the form for ``airport`` (as ``user``, from ``reply`` or for ``cycle``); returns the link's path (no
    host)."""

    def make(
        airport: OnboardingAirport,
        reply: OnboardingInboundEmail | None = None,
        user: str | None = None,
        cycle: OnboardingCycle | None = None,
    ) -> str:
        body = {"inboundEmailId": reply.id} if reply is not None else {"cycleId": cycle.id} if cycle is not None else {}
        response = client.post(f"{BASE}/airports/{airport.id}/manual-entry", json=body, headers=bearer(user or admin))
        assert response.status_code == 201, response.text
        return response.json()["url"].removeprefix("http://localhost:8000")

    return make


KEEP = {"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}  # current_set's account


def payload(**values) -> dict:
    """The form's whole answer: two answers, an AOCC contact, no account, the affirmation."""
    body = {
        "answers": [
            {"questionKey": "slot_format", "value": True},
            {"questionKey": "ppr_mandatory", "value": False},
        ],
        "contacts": {"aocc": [{"email": "aocc@example.com", "phone": "044 1234 5678"}]},
        "bankAccounts": [],
        "files": [],
        "affirmed": True,
    }
    return body | values


def newer_set(db_session: Session, airport: OnboardingAirport) -> OnboardingAnswerSet:
    """Another confirmed set (version 2) becomes the airport's current one."""
    answer_set = make_set(db_session, airport)
    answer_set.status, answer_set.version_number, answer_set.reviewed_at = "confirmed", 2, NOW
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = answer_set.id
    db_session.commit()
    return answer_set


def upload(client: TestClient, path: str, data: bytes = PDF, name: str = "slots.pdf"):
    return client.post(f"{path}/files", files={"file": (name, data, "application/pdf")})


# --- §21b.1 The link -------------------------------------------------------------------------------------------------


def test_link(client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable) -> None:
    airport = data.airport()
    current = current_set(db_session, airport)
    response = client.post(f"{BASE}/airports/{airport.id}/manual-entry", json={}, headers=bearer(admin))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["expiresAt"] == "2026-10-07T08:30:00.000Z"  # 2 hours
    token = body["url"].removeprefix("http://localhost:8000/api/v1/onboarding/public/manual-entries/")
    assert service.TOKEN_RE.fullmatch(token)
    [entry] = db_session.scalars(select(OnboardingManualEntry).where(OnboardingManualEntry.airport_id == airport.id))
    assert (entry.user_id, entry.based_on_answer_set_id, entry.inbound_email_id) == (admin, current.id, None)
    assert entry.token_hash != token.encode() and len(entry.token_hash) == 32  # the hash only

    other = data.airport()
    for reply in (
        inbound(data, other),  # matched to another airport
        inbound(data),  # unmatched
        inbound(data, airport, kind="bounce"),
    ):
        response = client.post(
            f"{BASE}/airports/{airport.id}/manual-entry", json={"inboundEmailId": reply.id}, headers=bearer(admin)
        )
        assert_error(response, 422, "validation_failed")
    data.session.get(OnboardingAirport, other.id).deleted_at = NOW
    data.commit()
    assert_error(
        client.post(f"{BASE}/airports/{other.id}/manual-entry", json={}, headers=bearer(admin)), 404, "not_found"
    )
    grant(admin, "onboarding.answers.review", False)
    assert_error(
        client.post(f"{BASE}/airports/{airport.id}/manual-entry", json={}, headers=bearer(admin)), 403, "forbidden"
    )


def test_open_replies(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    """Only the airport's replies whose answers are still to be entered: matched to it, a reply, its text kept and no
    answer set from it confirmed (one waiting for review or rejected still counts as open)."""
    airport = data.airport()
    other = data.airport()
    waiting = inbound(data, airport, received_at=NOW - timedelta(days=1), processing_status="answer_set_created")
    make_set(db_session, airport, inbound=data.session.get(OnboardingInboundEmail, waiting.id))
    nothing_found = inbound(data, airport, received_at=NOW - timedelta(days=2), processing_status="parsed")
    confirmed = inbound(data, airport, processing_status="answer_set_created")
    taken = make_set(db_session, airport, inbound=data.session.get(OnboardingInboundEmail, confirmed.id))
    taken.status, taken.version_number, taken.reviewed_at = "confirmed", 1, NOW
    db_session.commit()
    closed = [
        confirmed,
        inbound(data, airport, kind="bounce"),
        inbound(data, airport, kind="forward_request"),
        inbound(data, airport, content_deleted_at=NOW),
        inbound(data, other),
        inbound(data),  # not matched to any airport
    ]
    response = client.get(f"{BASE}/airports/{airport.id}/manual-entry/replies", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [waiting.id, nothing_found.id]  # newest first
    for reply in closed:
        response = client.post(
            f"{BASE}/airports/{airport.id}/manual-entry", json={"inboundEmailId": reply.id}, headers=bearer(admin)
        )
        assert_error(response, 422, "validation_failed")
    data.session.get(OnboardingAirport, other.id).deleted_at = NOW
    data.commit()
    assert_error(
        client.get(f"{BASE}/airports/{other.id}/manual-entry/replies", headers=bearer(admin)), 404, "not_found"
    )


# --- §21b.2 The page -------------------------------------------------------------------------------------------------


def test_page(client: TestClient, link: Callable, data: Data, db_session: Session, store: Callable) -> None:
    airport = data.airport(icao_code="VAME", name="Manual Test Airport")
    current_set(db_session, airport)
    reply = inbound(data, airport, subject="Our details")
    attach(data, store(), reply=reply)
    page = client.get(link(airport, reply))
    assert page.status_code == 200, page.text
    assert page.headers["Content-Security-Policy"] == FRAMED_CSP  # framed by the admin app only
    html = page.text
    assert "Manual Test Airport (VAME)" in html
    assert "as <strong>Asha Rao</strong>" in html
    assert "Our details" in html and "Files from the reply" in html and "slots.pdf" in html
    assert 'id="affirm-dialog"' in html and "Save and confirm" in html
    assert "as they sent them, and I have checked them" in html
    assert 'class="topbar"' not in html and "Your email ID" not in html and 'id="thanks"' not in html
    assert 'data-parent-origin="http://localhost:5174"' in html
    assert "Account ending 7890 — kept (changing bank details needs bank access)" in html  # no bank.reveal


def test_page_starts_from_the_confirmed_answers(
    client: TestClient, link: Callable, data: Data, db_session: Session
) -> None:
    """B126 is for the airport's own form: a form of theirs waiting for review is not shown here."""
    airport = data.airport()
    current_set(db_session, airport)
    waiting = submission(accounts=[bank(account_number="9999000011112222")])
    make_set(db_session, airport, waiting, channel="hosted_form")
    html = client.get(link(airport)).text
    assert "Account ending 7890" in html and "2222" not in html and "waiting for our review" not in html


def test_page_with_bank_access(
    client: TestClient, link: Callable, admin: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport = data.airport()
    current = current_set(db_session, airport)
    give_status(db_session, accounts_of(db_session, current.id)[0], "name_mismatch")
    db_session.commit()
    grant(admin, "onboarding.bank.reveal")
    html = client.get(link(airport)).text
    assert "Account ending 7890 — keep / replace" in html and "+ Add account" in html
    assert "Reason the account holder's name is accepted" in html
    assert html.count('class="field wide ack"') == 1  # shown for the flagged account; hidden for new ones


def test_page_states(client: TestClient, link: Callable, admin: str, data: Data, db_session: Session, grant) -> None:
    airport = data.airport()
    path = link(airport)
    page = client.get(path.replace(path[-43:], "A" * 43))
    assert page.status_code == 404 and "Form not found" in page.text
    assert page.headers["Content-Security-Policy"] == FRAMED_CSP

    current_set(db_session, airport)  # another set became current
    page = client.get(path)
    assert page.status_code == 409 and "The airport&#39;s answers changed" in page.text

    path = link(airport)
    clock_later = NOW + timedelta(hours=2)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(clock, "utcnow", lambda: clock_later)
        page = client.get(path)
    assert page.status_code == 410 and "This form has expired" in page.text

    grant(admin, "onboarding.answers.review", False)  # checked again on every request
    page = client.get(path)
    assert page.status_code == 403 and "No access" in page.text
    assert_error(client.post(path, json=payload()), 403, "forbidden")


# --- §21b.3 Uploads and previews ---------------------------------------------------------------------------------


def test_previews(client: TestClient, link: Callable, data: Data, db_session: Session, store: Callable) -> None:
    airport = data.airport()
    reply = inbound(data, airport)
    reply_attachment = attach(data, store(), reply=reply)
    path = link(airport, reply)
    response = client.get(f"{path}/reply-files/{reply_attachment.id}")
    assert response.status_code == 200, response.text
    assert response.content == PDF
    assert response.headers["Content-Type"] == "application/pdf"
    assert response.headers["Content-Disposition"].startswith("inline;")
    assert response.headers["Content-Security-Policy"] == "sandbox"
    viewed = db_session.scalars(select(CoreChangeSet).where(CoreChangeSet.source == "access")).all()
    assert viewed and viewed[-1].actor_user_id is not None  # the view is recorded as the person

    file_id = upload(client, path).json()["fileId"]
    response = client.get(f"{path}/files/{file_id}")
    assert response.status_code == 200 and response.content == PDF
    assert_error(client.get(f"{path}/files/{reply_attachment.file_id}"), 404, "not_found")  # not an upload
    other = attach(data, store(), reply=inbound(data, airport))
    assert_error(client.get(f"{path}/reply-files/{other.id}"), 404, "not_found")  # another reply's file


def test_bank_file_of_the_reply_needs_bank_access(
    client: TestClient, link: Callable, data: Data, store: Callable
) -> None:
    airport = data.airport()
    reply = inbound(data, airport)
    cheque = attach(data, store(), reply=reply, question_key="bank_aai_ans")
    path = link(airport, reply)
    assert "slots.pdf" not in client.get(path).text  # not listed
    assert_error(client.get(f"{path}/reply-files/{cheque.id}"), 403, "forbidden")


# --- §21b.4 Submit ---------------------------------------------------------------------------------------------------


def test_submit_from_a_reply(
    client: TestClient, link: Callable, admin: str, data: Data, db_session: Session, store: Callable
) -> None:
    airport = data.airport()
    cycle = data.cycle(airport, status="awaiting_answer")
    previous = current_set(db_session, airport)
    reply = inbound(data, airport, kind="other")  # still "received": the inbox reader would parse it
    pending = make_set(
        db_session, airport, submission(), cycle=cycle, inbound=data.session.get(OnboardingInboundEmail, reply.id)
    )
    reply_attachment = attach(data, store(), reply=reply)
    path = link(airport, reply)
    file_id = upload(client, path).json()["fileId"]

    body = payload(
        files=[{"fileId": file_id, "questionKey": "slot_format"}],
        replyFiles=[{"attachmentId": reply_attachment.id, "questionKey": "slot_format"}],
        bankAccounts=[{"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}],
    )
    response = client.post(path, json=body)
    assert response.status_code == 201, response.text
    saved = response.json()
    db_session.expire_all()
    answer_set = db_session.get(OnboardingAnswerSet, saved["answerSetId"])
    assert (answer_set.channel, answer_set.parse_method, answer_set.status) == ("admin_edit", "manual", "confirmed")
    assert (answer_set.inbound_email_id, answer_set.submitted_by_email) == (reply.id, "director@example.org")
    assert (answer_set.based_on_answer_set_id, answer_set.reviewed_by_user_id) == (previous.id, admin)
    assert answer_set.field_meta["slot_format"] == {"source": "admin", "confidence": "high"}
    airport_row = db_session.get(OnboardingAirport, airport.id)
    assert airport_row.current_answer_set_id == answer_set.id
    assert db_session.get(OnboardingCycle, cycle.id).status == "closed"
    assert (pending_row := db_session.get(OnboardingAnswerSet, pending.id)).status == "rejected"
    assert pending_row.review_note == "replaced by a manual entry"
    reply_row = db_session.get(OnboardingInboundEmail, reply.id)
    assert (reply_row.processing_status, reply_row.kind) == ("answer_set_created", "reply")  # not parsed again
    attachments = db_session.scalars(
        select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == answer_set.id)
    ).all()
    assert {(a.source, a.question_key) for a in attachments} == {
        ("form_upload", "slot_format"),
        ("email_attachment", "slot_format"),
    }
    assert all(db_session.get(CoreFile, a.file_id).delete_after is None for a in attachments)
    assert len(accounts_of(db_session, answer_set.id)) == 1  # the kept account
    entry = db_session.scalar(select(OnboardingManualEntry).where(OnboardingManualEntry.answer_set_id == answer_set.id))
    assert entry.used_at == NOW
    change_set = db_session.scalars(
        select(CoreChangeSet).where(CoreChangeSet.related_id == answer_set.id).order_by(CoreChangeSet.id)
    ).all()[-1]
    assert (change_set.source, change_set.actor_type, change_set.actor_user_id) == ("admin_edit", "admin", admin)
    assert change_set.reason == service.AFFIRMATION

    assert_error(client.post(path, json=body), 410, "link_used")


def test_submit_rules(client: TestClient, link: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport()
    current_set(db_session, airport)
    path = link(airport)
    assert_error(client.post(path, json=payload(affirmed=False)), 422, "validation_failed")
    assert_error(client.post(path, json=payload(submittedByEmail="x@example.com")), 422, "validation_failed")
    response = client.post(path, json=payload(contacts={"aocc": [{"email": "not an email"}]}))
    assert_error(response, 422, "validation_failed")

    blank = client.post(link(data.airport()), json=payload(answers=[], contacts={}))
    response = assert_error(blank, 422, "validation_failed")
    assert response["message"] == "Please answer at least one question."  # B128

    newer_set(db_session, airport)  # someone else's answers became current
    assert_error(client.post(path, json=payload()), 409, "stale")


def test_bank_details_need_bank_access(
    client: TestClient, link: Callable, admin: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport = data.airport()
    current_set(db_session, airport)
    path = link(airport)
    new_account = {"purpose": "bank_aai_ans", "position": 2, "accountHolder": "Test Holder"}
    keep = {"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}
    assert_error(client.post(path, json=payload(bankAccounts=[keep, new_account])), 403, "forbidden")
    assert_error(client.post(path, json=payload(bankAccounts=[])), 403, "forbidden")  # removing is a change
    grant(admin, "onboarding.bank.reveal")
    response = client.post(path, json=payload(bankAccounts=[keep, new_account]))
    assert response.status_code == 201, response.text
    assert len(accounts_of(db_session, response.json()["answerSetId"])) == 2


def test_name_mismatch(
    client: TestClient, link: Callable, admin: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport = data.airport()
    current = current_set(db_session, airport, submission(accounts=[bank()]))
    account = accounts_of(db_session, current.id)[0]
    give_status(db_session, account, "name_mismatch")
    db_session.commit()
    keep = {"purpose": "bank_aai_ans", "position": 1, "keepCurrent": True}
    path = link(airport)
    response = client.post(path, json=payload(bankAccounts=[keep]))
    body = assert_error(response, 409, "mismatch_ack_required")
    assert body["details"] == [{"field": "bankAccounts.0", "message": service.MSG_MISMATCH}]
    ack = {"purpose": "bank_aai_ans", "position": 1, "reason": "The trust's name, checked by phone"}
    response = client.post(path, json=payload(bankAccounts=[keep], bankMismatchAcks=[ack]))
    assert response.status_code == 201, response.text
    [kept] = accounts_of(db_session, response.json()["answerSetId"])
    assert (kept.mismatch_ack_by_user_id, kept.mismatch_ack_reason) == (admin, ack["reason"])

    path = link(airport)  # the acknowledgement stays with the kept account
    response = client.post(path, json=payload(bankAccounts=[keep]))
    assert response.status_code == 201, response.text
    [again] = accounts_of(db_session, response.json()["answerSetId"])
    assert again.mismatch_ack_reason == ack["reason"]


# --- B90 The request the airport did not answer ----------------------------------------------------------------------


def test_awaiting_cycle(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    """Offered while it awaits the airport's answer; a link answers it, or comes from a reply, not both."""
    airport = data.airport()
    data.cycle(airport, status="closed")
    cycle = data.cycle(airport)  # 2, revalidation
    replies = f"{BASE}/airports/{airport.id}/manual-entry/replies"
    response = client.get(replies, headers=bearer(admin))
    assert response.status_code == 200, response.text
    waiting = response.json()["awaitingCycle"]
    assert (waiting["id"], waiting["cycleNumber"], waiting["purpose"]) == (cycle.id, 2, "revalidation")

    create = f"{BASE}/airports/{airport.id}/manual-entry"
    response = client.post(create, json={"cycleId": cycle.id}, headers=bearer(admin))
    assert response.status_code == 201, response.text
    entry = db_session.scalar(select(OnboardingManualEntry).where(OnboardingManualEntry.airport_id == airport.id))
    assert (entry.cycle_id, entry.inbound_email_id) == (cycle.id, None)
    reply = inbound(data, airport)
    response = client.post(create, json={"cycleId": cycle.id, "inboundEmailId": reply.id}, headers=bearer(admin))
    assert_error(response, 422, "validation_failed")
    other_cycle = data.cycle(data.airport())
    assert_error(client.post(create, json={"cycleId": other_cycle.id}, headers=bearer(admin)), 422, "validation_failed")

    data.session.get(OnboardingCycle, cycle.id).status = "answer_received"  # an answer came in by another channel
    data.commit()
    assert client.get(replies, headers=bearer(admin)).json()["awaitingCycle"] is None
    assert_error(client.post(create, json={"cycleId": cycle.id}, headers=bearer(admin)), 422, "validation_failed")


def test_submit_for_the_request(client: TestClient, link: Callable, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.cycle(airport, status="closed")
    cycle = data.cycle(airport)
    current_set(db_session, airport)
    path = link(airport, cycle=cycle)
    page = client.get(path)
    assert page.status_code == 200, page.text
    assert "For the revalidation request of 07 Oct 2026 (cycle 2)" in page.text
    response = client.post(path, json=payload(bankAccounts=[KEEP]))
    assert response.status_code == 201, response.text
    db_session.expire_all()
    answer_set = db_session.get(OnboardingAnswerSet, response.json()["answerSetId"])
    assert (answer_set.cycle_id, answer_set.inbound_email_id, answer_set.status) == (cycle.id, None, "confirmed")
    cycle_row = db_session.get(OnboardingCycle, cycle.id)
    assert (cycle_row.status, cycle_row.closing_answer_set_id) == ("closed", answer_set.id)


def test_not_from_an_email_leaves_the_cycle_open(
    client: TestClient, link: Callable, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    cycle = data.cycle(airport)
    current_set(db_session, airport)
    response = client.post(link(airport), json=payload(bankAccounts=[KEEP]))
    assert response.status_code == 201, response.text
    db_session.expire_all()
    assert db_session.get(OnboardingAnswerSet, response.json()["answerSetId"]).cycle_id is None
    cycle_row = db_session.get(OnboardingCycle, cycle.id)
    assert (cycle_row.status, cycle_row.closing_answer_set_id) == ("awaiting_answer", None)  # reminders go on


@pytest.mark.parametrize("status", ["answer_received", "cancelled"])
def test_request_closed(client: TestClient, link: Callable, data: Data, db_session: Session, status: str) -> None:
    """Refused once the cycle no longer awaits an answer after the form was opened: the page and the submission."""
    airport = data.airport()
    cycle = data.cycle(airport)
    current_set(db_session, airport)
    path = link(airport, cycle=cycle)
    row = data.session.get(OnboardingCycle, cycle.id)
    row.status = status
    if status == "cancelled":
        row.closed_at, row.cancel_reason = NOW, "test"
    data.commit()
    page = client.get(path)
    assert page.status_code == 409 and "The request is no longer waiting" in page.text
    assert_error(client.post(path, json=payload()), 409, "request_closed")
