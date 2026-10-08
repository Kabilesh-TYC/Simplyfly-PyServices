"""Restore from history (PRD API §15.5). MS2 builds only ``is_restorable`` (§15.3, B26); preview and restore are MS8."""

from collections.abc import Mapping
from typing import Any

from pyservices.core.models.core import CoreFieldChange

# §15.5 (B27): the fields a person edits, per business record. Deletion and restore of airports and recipients go
# through their own endpoints (B12); columns written by confirm, import or bounces are not restorable.
RESTORABLE_FIELDS: Mapping[str, frozenset[str]] = {
    "onboarding_airports": frozenset(
        {
            "iata_code",  # only back to a non-null value while the current value is NULL
            "name",
            "operator_name",
            "operator_type",
            "state",
            "city",
            "atc_satco_applicable",
            "email_contactable",
            "not_contactable_reason",
            "is_active",
        }
    ),  # not icao_code, deleted_at, deleted_by, nor the columns confirm / import write
    "onboarding_recipients": frozenset(
        {
            "name",
            "designation",
            "designation_other",
            "phone",
            "mail_role",
            "do_not_contact",
            "do_not_contact_reason",
        }
    ),  # not email, deleted_at, deleted_by, nor the bounce and import columns
    "onboarding_airport_mailing": frozenset(
        {"auto_mailing_enabled", "interval_days_override", "pause_code", "paused_until", "pause_reason", "pause_source"}
    ),
}
# Restored by fieldChangeIds on any action (their row may have been deleted by a reset).
SETTINGS_AND_PERMISSIONS = frozenset({"core_settings", "core_admin_permissions", "core_permission_defaults"})


def is_restorable(field_change: CoreFieldChange, current_state: Mapping[str, Any] | None, *, truncated: bool) -> bool:
    """§15.3 ``restorable`` (B26): whether this field change could be restored by ``fieldChangeIds`` now (§15.5).

    - ``truncated`` (its stored value was shortened, DB §10.6 rule 4; known only from the decrypted secret) → False;
    - ``onboarding_airports``, ``onboarding_recipients``, ``onboarding_airport_mailing``: action ``changed`` and a
      field §15.5 allows (``RESTORABLE_FIELDS``); ``iata_code`` only when its ``old_value`` is not NULL and the
      airport's current ``iata_code`` is NULL (``current_state`` = the record's current columns by name, None when
      the record no longer exists);
    - ``core_settings``, ``core_admin_permissions``, ``core_permission_defaults``: action ``changed``, ``added`` or
      ``removed``;
    - everything else (answer sets, ``core_superadmins``, ``viewed``, ``exported``) → False.

    The user's own rights do not change it (the restore endpoints check them).
    """
    if truncated:
        return False
    entity_type, field, action = field_change.entity_type, field_change.field, field_change.action
    if entity_type in SETTINGS_AND_PERMISSIONS:
        return action in ("changed", "added", "removed")
    allowed = RESTORABLE_FIELDS.get(entity_type)
    if allowed is None or action != "changed" or field not in allowed:
        return False
    if entity_type == "onboarding_airports" and field == "iata_code":
        return (
            field_change.old_value is not None and current_state is not None and current_state.get("iata_code") is None
        )
    return True
