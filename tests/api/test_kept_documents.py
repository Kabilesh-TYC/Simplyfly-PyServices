"""B121: the slot format document of a confirmed version stays with the later ones until it is replaced or the answer is
no longer Yes; a document of a form still waiting for review goes to the form that replaces it. Fake values only."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.models.core import CoreFile
from pyservices.core.storage import LocalBlobStore
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingAnswerSet, OnboardingAttachment
from pyservices.modules.onboarding.services import answers as service

from . import test_public_form
from .answer_data import make_set, submission
from .factory import Data
from .test_public_form import BASE, NOW, upload

form, _frozen = test_public_form.form, test_public_form._frozen  # its fixtures

KEPT = "It is kept unless you attach another."


def answered(value: bool | None):
    content = submission()
    content.answers["slot_format"] = value
    return content


@pytest.fixture
def airport(data: Data) -> OnboardingAirport:
    return data.airport(icao_code="VAKD")


@pytest.fixture
def confirm(db_session: Session, airport: OnboardingAirport) -> Callable[..., OnboardingAnswerSet]:
    """The next confirmed version, with this answer to Slot format."""
    versions = iter(range(1, 10))

    def make(value: bool | None = True) -> OnboardingAnswerSet:
        answer_set = make_set(db_session, airport, answered(value))
        answer_set.status, answer_set.version_number, answer_set.reviewed_at = "confirmed", next(versions), NOW
        db_session.get(OnboardingAirport, airport.id).current_answer_set_id = answer_set.id
        db_session.commit()
        return answer_set

    return make


def kept(db_session: Session, answer_set: OnboardingAnswerSet) -> list[str]:
    return [item.file_id for item in service.earlier_attachments(db_session, answer_set)]


def test_kept_over_several_versions(db_session: Session, data: Data, confirm: Callable, airport) -> None:
    first = confirm()
    file = data.attachment(first)
    second, third = confirm(), confirm()
    assert kept(db_session, first) == []  # its own
    assert kept(db_session, second) == kept(db_session, third) == [file.id]
    waiting = make_set(db_session, airport, answered(True))
    assert kept(db_session, waiting) == [file.id]


def test_a_new_document_replaces_it(db_session: Session, data: Data, confirm: Callable) -> None:
    data.attachment(confirm())
    second = confirm()
    new = data.attachment(second)
    third = confirm()
    assert kept(db_session, second) == []
    assert kept(db_session, third) == [new.id]


@pytest.mark.parametrize("value", [False, None])
def test_dropped_when_the_answer_is_not_yes(db_session: Session, data: Data, confirm: Callable, value) -> None:
    data.attachment(confirm())
    assert kept(db_session, confirm(value)) == []
    assert kept(db_session, confirm(True)) == []  # Yes again: the document was given up in between


def test_a_document_on_a_version_without_an_answer_is_found(db_session: Session, data: Data, confirm: Callable) -> None:
    file = data.attachment(confirm(None))
    assert kept(db_session, confirm(True)) == [file.id]


def test_files_without_a_question_are_not_kept(db_session: Session, data: Data, confirm: Callable) -> None:
    first = confirm()
    data.attachment(first)
    attachment = db_session.scalars(
        select(OnboardingAttachment).where(OnboardingAttachment.answer_set_id == first.id)
    ).one()
    attachment.question_key = None
    db_session.commit()
    assert kept(db_session, confirm()) == []


def test_a_version_confirmed_meanwhile_counts(db_session: Session, data: Data, confirm: Callable, airport) -> None:
    """A set based on version 1, confirmed after version 2: the document of version 2 is the newest."""
    data.attachment(confirm())
    late = make_set(db_session, airport, answered(True))
    new = data.attachment(confirm())
    assert kept(db_session, late) == [new.id]


def test_the_form_names_the_document(
    client: TestClient, form: Callable, data: Data, confirm: Callable, airport
) -> None:
    first = confirm()
    _, token = form(airport)
    assert KEPT not in client.get(f"{BASE}/public/forms/{token}").text
    data.attachment(first)
    confirm()  # kept from version 1
    page = client.get(f"{BASE}/public/forms/{token}").text
    assert f"Current document: slots.pdf. {KEPT}" in page


def test_the_replaced_form_hands_its_document_over(
    client: TestClient,
    form: Callable,
    data: Data,
    db_session: Session,
    blob_store: LocalBlobStore,
    confirm: Callable,
    airport,
) -> None:
    data.attachment(confirm())
    email, token = form(airport)
    url = f"{BASE}/public/forms/{token}"
    yes = {"answers": [{"questionKey": "slot_format", "value": True}], "affirmed": True}
    file_id = upload(client, token, name="new-format.pdf").json()["fileId"]
    files = {"files": [{"fileId": file_id, "questionKey": "slot_format"}]}
    assert client.post(url, json=yes | files).status_code == 201
    assert f"Current document: new-format.pdf. {KEPT}" in client.get(url).text
    assert client.post(url, json=yes).status_code == 201  # e.g. a corrected phone number
    db_session.expire_all()
    waiting = db_session.scalars(
        select(OnboardingAnswerSet).where(
            OnboardingAnswerSet.email_id == email.id, OnboardingAnswerSet.status == "needs_review"
        )
    ).one()
    attachment = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.file_id == file_id)).one()
    assert attachment.answer_set_id == waiting.id
    assert db_session.get(CoreFile, file_id).delete_after is None  # not the rejected set's 180 days
    assert kept(db_session, waiting) == []


@pytest.mark.parametrize("answer", [True, False])
def test_the_replaced_form_keeps_a_document_not_wanted_any_more(
    client: TestClient,
    form: Callable,
    db_session: Session,
    blob_store: LocalBlobStore,
    answer: bool,
) -> None:
    """The newer form attaches another document, or answers No."""
    _, token = form()
    url = f"{BASE}/public/forms/{token}"
    first, second = (upload(client, token).json()["fileId"] for _ in range(2))

    def body(value: bool, file_id: str | None) -> dict:
        files = [{"fileId": file_id, "questionKey": "slot_format"}] if file_id else []
        return {"answers": [{"questionKey": "slot_format", "value": value}], "files": files, "affirmed": True}

    assert client.post(url, json=body(True, first)).status_code == 201
    assert client.post(url, json=body(answer, second if answer else None)).status_code == 201
    db_session.expire_all()
    attachment = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.file_id == first)).one()
    assert db_session.get(OnboardingAnswerSet, attachment.answer_set_id).status == "rejected"
    assert db_session.get(CoreFile, first).delete_after == NOW + timedelta(days=180)
