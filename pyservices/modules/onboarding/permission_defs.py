"""The onboarding permission catalogue (PRD database §12): exactly these 20, stored with the prefix ``onboarding.``.

The superadmin-only capabilities (``SUPERADMIN_CAPABILITIES``) are never grantable and not in the catalogue.
"""

from pyservices.core.permissions import PermissionDef

ONBOARDING_PERMISSIONS: tuple[PermissionDef, ...] = (
    PermissionDef("view", "View onboarding data", "View onboarding data", True, always_on=True, group="general"),
    PermissionDef("history.view", "View change history", "View change history", True, group="history"),
    PermissionDef("bank_access_log.view", "View bank access log", "View bank access log", False, group="bank"),
    PermissionDef("bank.reveal", "Show full bank details", "Show full bank details", False, group="bank"),
    PermissionDef("ai_spend.view", "View AI spend", "View AI spend", False, group="ai"),
    PermissionDef("answers.review", "Review answers", "Review answers", True, group="answers"),
    PermissionDef("replies.match", "Match replies to airports", "Match replies to airports", True, group="answers"),
    PermissionDef("reminders.send", "Send reminders now", "Send reminders now", True, group="mailing"),
    PermissionDef("airport_mailing.edit", "Edit airport mailing", "Edit airport mailing", False, group="mailing"),
    PermissionDef(
        "mailing.toggle",
        "Switch automatic mailing on/off",
        "Switch automatic mailing on/off",
        False,
        group="settings",
    ),
    PermissionDef(
        "mailing_settings.edit",
        "Edit mailing and inbox settings",
        "Edit mailing and inbox settings",
        False,
        group="settings",
    ),
    PermissionDef("ai_settings.edit", "Edit AI settings", "Edit AI settings", False, group="settings"),
    PermissionDef(
        "airports.edit",
        "Add and edit airports and recipients",
        "Add and edit airports and recipients",
        False,
        group="airports",
    ),
    PermissionDef("import.upload", "Import the airport Excel", "Import the airport Excel", False, group="airports"),
    PermissionDef("answers.edit", "Edit answers directly", "Edit answers directly", False, group="answers"),
    PermissionDef("history.restore", "Restore from history", "Restore from history", False, group="history"),
    PermissionDef("bank.validate", "Run and record bank checks", "Run and record bank checks", False, group="bank"),
    PermissionDef(
        "bank_notices.approve",
        "Approve bank validation emails",
        "Approve bank validation emails",
        True,
        group="bank",
    ),
    PermissionDef("data.export", "Export data (masked)", "Export data (masked)", False, group="data"),
    PermissionDef(
        "records.delete",
        "Delete and restore airports and recipients",
        "Delete and restore airports and recipients",
        False,
        group="airports",
    ),
)
