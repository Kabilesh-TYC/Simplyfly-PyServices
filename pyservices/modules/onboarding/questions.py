"""The onboarding questionnaire as data.

Both email variants render from ``SECTIONS``:

* the link variant shows each question's ``label`` with one chip per ``answer_types`` entry;
* the form variant renders ``form_rows`` as real inputs. Email clients run no JavaScript, so
  "add more" answers get a fixed number of rows. The ``name`` of every input is flat and stable
  (see the README's "Form field names" section) because the hosted form / POST handler will
  read them.

Labels, section titles, intros and ``BANKING_NOTE`` are verbatim from "Airport Letter v3.docx".
"""

from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class AnswerType(StrEnum):
    YES_NO = "yes_no"
    ATTACHMENT = "attachment"
    EMAIL_LIST = "email_list"
    PHONE_LIST = "phone_list"
    EMAIL_PHONE_LIST = "email_phone_list"
    ORG_CONTACT_LIST = "org_contact_list"
    TEXT_500 = "text_500"
    BANK_ACCOUNT = "bank_account"
    BANK_ACCOUNT_LIST = "bank_account_list"
    BILLING_EMAIL = "billing_email"
    ACCOUNT_VALIDATION = "account_validation"

    @property
    def chip(self) -> str:
        return _CHIPS[self]


_CHIPS = {
    AnswerType.YES_NO: "Yes / No",
    AnswerType.ATTACHMENT: "Attachment upload",
    AnswerType.EMAIL_LIST: "Email ID(s) — add more",
    AnswerType.PHONE_LIST: "Phone number(s)",
    AnswerType.EMAIL_PHONE_LIST: "Email ID & phone number — add more",
    AnswerType.ORG_CONTACT_LIST: "Organization name, email ID & phone — add more",
    AnswerType.TEXT_500: "Text — up to 500 characters",
    AnswerType.BANK_ACCOUNT: "Bank account details",
    AnswerType.BANK_ACCOUNT_LIST: "Bank account details — add more",
    AnswerType.BILLING_EMAIL: "Billing email ID",
    AnswerType.ACCOUNT_VALIDATION: "Account validation",
}

InputType = Literal["text", "email", "tel", "textarea", "yes_no", "file"]


@dataclass(frozen=True)
class FormField:
    name: str
    label: str
    input_type: InputType = "text"
    required: bool = False
    maxlength: int | None = None
    pattern: str | None = None
    accept: str | None = None


# A row of inputs rendered side by side on desktop and stacked on mobile.
FormRow = tuple[FormField, ...]


@dataclass(frozen=True)
class Question:
    key: str
    label: str
    answer_types: tuple[AnswerType, ...]
    form_rows: tuple[FormRow, ...]
    required: bool = False


@dataclass(frozen=True)
class Section:
    number: int
    title: str
    questions: tuple[Question, ...]
    intro: str | None = None


@dataclass(frozen=True)
class Questionnaire:
    sections: tuple[Section, ...]

    @property
    def questions(self) -> list[Question]:
        return [q for s in self.sections for q in s.questions]

    @property
    def form_field_names(self) -> list[str]:
        return [f.name for q in self.questions for row in q.form_rows for f in row]


# --- Field builders ---------------------------------------------------------------------------

EMAIL_MAX = 254
PHONE_MAX = 20
TEXT_MAX = 200
ATTACHMENT_ACCEPT = "application/pdf,image/png,image/jpeg"
IFSC_PATTERN = "[A-Za-z]{4}0[A-Za-z0-9]{6}"


def _email(name: str, label: str = "Email ID") -> FormField:
    return FormField(name, label, "email", maxlength=EMAIL_MAX)


def _phone(name: str, label: str = "Phone number") -> FormField:
    return FormField(name, label, "tel", maxlength=PHONE_MAX)


def _yes_no(name: str) -> FormRow:
    return (FormField(name, "Yes / No", "yes_no"),)


def _email_phone_rows(prefix: str, count: int) -> tuple[FormRow, ...]:
    return tuple(
        (_email(f"{prefix}_{i}_email", f"Email ID {i}"), _phone(f"{prefix}_{i}_phone", f"Phone number {i}"))
        for i in range(1, count + 1)
    )


def _org_contact_rows(prefix: str, count: int = 2) -> tuple[FormRow, ...]:
    return tuple(
        (
            FormField(f"{prefix}_{i}_name", f"Organization name {i}", maxlength=TEXT_MAX),
            _email(f"{prefix}_{i}_email", f"Email ID {i}"),
            _phone(f"{prefix}_{i}_phone", f"Phone number {i}"),
        )
        for i in range(1, count + 1)
    )


def _bank_rows(prefix: str, label_suffix: str = "") -> tuple[FormRow, ...]:
    return (
        (
            FormField(f"{prefix}_account_name", f"Account holder name{label_suffix}", maxlength=TEXT_MAX),
            FormField(f"{prefix}_bank_name", f"Bank name & branch{label_suffix}", maxlength=TEXT_MAX),
        ),
        (
            FormField(f"{prefix}_account_number", f"Account number{label_suffix}", maxlength=20),
            FormField(f"{prefix}_ifsc", f"IFSC code{label_suffix}", maxlength=11, pattern=IFSC_PATTERN),
        ),
        (_email(f"{prefix}_billing_email", f"Billing email ID{label_suffix}"),),
    )


# --- The questionnaire ------------------------------------------------------------------------

A = AnswerType

SLOT_MANAGEMENT = Section(
    number=1,
    title="Slot Management & Clearances",
    questions=(
        Question(
            key="slot_format",
            label="Is there a specific format required for applying for slots, or is the standard ICAO GCR "
            "format / readable HTML email accepted?",
            answer_types=(A.YES_NO, A.ATTACHMENT),
            form_rows=(
                _yes_no("slot_format"),
                (FormField("slot_format_file", "Attachment", "file", accept=ATTACHMENT_ACCEPT),),
            ),
        ),
        Question(
            key="slot_request_emails",
            label="Which specific email ID should slot requests be forwarded to?",
            answer_types=(A.EMAIL_LIST,),
            form_rows=(
                (_email("slot_request_email_1", "Email ID 1"),),
                (_email("slot_request_email_2", "Email ID 2"), _email("slot_request_email_3", "Email ID 3")),
            ),
        ),
        Question(
            key="slot_followup",
            label="Is a follow-up necessary for slot approval? If so, to which contact number can operators "
            "call for slot confirmations?",
            answer_types=(A.YES_NO, A.PHONE_LIST),
            form_rows=(
                _yes_no("slot_followup"),
                (
                    _phone("slot_followup_phone_1", "Phone number 1"),
                    _phone("slot_followup_phone_2", "Phone number 2"),
                ),
            ),
        ),
        Question(
            key="ppr_mandatory",
            label="Is Prior Permission Required (PPR) mandatory for your airport?",
            answer_types=(A.YES_NO,),
            form_rows=(_yes_no("ppr_mandatory"),),
        ),
    ),
)

AIRPORT_OPERATIONS = Section(
    number=2,
    title="Airport Operations & Security",
    questions=(
        Question(
            key="aocc_contacts",
            label="What is the official contact number for the Airport Operations Control Centre (AOCC)?",
            answer_types=(A.EMAIL_PHONE_LIST,),
            form_rows=_email_phone_rows("aocc", 2),
        ),
        Question(
            key="landing_parking_restrictions",
            label="Are there any specific landing or parking restrictions (e.g., maximum parking time) we "
            "should notify operators about?",
            answer_types=(A.TEXT_500,),
            form_rows=((FormField("landing_parking_restrictions", "Restrictions", "textarea", maxlength=500),),),
        ),
        Question(
            key="atc_satco_contacts",
            label="For defense-controlled establishments, please share the email ID and phone number of the "
            "ATC and SATCO for civil-military coordination.",
            answer_types=(A.EMAIL_PHONE_LIST,),
            form_rows=(
                (_email("atc_email", "ATC email ID"), _phone("atc_phone", "ATC phone number")),
                (_email("satco_email", "SATCO email ID"), _phone("satco_phone", "SATCO phone number")),
            ),
        ),
        Question(
            key="security_team_required",
            label="Does the airport require operators to hire an approved airline security team for "
            "passenger baggage or cargo screening? If yes, please share the details of the approved "
            "organizations.",
            answer_types=(A.YES_NO, A.ORG_CONTACT_LIST),
            form_rows=(_yes_no("security_team_required"), *_org_contact_rows("security")),
        ),
    ),
)

GROUND_SUPPORT = Section(
    number=3,
    title="Authorized Ground Support Partners",
    intro="Please provide the official email IDs and phone numbers for the following:",
    questions=(
        Question(
            key="gha_contacts",
            label="Approved Ground Handling Agencies (GHAs)",
            answer_types=(A.ORG_CONTACT_LIST,),
            form_rows=_org_contact_rows("gha"),
        ),
        Question(
            key="catering_contacts",
            label="Approved Catering Providers",
            answer_types=(A.ORG_CONTACT_LIST,),
            form_rows=_org_contact_rows("catering"),
        ),
        Question(
            key="mro_contacts",
            label="Approved MRO (Maintenance, Repair, and Overhaul) service providers, if available",
            answer_types=(A.ORG_CONTACT_LIST,),
            form_rows=_org_contact_rows("mro"),
        ),
    ),
)

FINANCIAL = Section(
    number=4,
    title="Financial & Banking Information",
    intro="To facilitate our upcoming seamless payment system, please provide the bank account details and "
    "corresponding billing email IDs for:",
    questions=(
        Question(
            key="bank_aai_ans",
            label="Payment of AAI and ANS (Air Navigation Services) charges",
            answer_types=(A.BANK_ACCOUNT, A.BILLING_EMAIL, A.ACCOUNT_VALIDATION),
            form_rows=_bank_rows("bank_aai_ans"),
        ),
        Question(
            key="bank_landing_parking_housing",
            label="Payment of Landing, Parking, and Housing charges",
            answer_types=(A.BANK_ACCOUNT, A.BILLING_EMAIL, A.ACCOUNT_VALIDATION),
            form_rows=_bank_rows("bank_landing_parking_housing"),
        ),
        Question(
            key="other_agency_fees",
            label="Any other agency fees that require payment by non-scheduled / business aviation operators "
            "for services at your airport",
            answer_types=(A.BANK_ACCOUNT_LIST, A.BILLING_EMAIL, A.ACCOUNT_VALIDATION),
            form_rows=(
                *_bank_rows("other_agency_fees_1", " 1"),
                *_bank_rows("other_agency_fees_2", " 2"),
            ),
        ),
    ),
)

QUESTIONNAIRE = Questionnaire(sections=(SLOT_MANAGEMENT, AIRPORT_OPERATIONS, GROUND_SUPPORT, FINANCIAL))
SECTIONS = QUESTIONNAIRE.sections

BANKING_NOTE = (
    "The Validation is done through RBI approved banking channels and uses SIMPLYFLY LLP banking services only"
)
