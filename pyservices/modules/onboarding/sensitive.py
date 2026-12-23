"""Sensitive history fields of the onboarding module (PRD database §10.6).

A field listed here is recorded with ``is_sensitive = TRUE`` and its values encrypted in
``core_field_change_secrets``. Entries ending in ``.*`` match every field starting with the text before the ``*``
(dot included).
"""

SENSITIVE_FIELDS: dict[str, frozenset[str]] = {
    "onboarding_airports": frozenset(
        {"apd_email", "terminal_manager_email", "excel_description", "excel_new_value"}  # pseudo-fields: Excel
    ),  # "Changes" sheet only
    "onboarding_recipients": frozenset({"name", "email", "phone"}),
    # Recorded from MS2 (API §7-§9; rule 4: later phases add the keys they record). Nothing in them is sensitive.
    "onboarding_airport_mailing": frozenset(),
    "onboarding_cycles": frozenset(),
    "onboarding_emails": frozenset(),
    "onboarding_imports": frozenset(),  # from MS3 (API §19.6, B28): status and file viewed, nothing sensitive
    # From MS5 (API §13, §14): matching and status columns, and downloads / body views; nothing sensitive.
    "onboarding_inbound_emails": frozenset(),
    "onboarding_attachments": frozenset(),
    "onboarding_answer_contacts": frozenset({"organization_name", "contact_person", "email", "phone"}),
    "onboarding_answer_sets": frozenset({"contacts.*", "bank.*", "submitted_by_email"}),  # prefix match on "*"
    "onboarding_answer_bank_accounts": frozenset(
        {"account_holder", "bank_branch", "account_number", "ifsc", "billing_email", "fee_description"}
    ),
    "onboarding_bank_validations": frozenset({"name_at_bank", "provider_reference"}),
    "export": frozenset(),  # exported(), B21
    "onboarding_zoho_submissions": frozenset(),  # B73: assign (status and match columns); nothing sensitive
    "onboarding_vendors": frozenset(  # B107; bank details: B118
        {
            "organization_name",
            "contact_person",
            "email",
            "phone",
            "account_holder",
            "bank_branch",
            "account_number",
            "ifsc",
        }
    ),
    "core_field_changes": frozenset(),  # from MS8 (API §15.4): sensitive history reveals, viewed rows only
}
