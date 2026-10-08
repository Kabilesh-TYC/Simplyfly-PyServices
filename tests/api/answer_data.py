"""Answer sets for the MS6 tests, created through ``create_answer_set`` (PRD API §23.5) as a reply would be.
Invented values only: example.com addresses and fake bank numbers."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingCycle,
    OnboardingInboundEmail,
)
from pyservices.modules.onboarding.services.answers import BankValue, ContactValue, Submission, create_answer_set
from pyservices.modules.onboarding.services.mailing import load_settings

NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
HOLDER = "Test Airport Authority"
NUMBER = "1234567890"
IFSC = "ABCD0123456"


def bank(purpose: str = "bank_aai_ans", position: int = 1, **values) -> BankValue:
    defaults = {
        "account_holder": HOLDER,
        "bank_branch": "Test Bank, Main Branch",
        "account_number": NUMBER,
        "ifsc": IFSC,
        "billing_email": "billing@example.com",
    }
    return BankValue(purpose=purpose, position=position, **(defaults | values))


def submission(
    *,
    answers: dict | None = None,
    contacts: dict | None = None,
    accounts: list[BankValue] | None = None,
    field_meta: dict | None = None,
    extra_answers: dict | None = None,
) -> Submission:
    """A reply's content: three answers, AOCC and GHA contacts, one bank account (unless given)."""
    result = Submission()
    result.answers.update(
        {"slot_format": True, "ppr_mandatory": False, "landing_parking_restrictions": "Maximum parking 48 hours."}
        | (answers or {})
    )
    result.contacts = (
        contacts
        if contacts is not None
        else {
            "aocc": [ContactValue("AOCC", None, "aocc@example.com", "044 1234 5678")],
            "gha": [ContactValue("Test Handling Ltd", None, "gha@example.com", None)],
        }
    )
    result.bank_accounts = accounts if accounts is not None else [bank()]
    rules = {"source": "rules", "confidence": "high"}
    result.field_meta = (
        field_meta
        if field_meta is not None
        else {"slot_format": dict(rules), "ppr_mandatory": dict(rules), "contacts.aocc": dict(rules)}
    )
    result.extra_answers = extra_answers
    return result


def make_set(
    session: Session,
    airport: OnboardingAirport,
    content: Submission | None = None,
    *,
    cycle: OnboardingCycle | None = None,
    inbound: OnboardingInboundEmail | None = None,
    submitted_at: datetime = NOW,
    channel: str = "email_reply",
) -> OnboardingAnswerSet:
    """A ``needs_review`` set created as a reply (or form) would create it, in an ``airport_submission`` change set."""
    answer_set_id = new_id()
    recorder = ChangeRecorder(
        session,
        module="onboarding",
        actor=Actor(type="airport"),
        source="airport_submission",
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    answer_set = create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=session.get(OnboardingAirport, airport.id),
        submission=content if content is not None else submission(),
        channel=channel,
        parse_method="rules" if channel == "email_reply" else "form",
        cycle=session.get(OnboardingCycle, cycle.id) if cycle is not None else None,
        email_id=None,
        inbound_email=inbound,
        submitted_at=submitted_at,
        submitted_by_email="director@example.org",
        raw_payload="the reply text",
        attachment_ids=[],
        recorder=recorder,
        settings=load_settings(session),
        now=NOW,
    )
    session.commit()
    return answer_set


def accounts_of(session: Session, answer_set_id: str, *, live: bool = True) -> list[OnboardingAnswerBankAccount]:
    session.expire_all()
    query = select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == answer_set_id)
    if live:
        query = query.where(OnboardingAnswerBankAccount.removed_at.is_(None))
    return list(
        session.scalars(query.order_by(OnboardingAnswerBankAccount.purpose, OnboardingAnswerBankAccount.position))
    )


def give_status(session: Session, account: OnboardingAnswerBankAccount, status: str, **values) -> None:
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
    session.add(validation)
    session.flush()
    account.validation_status, account.latest_validation_id, account.validated_at = status, validation.id, NOW
    session.commit()


def validations_of(session: Session, account_id: str) -> list[OnboardingBankValidation]:
    session.expire_all()
    return list(
        session.scalars(
            select(OnboardingBankValidation)
            .where(OnboardingBankValidation.bank_account_id == account_id)
            .order_by(OnboardingBankValidation.id)
        )
    )
