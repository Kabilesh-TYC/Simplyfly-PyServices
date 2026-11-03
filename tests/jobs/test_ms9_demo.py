"""The MS9 demo, end to end (PRD API §27): the full bank export opens only with the password shown in its header; a
reply below the AI threshold is parsed through ``FakeAiProvider`` with masking (no real value reaches the fake); a
reply parsed after the monthly AI budget is spent is flagged ``aiSkippedBudget``; a public form submission becomes a
``needs_review`` answer set. Fake bank values and example.com addresses only."""

import io
import re
from collections.abc import Callable

import msoffcrypto
import openpyxl
import pytest
from api.conftest import (  # noqa: F401 - fixtures
    boss,
    client,
    confirm_superadmin,
    db_app,
    make_db_app,
    session_calls,
    stand_in_directory,
)
from api.factory import Data
from fakes import FakeImap
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import crypto
from pyservices.core.ai.fake import FakeAiProvider
from pyservices.core.crypto import token_hash
from pyservices.core.models.core import CoreAiCall
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingAnswerSet, OnboardingInboundEmail
from pyservices.modules.onboarding.services.answers import Submission

from .conftest import ALL_MAIL, NOW
from .messages import message, reply_address, reply_token, sent_email
from .test_answer_sets import bank, confirm, create

BASE = "/api/v1/onboarding"
REPLY = (
    "Our account for AAI charges: Test Airport Authority, Test Bank Main Branch, account 0012 3456 7890, "
    "IFSC ABCD0123456.\n"
    "1.4 PPR mandatory: Yes\n"
)


def newest_set(db_session: Session, airport_id: str) -> OnboardingAnswerSet:
    db_session.expire_all()
    return db_session.scalars(
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.airport_id == airport_id)
        .order_by(OnboardingAnswerSet.created_at.desc(), OnboardingAnswerSet.id.desc())
        .limit(1)
    ).one()


def ai_answer(masked: str) -> dict:
    number, ifsc = re.findall(r"\[\[(?:NUM|IFSC)_\d+\]\]", masked)
    account = {
        "purpose": "bank_aai_ans",
        "position": 1,
        "accountHolder": "Test Airport Authority",
        "bankBranch": "Test Bank Main Branch",
        "accountNumber": number,
        "ifsc": ifsc,
    }
    return {"answers": {"slot_format": True}, "bankAccounts": [account]}


def test_ms9_demo(
    client: TestClient,  # noqa: F811
    boss: str,  # noqa: F811
    data: Data,
    db_session: Session,
    imap: FakeImap,
    run_inbox: Callable,
) -> None:
    from api.conftest import bearer

    # 1. The full bank export opens only with the shown password.
    exported = data.airport(icao_code="VMSA", name="Export Test Airport")
    current, _ = create(db_session, exported, _content())
    confirm(db_session, current)
    response = client.post(
        f"{BASE}/exports/bank", json={"airportIds": None, "reason": "Payments"}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    password = response.headers["X-Export-Password"]
    office = msoffcrypto.OfficeFile(io.BytesIO(response.content))
    with pytest.raises(Exception):  # noqa: B017 - the wrong password
        office.load_key(password="not-the-password")
        office.decrypt(io.BytesIO())
    office = msoffcrypto.OfficeFile(io.BytesIO(response.content))
    office.load_key(password=password)
    plain = io.BytesIO()
    office.decrypt(plain)
    rows = list(openpyxl.load_workbook(plain, read_only=True).active.iter_rows(values_only=True))
    assert rows[1][:8] == (
        "VMSA",
        "Export Test Airport",
        "bank_aai_ans",
        1,
        "Test Airport Authority",
        "Test Bank, Main Branch",
        "1234567890",
        "ABCD0123456",
    )

    # 2. A reply below the AI threshold: parsed through the fake with masking.
    replied = data.airport(icao_code="VMSB")
    data.recipient(replied, email="director@example.org")
    email = sent_email(data, replied, data.cycle(replied))
    imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), body=REPLY))
    fake = FakeAiProvider(ai_answer)
    assert run_inbox(ai=fake).summary["answerSetsCreated"] == 1
    [(masked, _, _, _)] = fake.calls
    assert "0012 3456 7890" not in masked and "ABCD0123456" not in masked
    parsed = newest_set(db_session, replied.id)
    assert parsed.parse_method == "rules_ai" and parsed.field_meta["bank.bank_aai_ans.1"]["source"] == "ai"
    detail = client.get(f"{BASE}/answer-sets/{parsed.id}", headers=bearer(boss)).json()
    assert detail["bankAccounts"][0]["accountNumber"] == "••••7890"
    assert detail["flags"]["aiSkippedBudget"] is False

    # 3. The budget is spent: the next reply is parsed by the rules alone and flagged.
    data.setting("ai.monthly_budget_usd", 0)
    skipped = data.airport(icao_code="VMSC")
    data.recipient(skipped, email="director@example.org")
    email = sent_email(data, skipped, data.cycle(skipped))
    imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), body=REPLY))
    run_inbox(manual=True, ai=fake)  # a manual run always reads the mailbox
    assert len(fake.calls) == 1  # no second call
    flagged = newest_set(db_session, skipped.id)
    inbound = db_session.get(OnboardingInboundEmail, flagged.inbound_email_id)
    assert db_session.get(CoreAiCall, inbound.ai_call_id).status == "skipped_budget"
    detail = client.get(f"{BASE}/answer-sets/{flagged.id}", headers=bearer(boss)).json()
    assert (detail["parseMethod"], detail["flags"]["aiSkippedBudget"]) == ("rules", True)
    listed = client.get(f"{BASE}/answer-sets?aiSkippedBudget=true", headers=bearer(boss)).json()["items"]
    assert [item["id"] for item in listed] == [flagged.id]

    # 4. A public form submission becomes a needs_review set.
    form_airport = data.airport(icao_code="VMSD")
    email = sent_email(data, form_airport, data.cycle(form_airport), link_expires_at=NOW.replace(year=2027))
    token = crypto.get_hmac().email_token(email.id, "form")
    assert email.form_token_hash == token_hash(token)
    page = client.get(f"{BASE}/public/forms/{token}")
    assert page.status_code == 200 and "VMSD" in page.text
    body = {
        "answers": [{"questionKey": "ppr_mandatory", "value": True}],
        "contacts": {"aocc": [{"organizationName": "AOCC", "email": "aocc@example.com"}]},
        "submittedByEmail": "director@example.org",
        "affirmed": True,
    }
    submitted = client.post(f"{BASE}/public/forms/{token}", json=body)
    assert submitted.status_code == 201, submitted.text
    answer_set = newest_set(db_session, form_airport.id)
    assert (answer_set.status, answer_set.channel, answer_set.email_id) == ("needs_review", "hosted_form", email.id)
    assert submitted.json()["reference"] == answer_set.id[:8].upper()
    review = client.get(f"{BASE}/answer-sets?status=needs_review", headers=bearer(boss)).json()["items"]
    assert answer_set.id in {item["id"] for item in review}
    assert db_session.get(OnboardingAirport, form_airport.id).current_answer_set_id is None  # waits for review


def _content() -> Submission:
    content = Submission()
    content.answers["ppr_mandatory"] = True
    content.bank_accounts = [bank()]
    return content
