"""The AI fallback in parsing (PRD API §23.5 with B42, §23.6): when it runs, what it may fill, the ``core_ai_calls``
row (cost, budget, no price / no key, provider errors), the two transactions around the call, an interrupted call,
reprocess, and carry-over after the AI. ``FakeAiProvider`` only; example.com addresses and fake bank values."""

import logging
import re
from collections.abc import Callable
from decimal import Decimal

import pytest
from api.factory import Data
from fakes import FakeImap
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.ai.fake import FakeAiProvider
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreAiCall
from pyservices.modules.onboarding.jobs import parsing
from pyservices.modules.onboarding.jobs.parsing import ParsedReply, ai_due
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingInboundEmail,
)
from pyservices.modules.onboarding.services import answers as answer_service
from pyservices.modules.onboarding.services.answers import Submission, reject_answer_set
from pyservices.modules.onboarding.services.replies import reprocess_reply

from .conftest import ALL_MAIL, NOW
from .messages import message, reply_address, reply_token, sent_email
from .test_answer_sets import confirm, create

# A reply with two rules answers (1.4, 2.3 SATCO) and bank details in free text, which the rules cannot read (text
# before the first question line belongs to no question, §23.5 step 3).
BODY = (
    "Our bank is Test Bank Main Branch, account 0012 3456 7890, IFSC ABCD0123456, bills to billing@example.com.\n"
    "Ground handling: Test Handling Ltd, call +91 98765 43210.\n"
    "1.4 PPR mandatory: Yes\n"
    "2.3 ATC / SATCO contacts: SATCO office satco@example.com\n"
)
REAL_VALUES = ("satco@example.com", "0012 3456 7890", "ABCD0123456", "billing@example.com", "98765 43210")
PRICE = {"input": 0.15, "output": 0.6, "cachedInput": 0.075}  # ai.prices["gpt-4o-mini"] (DB §11 default, B51)


def ai_answer(masked: str) -> dict:
    """What a model might return for ``BODY``: placeholders copied from the masked text."""
    placeholders = re.findall(r"\[\[[A-Z]+_\d+\]\]", masked)
    number, ifsc, billing, phone, email = placeholders
    return {
        "answers": {"ppr_mandatory": False, "slot_format": True, "gha_none_available": None},
        "contacts": {
            "atc": [{"organizationName": "ATC tower", "email": email}],  # 2.3 has a rules value: nothing taken
            "gha": [{"organizationName": "Test Handling Ltd", "phone": phone}],
        },
        "bankAccounts": [
            {
                "purpose": "bank_aai_ans",
                "position": 1,
                "accountHolder": "Test Airport Authority",
                "bankBranch": "Test Bank Main Branch",
                "accountNumber": number,
                "ifsc": ifsc,
                "billingEmail": billing,
            }
        ],
    }


@pytest.fixture
def reply(data: Data, imap: FakeImap) -> Callable[..., OnboardingAirport]:
    """An airport with a sent request and the airport's reply waiting in the mailbox."""

    def make(body: str = BODY, airport: OnboardingAirport | None = None) -> OnboardingAirport:
        airport = airport or data.airport()
        data.recipient(airport, email="director@example.org")
        email = sent_email(data, airport, data.cycle(airport))
        imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), body=body))
        return airport

    return make


def inbound(db_session: Session) -> OnboardingInboundEmail:
    db_session.expire_all()
    return db_session.scalars(select(OnboardingInboundEmail)).one()


def calls(db_session: Session) -> list[CoreAiCall]:
    db_session.expire_all()
    return list(db_session.scalars(select(CoreAiCall).order_by(CoreAiCall.created_at, CoreAiCall.id)))


def answer_set_of(db_session: Session, airport: OnboardingAirport) -> OnboardingAnswerSet:
    db_session.expire_all()
    return db_session.scalars(
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.airport_id == airport.id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
        .limit(1)
    ).one()


def contacts(db_session: Session, answer_set: OnboardingAnswerSet) -> dict[str, list[OnboardingAnswerContact]]:
    result: dict[str, list[OnboardingAnswerContact]] = {}
    for row in db_session.scalars(
        select(OnboardingAnswerContact)
        .where(OnboardingAnswerContact.answer_set_id == answer_set.id)
        .order_by(OnboardingAnswerContact.position)
    ):
        result.setdefault(row.category, []).append(row)
    return result


# --- When the AI runs (§23.5) -------------------------------------------------------------------------------------


@pytest.mark.parametrize(("threshold", "due"), [(50, False), (51, True), (0, False)])
def test_ratio_below_or_at_the_threshold(threshold: int, due: bool) -> None:
    parsed = ParsedReply(submission=Submission(), found=7)  # ratio 50
    settings = {"ai.fallback_enabled": True, "ai.trigger_threshold_pct": threshold}
    assert ai_due(parsed, settings) is due
    assert ai_due(parsed, settings | {"ai.fallback_enabled": False}) is False


@pytest.mark.parametrize("setting", [("ai.fallback_enabled", False), ("ai.trigger_threshold_pct", 0)])
def test_no_ai_no_row(setting: tuple, data: Data, reply: Callable, run_inbox: Callable, db_session: Session) -> None:
    data.setting(*setting)
    reply()
    fake = FakeAiProvider(ai_answer)
    assert run_inbox(ai=fake).summary["answerSetsCreated"] == 1
    assert fake.calls == [] and calls(db_session) == []
    row = inbound(db_session)
    assert (row.parse_method, row.ai_call_id, row.rules_fields_found) == ("rules", None, 2)


# --- The AI fills empty questions only; masking ---------------------------------------------------------------------


def test_ai_fills_only_empty_questions_with_masking(
    reply: Callable, run_inbox: Callable, db_session: Session, crypto, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    airport = reply()
    fake = FakeAiProvider(ai_answer, input_tokens=1200, cached_input_tokens=200, output_tokens=300)
    run = run_inbox(ai=fake)
    assert (run.summary["answerSetsCreated"], run.summary["repliesFailed"]) == (1, 0)

    # What reached the provider: the masked text only (§23.6), the configured model and timeout.
    [(masked, schema, model, timeout)] = fake.calls
    assert not any(value in masked for value in REAL_VALUES)
    assert "PPR mandatory: Yes" in masked and (model, timeout) == ("gpt-4o-mini", 30)
    assert schema == parsing.AI_SCHEMA

    # The call row: configured provider (never "fake"), cost from ai.prices, nothing of the prompt or response.
    [call] = calls(db_session)
    assert (call.module, call.purpose, call.related_type) == ("onboarding", "reply_parse", "inbound_email")
    assert (call.provider, call.model, call.status, call.error) == ("openai", "gpt-4o-mini", "success", None)
    assert (call.input_tokens, call.cached_input_tokens, call.output_tokens) == (1200, 200, 300)
    # (1000 × 0.15 + 200 × 0.075 + 300 × 0.6) / 1e6
    assert call.estimated_cost_usd == Decimal("0.000345") and call.price_snapshot == PRICE
    assert call.masked_values_count == 5 and call.duration_ms is not None
    row = inbound(db_session)
    assert (call.related_id, row.ai_call_id, row.parse_method, row.rules_fields_found) == (
        row.id,
        call.id,
        "rules_ai",
        2,
    )

    answer_set = answer_set_of(db_session, airport)
    assert (answer_set.parse_method, answer_set.channel) == ("rules_ai", "email_reply")
    answers = db_session.get(OnboardingAnswer, answer_set.id)
    assert (answers.ppr_mandatory, answers.slot_format) == (True, True)  # 1.4 keeps the rules value
    meta = answer_set.field_meta
    assert meta["ppr_mandatory"]["source"] == "rules"
    assert meta["slot_format"] == meta["contacts.gha"] == meta["bank.bank_aai_ans.1"] == parsing.AI_META
    by_category = contacts(db_session, answer_set)
    assert set(by_category) == {"satco", "gha"}  # no AI "atc" contact in the half-answered 2.3
    assert by_category["gha"][0].phone == "+91 98765 43210"  # unmasked
    [account] = db_session.scalars(
        select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == answer_set.id)
    ).all()
    assert crypto.decrypt_text(account.account_number_enc) == "001234567890"
    assert crypto.decrypt_text(account.ifsc_enc) == "ABCD0123456"
    assert crypto.decrypt_text(account.billing_email_enc) == "billing@example.com"

    logged = "\n".join(record.getMessage() + str(record.__dict__) for record in caplog.records)
    assert "[[" not in logged and not any(value in logged for value in REAL_VALUES)


def test_invalid_parts_and_leftover_placeholders_dropped() -> None:
    data = {
        "answers": {"slot_format": "maybe", "ppr_mandatory": True, "landing_parking_restrictions": "[[NUM_9]] tons"},
        "contacts": {
            "aocc": [{"organizationName": "No way to reach"}, {"email": "[[EMAIL_4]]"}, {"phone": "+91 44 1234 5678"}],
            "nonsense": [{"email": "x@example.com"}],
        },
        "bankAccounts": [
            {"purpose": "bank_aai_ans", "position": 1, "ifsc": "NOT-AN-IFSC"},
            {"purpose": "bank_aai_ans", "position": 4, "accountHolder": "Too far"},
            {"purpose": "other_agency_fees", "position": 1, "accountHolder": "Agency", "feeDescription": "Fees"},
            {"purpose": "other_agency_fees", "position": 1, "accountHolder": "Duplicate position"},
        ],
    }
    result = parsing.ai_submission(data)
    assert {key: value for key, value in result.answers.items() if value is not None} == {"ppr_mandatory": True}
    assert [contact.phone for contact in result.contacts["aocc"]] == ["+91 44 1234 5678"]
    assert set(result.contacts) == {"aocc"}
    assert [(a.purpose, a.position, a.account_holder) for a in result.bank_accounts] == [
        ("other_agency_fees", 1, "Agency")
    ]


def test_nothing_found_but_ai_values_make_a_set(reply: Callable, run_inbox: Callable, db_session: Session) -> None:
    airport = reply("Hello, our operations desk is ops@example.com.\n")
    answer = {"contacts": {"aocc": [{"organizationName": "Operations desk", "email": "[[EMAIL_1]]"}]}}
    run_inbox(ai=FakeAiProvider(answer))
    row = inbound(db_session)
    assert (row.processing_status, row.parse_method, row.rules_fields_found) == ("answer_set_created", "rules_ai", 0)
    answer_set = answer_set_of(db_session, airport)
    assert contacts(db_session, answer_set)["aocc"][0].email == "ops@example.com"


def test_nothing_found_and_no_ai_values(reply: Callable, run_inbox: Callable, db_session: Session) -> None:
    reply("Thank you, we will answer next week.\n")
    run_inbox(ai=FakeAiProvider({"answers": {}}))
    row = inbound(db_session)
    assert (row.processing_status, row.processing_error) == ("parsed", "no answers found")
    assert row.ai_call_id == calls(db_session)[0].id and row.parse_method == "rules_ai"


# --- Errors and the budget (§23.6, B42) -----------------------------------------------------------------------------


def test_provider_error_keeps_the_rules_values(reply: Callable, run_inbox: Callable, db_session: Session) -> None:
    airport = reply()
    fake = FakeAiProvider(error=TimeoutError("timed out talking to the provider with the masked text"))
    run_inbox(ai=fake)
    [call] = calls(db_session)
    assert (call.status, call.error, call.estimated_cost_usd, call.masked_values_count) == (
        "error",
        "TimeoutError",
        None,
        5,
    )
    row = inbound(db_session)
    assert (row.processing_status, row.parse_method, row.ai_call_id) == ("answer_set_created", "rules", call.id)
    answer_set = answer_set_of(db_session, airport)
    assert answer_set.parse_method == "rules"
    assert set(contacts(db_session, answer_set)) == {"satco"}


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        ({"ai.model": "unpriced-model"}, "NoPriceForModel"),
        ({"ai.provider": "openai", "ai.model": "gpt-4o-mini"}, "MissingApiKey"),
    ],
)
def test_no_price_or_no_key_no_call(
    settings: dict, error: str, data: Data, reply: Callable, run_inbox: Callable, db_session: Session
) -> None:
    """B42: no price → NoPriceForModel; the configured adapter without its key (the real factory, no key set) →
    MissingApiKey. No call either way, cost NULL, the reply goes on with the rules values."""
    for key, value in settings.items():
        data.setting(key, value)
    reply()
    run_inbox()  # the real provider factory: no API key is set in the tests
    [call] = calls(db_session)
    assert (call.status, call.error, call.estimated_cost_usd) == ("error", error, None)
    assert call.provider == settings.get("ai.provider", "openai") and call.input_tokens is None
    row = inbound(db_session)
    assert (row.processing_status, row.parse_method, row.ai_call_id) == ("answer_set_created", "rules", call.id)


def test_configured_provider_is_recorded(data: Data, reply: Callable, run_inbox: Callable, db_session: Session) -> None:
    data.setting("ai.provider", "openai")
    data.setting("ai.model", "gpt-4o-mini")
    reply()
    run_inbox(ai=FakeAiProvider(ai_answer, input_tokens=1000, output_tokens=100))
    [call] = calls(db_session)
    assert (call.provider, call.model, call.price_snapshot) == (
        "openai",
        "gpt-4o-mini",
        {"input": 0.15, "output": 0.6, "cachedInput": 0.075},
    )
    assert call.estimated_cost_usd == Decimal("0.000210")  # (1000 × 0.15 + 100 × 0.6) / 1e6


def test_budget_reached_skips_the_call(data: Data, reply: Callable, run_inbox: Callable, db_session: Session) -> None:
    db_session.add(
        CoreAiCall(
            id=new_id(),
            module="onboarding",
            purpose="reply_parse",
            provider="anthropic",
            model="claude-haiku-4-5",
            status="success",
            estimated_cost_usd=Decimal("10.000000"),  # the whole default budget, this month
            created_at=NOW,
        )
    )
    db_session.commit()
    airport = reply()
    fake = FakeAiProvider(ai_answer)
    run_inbox(ai=fake)
    assert fake.calls == []
    skipped = calls(db_session)[-1]
    assert (skipped.status, skipped.estimated_cost_usd, skipped.masked_values_count) == ("skipped_budget", None, None)
    row = inbound(db_session)
    assert (row.ai_call_id, row.parse_method) == (skipped.id, "rules")
    answer_set = answer_set_of(db_session, airport)
    assert answer_service.flags_of(db_session, answer_set, None).ai_skipped_budget is True


# --- Two transactions around the call (B11, B42) ------------------------------------------------------------------


def test_call_row_survives_a_later_failure(
    reply: Callable, run_inbox: Callable, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    reply()
    fake = FakeAiProvider(ai_answer)

    def broken(*args, **kwargs):
        raise RuntimeError("creating the set failed")

    monkeypatch.setattr(answer_service, "create_answer_set", broken)
    run = run_inbox(ai=fake)
    assert run.summary["repliesFailed"] == 1
    [call] = calls(db_session)
    row = inbound(db_session)
    assert (call.status, row.ai_call_id, row.processing_status, row.processing_error) == (
        "success",
        call.id,
        "failed",
        "RuntimeError",
    )
    run_inbox(ai=fake)  # a failed reply is never parsed (or paid for) again automatically
    assert len(fake.calls) == 1 and len(calls(db_session)) == 1


@pytest.mark.parametrize("status", ["success", "error"])
def test_received_reply_with_a_paid_call_fails(
    status: str, reply: Callable, run_inbox: Callable, db_session: Session
) -> None:
    """A crash between (b) and (c) leaves the reply ``received`` with its call: never called again (B42)."""
    reply()
    fake = FakeAiProvider(ai_answer) if status == "success" else FakeAiProvider(error=ValueError("x"))
    run_inbox(ai=fake)
    row = inbound(db_session)
    row.processing_status = "received"  # as if the process died before (c)
    db_session.commit()
    run = run_inbox(ai=fake)
    row = inbound(db_session)
    assert (row.processing_status, row.processing_error) == ("failed", "AiCallInterrupted")
    assert run.summary["repliesFailed"] == 1 and len(fake.calls) == 1 and len(calls(db_session)) == 1


def test_reprocess_clears_the_call_and_parses_again(
    reply: Callable, run_inbox: Callable, db_session: Session, node_admins: Callable
) -> None:
    airport = reply()
    fake = FakeAiProvider(ai_answer)
    run_inbox(ai=fake)
    first_call = calls(db_session)[0]
    answer_set = answer_set_of(db_session, airport)
    reject_answer_set(
        answer_set, "wrong values", None, ChangeRecorder(db_session, module="onboarding", actor=SYSTEM, source="system")
    )
    db_session.commit()
    row = inbound(db_session)
    user_id = node_admins(role="admin")
    reprocess_reply(db_session, row.id, None, "Parse again", row.lock_version, Actor(type="admin", user_id=user_id))
    db_session.commit()
    row = inbound(db_session)
    assert (row.processing_status, row.ai_call_id) == ("received", None)
    run_inbox(ai=fake)
    first, second = calls(db_session)
    row = inbound(db_session)
    assert first.id == first_call.id and first.related_id == row.id  # the old row keeps its reply
    assert (row.ai_call_id, row.processing_status, len(fake.calls)) == (second.id, "answer_set_created", 2)


def test_carry_over_after_the_ai(db_session: Session, data: Data, reply: Callable, run_inbox: Callable) -> None:
    """B13 after the AI: questions still empty are copied from the current set; a question the AI filled is not."""
    airport = data.airport()
    current = Submission()
    current.answers["landing_parking_restrictions"] = "No night parking."
    current.contacts = {
        "gha": [answer_service.ContactValue("Old Handling Ltd", None, "old-gha@example.com", None)],
        "aocc": [answer_service.ContactValue("AOCC", None, "aocc@example.com", None)],
    }
    current_set, _ = create(db_session, airport, current)
    confirm(db_session, current_set)
    reply(airport=db_session.get(OnboardingAirport, airport.id))
    run_inbox(ai=FakeAiProvider(ai_answer))
    answer_set = answer_set_of(db_session, airport)
    by_category = contacts(db_session, answer_set)
    assert [c.organization_name for c in by_category["gha"]] == ["Test Handling Ltd"]  # the AI's, not carried
    assert answer_set.field_meta["contacts.aocc"] == parsing.CARRIED  # still empty after the AI: carried
    answers = db_session.get(OnboardingAnswer, answer_set.id)
    assert answers.landing_parking_restrictions == "No night parking."
    assert answer_set.field_meta["landing_parking_restrictions"] == parsing.CARRIED
