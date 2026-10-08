"""Bank validation job (PRD API §23.7 steps 2-6, §23.1, §25 "bank", B7, B11, B17, B37, B40). Verifiers are
``FakeVerifier`` (or small stand-ins) and IFSC data is ``CsvIfscLookup`` on ``tests/ifsc.csv``; nothing calls a real
bank. Fixture values are invented."""

import logging
from collections.abc import Callable
from datetime import timedelta
from decimal import Decimal
from functools import partial
from pathlib import Path

import pytest
from api.answer_data import NUMBER, accounts_of, bank, give_status, make_set, submission, validations_of
from api.conftest import COMPANY
from api.factory import Data
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import crypto as core_crypto
from pyservices.core.config import Settings
from pyservices.core.ids import new_id
from pyservices.core.jobs import run_job
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreJobRun
from pyservices.modules.onboarding.bank.base import BankVerifier, VerificationResult
from pyservices.modules.onboarding.bank.fake import FakeVerifier
from pyservices.modules.onboarding.bank.ifsc import CsvIfscLookup, NullIfscLookup
from pyservices.modules.onboarding.jobs import bank_validation
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingEmail,
)
from pyservices.modules.onboarding.services import bank as bank_service
from pyservices.modules.onboarding.services.mailing import load_settings

from .conftest import NOW, Clock

IFSC_CSV = Path(__file__).resolve().parent.parent / "ifsc.csv"
UNKNOWN_IFSC = "WXYZ0000001"


class Raising(BankVerifier):
    """A provider whose call fails; ``seen`` = the validation row as the database held it during the call."""

    name = "fake"

    def __init__(self, session: Session) -> None:
        self.session = session
        self.seen: tuple[str, Decimal | None] | None = None

    def verify(self, holder: str, account_number: str, ifsc: str) -> VerificationResult:
        row = self.session.execute(
            select(OnboardingBankValidation.status, OnboardingBankValidation.cost_inr).where(
                OnboardingBankValidation.method == "provider"
            )
        ).one()
        self.seen = (row.status, row.cost_inr)
        raise ConnectionError("provider down")


class Answering(BankVerifier):
    name = "fake"

    def __init__(self, result: VerificationResult) -> None:
        self.result = result

    def verify(self, holder: str, account_number: str, ifsc: str) -> VerificationResult:
        return self.result


@pytest.fixture
def run_bank(db_session: Session, app_settings: Settings) -> Callable[..., CoreJobRun]:
    def run(*, verifier: BankVerifier | None = None, ifsc=None) -> CoreJobRun:
        fn = partial(
            bank_validation.run,
            settings=app_settings,
            company=COMPANY,
            verifiers={"fake": verifier or FakeVerifier()},
            ifsc=CsvIfscLookup(str(IFSC_CSV)) if ifsc is None else ifsc,
        )
        db_session.flush()
        result = run_job("onboarding", "bank_validation", fn, trigger="schedule", connection=db_session.connection())
        db_session.expire_all()
        return result

    return run


def reply_set(data: Data, db_session: Session, *accounts) -> tuple[OnboardingAirport, OnboardingAnswerSet]:
    airport = data.airport()
    data.recipient(airport)
    answer_set = make_set(db_session, airport, submission(accounts=list(accounts) or [bank()]))
    return airport, answer_set


def use_provider(data: Data, price: float | None = 10, budget: float = 100) -> None:
    data.setting("bank_validation.provider", "fake")
    data.setting("bank_validation.price_per_check_inr", price)
    data.setting("bank_validation.monthly_budget_inr", budget)


def account(db_session: Session, answer_set: OnboardingAnswerSet, index: int = 0) -> OnboardingAnswerBankAccount:
    return accounts_of(db_session, answer_set.id)[index]


def notices(db_session: Session, answer_set: OnboardingAnswerSet) -> list[OnboardingEmail]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.answer_set_id == answer_set.id)
            .order_by(OnboardingEmail.created_at, OnboardingEmail.id)
        )
    )


def system_change_sets(db_session: Session, airport_id: str) -> list[CoreChangeSet]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(CoreChangeSet)
            .where(CoreChangeSet.timeline_id == airport_id, CoreChangeSet.source == "system")
            .order_by(CoreChangeSet.id)
        )
    )


def changes(db_session: Session, change_set: CoreChangeSet) -> list[tuple]:
    rows = db_session.scalars(select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set.id)).all()
    return [(row.entity_type, row.field, row.old_value, row.new_value) for row in rows]


def latest(db_session: Session, row: OnboardingAnswerBankAccount) -> OnboardingBankValidation:
    db_session.expire_all()
    return db_session.get(
        OnboardingBankValidation, db_session.get(OnboardingAnswerBankAccount, row.id).latest_validation_id
    )


# --- Step 3: IFSC lookup ----------------------------------------------------------------------------------------------


def test_ifsc_found_then_manual_verifier_row(run_bank: Callable, data: Data, db_session: Session) -> None:
    """V1: provider none → a valid lookup leaves a manual pending row for a person (§12.6)."""
    airport, answer_set = reply_set(data, db_session)
    row = account(db_session, answer_set)
    [lookup] = validations_of(db_session, row.id)
    run = run_bank()
    assert run.status == "succeeded" and run.summary["ifscLookups"] == 1
    lookup = db_session.get(OnboardingBankValidation, lookup.id)
    assert (lookup.status, lookup.ifsc_bank_name, lookup.ifsc_branch_name, lookup.completed_at) == (
        "valid",
        "Test Bank",
        "Main Branch",
        NOW,
    )
    follow_up = latest(db_session, row)
    assert (follow_up.method, follow_up.provider, follow_up.status, follow_up.triggered_by) == (
        "manual",
        None,
        "pending",
        "system",
    )
    assert db_session.get(OnboardingAnswerBankAccount, row.id).validation_status == "pending"
    assert system_change_sets(db_session, airport.id) == []  # B7: a valid worker result writes no history


def test_ifsc_found_then_provider_check(run_bank: Callable, data: Data, db_session: Session) -> None:
    use_provider(data)
    airport, answer_set = reply_set(data, db_session)
    row = account(db_session, answer_set)
    run_bank()
    follow_up = latest(db_session, row)
    assert (follow_up.method, follow_up.provider, follow_up.status) == ("provider", "fake", "queued")
    run_bank()  # the provider check runs next time
    follow_up = db_session.get(OnboardingBankValidation, follow_up.id)
    assert (follow_up.status, follow_up.name_match_score, follow_up.cost_inr) == ("valid", 100, Decimal("10.00"))
    assert core_crypto.get_crypto().decrypt_text(follow_up.name_at_bank_enc) == "Test Airport Authority"
    reloaded = db_session.get(OnboardingAnswerBankAccount, row.id)
    assert (reloaded.validation_status, reloaded.validated_at) == ("valid", NOW)
    assert system_change_sets(db_session, airport.id) == [] and notices(db_session, answer_set) == []


def test_ifsc_not_found_drafts_a_notice(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set = reply_set(data, db_session, bank(ifsc=UNKNOWN_IFSC))
    row = account(db_session, answer_set)
    [lookup] = validations_of(db_session, row.id)
    run = run_bank()
    lookup = db_session.get(OnboardingBankValidation, lookup.id)
    assert (lookup.status, lookup.error_code) == ("invalid", "ifsc_not_found")
    assert latest(db_session, row).id == lookup.id  # no follow-up for an invalid lookup
    [notice] = notices(db_session, answer_set)
    assert (notice.kind, notice.status, notice.triggered_by, notice.template_key) == (
        "bank_validation_notice",
        "awaiting_approval",
        "system",
        "bank_notice",
    )
    assert [entry["bankAccountId"] for entry in notice.render_context["accounts"]] == [row.id]
    assert run.summary["noticesDrafted"] == 1
    [change_set] = system_change_sets(db_session, airport.id)
    assert (change_set.related_type, change_set.related_id, change_set.actor_type) == (
        "bank_validation",
        lookup.id,
        "system",
    )
    assert changes(db_session, change_set) == [
        ("onboarding_answer_sets", "bank_status.bank_aai_ans.1", "queued", "invalid")
    ]


def test_ifsc_lookup_unavailable(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set = reply_set(data, db_session)
    row = account(db_session, answer_set)
    run_bank(ifsc=NullIfscLookup())
    validation = latest(db_session, row)
    assert (validation.status, validation.error_code) == ("error", "ifsc_lookup_unavailable")
    assert notices(db_session, answer_set) == [] and system_change_sets(db_session, airport.id) == []
    _, other = reply_set(data, db_session)
    run_bank(ifsc=CsvIfscLookup(str(IFSC_CSV.parent / "missing.csv")))  # a file that cannot be read
    assert latest(db_session, account(db_session, other)).error_code == "ifsc_lookup_unavailable"


# --- Step 4 / 5: provider -------------------------------------------------------------------------------------------


def provider_ready(data: Data, db_session: Session, number: str = NUMBER, **settings):
    """A set whose account already passed the IFSC lookup and has a queued provider check."""
    use_provider(data, **settings)
    data.setting("bank_validation.ifsc_lookup", False)
    airport, answer_set = reply_set(data, db_session, bank(account_number=number))
    return airport, answer_set, account(db_session, answer_set)


def test_provider_invalid(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set, row = provider_ready(data, db_session, "9876540000")
    run = run_bank()
    validation = latest(db_session, row)
    assert (validation.status, validation.cost_inr, validation.completed_at) == ("invalid", Decimal("10.00"), NOW)
    assert run.summary["providerCalls"] == 1
    [notice] = notices(db_session, answer_set)
    assert notice.render_context["accounts"][0]["problem"] == "invalid"
    [change_set] = system_change_sets(db_session, airport.id)
    assert changes(db_session, change_set) == [
        ("onboarding_answer_sets", "bank_status.bank_aai_ans.1", "pending", "invalid")
    ]


def test_provider_name_mismatch(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set, row = provider_ready(data, db_session, "9876541111")
    run_bank()
    validation = latest(db_session, row)
    assert validation.status == "name_mismatch" and validation.name_match_score < 80
    assert db_session.get(OnboardingAnswerBankAccount, row.id).validation_status == "name_mismatch"
    [notice] = notices(db_session, answer_set)
    assert notice.render_context["accounts"][0]["problem"] == "name_mismatch"


def test_provider_pending_then_webhook_then_notice(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set, row = provider_ready(data, db_session, "9876542222")
    run_bank()
    validation = latest(db_session, row)
    assert (validation.status, validation.completed_at) == ("pending", None)
    reference = core_crypto.get_crypto().decrypt_text(validation.provider_reference_enc)
    assert reference.startswith("fake-")
    # The provider reports later (§12.10 writes the result as step 5); the next run drafts the notice (step 6 alone).
    verifier = FakeVerifier(b"secret-for-tests")
    from pyservices.modules.onboarding.bank.fake import sign

    body = f'{{"reference": "{reference}", "status": "invalid"}}'.encode()
    outcome = bank_service.handle_webhook(
        db_session,
        "fake",
        {"X-Fake-Signature": sign(b"secret-for-tests", body)},
        body,
        {"fake": verifier},
        load_settings(db_session),
        NOW,
    )
    db_session.commit()
    assert outcome == "ok"
    assert db_session.get(OnboardingBankValidation, validation.id).status == "invalid"
    assert notices(db_session, answer_set) == []
    assert bank_validation.has_work(db_session) is True  # the notice condition (§23.1)
    run = run_bank()
    [notice] = notices(db_session, answer_set)
    assert run.summary["noticesDrafted"] == 1
    [change_set] = system_change_sets(db_session, airport.id)
    assert changes(db_session, change_set) == [
        ("onboarding_answer_sets", "bank_status.bank_aai_ans.1", "pending", "invalid")
    ]
    assert bank_validation.has_work(db_session) is False
    run_bank()
    assert len(notices(db_session, answer_set)) == 1  # once


def test_provider_error_result(run_bank: Callable, data: Data, db_session: Session) -> None:
    data.setting("bank_validation.notice_on", ["invalid", "name_mismatch", "error"])
    _, answer_set, row = provider_ready(data, db_session)
    run_bank(verifier=Answering(VerificationResult(status="error", error_code="provider_timeout")))
    validation = latest(db_session, row)
    assert (validation.status, validation.error_code) == ("error", "provider_timeout")
    [notice] = notices(db_session, answer_set)
    assert notice.render_context["accounts"][0]["problem"] == "error"


@pytest.mark.parametrize(("price", "spent"), [(None, None), (10, Decimal("95"))])
def test_budget_skip(run_bank: Callable, data: Data, db_session: Session, price, spent) -> None:
    _, _, row = provider_ready(data, db_session, price=price)
    if spent is not None:  # an earlier paid check this month: 95 + 10 > 100
        db_session.add(
            OnboardingBankValidation(
                id=new_id(),
                bank_account_id=row.id,
                method="provider",
                provider="fake",
                status="valid",
                cost_inr=spent,
                triggered_by="system",
                requested_at=NOW - timedelta(days=1),
                completed_at=NOW - timedelta(days=1),
            )
        )
        db_session.commit()
    run = run_bank()
    validation = latest(db_session, row)
    assert (validation.status, validation.cost_inr) == ("skipped_budget", None)
    assert run.summary["skippedBudget"] == 1 and run.summary["providerCalls"] == 0
    assert db_session.get(OnboardingAnswerBankAccount, row.id).validation_status == "skipped_budget"


def test_cost_committed_before_the_call(run_bank: Callable, data: Data, db_session: Session) -> None:
    """B11: the row is pending with its cost before verify; a failing call leaves it so (no second paid call)."""
    _, _, row = provider_ready(data, db_session)
    verifier = Raising(db_session)
    run = run_bank(verifier=verifier)
    assert verifier.seen == ("pending", Decimal("10.00"))
    assert (run.status, run.summary["failed"]) == ("succeeded", 1)
    validation = latest(db_session, row)
    assert (validation.status, validation.cost_inr, validation.completed_at) == ("pending", Decimal("10.00"), None)
    assert bank_service.month_spend(db_session, load_settings(db_session), NOW) == Decimal("10.00")
    run_bank()  # pending is not queued: never called again
    assert latest(db_session, row).status == "pending"


def test_interrupted_after_60_minutes(run_bank: Callable, frozen: Clock, data: Data, db_session: Session) -> None:
    _, _, row = provider_ready(data, db_session)
    run_bank(verifier=Raising(db_session))
    frozen.now = NOW + timedelta(minutes=59)
    run_bank()
    assert latest(db_session, row).status == "pending"
    frozen.now = NOW + timedelta(minutes=61)
    run = run_bank()
    validation = latest(db_session, row)
    assert (validation.status, validation.error_code, validation.cost_inr) == ("error", "interrupted", Decimal("10.00"))
    assert run.summary["interrupted"] == 1


# --- Step 2: withdrawn ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["rejected", "deleted", "removed"])
def test_withdrawn(run_bank: Callable, data: Data, db_session: Session, case: str) -> None:
    data.setting("bank_validation.notice_on", ["invalid", "name_mismatch", "error"])
    airport, answer_set = reply_set(data, db_session, bank(ifsc=UNKNOWN_IFSC))
    row = account(db_session, answer_set)
    [queued] = validations_of(db_session, row.id)
    if case == "rejected":
        db_session.get(OnboardingAnswerSet, answer_set.id).status = "rejected"
        db_session.get(OnboardingAnswerSet, answer_set.id).review_note = "test"
    elif case == "deleted":
        db_session.get(OnboardingAirport, airport.id).deleted_at = NOW
    else:
        target = db_session.get(OnboardingAnswerBankAccount, row.id)
        target.removed_at, target.removed_by_user_id = NOW, "someone"
    db_session.commit()
    run = run_bank()
    queued = db_session.get(OnboardingBankValidation, queued.id)
    code = "account_removed" if case == "removed" else "withdrawn"  # DB §8.13 / API §25 (see the MS7 report)
    assert (queued.status, queued.error_code, queued.completed_at, queued.cost_inr) == ("error", code, NOW, None)
    assert run.summary["withdrawn"] == 1 and run.summary["ifscLookups"] == 0
    assert notices(db_session, answer_set) == [] and system_change_sets(db_session, airport.id) == []


# --- Latest only (B11, B40) and acknowledgements (B37) ---------------------------------------------------------------


def test_late_older_result_never_touches_the_account(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set = reply_set(data, db_session, bank(ifsc=UNKNOWN_IFSC))
    row = account(db_session, answer_set)
    [older] = validations_of(db_session, row.id)
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, row.id), "valid")  # a newer result
    newer = latest(db_session, row)
    run_bank()
    older = db_session.get(OnboardingBankValidation, older.id)
    assert (older.status, older.error_code) == ("invalid", "ifsc_not_found")  # kept on its own row
    reloaded = db_session.get(OnboardingAnswerBankAccount, row.id)
    assert (reloaded.validation_status, reloaded.latest_validation_id) == ("valid", newer.id)
    assert len(validations_of(db_session, row.id)) == 2  # no follow-up row
    assert notices(db_session, answer_set) == [] and system_change_sets(db_session, airport.id) == []


def test_late_valid_lookup_inserts_no_follow_up(run_bank: Callable, data: Data, db_session: Session) -> None:
    _, answer_set = reply_set(data, db_session)
    row = account(db_session, answer_set)
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, row.id), "invalid")
    newer = latest(db_session, row)
    run_bank()
    assert latest(db_session, row).id == newer.id and len(validations_of(db_session, row.id)) == 2


def test_new_result_clears_the_ack(run_bank: Callable, data: Data, db_session: Session) -> None:
    _, answer_set, row = provider_ready(data, db_session, "9876541111")
    target = db_session.get(OnboardingAnswerBankAccount, row.id)
    target.mismatch_ack_by_user_id, target.mismatch_ack_at, target.mismatch_ack_reason = "someone", NOW, "older"
    db_session.commit()
    run_bank()
    reloaded = db_session.get(OnboardingAnswerBankAccount, row.id)
    assert reloaded.validation_status == "name_mismatch"
    assert (reloaded.mismatch_ack_at, reloaded.mismatch_ack_by_user_id, reloaded.mismatch_ack_reason) == (
        None,
        None,
        None,
    )


# --- Step 6: notices --------------------------------------------------------------------------------------------------


def test_one_notice_per_set(run_bank: Callable, data: Data, db_session: Session) -> None:
    airport, answer_set = reply_set(
        data, db_session, bank(ifsc=UNKNOWN_IFSC), bank("other_agency_fees", 1, ifsc=UNKNOWN_IFSC)
    )
    run_bank()
    [notice] = notices(db_session, answer_set)
    assert [entry["purpose"] for entry in notice.render_context["accounts"]] == ["bank_aai_ans", "other_agency_fees"]
    assert len(system_change_sets(db_session, airport.id)) == 2  # one per drafted account


def test_second_account_added_to_an_awaiting_notice(run_bank: Callable, data: Data, db_session: Session) -> None:
    _, answer_set = reply_set(data, db_session, bank(ifsc=UNKNOWN_IFSC), bank("other_agency_fees", 1))
    first, second = accounts_of(db_session, answer_set.id)
    run_bank()  # the first lookup fails, the second passes (a manual check waits)
    [notice] = notices(db_session, answer_set)
    assert [entry["bankAccountId"] for entry in notice.render_context["accounts"]] == [first.id]
    loaded = notice.lock_version
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, second.id), "name_mismatch")  # later
    run_bank()
    [notice] = notices(db_session, answer_set)
    assert [entry["bankAccountId"] for entry in notice.render_context["accounts"]] == [first.id, second.id]
    assert notice.lock_version == loaded + 1  # B41: an approver who loaded it before gets 409 stale


def test_sent_notice_not_reused(run_bank: Callable, data: Data, db_session: Session) -> None:
    _, answer_set = reply_set(data, db_session, bank(ifsc=UNKNOWN_IFSC), bank("other_agency_fees", 1))
    first, second = accounts_of(db_session, answer_set.id)
    run_bank()
    [sent] = notices(db_session, answer_set)
    sent.status, sent.queued_at, sent.sent_at = "sent", NOW, NOW
    db_session.commit()
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, second.id), "invalid")
    give_status(db_session, db_session.get(OnboardingAnswerBankAccount, first.id), "invalid")  # already named
    run_bank()
    old, new = notices(db_session, answer_set)
    assert old.id == sent.id and new.status == "awaiting_approval"
    assert [entry["bankAccountId"] for entry in new.render_context["accounts"]] == [second.id]


def test_has_work(data: Data, db_session: Session, run_bank: Callable) -> None:
    assert bank_validation.has_work(db_session) is False
    _, answer_set = reply_set(data, db_session)
    assert bank_validation.has_work(db_session) is True  # a queued validation
    run_bank()  # valid lookup → manual pending: nothing to do
    assert bank_validation.has_work(db_session) is False


def test_has_work_for_an_interrupted_check_alone(
    run_bank: Callable, frozen: Clock, data: Data, db_session: Session
) -> None:
    """B41: a provider check still pending without a reference, requested more than 60 minutes ago, is work by
    itself (no queued validation, no notice candidate)."""
    _, _, row = provider_ready(data, db_session)
    run_bank(verifier=Raising(db_session))  # pending, cost committed, no reference
    assert bank_validation.has_work(db_session) is False
    frozen.now = NOW + timedelta(minutes=61)
    assert bank_validation.has_work(db_session) is True
    run_bank()
    assert (latest(db_session, row).status, latest(db_session, row).error_code) == ("error", "interrupted")
    assert bank_validation.has_work(db_session) is False


def test_no_value_in_logs(
    run_bank: Callable, data: Data, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    _, _, row = provider_ready(data, db_session, "9876541111")
    run_bank(verifier=Raising(db_session))
    text = "\n".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    assert "9876541111" not in text and "Test Airport Authority" not in text and "ABCD0123456" not in text
    assert "bank_validation_failed" in text
