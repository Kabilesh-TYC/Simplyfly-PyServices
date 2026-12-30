"""The rules parser (PRD API §23.5 steps 1-8), carry-over (B13) and the B20 parser cases — pure functions, no
database. Fixtures under ``replies/`` use example.com addresses and fake bank values only."""

from pathlib import Path

import pytest

from pyservices.modules.onboarding.emails import reply_draft_body
from pyservices.modules.onboarding.jobs.parsing import (
    QUESTION_COUNT,
    carry_over,
    cut_quoted,
    parse_reply_text,
    question_blocks,
    reply_text,
    yes_no,
)
from pyservices.modules.onboarding.models import OnboardingAnswerBankAccount
from pyservices.modules.onboarding.services.answers import (
    ANSWER_KEYS,
    BankValue,
    ContactValue,
    CurrentContent,
    Submission,
)

REPLIES = Path(__file__).parent / "replies"
HIGH = {"source": "rules", "confidence": "high"}
LOW = {"source": "rules", "confidence": "low"}
CARRIED = {"source": "carried", "confidence": "high"}


def fixture(name: str) -> str:
    return (REPLIES / name).read_text(encoding="utf-8")


def parse(text: str):
    return parse_reply_text(text)


def emails(result, category: str) -> list[str | None]:
    return [contact.email for contact in result.submission.contacts.get(category, [])]


def phones(result, category: str) -> list[str | None]:
    return [contact.phone for contact in result.submission.contacts.get(category, [])]


def accounts(result, purpose: str) -> list[BankValue]:
    return [account for account in result.submission.bank_accounts if account.purpose == purpose]


# --- The draft fixtures (§25) ------------------------------------------------------------------------------------


def test_full_draft() -> None:
    result = parse(fixture("full_draft.txt"))
    answers = result.submission.answers
    assert result.found == QUESTION_COUNT and result.ratio == 100
    assert result.warnings == []
    assert answers == {
        "slot_format": True,
        "slot_followup": True,
        "ppr_mandatory": False,
        "landing_parking_restrictions": "Maximum parking 48 hours on the general aviation apron.",
        "atc_satco_not_applicable": None,
        "security_team_required": True,
        "gha_none_available": None,
        "catering_none_available": None,
        "mro_none_available": None,
    }
    assert emails(result, "slot_request") == ["slots@example.com"]
    assert phones(result, "slot_followup") == ["+91 98765 43210"]
    [aocc] = result.submission.contacts["aocc"]
    assert (aocc.organization_name, aocc.email, aocc.phone) == ("AOCC desk", "aocc@example.com", "044 1234 5678")
    assert emails(result, "atc") == ["atc@example.com"] and emails(result, "satco") == ["satco@example.com"]
    assert result.submission.contacts["satco"][0].organization_name == "SATCO office"
    [security] = result.submission.contacts["security_org"]
    assert (security.organization_name, security.phone) == ("Test Security Services", "98765 00001")
    assert emails(result, "gha") == ["gha@example.com"] and emails(result, "catering") == ["catering@example.com"]
    assert phones(result, "mro") == ["98765 00003"] and emails(result, "mro") == [None]
    [aai] = accounts(result, "bank_aai_ans")
    assert (aai.account_holder, aai.bank_branch, aai.account_number, aai.ifsc, aai.billing_email) == (
        "Test Airport Authority",
        "Test Bank, Main Branch",
        "001234567890",  # normalised (DB §10.4)
        "ABCD0123456",
        "billing@example.com",
    )
    assert [a.position for a in accounts(result, "other_agency_fees")] == [1]
    assert result.submission.field_meta["bank.bank_aai_ans.1"] == HIGH
    assert result.submission.field_meta["slot_format"] == HIGH
    assert "regards" not in str(result.submission).lower()  # the signature after "Attachments" belongs to nothing


def test_short_labels_draft() -> None:
    result = parse(fixture("short_labels.txt"))
    answers = result.submission.answers
    assert (answers["slot_format"], answers["slot_followup"], answers["ppr_mandatory"]) == (False, False, True)
    assert answers["landing_parking_restrictions"] == "None"
    assert answers["atc_satco_not_applicable"] is True
    assert answers["security_team_required"] is False
    assert (answers["catering_none_available"], answers["mro_none_available"]) == (True, True)
    assert answers["gha_none_available"] is None and emails(result, "gha") == ["gha@example.com"]
    assert [a.purpose for a in result.submission.bank_accounts] == ["bank_aai_ans"]  # empty fields give no account
    assert result.found == 12  # 4.2 and 4.3 left empty


def test_numbers_only_draft() -> None:
    result = parse(fixture("numbers_only.txt"))
    answers = result.submission.answers
    assert (answers["slot_format"], answers["slot_followup"], answers["ppr_mandatory"]) == (True, True, False)
    assert phones(result, "slot_followup") == ["98765 43210"]
    assert emails(result, "aocc") == ["aocc@example.com"]
    assert answers["gha_none_available"] is True
    [account] = accounts(result, "bank_aai_ans")  # the five-field line of the shortest draft
    assert (account.account_holder, account.account_number, account.ifsc, account.billing_email) == (
        "Test Airport Authority",
        "0012345678",
        "ABCD0123456",
        "billing@example.com",
    )
    assert account.bank_branch == "Test Bank Main Branch"
    assert result.found == 8  # 1.1-1.4, 2.1, 2.4, 3.1, 4.1


def test_every_draft_level_is_read_back() -> None:
    """The labels the reply draft writes (emails.reply_draft_body) are the ones the parser reads, at every level."""
    for level in range(5):
        lines = reply_draft_body("Test Airport", level).splitlines()
        filled = "\n".join(line + "Yes" if line.startswith(("1.1", "1.4")) else line for line in lines)
        result = parse(filled)
        assert result.submission.answers["slot_format"] is True, level
        assert result.submission.answers["ppr_mandatory"] is True, level
        assert result.found == 2, level


def test_bank_five_field_line() -> None:
    text = (
        "4.2 Bank details for Landing, Parking & Housing charges: Test Holder, Test Bank City Branch, 99887766, "
        "abcd0654321, fees@example.com\n"
    )
    [account] = accounts(parse(text), "bank_landing_parking_housing")
    assert (account.account_holder, account.bank_branch, account.account_number, account.ifsc) == (
        "Test Holder",
        "Test Bank City Branch",
        "99887766",
        "ABCD0654321",
    )
    assert account.billing_email == "fees@example.com"


def test_two_other_agency_accounts() -> None:
    text = """4.3 Bank details for other agency fees:
Account holder name: Test Fuel Agency
Bank name & branch: Test Bank, Airport Branch
Account number: 5566778899
IFSC: ABCD0111111
Billing email ID: fuel@example.com
Account holder name: Test Cargo Agency
Bank name and branch: Test Bank, Cargo Branch
Account number: 6677889900
IFSC code: ABCD0222222
Billing email: cargo@example.com
"""
    result = parse(text)
    first, second = accounts(result, "other_agency_fees")
    assert (first.position, first.account_holder, first.account_number) == (1, "Test Fuel Agency", "5566778899")
    assert (second.position, second.account_holder, second.ifsc) == (2, "Test Cargo Agency", "ABCD0222222")
    assert (first.billing_email, second.billing_email) == ("fuel@example.com", "cargo@example.com")
    assert result.submission.field_meta["bank.other_agency_fees.2"] == HIGH


@pytest.mark.parametrize(
    "quote",
    [
        "On Wed, 7 Oct 2026 at 12:00, Desk <desk@example.com> wrote:",
        "On Wed, 7 Oct 2026 at 12:00, Desk <\ndesk@example.com> wrote:",
        "-----Original Message-----",
        "________________________________",
        "From: Desk <desk@example.com>\nTo: Airport <apd@example.org>\nSent: Wednesday, 7 October 2026 12:00",
    ],
    ids=["on-wrote", "on-wrote-broken", "original-message", "underscores", "from-sent"],
)
def test_quoted_text_is_cut(quote: str) -> None:
    text = f"1.4 PPR mandatory: No\n\n{quote}\n1.1 Slot format: Yes\n2.1 AOCC contact: quoted@example.com\n"
    result = parse(text)
    assert result.submission.answers["ppr_mandatory"] is False
    assert result.submission.answers["slot_format"] is None and result.found == 1


def test_lines_starting_with_gt_are_dropped() -> None:
    assert cut_quoted("1.4 PPR mandatory: Yes\n> 1.1 Slot format: Yes\n") == ["1.4 PPR mandatory: Yes"]
    assert parse("> 1.1 Slot format: Yes\n").found == 0


def test_html_only_reply() -> None:
    text = reply_text(None, fixture("html_only.html"))
    result = parse(text)
    answers = result.submission.answers
    assert (answers["slot_format"], answers["ppr_mandatory"]) == (True, False)
    assert answers["landing_parking_restrictions"] == "Night landing & parking on request"
    assert emails(result, "slot_request") == ["slots@example.com"]
    assert answers["slot_followup"] is None  # only in the quoted part
    assert result.found == 4


def test_text_body_wins_over_html() -> None:
    assert reply_text("1.4 PPR mandatory: Yes", "<p>1.4 PPR mandatory: No</p>") == "1.4 PPR mandatory: Yes"
    assert reply_text(None, None) == ""


GHA = "3.1 Ground Handling Agencies (GHAs): Test Handling Ltd, gha@example.com, 98765 00024"
ALPHA = "Alpha Handling Ltd, alpha@example.com, 98765 00001"
BETA = "Beta Handling Ltd, beta@example.com, 98765 00002"


def test_lines_broken_by_gmail_are_joined() -> None:
    """B120: Gmail breaks the plain text at about 77 characters; its HTML has the lines whole."""
    text = (
        "2.3 ATC and SATCO email ID & phone: ATC tower, reply.atc@example.com, 98765\r\n"
        "00022\r\n"
        "3.1 Ground Handling Agencies (GHAs): Test Handling Ltd,\r\n"
        "gha@example.com, 98765\r\n"
        "00024\r\n"
        "\r\n"
        "4.1 Bank details for AAI & ANS charges:\r\n"
        "Account holder name: Airports Authority of India Test Airport Collection\r\n"
        "Account\r\n"
        "Account number: 1234567890\r\n"
    )
    html = (
        '<div dir="ltr">2.3 ATC and SATCO email ID &amp; phone: ATC tower, '
        '<a href="mailto:reply.atc@example.com">reply.atc@example.com</a>, 98765 00022<br>'
        f"{GHA}<br><br>4.1 Bank details for AAI &amp; ANS charges:<br>"
        "Account holder name: Airports Authority of India Test Airport Collection Account<br>"
        "Account number: 1234567890</div>"
    )
    result = parse(reply_text(text, html))
    [atc] = result.submission.contacts["atc"]
    assert (atc.organization_name, atc.email, atc.phone) == ("ATC tower", "reply.atc@example.com", "98765 00022")
    [gha] = result.submission.contacts["gha"]
    assert (gha.organization_name, gha.email, gha.phone) == ("Test Handling Ltd", "gha@example.com", "98765 00024")
    [account] = accounts(result, "bank_aai_ans")
    assert account.account_holder == "Airports Authority of India Test Airport Collection Account"
    assert account.account_number == "1234567890"


@pytest.mark.parametrize(
    "html",
    [
        f"<div>3.1 GHAs:<br>{ALPHA}<br>{BETA}</div>",
        f"<div>3.1 GHAs:</div><div>{ALPHA}</div><div>{BETA}</div>",
        f"<p>3.1 GHAs:</p>\n<p>{ALPHA}</p>\n<p>{BETA}</p>",
        f"<p>3.1 GHAs:</p><ul><li>{ALPHA}</li> <li>{BETA}</li></ul>",
        f"<p>3.1 GHAs:</p><table><tr><td>{ALPHA}</td> <td>{BETA}</td></tr></table>",
        f"<pre>3.1 GHAs:\n{ALPHA}\n{BETA}</pre>",
    ],
    ids=["br", "div", "p", "list", "table", "pre"],
)
def test_lines_written_apart_stay_apart(html: str) -> None:
    text = f"3.1 GHAs:\n{ALPHA}\n{BETA}"
    assert reply_text(text, html) == text


def test_a_line_is_joined_despite_bold_marks_and_spaces() -> None:
    text = "*3.1 GHAs:* Test Handling Ltd,\ngha@example.com"
    html = "<div><b>3.1 GHAs:</b>&nbsp;Test Handling Ltd, gha@example.com</div>"
    assert reply_text(text, html) == "*3.1 GHAs:* Test Handling Ltd, gha@example.com"


def test_without_html_the_text_is_unchanged() -> None:
    text = "3.1 GHAs: Test Handling Ltd,\r\ngha@example.com\r\n"
    assert reply_text(text, None) == text


def test_none_available_flags() -> None:
    text = (
        "2.3 ATC and SATCO email ID & phone: N/A\n"
        "3.1 Ground Handling Agencies: None\n"
        "3.2 Catering Providers: nil\n"
        "3.3 MRO service providers: Not available at present\n"
    )
    result = parse(text)
    answers = result.submission.answers
    assert answers["atc_satco_not_applicable"] is True
    assert (answers["gha_none_available"], answers["catering_none_available"], answers["mro_none_available"]) == (
        True,
        True,
        True,
    )
    assert result.submission.contacts == {}
    assert result.found == 4


def test_nothing_found() -> None:
    result = parse("Thank you, we will reply next week.\n\nRegards,\nTest Airport")
    assert (result.found, result.ratio, result.submission.contacts, result.submission.bank_accounts) == (0, 0, {}, [])
    assert all(value is None for value in result.submission.answers.values())


def test_unrecognised_yes_no_is_null_and_low() -> None:
    result = parse("1.4 PPR mandatory: Only for night operations\n")
    assert result.submission.answers["ppr_mandatory"] is None
    assert result.submission.field_meta["ppr_mandatory"] == LOW
    assert result.found == 0


def test_yes_no_first_word() -> None:
    assert [yes_no(text) for text in ("Yes, attached", "y", "TRUE.", "No - none", "n", "false", "maybe", "")] == [
        True,
        True,
        True,
        False,
        False,
        False,
        None,
        None,
    ]


def test_long_block_is_low_and_text_cut_to_500() -> None:
    lines = "\n".join(f"Rule {n}: no parking on taxiway {n}" + " x" * 30 for n in range(8))
    result = parse(f"2.2 Landing or parking restrictions:\n{lines}\n")
    value = result.submission.answers["landing_parking_restrictions"]
    assert len(value) == 500 and value.startswith("Rule 0")
    assert result.submission.field_meta["landing_parking_restrictions"] == LOW


def test_question_blocks_end_at_the_attachments_line() -> None:
    blocks = question_blocks(["intro", "1.1 Slot format: Yes", "more", "Attachments: see file", "after", "5.1 x: y"])
    assert blocks == {"slot_format": ["Yes", "more"]}


def test_invalid_bank_values_are_left_empty_and_low() -> None:
    text = """4.1 Bank details:
Account holder name: Test Airport Authority
Account number: 12-34-5ſ
IFSC: NOT-AN-IFSC
Billing email ID: not an address
"""
    result = parse(text)
    [account] = accounts(result, "bank_aai_ans")
    assert (account.account_holder, account.account_number, account.ifsc, account.billing_email) == (
        "Test Airport Authority",
        None,
        None,
        None,
    )
    assert result.submission.field_meta["bank.bank_aai_ans.1"] == LOW


def test_non_ascii_contact_email_is_dropped() -> None:
    result = parse("2.1 AOCC contact: AOCC, opé@example.com, 044 1234 5678\n")
    [contact] = result.submission.contacts["aocc"]
    assert (contact.email, contact.phone) == (None, "044 1234 5678")
    assert result.submission.field_meta["contacts.aocc"] == LOW
    assert "email_dropped" in result.warnings


# --- B20 parser cases ----------------------------------------------------------------------------------------------


def test_b20_two_holder_names_give_two_accounts() -> None:
    text = """4.1 Bank details:
Account holder name: First Holder
Account number: 1111111111
IFSC: ABCD0000001
Account holder name: Second Holder
Account number: 2222222222
IFSC: ABCD0000002
"""
    first, second = accounts(parse(text), "bank_aai_ans")
    assert (first.account_holder, first.account_number, first.ifsc) == ("First Holder", "1111111111", "ABCD0000001")
    assert (second.account_holder, second.account_number, second.ifsc) == ("Second Holder", "2222222222", "ABCD0000002")


def test_b20_second_account_number_starts_a_new_account() -> None:
    text = """4.1 Bank details:
Account holder name: Only Holder
Account number: 1111111111
IFSC: ABCD0000001
Account number: 2222222222
IFSC: ABCD0000002
"""
    result = parse(text)
    first, second = accounts(result, "bank_aai_ans")
    assert (first.account_holder, first.account_number) == ("Only Holder", "1111111111")
    assert (second.account_holder, second.account_number, second.ifsc) == (None, "2222222222", "ABCD0000002")


def test_b20_second_billing_email_stays_on_the_account() -> None:
    text = """4.1 Bank details:
Account holder name: Only Holder
Account number: 1111111111
Billing email ID: first@example.com
Billing email ID: second@example.com
"""
    result = parse(text)
    [account] = accounts(result, "bank_aai_ans")
    assert account.billing_email == "first@example.com"
    assert result.submission.field_meta["bank.bank_aai_ans.1"] == LOW


def test_b20_account_with_only_bank_name_or_billing_email_is_dropped() -> None:
    text = """4.1 Bank details:
Bank name & branch: Test Bank, Main Branch
Billing email ID: billing@example.com
"""
    result = parse(text)
    assert accounts(result, "bank_aai_ans") == []
    assert result.warnings == ["account_dropped"]
    assert result.found == 0


def test_b20_five_field_line_with_two_billing_emails_is_one_account() -> None:
    text = "4.1: Test Holder, Test Bank, 1111111111, ABCD0000001, one@example.com, two@example.com\n"
    result = parse(text)
    [account] = accounts(result, "bank_aai_ans")
    assert account.billing_email == "one@example.com"
    assert result.submission.field_meta["bank.bank_aai_ans.1"] == LOW


def test_b20_fourth_aai_account_is_dropped() -> None:
    lines = "\n".join(f"Account holder name: Holder {n}\nAccount number: {n}{n}{n}{n}{n}{n}" for n in range(1, 5))
    result = parse(f"4.1 Bank details:\n{lines}\n")
    kept = accounts(result, "bank_aai_ans")
    assert [account.account_holder for account in kept] == ["Holder 1", "Holder 2", "Holder 3"]
    assert "account_limit" in result.warnings
    assert all(result.submission.field_meta[f"bank.bank_aai_ans.{n}"] == LOW for n in (1, 2, 3))


def test_b20_several_values_on_one_line() -> None:
    result = parse("2.1 AOCC: ops@example.in, duty@example.in, 044 1234 5678\n")
    first, second = result.submission.contacts["aocc"]
    assert (first.email, first.phone) == ("ops@example.in", "044 1234 5678")  # the phone goes on the first
    assert (second.email, second.phone) == ("duty@example.in", None)
    assert result.submission.field_meta["contacts.aocc"] == LOW


def test_b20_slot_request_with_three_emails() -> None:
    result = parse("1.2 Slot request email ID(s): a@example.com, b@example.com; c@example.com\n")
    assert emails(result, "slot_request") == ["a@example.com", "b@example.com", "c@example.com"]


def test_b20_contact_limit_and_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pyservices.modules.onboarding.services.answers.MAX_CONTACTS", 10)
    lines = "\n".join(f"Agency {n}, gha{n}@example.com" for n in range(12))
    result = parse(f"3.1 Ground Handling Agencies:\n{lines}\n")
    assert len(result.submission.contacts["gha"]) == 10
    assert "contact_limit" in result.warnings
    assert result.submission.field_meta["contacts.gha"] == LOW
    # 1.3 gives one slot_followup contact per phone; an email there gives no contact (the category needs a phone)
    assert parse("1.3 Slot approval follow-up: Yes, desk@example.com\n").submission.contacts == {}


# --- Carry-over (B13, B20) -----------------------------------------------------------------------------------------


def account(purpose: str, position: int) -> OnboardingAnswerBankAccount:
    return OnboardingAnswerBankAccount(id=f"{purpose}-{position}", purpose=purpose, position=position)


def current(**values) -> CurrentContent:
    defaults = {
        "answer_set_id": "current",
        "answers": dict.fromkeys(ANSWER_KEYS) | {"ppr_mandatory": True, "gha_none_available": None},
        "contacts": {
            "aocc": [ContactValue(email="aocc@example.com")],
            "gha": [ContactValue(organization_name="Old GHA", email="old@example.com")],
        },
        "bank_accounts": [account("bank_aai_ans", 1), account("bank_aai_ans", 2), account("other_agency_fees", 1)],
    }
    return CurrentContent(**(defaults | values))


def test_carry_over_fills_only_what_the_reply_left_empty() -> None:
    reply = parse("4.1: Test Holder, Test Bank, 1111111111, ABCD0000001, billing@example.com\n")
    found = reply.found
    submission = carry_over(reply.submission, current())
    assert submission.answers["ppr_mandatory"] is True and submission.field_meta["ppr_mandatory"] == CARRIED
    assert submission.contacts["aocc"][0].email == "aocc@example.com"
    assert submission.field_meta["contacts.aocc"] == CARRIED
    aai = [value for value in submission.bank_accounts if value.purpose == "bank_aai_ans"]
    assert len(aai) == 1 and aai[0].copy_of is None  # B20: the reply's one account, the second never comes back
    [fees] = [value for value in submission.bank_accounts if value.purpose == "other_agency_fees"]
    assert fees.copy_of.id == "other_agency_fees-1" and submission.field_meta["bank.other_agency_fees.1"] == CARRIED
    assert submission.field_meta["bank.bank_aai_ans.1"] == HIGH
    assert reply.found == found == 1  # found counts only what the reply contained


def test_carry_over_copies_every_account_of_an_unanswered_purpose() -> None:
    submission = carry_over(parse("1.4 PPR mandatory: No\n").submission, current())
    copied = [(value.purpose, value.position) for value in submission.bank_accounts]
    assert copied == [("bank_aai_ans", 1), ("bank_aai_ans", 2), ("other_agency_fees", 1)]
    assert submission.answers["ppr_mandatory"] is False  # answered: never mixed with the current value


def test_none_available_is_not_overwritten_by_carried_contacts() -> None:
    submission = carry_over(parse("3.1 Ground Handling Agencies: None\n").submission, current())
    assert submission.answers["gha_none_available"] is True
    assert "gha" not in submission.contacts


def test_no_current_set_nothing_carried() -> None:
    reply = parse("1.4 PPR mandatory: No\n").submission
    assert carry_over(reply, None) is reply
    assert Submission().answers == dict.fromkeys(ANSWER_KEYS)


# --- B33: the unit of carry-over is the question --------------------------------------------------------------------


def test_b33_satco_only_carries_no_atc() -> None:
    contacts = {"atc": [ContactValue(email="old-atc@example.com")], "satco": [ContactValue(email="old@example.com")]}
    reply = parse("2.3 ATC and SATCO: SATCO, satco@example.com\n").submission
    submission = carry_over(reply, current(contacts=contacts))
    assert "atc" not in submission.contacts
    assert [c.email for c in submission.contacts["satco"]] == ["satco@example.com"]
    assert submission.field_meta["contacts.satco"]["source"] == "rules"


def test_b33_listed_ghas_carry_no_none_available_flag() -> None:
    answers = dict.fromkeys(ANSWER_KEYS) | {"gha_none_available": True}
    reply = parse("3.1 Ground Handling Agencies: Test Handling Ltd, gha@example.com\n").submission
    submission = carry_over(reply, current(answers=answers, contacts={}))
    assert submission.answers["gha_none_available"] is None
    assert "gha_none_available" not in submission.field_meta
    assert [c.email for c in submission.contacts["gha"]] == ["gha@example.com"]


def test_b33_yes_without_a_phone_carries_no_phones() -> None:
    contacts = {"slot_followup": [ContactValue(phone="98765 43210")]}
    reply = parse("1.3 Slot approval follow-up: Yes\n").submission
    submission = carry_over(reply, current(contacts=contacts))
    assert submission.answers["slot_followup"] is True
    assert "slot_followup" not in submission.contacts


def test_b33_an_unanswered_question_gets_all_its_parts() -> None:
    answers = dict.fromkeys(ANSWER_KEYS) | {"atc_satco_not_applicable": False}
    contacts = {"atc": [ContactValue(email="atc@example.com")], "satco": [ContactValue(email="satco@example.com")]}
    reply = parse("1.4 PPR mandatory: No\n").submission
    submission = carry_over(reply, current(answers=answers, contacts=contacts))
    assert submission.answers["atc_satco_not_applicable"] is False
    assert sorted(submission.contacts) == ["atc", "satco"]
    assert submission.field_meta["contacts.atc"] == CARRIED == submission.field_meta["atc_satco_not_applicable"]
