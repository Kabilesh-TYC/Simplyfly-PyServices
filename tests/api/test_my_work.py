"""§15.1a what the signed-in person did (PRD API §15, B127): the four groups, what each action is called, the record it
opens, the period and who sees it. The actions run through their own endpoints, so a change in what they record fails
here."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.modules.onboarding.models import OnboardingAnswerSet, OnboardingEmail

from .answer_data import make_set
from .conftest import bearer
from .factory import Data, recorder
from .test_airports import assert_error
from .test_files import attach, inbound
from .test_queueing import mailable, remind, start

BASE = "/api/v1/onboarding"
START = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata


@pytest.fixture(autouse=True)
def _ticking(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every read of the clock is a second later, so the actions keep their order."""
    ticks = iter(range(1_000_000))
    monkeypatch.setattr(clock, "utcnow", lambda: START + timedelta(seconds=next(ticks)))


def mine(client: TestClient, user: str, **params) -> dict[str, list[dict]]:
    response = client.get(f"{BASE}/history/mine", params=params, headers=bearer(user))
    assert response.status_code == 200, response.text
    groups = response.json()["groups"]
    assert [group["key"] for group in groups] == ["review", "emails", "replies", "airports"]
    assert all(group["total"] == len(group["items"]) for group in groups)
    return {group["key"]: group["items"] for group in groups}


def whats(items: list[dict]) -> list[str]:
    return [item["what"] for item in items]


def test_reviews(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VAMA", name="My Work Airport")
    first, second = make_set(db_session, airport), make_set(db_session, airport)
    url = f"{BASE}/answer-sets"
    assert (
        client.get(f"{BASE}/history/mine", headers=bearer(boss)).json()["groups"][0]["total"] == 0
    )  # not the airport's
    patch = {"lockVersion": first.lock_version, "answers": [{"questionKey": "ppr_mandatory", "value": True}]}
    assert client.patch(f"{url}/{first.id}", json=patch, headers=bearer(boss)).status_code == 200
    db_session.expire_all()
    body = {"lockVersion": db_session.get(OnboardingAnswerSet, first.id).lock_version}
    assert client.post(f"{url}/{first.id}/confirm", json=body, headers=bearer(boss)).status_code == 200
    body = {"lockVersion": second.lock_version, "reviewNote": "Same answers"}
    assert client.post(f"{url}/{second.id}/reject", json=body, headers=bearer(boss)).status_code == 200

    groups = mine(client, boss)
    rejected, confirmed, corrected = groups["review"]
    assert whats(groups["review"]) == ["answers_rejected", "answers_confirmed", "answers_corrected"]
    assert (rejected["reason"], rejected["target"]) == ("Same answers", {"type": "answer_set", "id": second.id})
    assert (confirmed["number"], confirmed["target"]["id"], corrected["target"]["id"]) == (1, first.id, first.id)
    assert confirmed["airport"] == {"id": airport.id, "icaoCode": "VAMA", "name": "My Work Airport"}
    assert (
        groups["emails"] == groups["replies"] == groups["airports"] == []
    )  # the closed request is not a row of its own


def test_emails(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    data.setting("mailing.enabled", True)
    airport = mailable(data)
    assert start(client, boss, airport).status_code == 202
    email = db_session.scalars(select(OnboardingEmail).where(OnboardingEmail.airport_id == airport.id)).one()
    email.status, email.sent_at, email.sending_started_at = "sent", START, START
    data.commit()
    assert remind(client, boss, airport).status_code == 202
    reminder = db_session.scalars(select(OnboardingEmail).where(OnboardingEmail.kind == "reminder")).one()
    reminder.status, reminder.failed_at = "failed", START
    data.commit()
    body = {"lockVersion": reminder.lock_version, "reason": "Try again"}
    response = client.post(f"{BASE}/emails/{reminder.id}/requeue", json=body, headers=bearer(boss))
    assert response.status_code in (200, 202), response.text
    cycles = client.get(f"{BASE}/airports/{airport.id}/cycles", headers=bearer(boss)).json()["items"]
    body = {"reason": "Not now", "lockVersion": cycles[0]["lockVersion"]}
    response = client.post(f"{BASE}/cycles/{cycles[0]['id']}/cancel", json=body, headers=bearer(boss))
    assert response.status_code == 200, response.text

    items = mine(client, boss)["emails"]
    assert whats(items) == ["request_cancelled", "email_resent", "reminder_sent", "request_started"]
    assert (items[3]["number"], items[3]["reason"]) == (1, "Ask now")
    assert items[3]["target"] == {"type": "email", "id": email.id}
    assert items[1]["target"] == items[2]["target"] == {"type": "email", "id": reminder.id}
    assert items[0]["target"] == {"type": "airport", "id": airport.id}


def test_replies(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport()
    ignored, matched = inbound(data, None), inbound(data, None)
    body = {"reason": "Old mail", "lockVersion": ignored.lock_version}
    response = client.post(f"{BASE}/replies/{ignored.id}/ignore", json=body, headers=bearer(boss))
    assert response.status_code == 200, response.text
    body = {"airportId": airport.id, "emailId": None, "reason": "Theirs", "lockVersion": matched.lock_version}
    response = client.post(f"{BASE}/replies/{matched.id}/assign", json=body, headers=bearer(boss))
    assert response.status_code == 202, response.text

    second, first = mine(client, boss)["replies"]
    assert (first["what"], first["reason"], first["airport"]) == ("reply_ignored", "Old mail", None)
    assert first["target"] == {"type": "inbound_email", "id": ignored.id}
    assert (second["what"], second["airport"]["id"]) == ("reply_matched", airport.id)


def test_file_put_under_a_question(client: TestClient, boss: str, data: Data, store: Callable) -> None:
    """The row opens the answers, also when the file already belonged to them (only its question is recorded then)."""
    airport = data.airport()
    reply = inbound(data, airport)
    answer_set = data.answer_set(airport, inbound_email_id=reply.id)
    from_reply = attach(data, store(), reply=reply)
    form = data.answer_set(airport, channel="hosted_form", parse_method="form")
    from_form = attach(data, store(), answer_set=form)

    def assign(attachment_id: str, set_id: str, question: str | None, version: int) -> None:
        body = {"answerSetId": set_id, "questionKey": question, "lockVersion": version}
        response = client.post(f"{BASE}/attachments/{attachment_id}/assign", json=body, headers=bearer(boss))
        assert response.status_code == 200, response.text

    assign(from_reply.id, answer_set.id, "slot_format", 1)
    assign(from_reply.id, answer_set.id, None, 2)
    assign(from_form.id, form.id, "slot_format", 1)

    items = mine(client, boss)["review"]
    assert whats(items) == ["file_assigned"] * 3
    assert [item["target"] for item in items] == [
        {"type": "answer_set", "id": set_id} for set_id in (form.id, answer_set.id, answer_set.id)
    ]


def test_airports_and_contacts(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VAMB")

    def call(method: str, path: str, **body) -> dict:
        response = client.request(method, f"{BASE}/{path}", json=body, headers=bearer(boss))
        assert response.status_code in (200, 201), response.text
        return response.json()

    def version(part: str | None = None) -> int:
        view = client.get(f"{BASE}/airports/{airport.id}", headers=bearer(boss)).json()
        return (view[part] if part else view)["lockVersion"]

    path = f"airports/{airport.id}"
    call("PATCH", path, city="Mumbai", lockVersion=version())
    contact = call("POST", f"{path}/recipients", designation="apd", email="new.director@example.org")
    edited = call("PATCH", f"recipients/{contact['id']}", name="Ms Director", lockVersion=contact["lockVersion"])
    call("POST", f"recipients/{contact['id']}/delete", reason="Left", lockVersion=edited["lockVersion"])
    call("POST", f"{path}/mailing/pause", until=None, reason="Holiday", lockVersion=version("mailing"))
    call("POST", f"{path}/mailing/resume", lockVersion=version("mailing"))
    call("PATCH", f"{path}/mailing", intervalDaysOverride=90, lockVersion=version("mailing"))
    call("POST", f"{path}/delete", reason="Closed", lockVersion=version())
    call("POST", f"{path}/restore", reason="Open again", lockVersion=version())

    items = mine(client, boss)["airports"]
    assert whats(items)[::-1] == [
        "airport_changed",
        "contact_added",
        "contact_changed",
        "contact_deleted",
        "mailing_paused",
        "mailing_resumed",
        "mailing_changed",
        "airport_deleted",
        "airport_restored",
    ]
    assert {(item["target"]["type"], item["target"]["id"]) for item in items} == {("airport", airport.id)}
    assert "new.director" not in str(items)  # no address


def test_recorded_shapes(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    """The actions with no short way through an endpoint, as their services record them."""
    actor = Actor(type="admin", user_id=boss, name="Mira Sen", email="mira.sen@example.org", role="superadmin")
    airport = data.airport()
    set_id, email_id, import_id = new_id(), new_id(), new_id()

    def edit(**values) -> ChangeRecorder:
        return recorder(db_session, actor, airport.id, **values)

    entered = edit(related=("answer_set", set_id), reason="I entered these answers")
    entered.added("onboarding_answer_sets", set_id, "x", {"answers.ppr_mandatory": True})
    entered.changed("onboarding_answer_sets", set_id, "x", "version_number", None, 3)
    checked = edit(related=("bank_validation", new_id()))
    checked.changed("onboarding_answer_sets", set_id, "x", "bank_status.bank_aai_ans.1", "pending", "valid")
    zoho = edit(related=("answer_set", new_id()))
    zoho.changed("onboarding_zoho_submissions", new_id(), "x", "status", "unmatched", "answer_set_created")
    drafted = edit(related=("email", email_id))
    drafted.added_record("onboarding_emails", email_id, "x", {"kind": "answers_followup"})
    approved = edit()
    approved.changed("onboarding_emails", email_id, "x", "status", "awaiting_approval", "queued")
    approved.changed("onboarding_emails", email_id, "x", "approved_at", None, START)
    discarded = edit()
    discarded.changed("onboarding_emails", email_id, "x", "status", "awaiting_approval", "discarded")
    imported = ChangeRecorder(
        db_session, module="onboarding", actor=actor, source="excel_import", related=("import", import_id)
    )
    imported.added("onboarding_airports", airport.id, "x", {"icao_code": "VAMC"})
    data.commit()

    groups = mine(client, boss)
    assert set(whats(groups["review"])) == {"answers_entered", "bank_checked"}
    by_what = {item["what"]: item for items in groups.values() for item in items}
    assert (by_what["answers_entered"]["number"], by_what["answers_entered"]["reason"]) == (3, None)
    assert by_what["bank_checked"]["target"] == {"type": "answer_set", "id": set_id}
    assert whats(groups["replies"]) == ["reply_matched"]
    assert set(whats(groups["emails"])) == {"followup_drafted", "email_approved", "email_discarded"}
    assert all(item["target"] == {"type": "email", "id": email_id} for item in groups["emails"])
    [item] = groups["airports"]
    assert (item["what"], item["airport"], item["target"]) == (
        "airports_imported",
        None,
        {"type": "import", "id": import_id},
    )


def test_only_mine_in_the_period(
    client: TestClient, boss: str, admin: str, data: Data, db_session: Session, grant: Callable
) -> None:
    airport = data.airport()

    def change(user_id: str, **values) -> None:
        actor = Actor(type="admin", user_id=user_id, name="A", email="a@example.org", role="admin")
        recorder(db_session, actor, airport.id, **values).changed(
            "onboarding_airports", airport.id, "x", "city", "A", "B"
        )
        data.commit()

    change(boss)
    change(admin)
    change(admin, source="access")
    assert (len(mine(client, boss)["airports"]), len(mine(client, admin)["airports"])) == (1, 1)
    assert len(mine(client, admin, occurredFrom="2026-10-07")["airports"]) == 1  # the day in the mailing time zone
    assert mine(client, admin, occurredFrom="2026-10-08")["airports"] == []
    assert mine(client, admin, occurredTo="2026-10-06")["airports"] == []

    airport.deleted_at, airport.deleted_by = START, boss
    data.commit()
    assert mine(client, admin)["airports"] == []  # §7.3: a deleted airport, without records.delete
    assert len(mine(client, boss)["airports"]) == 1
    grant(admin, "onboarding.history.view", False)
    assert_error(client.get(f"{BASE}/history/mine", headers=bearer(admin)), 403, "forbidden")
