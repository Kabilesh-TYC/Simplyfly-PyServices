"""The ``/meta`` option tuples equal the ``IN (...)`` lists of their CHECKs, order included (PRD API §5.4), and the
questionnaire package (§2, §4.6). No database: the constraints are read from the models."""

import re

import pytest
from sqlalchemy import CheckConstraint, Table

from pyservices.core.models.core import CoreChangeSet, CoreJobRun
from pyservices.modules.onboarding import options, questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerContact,
    OnboardingAnswerSet,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.questions import v3

# Option list -> (model, CHECK name, column).
CHECK_SOURCES = {
    "CONTACT_CATEGORIES": (OnboardingAnswerContact, "ck_oac_category", "category"),
    "BANK_PURPOSES": (OnboardingAnswerBankAccount, "ck_oba_purpose", "purpose"),
    "OPERATOR_TYPES": (OnboardingAirport, "ck_oa_operator_type", "operator_type"),
    "DESIGNATIONS": (OnboardingRecipient, "ck_orc_designation", "designation"),
    "MAIL_ROLES": (OnboardingRecipient, "ck_orc_mail_role", "mail_role"),
    "EMAIL_KINDS": (OnboardingEmail, "ck_oe_kind", "kind"),
    "EMAIL_STATUSES": (OnboardingEmail, "ck_oe_status", "status"),
    "CYCLE_PURPOSES": (OnboardingCycle, "ck_ocy_purpose", "purpose"),
    "CYCLE_STATUSES": (OnboardingCycle, "ck_ocy_status", "status"),
    "ANSWER_SET_STATUSES": (OnboardingAnswerSet, "ck_oas_status", "status"),
    "CHANNELS": (OnboardingAnswerSet, "ck_oas_channel", "channel"),
    "PARSE_METHODS": (OnboardingAnswerSet, "ck_oas_parse_method", "parse_method"),
    "VALIDATION_STATUSES": (OnboardingAnswerBankAccount, "ck_oba_validation_status", "validation_status"),
    "MATCH_STATUSES": (OnboardingInboundEmail, "ck_oie_match_status", "match_status"),
    "PROCESSING_STATUSES": (OnboardingInboundEmail, "ck_oie_processing", "processing_status"),
    "REPLY_KINDS": (OnboardingInboundEmail, "ck_oie_kind", "kind"),
    "HISTORY_SOURCES": (CoreChangeSet, "ck_ccs_source", "source"),
    "JOBS": (CoreJobRun, "ck_cjr_job", "job"),
}
# The §4.2 calculated statuses have no CHECK.
CALCULATED = {"ANSWER_STATUSES", "MAILING_STATES", "BLOCKER_CODES"}


def check_values(table: Table, name: str, column: str) -> tuple[str, ...]:
    [constraint] = [c for c in table.constraints if isinstance(c, CheckConstraint) and c.name == name]
    match = re.fullmatch(rf"{column} IN \(([^)]*)\)", str(constraint.sqltext))
    assert match, f"{name} is not a plain IN list"
    return tuple(re.findall(r"'([^']*)'", match.group(1)))


@pytest.mark.parametrize("list_name", sorted(CHECK_SOURCES))
def test_option_tuple_equals_its_check(list_name: str) -> None:
    model, name, column = CHECK_SOURCES[list_name]
    assert getattr(options, list_name) == check_values(model.__table__, name, column)


def test_every_option_list_has_a_source() -> None:
    tuples = {name for name, value in vars(options).items() if name.isupper() and isinstance(value, tuple)}
    assert tuples == set(CHECK_SOURCES) | CALCULATED
    assert set(options.OPTION_LISTS.values()) == {getattr(options, name) for name in tuples}


def test_default_label() -> None:
    assert options.default_label("awaiting_answer") == "Awaiting answer"
    assert options.label("jobs", "inbox_reader") == "Inbox reader"
    assert options.label("mailRoles", "none") == "Not included"


# --- questions package ---------------------------------------------------------------------------------------------


def test_current_is_v3_and_get() -> None:
    assert questions.CURRENT is v3
    assert questions.get("v3") is v3
    assert questions.CURRENT.QUESTIONNAIRE_VERSION == "v3"
    with pytest.raises(KeyError):
        questions.get("v2")


def test_package_re_exports_current_names() -> None:
    for name in ("QUESTIONNAIRE", "SECTIONS", "BANKING_NOTE", "BANK_REPLY_FIELDS", "QUESTION_STORAGE", "AnswerType"):
        assert getattr(questions, name) is getattr(v3, name)


def test_question_storage_covers_every_question_in_order() -> None:
    assert list(v3.QUESTION_STORAGE) == [question.key for question in v3.QUESTIONNAIRE.questions]
    answer_keys = [key.key for storage in v3.QUESTION_STORAGE.values() for key in storage.answer_keys]
    assert answer_keys == [  # the AnswerKey order of §4.6
        "slot_format",
        "slot_followup",
        "ppr_mandatory",
        "landing_parking_restrictions",
        "atc_satco_not_applicable",
        "security_team_required",
        "gha_none_available",
        "catering_none_available",
        "mro_none_available",
    ]
    categories = [c for storage in v3.QUESTION_STORAGE.values() for c in storage.contact_categories]
    assert tuple(categories) == options.CONTACT_CATEGORIES
    purposes = [(s.bank_purpose, s.max_accounts) for s in v3.QUESTION_STORAGE.values() if s.bank_purpose]
    assert purposes == [("bank_aai_ans", 3), ("bank_landing_parking_housing", 3), ("other_agency_fees", 10)]
    with_attachments = [key for key, storage in v3.QUESTION_STORAGE.items() if storage.attachments]
    assert with_attachments == ["slot_format", "bank_aai_ans", "bank_landing_parking_housing", "other_agency_fees"]
