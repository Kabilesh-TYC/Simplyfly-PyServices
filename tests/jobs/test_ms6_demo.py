"""The MS6 demo, end to end (PRD API §27): the airport's answers v1 exist (an admin edit, §11.9); a new cycle sends a
request to the file mailbox, the airport's reply (an ``.eml`` fixture) becomes a ``needs_review`` set (MS5), and a
reviewer confirms it (§11.5). The airport's next request is scheduled 60 days after the confirmation, and the airport
timeline (§15.2, §15.3) shows the field differences old → new."""

from collections.abc import Callable
from datetime import timedelta
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

from api.conftest import (  # noqa: F401 - fixtures (view_default: the admin's `view`, B44)
    admin,
    boss,
    client,
    confirm_superadmin,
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
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingCycle,
    OnboardingEmail,
)

from .conftest import ALL_MAIL, NOW, SENDER_ADDRESS

FIXTURE = Path(__file__).parent / "replies" / "reply_demo.eml"
BASE = "/api/v1/onboarding"


def test_ms6_demo(
    run_sender: Callable,
    run_inbox: Callable,
    imap: FakeImap,
    data: Data,
    db_session: Session,
    app_settings: Settings,
    client: TestClient,  # noqa: F811
    admin: str,  # noqa: F811
    boss: str,  # noqa: F811
) -> None:
    from api.conftest import bearer

    data.setting("mailing.enabled", True)
    airport = data.airport(name="First Test Airport")
    data.recipient(airport, name="Ms Director", email="director@first.example.com")

    # Answers v1: an admin edit (§11.9) says PPR is mandatory and 2.2 has no restriction.
    v1 = client.post(
        f"{BASE}/airports/{airport.id}/answer-sets",
        json={
            "basedOnAnswerSetId": None,
            "answers": [
                {"questionKey": "ppr_mandatory", "value": True},
                {"questionKey": "landing_parking_restrictions", "value": "No restrictions."},
            ],
            "reason": "Answers taken by phone",
        },
        headers=bearer(boss),
    )
    assert v1.status_code == 201, v1.text
    assert v1.json()["versionNumber"] == 1

    # A new cycle now (§9.6): the request goes out to the file mailbox (MS4) and the reply comes back (MS5).
    started = client.post(f"{BASE}/airports/{airport.id}/cycles", json={"reason": "Revalidate"}, headers=bearer(boss))
    assert started.status_code == 202, started.text
    mailer = FileMailer(directory=app_settings.mail_file_dir, from_address=SENDER_ADDRESS)
    assert run_sender(mailer).summary["sent"] == 1
    request = db_session.get(OnboardingEmail, started.json()["emailId"])
    sent = message_from_bytes(mailer.path_for(request.message_id).read_bytes(), policy=default_policy)
    raw = FIXTURE.read_text(encoding="utf-8").format(reply_to=sent["Reply-To"], subject=sent["Subject"])
    imap.add(ALL_MAIL, raw.replace("\n", "\r\n").encode("utf-8"), on=NOW)
    assert run_inbox().summary["answerSetsCreated"] == 1
    answer_set = db_session.scalars(
        select(OnboardingAnswerSet).where(OnboardingAnswerSet.status == "needs_review")
    ).one()
    assert answer_set.based_on_answer_set_id == v1.json()["id"]

    # MS6: the reviewer sees the comparison and confirms.
    detail = client.get(f"{BASE}/answer-sets/{answer_set.id}", headers=bearer(admin))
    assert detail.status_code == 200, detail.text
    ppr = next(item for item in detail.json()["comparison"]["answers"] if item["questionKey"] == "ppr_mandatory")
    assert (ppr["current"], ppr["received"], ppr["changed"]) == (True, False, True)
    confirmed = client.post(
        f"{BASE}/answer-sets/{answer_set.id}/confirm",
        json={"lockVersion": detail.json()["lockVersion"]},
        headers=bearer(admin),
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (confirmed.json()["status"], confirmed.json()["versionNumber"]) == ("confirmed", 2)

    # The next request: 60 days after the confirmation.
    db_session.expire_all()
    stored = db_session.get(OnboardingAirport, airport.id)
    assert (stored.current_answer_set_id, stored.last_confirmed_at) == (answer_set.id, NOW)
    assert db_session.get(OnboardingCycle, request.cycle_id).status == "closed"
    mailing = data.mailing(airport)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (NOW + timedelta(days=60), "request")

    # The airport timeline shows the field differences, old → new.
    timeline = client.get(f"{BASE}/airports/{airport.id}/timeline", headers=bearer(admin))
    assert timeline.status_code == 200, timeline.text
    entry = next(item for item in timeline.json()["items"] if item["source"] == "review_confirmed")
    assert entry["actor"]["userId"] == admin and entry["timeline"]["label"] == airport.icao_code
    detail = client.get(f"{BASE}/change-sets/{entry['id']}", headers=bearer(admin)).json()
    differences = {
        change["field"]: change
        for change in detail["fieldChanges"]
        if change["entityLabel"] == f"{airport.icao_code}: answers v2"
    }
    assert (differences["answers.ppr_mandatory"]["oldValue"], differences["answers.ppr_mandatory"]["newValue"]) == (
        True,
        False,
    )
    restrictions = differences["answers.landing_parking_restrictions"]
    assert (restrictions["oldValue"], restrictions["newValue"]) == ("No restrictions.", "Maximum parking 48 hours.")
    slot_email = differences["contacts.slot_request.1.email"]  # sensitive: masked, the value only in secrets
    assert (slot_email["isSensitive"], slot_email["oldValue"], slot_email["newValue"]) == (
        True,
        None,
        "s•••@first.example.com",
    )
    assert differences["bank.bank_aai_ans.1.account_number"]["newValue"] == "••••7890"
