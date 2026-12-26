"""Follow-ups on answers (PRD API §11.10-§11.13, §24.5, B75): draft on the airport's current confirmed set, list,
approve, discard, the rules and errors, the history rows and the preview. Invented values only (example.org
addresses)."""

import re
from collections.abc import Callable

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingAnswerSet, OnboardingEmail

from .answer_data import IFSC, NOW, NUMBER, make_set
from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers
from .test_bank import DETAIL_KEYS, change_sets, field_changes, new_change_sets
from .test_mailing import EMAIL_ITEM_KEYS

BASE = "/api/v1/onboarding"
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
ITEMS = [
    {"questionKey": "bank_aai_ans", "position": 1, "problem": "invalid_format"},
    {"questionKey": "slot_request_emails", "problem": "not_answered"},
]


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def current_set(
    data: Data, db_session: Session, airport: OnboardingAirport, submitted_by: str | None = "answered@example.org"
) -> OnboardingAnswerSet:
    """A set made the airport's current confirmed answers."""
    answer_set = make_set(db_session, airport)
    answer_set.status, answer_set.version_number, answer_set.submitted_by_email = "confirmed", 1, submitted_by
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = answer_set.id
    data.commit()
    return answer_set


def draft(client: TestClient, user: str, answer_set_id: str, **body):
    return client.post(
        f"{BASE}/answer-sets/{answer_set_id}/followups", json={"items": ITEMS} | body, headers=bearer(user)
    )


def drafted_email(db_session: Session, email_id: str) -> OnboardingEmail:
    db_session.expire_all()
    return db_session.get(OnboardingEmail, email_id)


# --- §11.10 draft --------------------------------------------------------------------------------------------------


def test_draft_waits_for_approval(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport(name="Follow-up Airport")
    data.recipient(airport, name="Airport Director One")
    answer_set = current_set(data, db_session, airport)
    before = len(change_sets(db_session, airport.id))
    response = draft(client, admin, answer_set.id, note="  Please check the IFSC code.  ", reason="IFSC dropped")
    assert response.status_code == 201, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert (body["kind"], body["status"], body["cycleId"], body["answerSetId"]) == (
        "answers_followup",
        "awaiting_approval",
        None,
        answer_set.id,
    )
    assert (body["templateKey"], body["templateVersion"]) == ("answers_followup", "2")  # B98 (1: B75)
    assert body["subject"] == "Some of your answers need attention – Follow-up Airport"
    assert body["triggeredBy"]["type"] == "admin" and body["addresses"] == []  # written at send time
    email = drafted_email(db_session, body["id"])
    assert email.queued_at is None and email.settings_snapshot["ignoreWindow"] is False
    context = email.render_context
    assert context["items"] == [
        {
            "questionKey": "bank_aai_ans",
            "label": "4.1 Bank details for AAI & ANS charges",
            "position": 1,
            "problem": "invalid_format",
        },
        {
            "questionKey": "slot_request_emails",
            "label": "1.2 Slot request email ID(s)",
            "position": None,
            "problem": "not_answered",
        },
    ]
    assert (context["note"], context["answerBy"], context["recipientName"]) == (
        "Please check the IFSC code.",
        "reply",
        "Airport Director One",  # the person who answered is no recipient: greeted as a request
    )
    assert "zohoFormUrl" not in context
    text = str(context)
    assert NUMBER not in text and IFSC not in text and "answered@example.org" not in text  # no value, no address
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert (change_set.source, change_set.reason) == ("admin_edit", "IFSC dropped")
    [row] = field_changes(db_session, change_set.id)
    assert (row.entity_type, row.entity_id, row.action, row.field) == ("onboarding_emails", email.id, "added", None)


def test_draft_greets_a_named_recipient_and_links_zoho(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    data.setting("template.active", "zoho")
    data.setting("zoho_forms.form_url", "https://forms.zohopublic.in/example/form/Test/formperma/abc")
    airport = data.airport()
    data.recipient(airport, name="Duty Officer", email="Answered@Example.org", designation="other", mail_role="none")
    answer_set = current_set(data, db_session, airport)
    response = draft(client, admin, answer_set.id)
    assert response.status_code == 201, response.text
    context = drafted_email(db_session, response.json()["id"]).render_context
    assert (context["recipientName"], context["answerBy"]) == ("Duty Officer", "zoho")
    assert context["zohoFormUrl"] == "https://forms.zohopublic.in/example/form/Test/formperma/abc"
    assert context["note"] is None


def test_draft_without_a_submitter_greets_as_a_request(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport, name="Airport Director One")
    answer_set = current_set(data, db_session, airport, submitted_by=None)
    response = draft(client, admin, answer_set.id)
    context = drafted_email(db_session, response.json()["id"]).render_context
    assert context["recipientName"] == "Airport Director One"


def test_draft_greets_an_unnamed_recipient_as_sir_or_madam(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport, name="Airport Director One")
    data.recipient(airport, name=None, email="answered@example.org", designation="other", mail_role="none")
    answer_set = current_set(data, db_session, airport)
    context = drafted_email(db_session, draft(client, admin, answer_set.id).json()["id"]).render_context
    assert (context["recipientName"], context["toSubmitter"]) == ("Sir/Madam", True)


@pytest.mark.parametrize("state", ["needs_review", "rejected", "not_current"])
def test_draft_only_on_the_current_confirmed_set(
    client: TestClient, admin: str, data: Data, db_session: Session, state: str
) -> None:
    airport = data.airport()
    answer_set = current_set(data, db_session, airport)
    if state == "not_current":
        newer = make_set(db_session, airport)
        newer.status, newer.version_number = "confirmed", 2
        db_session.get(OnboardingAirport, airport.id).current_answer_set_id = newer.id
    else:
        answer_set.status, answer_set.version_number = state, None
        answer_set.review_note = "test" if state == "rejected" else None
    data.commit()
    assert_error(draft(client, admin, answer_set.id), 409, "wrong_state")


def test_draft_errors(client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable) -> None:
    airport = data.airport()
    answer_set = current_set(data, db_session, airport)
    missing = client.post(f"{BASE}/answer-sets/{MISSING_ID}/followups", json={"items": ITEMS}, headers=bearer(admin))
    assert_error(missing, 404, "not_found")
    assert draft(client, admin, answer_set.id).status_code == 201
    assert_error(draft(client, admin, answer_set.id), 409, "followup_pending")
    grant(admin, "onboarding.answers.review", False)
    assert_error(draft(client, admin, answer_set.id), 403, "forbidden")


@pytest.mark.parametrize(
    ("items", "field"),
    [
        ([], "items"),
        ([{"questionKey": "no_such_question", "problem": "unclear"}], "items.0.questionKey"),
        ([{"questionKey": "ppr_mandatory", "position": 1, "problem": "unclear"}], "items.0.position"),
        ([{"questionKey": "bank_aai_ans", "position": 4, "problem": "unclear"}], "items.0.position"),
        (
            [
                {"questionKey": "other_agency_fees", "position": 2, "problem": "unclear"},
                {"questionKey": "other_agency_fees", "position": 2, "problem": "not_answered"},
            ],
            "items.1",
        ),
        ([{"questionKey": "ppr_mandatory", "problem": "wrong"}], None),
    ],
)
def test_draft_rules(
    client: TestClient, admin: str, data: Data, db_session: Session, items: list, field: str | None
) -> None:
    answer_set = current_set(data, db_session, data.airport())
    response = client.post(
        f"{BASE}/answer-sets/{answer_set.id}/followups", json={"items": items}, headers=bearer(admin)
    )
    assert_error(response, 422, "validation_failed")
    if field is not None and field != "items":
        assert [detail["field"] for detail in response.json()["details"]] == [field]
    assert "no_such_question" not in response.text  # the input is never echoed


def test_draft_note_limit(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    answer_set = current_set(data, db_session, data.airport())
    assert_error(draft(client, admin, answer_set.id, note="x" * 501), 422, "validation_failed")
    assert draft(client, admin, answer_set.id, note="x" * 500).status_code == 201


def test_draft_needs_the_zoho_link(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    data.setting("template.active", "zoho")
    answer_set = current_set(data, db_session, data.airport())
    assert_error(draft(client, admin, answer_set.id), 409, "zoho_form_url_missing")


# --- §11.11 list ---------------------------------------------------------------------------------------------------


def test_list_newest_first(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport, email="apd@example.org")
    data.recipient(airport, email="answered@example.org", designation="other", mail_role="none")
    answer_set = current_set(data, db_session, airport)
    first = draft(client, admin, answer_set.id).json()
    assert discard(client, admin, first["id"], first["lockVersion"]).status_code == 200
    second = draft(client, admin, answer_set.id).json()
    response = client.get(f"{BASE}/answer-sets/{answer_set.id}/followups", headers=bearer(admin))
    assert response.status_code == 200, response.text
    items = response.json()["items"]
    assert {item["id"] for item in items} == {first["id"], second["id"]}
    assert all(set(item) == EMAIL_ITEM_KEYS | {"plannedAddresses"} for item in items)
    assert {item["id"]: item["status"] for item in items} == {
        first["id"]: "discarded",
        second["id"]: "awaiting_approval",
    }
    planned = {item["id"]: item["plannedAddresses"] for item in items}
    assert planned == {first["id"]: None, second["id"]: {"to": ["answered@example.org"], "cc": ["apd@example.org"]}}


# --- §11.12 approve, §11.13 discard ----------------------------------------------------------------------------------


def approve(client: TestClient, user: str, email_id: str, lock_version: int):
    return client.post(f"{BASE}/followups/{email_id}/approve", json={"lockVersion": lock_version}, headers=bearer(user))


def discard(client: TestClient, user: str, email_id: str, lock_version: int, reason: str = "Fixed by phone"):
    body = {"lockVersion": lock_version, "reason": reason}
    return client.post(f"{BASE}/followups/{email_id}/discard", json=body, headers=bearer(user))


def test_approve_queues_it(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport)
    answer_set = current_set(data, db_session, airport)
    drafted = draft(client, admin, answer_set.id).json()
    before = len(change_sets(db_session, airport.id))
    response = approve(client, admin, drafted["id"], drafted["lockVersion"])
    assert response.status_code == 202, response.text
    assert response.json() == {"emailId": drafted["id"]}
    email = drafted_email(db_session, drafted["id"])
    assert (email.status, email.queued_at, email.approved_by_user_id, email.approved_at) == ("queued", NOW, admin, NOW)
    assert email.settings_snapshot["ignoreWindow"] is True  # B122
    [change_set] = new_change_sets(db_session, airport.id, before)
    assert [row.field for row in field_changes(db_session, change_set.id)] == [
        "status",
        "queued_at",
        "approved_by_user_id",
        "approved_at",
    ]


@pytest.mark.parametrize(
    "case", ["deleted", "not_contactable", "no_address", "submitter_do_not_contact", "submitter_no_recipient"]
)
def test_approve_not_mailable(client: TestClient, admin: str, data: Data, db_session: Session, case: str) -> None:
    airport = data.airport()
    submitter = None if case == "no_address" else "answered@example.org"
    if case == "submitter_do_not_contact":
        data.recipient(airport, email="answered@example.org", do_not_contact=True, do_not_contact_reason="Asked")
    answer_set = current_set(data, db_session, airport, submitted_by=submitter)
    drafted = draft(client, admin, answer_set.id).json()
    row = db_session.get(OnboardingAirport, airport.id)
    if case == "deleted":
        row.deleted_at = NOW
    elif case == "not_contactable":
        row.email_contactable, row.not_contactable_reason = False, "Mailbox closed"
    data.commit()
    assert_error(approve(client, admin, drafted["id"], drafted["lockVersion"]), 409, "not_mailable")
    assert drafted_email(db_session, drafted["id"]).status == "awaiting_approval"


def test_approve_with_only_the_airport_recipients(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    answer_set = current_set(data, db_session, airport, submitted_by=None)
    drafted = draft(client, admin, answer_set.id).json()
    assert approve(client, admin, drafted["id"], drafted["lockVersion"]).status_code == 202


def test_approve_and_discard_errors(
    client: TestClient, admin: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport = data.airport()
    answer_set = current_set(data, db_session, airport)
    drafted = draft(client, admin, answer_set.id).json()
    other = data.email(airport, data.cycle(airport))
    assert_error(approve(client, admin, other.id, other.lock_version), 404, "not_found")
    assert_error(discard(client, admin, other.id, other.lock_version), 404, "not_found")
    assert_error(approve(client, admin, drafted["id"], 9), 409, "stale")
    assert_error(discard(client, admin, drafted["id"], drafted["lockVersion"], reason=""), 422, "validation_failed")
    response = discard(client, admin, drafted["id"], drafted["lockVersion"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["discardReason"], body["discardedBy"]["userId"]) == (
        "discarded",
        "Fixed by phone",
        admin,
    )
    assert_error(approve(client, admin, drafted["id"], body["lockVersion"]), 409, "wrong_state")
    assert_error(discard(client, admin, drafted["id"], body["lockVersion"]), 409, "wrong_state")
    again = draft(client, admin, answer_set.id).json()
    grant(admin, "onboarding.answers.review", False)
    assert_error(approve(client, admin, again["id"], again["lockVersion"]), 403, "forbidden")


# --- §10.3 preview -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("answer_by", ["reply", "link", "zoho"])
def test_preview(client: TestClient, admin: str, data: Data, db_session: Session, answer_by: str) -> None:
    data.setting("template.active", answer_by)
    data.setting("zoho_forms.form_url", "https://forms.zohopublic.in/example/form/Test/formperma/abc")
    answer_set = current_set(data, db_session, data.airport(name="Preview Airport"))
    drafted = draft(client, admin, answer_set.id, note="Please check the IFSC code.").json()
    html = client.get(f"{BASE}/emails/{drafted['id']}/preview", headers=bearer(admin))
    text = client.get(f"{BASE}/emails/{drafted['id']}/preview?format=text", headers=bearer(admin))
    assert html.status_code == 200 and text.status_code == 200, html.text
    for body in (html.text, text.text):
        assert "Preview Airport" in body
        assert "4.1 Bank details for AAI &amp; ANS charges" in body or "4.1 Bank details for AAI & ANS charges" in body
        assert "the answer is not in the expected format" in body and "we did not receive an answer" in body
        assert "Please check the IFSC code." in body
        assert "zohopublic" not in body  # the link is never shown in a preview
    if answer_by == "reply":
        assert "Update Airport Details" not in html.text and "reply to this email" in text.text
    else:
        assert "Update Airport Details" in html.text and "https://••••" in html.text
    paragraphs = re.findall(r'<p class="p"[^>]*>', html.text)  # B98: justified from version 2
    assert paragraphs and all("text-align: justify" in tag for tag in paragraphs)


def test_approve_refuses_after_newer_answers(client: TestClient, admin: str, data: Data, db_session: Session) -> None:
    """A follow-up drafted on answers that were replaced by newer confirmed ones asks about old answers: refused."""
    airport = data.airport()
    answer_set = current_set(data, db_session, airport)
    drafted = draft(client, admin, answer_set.id).json()
    newer = make_set(db_session, airport)
    newer.status, newer.version_number = "confirmed", 2
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = newer.id
    data.commit()
    response = approve(client, admin, drafted["id"], drafted["lockVersion"])
    assert_error(response, 409, "wrong_state")
    assert "Newer answers" in response.json()["message"]
    assert discard(client, admin, drafted["id"], drafted["lockVersion"]).status_code == 200  # it can still be dropped


@pytest.mark.parametrize("note", ["IFSC is ABCD0123456", "account 1234 5678 90", "acc 123-456-789"])
def test_draft_refuses_bank_details_in_the_note(
    client: TestClient, admin: str, data: Data, db_session: Session, note: str
) -> None:
    answer_set = current_set(data, db_session, data.airport())
    response = draft(client, admin, answer_set.id, note=note)
    assert_error(response, 422, "validation_failed")
    assert "ABCD0123456" not in response.text and "1234" not in response.text  # never echoed


def test_draft_records_whether_it_goes_to_the_submitter(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    data.recipient(airport, email="answered@example.org", designation="other", mail_role="none")
    with_submitter = current_set(data, db_session, airport)
    context = drafted_email(db_session, draft(client, admin, with_submitter.id).json()["id"]).render_context
    assert context["toSubmitter"] is True
    unknown = data.airport()
    data.recipient(unknown)
    no_recipient = current_set(data, db_session, unknown)  # answered@example.org is no recipient of this airport
    context = drafted_email(db_session, draft(client, admin, no_recipient.id).json()["id"]).render_context
    assert context["toSubmitter"] is False
    other = data.airport()
    data.recipient(other)
    without = current_set(data, db_session, other, submitted_by=None)
    context = drafted_email(db_session, draft(client, admin, without.id).json()["id"]).render_context
    assert context["toSubmitter"] is False


def test_approve_refuses_when_the_submitter_became_unusable(
    client: TestClient, admin: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    person = data.recipient(airport, email="answered@example.org", designation="other", mail_role="none")
    answer_set = current_set(data, db_session, airport)
    drafted = draft(client, admin, answer_set.id).json()
    person.do_not_contact, person.do_not_contact_reason = True, "Asked"
    data.commit()
    response = approve(client, admin, drafted["id"], drafted["lockVersion"])
    assert_error(response, 409, "wrong_state")
    assert "can no longer be emailed" in response.json()["message"]
