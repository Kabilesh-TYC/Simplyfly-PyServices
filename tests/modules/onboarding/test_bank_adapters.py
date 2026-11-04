"""Bank adapters, ``name_match`` and the ``bank_notice`` templates (PRD API §23.7, §24.4, §25). No database, no
network; invented values only."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path

import jinja2
import pytest
from cryptography.fernet import Fernet

from pyservices.core import crypto as core_crypto
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.templates import EMAIL_SIZE_BUDGET_BYTES, html_size_bytes
from pyservices.modules.onboarding import questions
from pyservices.modules.onboarding.bank import ifsc_lookup, name_match, provider_registry
from pyservices.modules.onboarding.bank.base import IfscLookupUnavailable, InvalidSignature, VerificationResult
from pyservices.modules.onboarding.bank.fake import FakeVerifier, sign
from pyservices.modules.onboarding.bank.ifsc import CsvIfscLookup, IfscInfo, NullIfscLookup
from pyservices.modules.onboarding.bank.manual import ManualVerifier
from pyservices.modules.onboarding.models import OnboardingAnswerBankAccount, OnboardingBankValidation, OnboardingEmail
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.services.bank import write_result

IFSC_CSV = Path(__file__).resolve().parents[2] / "ifsc.csv"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)

# --- name_match (§23.7) -----------------------------------------------------------------------------------------------


def test_titles_and_company_words_dropped() -> None:
    assert name_match("Mr. Ravi Kumar", "RAVI KUMAR") == 100
    assert name_match("M/S Test Airport Pvt. Ltd.", "TEST AIRPORT") == 100
    assert name_match("The Test & Co Company Limited", "test") == 100
    assert name_match("Shri R Kumar", "Smt R Kumar") == 100


def test_word_order_and_punctuation() -> None:
    assert name_match("Kumar, Ravi", "RAVI KUMAR") == 100
    assert name_match("R.K. Sharma", "RK SHARMA") == 100


def test_different_names_score_low() -> None:
    assert name_match("Test Airport Authority", "SOMEONE ELSE") < 50


def test_threshold_boundary(monkeypatch: pytest.MonkeyPatch) -> None:
    """§23.7 step 5: a score equal to ``name_match_threshold_pct`` stays valid; one below it is a name mismatch."""
    cipher = Crypto([("t1", Fernet.generate_key())])
    monkeypatch.setattr(core_crypto, "get_crypto", lambda: cipher)
    score = name_match("Ravi Kumar", "Ravi Kumari")
    assert 0 < score < 100
    for threshold, expected in ((score, "valid"), (score + 1, "name_mismatch")):
        validation = OnboardingBankValidation(id="v1", status="pending")
        account = OnboardingAnswerBankAccount(id="a1", latest_validation_id="v1", validation_status="pending")
        result = VerificationResult(status="valid", name_at_bank="Ravi Kumari")
        settings = {"bank_validation.name_match_threshold_pct": threshold}
        before = write_result(validation, account, result, holder="Ravi Kumar", settings=settings, now=NOW)
        assert (before, validation.name_match_score) == ("pending", score)
        assert validation.status == account.validation_status == expected


# --- Adapters -------------------------------------------------------------------------------------------------------


def test_manual_verifier_makes_no_call() -> None:
    verifier = ManualVerifier()
    assert (verifier.name, verifier.is_async) == ("manual", True)
    assert verifier.verify("Test Holder", "1234567890", "ABCD0123456").status == "pending"
    assert not verifier.has_callback()


@pytest.mark.parametrize(
    ("number", "status", "name"),
    [("123450000", "invalid", None), ("123451111", "valid", "SOMEONE ELSE"), ("123456789", "valid", "Test Holder")],
)
def test_fake_verifier(number: str, status: str, name: str | None) -> None:
    result = FakeVerifier().verify("Test Holder", number, "ABCD0123456")
    assert (result.status, result.name_at_bank) == (status, name)


def test_fake_verifier_pending_and_callback() -> None:
    verifier = FakeVerifier(b"test-secret")
    pending = verifier.verify("Test Holder", "123452222", "ABCD0123456")
    assert pending.status == "pending" and pending.reference
    body = json.dumps({"reference": pending.reference, "status": "valid", "nameAtBank": "TEST HOLDER"}).encode()
    reference, result = verifier.handle_callback({"X-Fake-Signature": sign(b"test-secret", body)}, body)
    assert (reference, result.status, result.name_at_bank) == (pending.reference, "valid", "TEST HOLDER")
    with pytest.raises(InvalidSignature):
        verifier.handle_callback({"X-Fake-Signature": sign(b"other", body)}, body)
    with pytest.raises(InvalidSignature):
        verifier.handle_callback({}, body)
    bad = b'{"reference": "x", "status": "maybe"}'
    with pytest.raises(InvalidSignature):
        verifier.handle_callback({"X-Fake-Signature": sign(b"test-secret", bad)}, bad)


def test_registry_has_the_fake_in_development_only() -> None:
    assert set(provider_registry(Settings(_env_file=None, environment="development"))) == {"fake"}
    assert provider_registry(Settings(_env_file=None, environment="production")) == {}


def test_csv_ifsc_lookup() -> None:
    lookup = CsvIfscLookup(str(IFSC_CSV))
    assert lookup.lookup("abcd0123456") == IfscInfo(bank="Test Bank", branch="Main Branch")
    assert lookup.lookup("WXYZ0000001") is None
    with pytest.raises(IfscLookupUnavailable):
        CsvIfscLookup(str(IFSC_CSV.parent / "missing.csv")).lookup("ABCD0123456")
    with pytest.raises(IfscLookupUnavailable):
        NullIfscLookup().lookup("ABCD0123456")
    assert isinstance(ifsc_lookup(Settings(_env_file=None)), NullIfscLookup)
    assert isinstance(ifsc_lookup(Settings(_env_file=None, ifsc_data_file=str(IFSC_CSV))), CsvIfscLookup)


# --- bank_notice v1 (§24.4) ------------------------------------------------------------------------------------------


def stored_notice(*problems: str) -> OnboardingEmail:
    accounts = [
        email_service.notice_account(f"id-{index}", "bank_aai_ans", index, problem, "12345678904321", "ABCD0123456")
        for index, problem in enumerate(problems or ("invalid",), start=1)
    ]
    return OnboardingEmail(
        kind="bank_validation_notice",
        template_key="bank_notice",
        template_version="1",
        subject="Please check your bank account details – Test Airport",
        render_context={
            "questionnaireVersion": "v3",
            "airportName": "Test Airport",
            "icaoCode": "VTST",
            "recipientName": "Ms Director",
            "senderName": "Test Sender",
            "contactEmail": "onboarding@example.com",
            "contactPhone": "+91 00000 00000",
            "accounts": accounts,
        },
    )


def test_notice_renders_with_the_wording() -> None:
    rendered = email_service.render_stored(stored_notice("invalid", "name_mismatch", "error"))
    assert html_size_bytes(rendered.html) <= EMAIL_SIZE_BUDGET_BYTES
    note = questions.get("v3").BANKING_NOTE
    for part in (rendered.html, rendered.text):
        assert "Dear Ms Director," in part
        assert "Thank you for sharing the details of Test Airport (VTST)." in part
        assert note in part
        assert "Please reply to this email with the corrected account holder name, bank name and branch" in part
        for text in email_service.NOTICE_PROBLEM_TEXT.values():
            assert text in part
    assert "AAI &amp; ANS charges</span>: account ending 4321, IFSC ABCD0•••••• — " in rendered.html
    line = "- AAI & ANS charges: account ending 4321, IFSC ABCD0•••••• — the check could not be completed"
    assert line in rendered.text
    assert "Regards,\nTest Sender · onboarding@example.com · +91 00000 00000" in rendered.text
    assert 'name="color-scheme" content="light only"' in rendered.html and "bgcolor=" in rendered.html
    assert "12345678904321" not in rendered.html + rendered.text and "ABCD0123456" not in rendered.html


def test_notice_paragraphs_justified_from_version_2() -> None:
    """B98: version 2 justifies the paragraphs and the note; version 1 (notices already sent) does not."""
    newest = stored_notice()
    newest.template_version = "2"
    html = email_service.render_stored(newest).html
    for tag in re.findall(r'<[a-z0-9]+ class="(?:p|note|signoff|signature-meta)"[^>]*>', html):
        assert "text-align: justify" in tag, tag
    assert "text-align: justify" not in email_service.render_stored(stored_notice()).html
    assert email_service.render_stored(newest).text == email_service.render_stored(stored_notice()).text


def test_notice_strict_undefined() -> None:
    email = stored_notice()
    del email.render_context["accounts"][0]["accountEnding"]
    with pytest.raises(KeyError):
        email_service.render_stored(email)
    with pytest.raises(jinja2.UndefinedError):
        email_service._text_environment().get_template("email/bank_notice.txt.j2").render(accounts=[])


def test_notice_account_masks() -> None:
    entry = email_service.notice_account("id", "other_agency_fees", 2, "invalid", "1234 5678", "SBIN0001234")
    assert entry["purposeLabel"] == "Other agency fees"
    assert (entry["accountEnding"], entry["ifscMasked"]) == ("5678", "SBIN0••••••")
    short = email_service.notice_account("id", "bank_aai_ans", 1, "invalid", "12345", "SBIN0001234")
    assert short["accountEnding"] == "••••"  # mask_account_number shows nothing of a short number
