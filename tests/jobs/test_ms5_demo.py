"""The MS5 demo, end to end (PRD API §27): the scheduler and the sender deliver a request to the file mailbox; the
airport's reply (an ``.eml`` fixture addressed to the request's ``+onb-`` Reply-To) is served by ``FakeImap``, fetched,
matched by its token, parsed, and becomes a ``needs_review`` answer set on the airport's cycle (cycle
``answer_received``), visible through ``GET /replies/{id}`` (§14.2)."""

from collections.abc import Callable
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

from api.conftest import (  # noqa: F401 - fixtures (view_default: the admin's `view`, B44)
    admin,
    client,
    db_app,
    make_db_app,
    session_calls,
    stand_in_directory,
    view_default,
)
from api.factory import Data
from fakes import FakeImap
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.config import Settings
from pyservices.core.mailer import FileMailer
from pyservices.modules.onboarding.models import (
    OnboardingAnswer,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
)

from .conftest import ALL_MAIL, NOW, SENDER_ADDRESS

FIXTURE = Path(__file__).parent / "replies" / "reply_demo.eml"


def test_ms5_demo(
    run_scheduler: Callable,
    run_sender: Callable,
    run_inbox: Callable,
    imap: FakeImap,
    data: Data,
    db_session: Session,
    app_settings: Settings,
    client: TestClient,  # noqa: F811
    admin: str,  # noqa: F811
) -> None:
    from api.conftest import bearer

    # MS4: the request goes out to the file mailbox.
    mailer = FileMailer(directory=app_settings.mail_file_dir, from_address=SENDER_ADDRESS)
    data.setting("mailing.enabled", True)
    airport = data.airport(name="First Test Airport")
    data.recipient(airport, name="Ms Director", email="director@first.example.com")
    assert run_scheduler().summary["cyclesStarted"] == 1
    assert run_sender(mailer).summary["sent"] == 1
    [request] = db_session.scalars(select(OnboardingEmail).where(OnboardingEmail.airport_id == airport.id)).all()
    sent = message_from_bytes(mailer.path_for(request.message_id).read_bytes(), policy=default_policy)
    reply_to = sent["Reply-To"]
    assert "+onb-" in reply_to

    # MS5: the airport replies to the +onb- address; the inbox reader fetches, matches, parses.
    raw = FIXTURE.read_text(encoding="utf-8").format(reply_to=reply_to, subject=sent["Subject"])
    imap.add(ALL_MAIL, raw.replace("\n", "\r\n").encode("utf-8"), on=NOW)
    run = run_inbox()
    assert run.status == "succeeded", run.error
    assert (run.summary["messagesStored"], run.summary["answerSetsCreated"]) == (1, 1)

    reply = db_session.scalars(select(OnboardingInboundEmail)).one()
    assert (reply.kind, reply.match_status, reply.matched_by) == ("reply", "matched", "token")
    assert (reply.matched_airport_id, reply.matched_email_id) == (airport.id, request.id)
    assert reply.processing_status == "answer_set_created"
    answer_set = db_session.scalars(select(OnboardingAnswerSet)).one()
    assert (answer_set.status, answer_set.airport_id, answer_set.cycle_id) == (
        "needs_review",
        airport.id,
        request.cycle_id,
    )
    assert (answer_set.inbound_email_id, answer_set.email_id) == (reply.id, request.id)
    assert db_session.get(OnboardingCycle, request.cycle_id).status == "answer_received"
    answers = db_session.get(OnboardingAnswer, answer_set.id)
    assert (answers.slot_format, answers.ppr_mandatory, answers.atc_satco_not_applicable) == (True, False, True)
    assert (answers.catering_none_available, answers.mro_none_available) == (True, True)
    [attachment] = db_session.scalars(select(OnboardingAttachment)).all()
    assert attachment.answer_set_id == answer_set.id

    # Visible through §14.2.
    response = client.get(f"/api/v1/onboarding/replies/{reply.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["matchStatus"], body["matchedBy"], body["processingStatus"]) == (
        "matched",
        "token",
        "answer_set_created",
    )
    assert body["airport"]["id"] == airport.id and body["answerSetId"] == answer_set.id
    assert body["answerSets"][0] == {
        "id": answer_set.id,
        "status": "needs_review",
        "createdAt": body["answerSets"][0]["createdAt"],
    }
    assert body["toAddresses"] == [reply_to.split("+onb-")[0] + "+onb-••••@" + reply_to.split("@")[1]]
    assert body["attachmentCount"] == 1 and body["rulesFieldsFound"] == 12
