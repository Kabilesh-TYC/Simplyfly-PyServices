"""The option values served by ``GET /meta`` (PRD API §5.4): one tuple per list, every value of its source in its order.

Lists from a column take the values of that column's CHECK, in CHECK order; ``tests/api`` checks each tuple against the
``IN (...)`` list of its model's ``CheckConstraint``. ``ANSWER_STATUSES``, ``MAILING_STATES`` and ``BLOCKER_CODES`` are
the calculated statuses of §4.2, in the order listed there.
"""

CONTACT_CATEGORIES = (  # ck_oac_category
    "slot_request",
    "slot_followup",
    "aocc",
    "atc",
    "satco",
    "security_org",
    "gha",
    "catering",
    "mro",
)
BANK_PURPOSES = ("bank_aai_ans", "bank_landing_parking_housing", "other_agency_fees")  # ck_oba_purpose
OPERATOR_TYPES = (  # ck_oa_operator_type
    "aai",
    "private",
    "state_govt",
    "psu",
    "defence",
    "civil_defence_joint",
    "other",
)
DESIGNATIONS = ("apd", "terminal_manager", "other")  # ck_orc_designation
MAIL_ROLES = ("to", "cc", "none")  # ck_orc_mail_role
ANSWER_STATUSES = (  # §4.2 answerStatus
    "not_contactable",
    "in_review",
    "awaiting_answer",
    "up_to_date",
    "no_response",
    "never_asked",
)
MAILING_STATES = (  # §4.2 mailingState
    "deleted",
    "inactive",
    "not_contactable",
    "off",
    "paused",
    "no_recipient",
    "scheduled",
    "idle",
)
BLOCKER_CODES = (  # §4.2 blockers
    "mailing_disabled",
    "inactive",
    "not_contactable",
    "auto_off",
    "paused",
    "no_to_recipient",
    "outside_window",
    "blackout_date",
    "daily_limit_reached",
    "max_reminders_reached",
)
EMAIL_KINDS = ("request", "reminder", "bank_validation_notice", "forward", "answers_followup")  # ck_oe_kind
EMAIL_STATUSES = (  # ck_oe_status
    "awaiting_approval",
    "queued",
    "sending",
    "sent",
    "failed",
    "unknown",
    "discarded",
)
CYCLE_PURPOSES = ("first_request", "revalidation")  # ck_ocy_purpose
CYCLE_STATUSES = ("awaiting_answer", "answer_received", "closed", "no_response", "cancelled")  # ck_ocy_status
ANSWER_SET_STATUSES = ("needs_review", "confirmed", "rejected")  # ck_oas_status
CHANNELS = ("hosted_form", "email_reply", "admin_edit", "zoho_form")  # ck_oas_channel (zoho_form: B73)
PARSE_METHODS = ("form", "rules", "rules_ai", "manual")  # ck_oas_parse_method
VALIDATION_STATUSES = (  # ck_oba_validation_status
    "not_validated",
    "queued",
    "pending",
    "valid",
    "invalid",
    "name_mismatch",
    "error",
    "skipped_budget",
)
MATCH_STATUSES = ("matched", "unmatched", "ambiguous", "ignored")  # ck_oie_match_status
PROCESSING_STATUSES = ("received", "parsed", "answer_set_created", "failed", "ignored")  # ck_oie_processing
REPLY_KINDS = ("reply", "auto_reply", "bounce", "other", "forward_request")  # ck_oie_kind
HISTORY_SOURCES = (  # ck_ccs_source
    "admin_edit",
    "review_confirmed",
    "review_rejected",
    "airport_submission",
    "settings",
    "permissions",
    "superadmins",
    "system",
    "excel_import",
    "restore",
    "access",
)
JOBS = (  # ck_cjr_job
    "scheduler",
    "sender",
    "inbox_reader",
    "bank_validation",
    "retention_cleanup",
    "reencryption",
    "mail_check",  # B111
)

# The labels §5.4 fixes; every other value's label is the value with "_" -> " " and the first letter capitalised.
LABELS: dict[str, dict[str, str]] = {
    "contactCategories": {
        "slot_request": "Slot request email",
        "slot_followup": "Slot follow-up phone",
        "aocc": "AOCC",
        "atc": "ATC",
        "satco": "SATCO",
        "security_org": "Security organisation",
        "gha": "Ground handling agency",
        "catering": "Catering provider",
        "mro": "MRO provider",
    },
    "bankPurposes": {
        "bank_aai_ans": "AAI & ANS charges",
        "bank_landing_parking_housing": "Landing, parking & housing charges",
        "other_agency_fees": "Other agency fees",
    },
    "operatorTypes": {
        "aai": "AAI",
        "private": "Private",
        "state_govt": "State government",
        "psu": "Public sector",
        "defence": "Defence",
        "civil_defence_joint": "Civil–defence joint",
        "other": "Other",
    },
    "designations": {"apd": "Airport Director (APD)", "terminal_manager": "Terminal Manager", "other": "Other"},
    "mailRoles": {"to": "To", "cc": "CC", "none": "Not included"},
    "channels": {"zoho_form": "Zoho Forms"},  # B73
}

# Meta key -> values, in the order of the Meta schema.
OPTION_LISTS: dict[str, tuple[str, ...]] = {
    "contactCategories": CONTACT_CATEGORIES,
    "bankPurposes": BANK_PURPOSES,
    "operatorTypes": OPERATOR_TYPES,
    "designations": DESIGNATIONS,
    "mailRoles": MAIL_ROLES,
    "answerStatuses": ANSWER_STATUSES,
    "mailingStates": MAILING_STATES,
    "blockerCodes": BLOCKER_CODES,
    "emailKinds": EMAIL_KINDS,
    "emailStatuses": EMAIL_STATUSES,
    "cyclePurposes": CYCLE_PURPOSES,
    "cycleStatuses": CYCLE_STATUSES,
    "answerSetStatuses": ANSWER_SET_STATUSES,
    "channels": CHANNELS,
    "parseMethods": PARSE_METHODS,
    "validationStatuses": VALIDATION_STATUSES,
    "matchStatuses": MATCH_STATUSES,
    "processingStatuses": PROCESSING_STATUSES,
    "replyKinds": REPLY_KINDS,
    "historySources": HISTORY_SOURCES,
    "jobs": JOBS,
}


def default_label(value: str) -> str:
    """``awaiting_answer`` -> ``Awaiting answer``."""
    text = value.replace("_", " ")
    return text[:1].upper() + text[1:]


def label(list_name: str, value: str) -> str:
    return LABELS.get(list_name, {}).get(value) or default_label(value)
