"""Sender with answers follow-ups (PRD API §23.3 step 4c, §24.3, §24.5; B75): To the person who answered, the
airport's To recipients in CC, the request's addresses without a usable submitter, and the link of ``answerBy``.
Invented values only (example.org addresses)."""

from collections.abc import Callable

import pytest
from api.answer_data import IFSC, NUMBER, make_set
from api.conftest import COMPANY
from api.factory import Data
from fakes import FakeMailer
from sqlalchemy.orm import Session

from pyservices.core.crypto import Hmac
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingAnswerSet, OnboardingEmail
from pyservices.modules.onboarding.services import followups
from pyservices.modules.onboarding.services.emails import queue_email
from pyservices.modules.onboarding.services.mailing import load_settings

from .conftest import NOW
from .test_sender import reload, summary, written

ITEMS = [
    {
        "questionKey": "bank_aai_ans",
        "label": "4.1 Bank details for AAI & ANS charges",
        "position": 1,
        "problem": "invalid_format",
    },
]
ZOHO_URL = "https://forms.zohopublic.in/example/form/Test/formperma/abc"


@pytest.fixture(autouse=True)
def _mailing_on(data: Data) -> None:
    data.setting("mailing.enabled", True)


def followup(
    data: Data, db_session: Session, airport: OnboardingAirport, submitted_by: str | None = "answered@example.org"
) -> OnboardingEmail:
    """An approved (queued) follow-up on the airport's current confirmed set."""
    answer_set = make_set(db_session, airport)
    answer_set.status, answer_set.version_number, answer_set.submitted_by_email = "confirmed", 1, submitted_by
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = answer_set.id
    data.commit()
    settings = load_settings(db_session)
    airport = db_session.get(OnboardingAirport, airport.id)
    answer_set = db_session.get(OnboardingAnswerSet, answer_set.id)
    email = queue_email(
        db_session,
        kind="answers_followup",
        airport=airport,
        answer_set=answer_set,
        followup=followups.build_context(db_session, airport, answer_set, ITEMS, None, settings, COMPANY),
        triggered_by="admin",
        user_id="7",
        ignore_window=False,
        settings=settings,
        company=COMPANY,
        now=NOW,
    )
    email.status, email.queued_at = "queued", NOW
    db_session.commit()
    return email


def test_to_the_submitter_cc_the_airport(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    director = data.recipient(airport, email="apd@example.org")
    data.recipient(airport, designation="terminal_manager", email="tm@example.org")  # a CC recipient: not copied
    person = data.recipient(airport, email="answered@example.org", designation="other", mail_role="none")
    email = followup(data, db_session, airport)
    summary(run_sender(), sent=1)
    [outgoing] = mailer.sent
    assert (outgoing.to, outgoing.cc) == (["answered@example.org"], ["apd@example.org"])
    assert outgoing.subject == "Some of your answers need attention – Test Airport"
    assert "4.1 Bank details for AAI &amp; ANS charges, account 1" in outgoing.html
    assert "the answer is not in the expected format" in outgoing.text
    assert "reply to this email" in outgoing.text and "Update Airport Details" not in outgoing.html
    assert NUMBER not in outgoing.html and IFSC not in outgoing.html
    assert written(db_session, email) == [
        ("to", "answered@example.org", person.id),
        ("cc", "apd@example.org", director.id),
    ]
    assert reload(db_session, email).status == "sent"


def test_a_submitter_who_is_the_to_recipient_is_not_copied(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    director = data.recipient(airport, email="apd@example.org")
    email = followup(data, db_session, airport, submitted_by="APD@example.org")
    run_sender()
    [outgoing] = mailer.sent
    assert (outgoing.to, outgoing.cc) == (["apd@example.org"], [])  # the recipient's own spelling
    assert written(db_session, email) == [("to", "apd@example.org", director.id)]


@pytest.mark.parametrize("submitter", [None, "not an address", "blocked@example.org", "stranger@example.org"])
def test_without_a_usable_submitter_the_request_addresses(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, submitter: str | None
) -> None:
    airport = data.airport()
    data.recipient(airport, email="apd@example.org")
    data.recipient(airport, designation="terminal_manager", email="tm@example.org")
    data.recipient(
        airport, designation="other", email="blocked@example.org", do_not_contact=True, do_not_contact_reason="Asked"
    )
    followup(data, db_session, airport, submitted_by=submitter)
    run_sender()
    [outgoing] = mailer.sent
    assert (outgoing.to, outgoing.cc) == (["apd@example.org"], ["tm@example.org"])


@pytest.mark.parametrize("answer_by", ["link", "zoho"])
def test_the_button_of_answer_by(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session, test_hmac: Hmac, answer_by: str
) -> None:
    data.setting("template.active", answer_by)
    data.setting("zoho_forms.form_url", ZOHO_URL)
    airport = data.airport()
    data.recipient(airport)
    email = followup(data, db_session, airport)
    run_sender()
    [outgoing] = mailer.sent
    assert "Update Airport Details" in outgoing.html
    if answer_by == "link":
        form_token = test_hmac.email_token(email.id, "form")
        assert f"/api/v1/onboarding/public/forms/{form_token}" in outgoing.html
        assert "zohopublic" not in outgoing.html
    else:
        reply_token = test_hmac.email_token(email.id, "reply")
        assert f"{ZOHO_URL}?ref={reply_token}" in outgoing.html


def test_withdrawn_when_newer_answers_were_confirmed(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    email = followup(data, db_session, airport)
    newer = make_set(db_session, airport)
    newer.status, newer.version_number = "confirmed", 2
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = newer.id
    data.commit()
    summary(run_sender(), failed=1)
    assert mailer.attempts == []
    email = reload(db_session, email)
    assert (email.status, email.last_error) == ("failed", "withdrawn: answers replaced")


def test_withdrawn_when_the_submitter_became_unusable(
    run_sender: Callable, mailer: FakeMailer, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    person = data.recipient(airport, email="answered@example.org", designation="other", mail_role="none")
    email = followup(data, db_session, airport)
    person.do_not_contact, person.do_not_contact_reason = True, "Asked"
    data.commit()
    summary(run_sender(), failed=1)
    assert mailer.attempts == []
    assert reload(db_session, email).last_error == "withdrawn: recipients changed"
