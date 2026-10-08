"""``create_answer_set`` (PRD API §23.5 steps 1-5), the outcome of a reply, carry-over (B13, B20) and the bank
validation chain on arrival (§23.7 step 1 a / b / c, B7, B14, B32), with the attachment file lifecycle (§23.8).
Fake bank values and example.com addresses only."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from api.factory import Data
from fakes import FakeImap
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFieldChangeSecret, CoreFile
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingBankValidation,
    OnboardingCycle,
    OnboardingInboundEmail,
)
from pyservices.modules.onboarding.services.answers import (
    BankValue,
    ContactValue,
    Submission,
    create_answer_set,
    reject_answer_set,
)
from pyservices.modules.onboarding.services.mailing import load_settings

from .conftest import ALL_MAIL, NOW
from .messages import PDF, message, reply_address, reply_token, sent_email
from .test_parsing import fixture

HOLDER = "Test Airport Authority"


def bank(purpose: str = "bank_aai_ans", position: int = 1, **values) -> BankValue:
    defaults = {
        "account_holder": HOLDER,
        "bank_branch": "Test Bank, Main Branch",
        "account_number": "1234567890",
        "ifsc": "ABCD0123456",
        "billing_email": "billing@example.com",
    }
    return BankValue(purpose=purpose, position=position, **(defaults | values))


def create(
    db_session: Session,
    airport: OnboardingAirport,
    submission: Submission,
    *,
    inbound: OnboardingInboundEmail | None = None,
    cycle: OnboardingCycle | None = None,
    attachment_ids: list[str] = (),
) -> tuple[OnboardingAnswerSet, ChangeRecorder]:
    answer_set_id = new_id()
    recorder = ChangeRecorder(
        db_session,
        module="onboarding",
        actor=Actor(type="airport"),
        source="airport_submission",
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    answer_set = create_answer_set(
        db_session,
        answer_set_id=answer_set_id,
        airport=db_session.get(OnboardingAirport, airport.id),
        submission=submission,
        channel="email_reply",
        parse_method="rules",
        cycle=cycle,
        email_id=None,
        inbound_email=inbound,
        submitted_at=NOW,
        submitted_by_email="director@example.org",
        raw_payload="the reply text",
        attachment_ids=list(attachment_ids),
        recorder=recorder,
        settings=load_settings(db_session),
        now=NOW,
    )
    db_session.commit()
    return answer_set, recorder


def confirm(db_session: Session, answer_set: OnboardingAnswerSet, version: int = 1) -> None:
    """Stands in for the MS6 confirmation: the set becomes the airport's current set."""
    answer_set.status, answer_set.version_number, answer_set.reviewed_at = "confirmed", version, NOW
    db_session.get(OnboardingAirport, answer_set.airport_id).current_answer_set_id = answer_set.id
    db_session.commit()


def live_accounts(db_session: Session, answer_set: OnboardingAnswerSet) -> list[OnboardingAnswerBankAccount]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(OnboardingAnswerBankAccount)
            .where(OnboardingAnswerBankAccount.answer_set_id == answer_set.id)
            .order_by(OnboardingAnswerBankAccount.purpose, OnboardingAnswerBankAccount.position)
        )
    )


def give_status(db_session: Session, account: OnboardingAnswerBankAccount, status: str, **values) -> None:
    """A completed (or waiting) validation as the account's latest."""
    validation = OnboardingBankValidation(
        id=new_id(),
        bank_account_id=account.id,
        method="manual",
        status=status,
        triggered_by="system",
        requested_at=NOW,
        completed_at=NOW,
        **values,
    )
    db_session.add(validation)
    db_session.flush()
    account.validation_status, account.latest_validation_id, account.validated_at = status, validation.id, NOW
    db_session.commit()


def validations(db_session: Session, account: OnboardingAnswerBankAccount) -> list[OnboardingBankValidation]:
    return list(
        db_session.scalars(
            select(OnboardingBankValidation).where(OnboardingBankValidation.bank_account_id == account.id)
        )
    )


def changes(db_session: Session, recorder: ChangeRecorder) -> list[CoreFieldChange]:
    db_session.flush()
    return list(
        db_session.scalars(
            select(CoreFieldChange)
            .where(CoreFieldChange.change_set_id == recorder.change_set_id)
            .order_by(CoreFieldChange.id)
        )
    )


def status_rows(db_session: Session, recorder: ChangeRecorder) -> dict[str, str]:
    return {c.field: c.new_value for c in changes(db_session, recorder) if c.field.startswith("bank_status.")}


# --- A reply becomes an answer set (§23.5 outcome, B3) -------------------------------------------------------------


def test_a_reply_becomes_an_answer_set(
    db_session: Session, data: Data, imap: FakeImap, run_inbox: Callable, crypto
) -> None:
    airport = data.airport()
    data.recipient(airport, email="director@example.org")
    cycle = data.cycle(airport)
    email = sent_email(data, airport, cycle)
    raw = message(
        to=reply_address(reply_token(email)),
        body=fixture("full_draft.txt"),
        attachments=[("slots.pdf", PDF, "application/pdf")],
    )
    imap.add(ALL_MAIL, raw)
    run = run_inbox()
    assert (run.summary["answerSetsCreated"], run.summary["repliesProcessed"]) == (1, 1)
    inbound = db_session.scalars(select(OnboardingInboundEmail)).one()
    [answer_set] = db_session.scalars(select(OnboardingAnswerSet)).all()
    assert (inbound.processing_status, inbound.parse_method, inbound.rules_fields_found, inbound.ai_call_id) == (
        "answer_set_created",
        "rules",
        14,
        None,
    )
    assert (answer_set.status, answer_set.channel, answer_set.parse_method) == ("needs_review", "email_reply", "rules")
    assert (answer_set.inbound_email_id, answer_set.email_id, answer_set.cycle_id) == (inbound.id, email.id, cycle.id)
    assert (answer_set.questionnaire_version, answer_set.based_on_answer_set_id) == ("v3", None)
    assert (answer_set.submitted_at, answer_set.submitted_by_email) == (inbound.received_at, "director@example.org")
    assert crypto.decrypt_text(answer_set.raw_payload_enc).startswith("Dear Simplyfly team")
    assert answer_set.raw_payload_delete_after == NOW + timedelta(days=180)
    assert answer_set.field_meta["slot_format"] == {"source": "rules", "confidence": "high"}
    row = db_session.get(OnboardingAnswer, answer_set.id)
    assert (row.slot_format, row.ppr_mandatory) == (True, False)
    contacts = db_session.scalars(
        select(OnboardingAnswerContact).where(OnboardingAnswerContact.answer_set_id == answer_set.id)
    ).all()
    assert {(c.category, c.position) for c in contacts} >= {("slot_request", 1), ("aocc", 1), ("satco", 1)}
    accounts = live_accounts(db_session, answer_set)
    assert [(a.purpose, a.position) for a in accounts] == [
        ("bank_aai_ans", 1),
        ("bank_landing_parking_housing", 1),
        ("other_agency_fees", 1),
    ]
    assert crypto.decrypt_text(accounts[0].account_number_enc) == "001234567890"
    assert accounts[0].account_hmac is not None and accounts[0].hmac_key_id == "t1"
    # §23.7 step 1 c with the default settings (enabled, IFSC lookup on): queued, not recorded (B7)
    assert [a.validation_status for a in accounts] == ["queued"] * 3
    assert [(v.method, v.status, v.triggered_by) for v in validations(db_session, accounts[0])] == [
        ("ifsc_lookup", "queued", "system")
    ]
    assert db_session.get(OnboardingCycle, cycle.id).status == "answer_received"
    # The attachment: linked, kept while in review (DB §8.15)
    attachment = db_session.scalars(select(OnboardingAttachment)).one()
    assert attachment.answer_set_id == answer_set.id
    assert db_session.get(CoreFile, attachment.file_id).delete_after is None

    # B3: an airport_submission change set without any airport staff data
    [change_set] = data.change_sets(airport.id)
    assert (change_set.source, change_set.actor_type) == ("airport_submission", "airport")
    assert (change_set.actor_user_id, change_set.actor_name, change_set.actor_email) == (None, None, None)
    assert (change_set.related_type, change_set.related_id) == ("answer_set", answer_set.id)
    rows = data.field_changes(change_set.id)
    by_field = {row.field: row for row in rows}
    assert by_field["answers.slot_format"].new_value is True and not by_field["answers.slot_format"].is_sensitive
    for field in ("contacts.slot_request.1.email", "bank.bank_aai_ans.1.account_number", "bank.bank_aai_ans.1.ifsc"):
        row = by_field[field]
        assert (row.action, row.is_sensitive, row.new_value) == ("added", True, None)
        secret = db_session.get(CoreFieldChangeSecret, row.id)
        assert secret.new_value_enc is not None and b"001234567890" not in secret.new_value_enc
    assert by_field["status"].entity_type == "onboarding_cycles" and by_field["status"].new_value == "answer_received"
    assert not any(field.startswith("bank_status.") for field in by_field)  # queued: not recorded (B7)

    # Rejected → the attachment's file is deleted 180 days later (§23.8)
    reject_answer_set(
        answer_set, "test", None, ChangeRecorder(db_session, module="onboarding", actor=SYSTEM, source="system")
    )
    db_session.commit()
    assert db_session.get(CoreFile, attachment.file_id).delete_after == NOW + timedelta(days=180)


def test_nothing_found(db_session: Session, data: Data, imap: FakeImap, run_inbox: Callable) -> None:
    airport = data.airport()
    email = sent_email(data, airport, data.cycle(airport))
    imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), body="Thanks, we will answer next week.\n"))
    run = run_inbox()
    assert run.summary["noAnswersFound"] == 1
    inbound = db_session.scalars(select(OnboardingInboundEmail)).one()
    assert (inbound.processing_status, inbound.processing_error) == ("parsed", "no answers found")
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []


def test_processing_failure_is_recorded_by_class(db_session: Session, data: Data, run_inbox: Callable) -> None:
    airport = data.airport(deleted_at=NOW, deleted_by="x")
    data.session.add(
        OnboardingInboundEmail(
            id=new_id(),
            received_via="imap",
            message_id="<late@mail.example.org>",
            kind="reply",
            from_address="director@example.org",
            to_addresses=[],
            received_at=NOW,
            fetched_at=NOW,
            match_status="matched",
            matched_by="admin",
            matched_by_user_id="someone",
            matched_airport_id=airport.id,
            processing_status="received",
        )
    )
    data.commit()
    run = run_inbox()
    assert run.summary["repliesFailed"] == 1
    inbound = db_session.scalars(select(OnboardingInboundEmail)).one()
    assert (inbound.processing_status, inbound.processing_error) == ("failed", "NotFound")


def test_the_reply_must_be_matched_to_the_airport(db_session: Session, data: Data) -> None:
    airport, other = data.airport(), data.airport()
    inbound = OnboardingInboundEmail(
        id=new_id(),
        received_via="imap",
        message_id="<x@mail.example.org>",
        kind="reply",
        from_address="director@example.org",
        to_addresses=[],
        received_at=NOW,
        fetched_at=NOW,
        match_status="matched",
        matched_by="sender",
        matched_airport_id=other.id,
        processing_status="received",
    )
    db_session.add(inbound)
    db_session.commit()
    with pytest.raises(ValueError, match="another airport"):
        create(db_session, airport, Submission(), inbound=inbound)


def test_airport_actor_with_personal_data_is_refused(db_session: Session, data: Data) -> None:
    with pytest.raises(ValueError):
        ChangeRecorder(
            db_session,
            module="onboarding",
            actor=Actor(type="airport", email="director@example.org"),
            source="airport_submission",
        ).added("onboarding_answer_sets", new_id(), None, {"answers.slot_format": True})


def test_over_limit_bank_value_is_left_empty_and_low(db_session: Session, data: Data) -> None:
    airport = data.airport()
    submission = Submission(bank_accounts=[bank(billing_email="b" * 320 + "@example.com")])
    answer_set, _ = create(db_session, airport, submission)
    [account] = live_accounts(db_session, answer_set)
    assert account.billing_email_enc is None and account.account_number_enc is not None
    assert answer_set.field_meta["bank.bank_aai_ans.1"]["confidence"] == "low"


# --- Carry-over (B13, B20) ------------------------------------------------------------------------------------------


@pytest.fixture
def current_set(db_session: Session, data: Data):
    """An airport whose current (confirmed, version 1) set has answers, contacts and two 4.1 accounts and one 4.3."""
    airport = data.airport()
    data.recipient(airport, email="director@example.org")
    submission = Submission(
        contacts={"aocc": [ContactValue(email="aocc@example.com")], "gha": [ContactValue(email="gha@example.com")]},
        bank_accounts=[
            bank(),
            bank(position=2, account_holder="Second Holder", account_number="2222222222"),
            bank("other_agency_fees", 1, account_holder="Fuel Agency", account_number="3333333333"),
        ],
    )
    submission.answers |= {"ppr_mandatory": True, "slot_format": False}
    answer_set, _ = create(db_session, airport, submission)
    confirm(db_session, answer_set)
    return airport, answer_set


def reply(data: Data, db_session: Session, airport: OnboardingAirport, imap: FakeImap, body: str) -> None:
    email = sent_email(data, airport, data.cycle(airport))
    imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), body=body, sender="director@example.org"))


def newest(db_session: Session, airport: OnboardingAirport) -> OnboardingAnswerSet:
    db_session.expire_all()
    return db_session.scalars(
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.airport_id == airport.id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
    ).first()


def test_b13_reply_with_only_bank_details_keeps_everything_else(
    db_session: Session, data: Data, imap: FakeImap, run_inbox: Callable, current_set, crypto
) -> None:
    airport, current = current_set
    body = "4.1: New Holder, New Bank, 9999999999, ABCD0999999, new@example.com\n"
    reply(data, db_session, airport, imap, body)
    run_inbox()
    new = newest(db_session, airport)
    assert new.id != current.id and new.based_on_answer_set_id == current.id
    inbound = db_session.scalars(select(OnboardingInboundEmail)).one()
    assert inbound.rules_fields_found == 1  # found counts only what the reply contained
    row = db_session.get(OnboardingAnswer, new.id)
    assert (row.ppr_mandatory, row.slot_format) == (True, False)
    assert new.field_meta["ppr_mandatory"] == {"source": "carried", "confidence": "high"}
    assert new.field_meta["contacts.aocc"] == {"source": "carried", "confidence": "high"}
    contacts = db_session.scalars(
        select(OnboardingAnswerContact.category).where(OnboardingAnswerContact.answer_set_id == new.id)
    ).all()
    assert sorted(contacts) == ["aocc", "gha"]
    accounts = live_accounts(db_session, new)
    assert [(a.purpose, a.position) for a in accounts] == [("bank_aai_ans", 1), ("other_agency_fees", 1)]
    assert crypto.decrypt_text(accounts[0].account_holder_enc) == "New Holder"  # the reply's own account only (B20)
    old_fees = [a for a in live_accounts(db_session, current) if a.purpose == "other_agency_fees"][0]
    assert accounts[1].account_number_enc == old_fees.account_number_enc  # copied encrypted
    assert accounts[1].account_hmac == old_fees.account_hmac
    assert new.field_meta["bank.other_agency_fees.1"] == {"source": "carried", "confidence": "high"}
    assert new.field_meta["bank.bank_aai_ans.1"] == {"source": "rules", "confidence": "high"}


def test_b13_none_available_is_not_overwritten(
    db_session: Session, data: Data, imap: FakeImap, run_inbox: Callable, current_set
) -> None:
    airport, _ = current_set
    reply(data, db_session, airport, imap, "3.1 Ground Handling Agencies: None\n")
    run_inbox()
    new = newest(db_session, airport)
    assert db_session.get(OnboardingAnswer, new.id).gha_none_available is True
    categories = db_session.scalars(
        select(OnboardingAnswerContact.category).where(OnboardingAnswerContact.answer_set_id == new.id)
    ).all()
    assert categories == ["aocc"]  # gha not carried


def test_b20_carry_over_copies_all_accounts_of_an_unanswered_purpose(
    db_session: Session, data: Data, imap: FakeImap, run_inbox: Callable, current_set
) -> None:
    airport, current = current_set
    reply(data, db_session, airport, imap, "1.4 PPR mandatory: No\n")
    run_inbox()
    new = newest(db_session, airport)
    accounts = live_accounts(db_session, new)
    assert [(a.purpose, a.position) for a in accounts] == [
        ("bank_aai_ans", 1),
        ("bank_aai_ans", 2),
        ("other_agency_fees", 1),
    ]
    assert all(new.field_meta[f"bank.{a.purpose}.{a.position}"]["source"] == "carried" for a in accounts)
    assert db_session.get(OnboardingAnswer, new.id).ppr_mandatory is False


# --- §23.7 step 1 (B14, B32) ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("enabled", [True, False])
def test_step_a_carries_over_from_the_based_on_set(db_session: Session, data: Data, enabled: bool) -> None:
    data.setting("bank_validation.enabled", enabled)
    airport = data.airport()
    current, _ = create(db_session, airport, Submission(bank_accounts=[bank()]))
    [old] = live_accounts(db_session, current)
    give_status(db_session, old, "invalid", name_match_score=40, ifsc_bank_name="Test Bank")
    confirm(db_session, current)
    new, recorder = create(
        db_session, airport, Submission(bank_accounts=[bank(account_holder="test airport authority.")])
    )
    [account] = live_accounts(db_session, new)
    [validation] = validations(db_session, account)
    assert (validation.method, validation.status, validation.name_match_score, validation.ifsc_bank_name) == (
        "carry_over",
        "invalid",
        40,
        "Test Bank",
    )
    assert (validation.completed_at, account.validation_status, account.latest_validation_id) == (
        NOW,
        "invalid",
        validation.id,
    )
    assert status_rows(db_session, recorder) == {"bank_status.bank_aai_ans.1": "carried over from version 1: invalid"}
    row = [c for c in changes(db_session, recorder) if c.field == "bank_status.bank_aai_ans.1"][0]
    assert (row.old_value, row.is_sensitive) == ("not_validated", False)


def test_step_a_never_copies_a_waiting_status(db_session: Session, data: Data) -> None:
    airport = data.airport()
    current, _ = create(db_session, airport, Submission(bank_accounts=[bank()]))
    confirm(db_session, current)  # its account is queued (step c of its own arrival)
    new, recorder = create(db_session, airport, Submission(bank_accounts=[bank()]))
    [account] = live_accounts(db_session, new)
    assert [(v.method, v.status) for v in validations(db_session, account)] == [("ifsc_lookup", "queued")]
    assert status_rows(db_session, recorder) == {}


@pytest.mark.parametrize("confirmed", [True, False])
def test_step_b_carries_over_a_valid_account_of_another_airport(
    db_session: Session, data: Data, confirmed: bool
) -> None:
    other = data.airport(icao_code="VOTH")
    source, _ = create(db_session, other, Submission(bank_accounts=[bank()]))
    give_status(db_session, live_accounts(db_session, source)[0], "valid", name_match_score=97)
    if confirmed:
        confirm(db_session, source, version=3)
    new, recorder = create(db_session, data.airport(), Submission(bank_accounts=[bank()]))
    [account] = live_accounts(db_session, new)
    [validation] = validations(db_session, account)
    assert (validation.method, validation.status, validation.name_match_score) == ("carry_over", "valid", 97)
    text = (
        "carried over from VOTH version 3: valid" if confirmed else "carried over from an unconfirmed answer set: valid"
    )
    assert status_rows(db_session, recorder) == {"bank_status.bank_aai_ans.1": text}


def test_step_b_needs_validation_enabled(db_session: Session, data: Data) -> None:
    data.setting("bank_validation.enabled", False)
    source, _ = create(db_session, data.airport(), Submission(bank_accounts=[bank()]))
    give_status(db_session, live_accounts(db_session, source)[0], "valid")
    new, recorder = create(db_session, data.airport(), Submission(bank_accounts=[bank()]))
    [account] = live_accounts(db_session, new)
    assert (account.validation_status, validations(db_session, account)) == ("not_validated", [])
    assert status_rows(db_session, recorder) == {}


def test_b14_another_holder_name_gets_a_normal_check(db_session: Session, data: Data) -> None:
    airport = data.airport()
    current, _ = create(db_session, airport, Submission(bank_accounts=[bank()]))
    give_status(db_session, live_accounts(db_session, current)[0], "valid")
    confirm(db_session, current)
    new, recorder = create(db_session, airport, Submission(bank_accounts=[bank(account_holder="Someone Else")]))
    [account] = live_accounts(db_session, new)
    assert account.account_hmac == live_accounts(db_session, current)[0].account_hmac  # same account
    assert [(v.method, v.status) for v in validations(db_session, account)] == [("ifsc_lookup", "queued")]
    assert status_rows(db_session, recorder) == {}


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({}, ("ifsc_lookup", None, "queued")),
        ({"bank_validation.ifsc_lookup": False}, ("manual", None, "pending")),
        ({"bank_validation.ifsc_lookup": False, "bank_validation.provider": "fake"}, ("provider", "fake", "queued")),
    ],
    ids=["ifsc-lookup", "manual-verifier", "provider"],
)
def test_step_c(db_session: Session, data: Data, settings: dict, expected: tuple) -> None:
    for key, value in settings.items():
        data.setting(key, value)
    answer_set, recorder = create(db_session, data.airport(), Submission(bank_accounts=[bank()]))
    [account] = live_accounts(db_session, answer_set)
    [validation] = validations(db_session, account)
    assert (validation.method, validation.provider, validation.status) == expected
    assert (validation.triggered_by, validation.requested_at, validation.completed_at) == ("system", NOW, None)
    assert (account.validation_status, account.latest_validation_id, account.validated_at) == (
        expected[2],
        validation.id,
        None,
    )
    assert status_rows(db_session, recorder) == {}  # B7: queued / pending are not recorded


def test_disabled_and_incomplete_accounts_stay_not_validated(db_session: Session, data: Data) -> None:
    data.setting("bank_validation.enabled", False)
    answer_set, _ = create(db_session, data.airport(), Submission(bank_accounts=[bank()]))
    [account] = live_accounts(db_session, answer_set)
    assert (account.validation_status, validations(db_session, account)) == ("not_validated", [])
    data.setting("bank_validation.enabled", True)
    answer_set, _ = create(db_session, data.airport(), Submission(bank_accounts=[bank(ifsc=None)]))
    [account] = live_accounts(db_session, answer_set)
    assert (account.validation_status, account.account_hmac, validations(db_session, account)) == (
        "not_validated",
        None,
        [],
    )


def test_history_is_in_one_change_set(db_session: Session, data: Data) -> None:
    airport = data.airport()
    current, _ = create(db_session, airport, Submission(bank_accounts=[bank()]))
    give_status(db_session, live_accounts(db_session, current)[0], "name_mismatch")
    confirm(db_session, current)
    before = len(db_session.scalars(select(CoreChangeSet)).all())
    create(db_session, airport, Submission(bank_accounts=[bank()]))
    assert len(db_session.scalars(select(CoreChangeSet)).all()) == before + 1
