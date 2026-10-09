"""The MS7 demo, end to end (PRD API §27): a reply set arrives with an account whose holder name does not match the
bank's (``FakeVerifier``, number ending ``1111``); the bank job checks the IFSC, then the provider, and finds a name
mismatch. Confirming returns 409 ``mismatch_ack_required`` until the mismatch is acknowledged with a reason. The
drafted notice waits for approval and the sender does not send it; after §12.8 approve the sender sends it
(``FakeMailer``) with the masked account ending only."""

from collections.abc import Callable
from functools import partial
from pathlib import Path

from api.answer_data import accounts_of, bank, make_set, submission
from api.conftest import (  # noqa: F401 - fixtures (view_default: the admin's `view`, B44)
    COMPANY,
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
from fakes import FakeMailer
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.config import Settings
from pyservices.core.jobs import run_job
from pyservices.modules.onboarding.bank.fake import FakeVerifier
from pyservices.modules.onboarding.bank.ifsc import CsvIfscLookup
from pyservices.modules.onboarding.jobs import bank_validation
from pyservices.modules.onboarding.models import OnboardingAnswerSet, OnboardingEmail

BASE = "/api/v1/onboarding"
IFSC_CSV = Path(__file__).resolve().parent.parent / "ifsc.csv"
NUMBER = "5555001111"  # FakeVerifier: valid, with the name SOMEONE ELSE


def test_ms7_demo(
    run_sender: Callable,
    mailer: FakeMailer,
    data: Data,
    db_session: Session,
    app_settings: Settings,
    client: TestClient,  # noqa: F811
    admin: str,  # noqa: F811
    boss: str,  # noqa: F811
) -> None:
    from api.conftest import bearer

    data.setting("mailing.enabled", True)
    data.setting("bank_validation.provider", "fake")
    data.setting("bank_validation.price_per_check_inr", 10)
    data.setting("bank_validation.monthly_budget_inr", 100)
    airport = data.airport(name="Demo Test Airport")
    data.recipient(airport, name="Ms Director", email="director@demo.example.com")

    # A reply set arrives (§23.5): its account gets an IFSC lookup (§23.7 step 1).
    answer_set = make_set(db_session, airport, submission(accounts=[bank(account_number=NUMBER)]))
    [account] = accounts_of(db_session, answer_set.id)

    def run_bank() -> None:
        fn = partial(
            bank_validation.run,
            settings=app_settings,
            company=COMPANY,
            verifiers={"fake": FakeVerifier()},
            ifsc=CsvIfscLookup(str(IFSC_CSV)),
        )
        db_session.flush()
        run = run_job("onboarding", "bank_validation", fn, trigger="schedule", connection=db_session.connection())
        assert run.status == "succeeded", run.error
        db_session.expire_all()

    run_bank()  # the IFSC is found: a provider check is queued
    run_bank()  # the provider answers with another name: name_mismatch, and a notice is drafted
    shown = client.get(f"{BASE}/bank-accounts/{account.id}", headers=bearer(admin)).json()
    assert shown["validation"]["status"] == "name_mismatch" and shown["validation"]["nameMatchScore"] < 80
    assert shown["accountNumber"] == "••••1111"

    # Confirm is refused until the mismatch is acknowledged with a reason (§11.5).
    def confirm(**body):
        lock = db_session.get(OnboardingAnswerSet, answer_set.id, populate_existing=True).lock_version
        url = f"{BASE}/answer-sets/{answer_set.id}/confirm"
        return client.post(url, json={"lockVersion": lock} | body, headers=bearer(admin))

    refused = confirm()
    assert refused.status_code == 409 and refused.json()["code"] == "mismatch_ack_required"
    assert refused.json()["details"] == [{"bankAccountId": account.id}]
    confirmed = confirm(bankMismatchAcks=[{"bankAccountId": account.id, "reason": "Trading name of the operator"}])
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"

    # The notice waits for approval: the sender leaves it.
    [notice] = db_session.scalars(select(OnboardingEmail).where(OnboardingEmail.answer_set_id == answer_set.id)).all()
    assert (notice.kind, notice.status) == ("bank_validation_notice", "awaiting_approval")
    run_sender()
    assert mailer.sent == []
    listed = client.get(f"{BASE}/bank-notices", headers=bearer(admin)).json()
    assert [item["id"] for item in listed["items"]] == [notice.id]

    # Approved (§12.8), it is sent with the masked account values only.
    approved = client.post(
        f"{BASE}/bank-notices/{notice.id}/approve", json={"lockVersion": notice.lock_version}, headers=bearer(admin)
    )
    assert approved.status_code == 202, approved.text
    assert run_sender().summary["sent"] == 1
    [sent] = mailer.sent
    assert sent.to == ["director@demo.example.com"]
    assert sent.subject == "Please check your bank account details – Demo Test Airport"
    assert sent.reply_to.startswith("desk+onb-")  # a reply to the notice is matched like any reply
    for part in (sent.html, sent.text):
        assert "account ending 1111, IFSC ABCD0••••••" in part
        assert NUMBER not in part and "ABCD0123456" not in part
    assert "the account holder name registered with the bank does not match the name you provided" in sent.text
    assert db_session.get(OnboardingEmail, notice.id, populate_existing=True).status == "sent"
