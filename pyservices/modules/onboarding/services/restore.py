"""Restore from history (PRD API §15.3 ``restorable``, §15.5 preview and restore; B2, B12, B26, B27, B41).

A restore is always a new change set (``source='restore'``, ``restore_of_change_set_id``, the reason). It never
writes a record directly:

- **Business records** go through their own edit services with the restore change set's recorder (B41 note 1):
  ``airports.update_airport`` (§7.5), ``recipients.update_recipient`` / ``set_mail_role`` / ``set_do_not_contact``
  (§8.3-§8.5, §8.8 runs there), ``mailing.update_mailing`` / ``pause_mailing`` / ``resume_mailing`` (§9.2-§9.4,
  ``recalculate_airport`` runs there): the same 422s, the same ``lock_version`` check (``expectedLockVersion``) and
  the same side effects. When one restore needs two of them, the second gets the version the first left.
- The four **pause columns** are one value (B41 note 2): restoring any of them restores all four as they were just
  before the selected change set (a column that change set did not record keeps the value it had then), as a pause
  (``pause_mailing``) or a resume (all NULL, ``resume_mailing``). ``do_not_contact`` and its reason go together the
  same way (``set_do_not_contact`` takes both).
- **Answer sets** (``asOfChangeSetId`` = the change set that confirmed version N, B41 note 3): a new ``admin_edit``
  set copying version N, created and confirmed with the §11.9 helpers of ``services/answers.py``.
- **Settings and permission rows** by ``fieldChangeIds`` only, through ``SettingsService`` / ``PermissionService``:
  the old value, or a reset when the old value was the default or absent.

The preview runs the same code inside a savepoint that is always rolled back, so it applies the same validation and
saves nothing; sensitive values are masked (§4.8).
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from pydantic.alias_generators import to_camel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.exceptions import NotFound, StaleRecord
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError, validation_details
from pyservices.core.ids import new_id
from pyservices.core.locking import bump
from pyservices.core.models.core import (
    CoreAdminPermission,
    CoreChangeSet,
    CoreFieldChange,
    CoreFieldChangeSecret,
    CorePermissionDefault,
    CoreSetting,
)
from pyservices.core.permissions import AuthUser, OverrideChange, PermissionChange, PermissionDef, PermissionService
from pyservices.core.settings_registry import SettingChange, SettingDef, SettingsService
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerSet,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.history import RestoredField, RestorePreview, RestoreRequest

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
        {
            "auto_mailing_enabled",
            "interval_days_override",
            "reminder_days_override",
            "pause_code",
            "paused_until",
            "pause_reason",
            "pause_source",
        }
    ),
}
# Restored by fieldChangeIds on any action (their row may have been deleted by a reset).
SETTINGS_AND_PERMISSIONS = frozenset({"core_settings", "core_admin_permissions", "core_permission_defaults"})
# B2: restoring these needs a confirmed superadmin (checked first, preview and restore).
SUPERADMIN_ENTITIES = SETTINGS_AND_PERMISSIONS | {"core_superadmins"}

MODULE = "onboarding"
CORE_MODULE = "core"
AIRPORTS = "onboarding_airports"
RECIPIENTS = "onboarding_recipients"
MAILING = "onboarding_airport_mailing"
ANSWER_SETS = "onboarding_answer_sets"
TRUNCATED_KEY = "__truncated__"  # DB §10.6 rule 4
# The order in which a record's fields are restored and listed.
FIELD_ORDER: Mapping[str, tuple[str, ...]] = {
    AIRPORTS: (
        "iata_code",
        "name",
        "operator_name",
        "operator_type",
        "state",
        "city",
        "atc_satco_applicable",
        "email_contactable",
        "not_contactable_reason",
        "is_active",
    ),
    RECIPIENTS: (
        "name",
        "designation",
        "designation_other",
        "phone",
        "mail_role",
        "do_not_contact",
        "do_not_contact_reason",
    ),
    MAILING: (
        "auto_mailing_enabled",
        "interval_days_override",
        "reminder_days_override",
        "pause_code",
        "paused_until",
        "pause_source",
        "pause_reason",
    ),
}
RECIPIENT_EDIT = ("name", "designation", "designation_other", "phone")  # §8.3
DO_NOT_CONTACT = ("do_not_contact", "do_not_contact_reason")  # §8.5: one value
MAILING_EDIT = ("auto_mailing_enabled", "interval_days_override", "reminder_days_override")  # §9.2
PAUSE = ("pause_code", "paused_until", "pause_source", "pause_reason")  # §9.3 / §9.4: one value (B41)

MSG_INVALID = "The request is invalid."
MSG_SUPERADMIN = "Only a confirmed superadmin can restore settings, permission or superadmin changes."
MSG_NOT_RESTORABLE = "This change cannot be restored."
MSG_NOTHING = "Nothing to restore: the values are already current."
MSG_OVERRIDE_GONE = "This permission override no longer exists; set it again in the permissions screen."


def is_restorable(field_change: CoreFieldChange, current_state: Mapping[str, Any] | None, *, truncated: bool) -> bool:
    """§15.3 ``restorable`` (B26): whether this field change could be restored by ``fieldChangeIds`` now (§15.5).

    - ``truncated`` (its stored value was shortened, DB §10.6 rule 4; known only from the decrypted secret) → False;
    - ``onboarding_airports``, ``onboarding_recipients``, ``onboarding_airport_mailing``: action ``changed`` and a
      field §15.5 allows (``RESTORABLE_FIELDS``); ``iata_code`` only when its ``old_value`` is not NULL and the
      airport's current ``iata_code`` is NULL (``current_state`` = the record's current columns by name, None when
      the record no longer exists);
    - ``core_settings``, ``core_admin_permissions``, ``core_permission_defaults``: action ``changed``, ``added`` or
      ``removed``; a ``core_admin_permissions`` row only while its override row exists (B42: its admin is known only
      from that row; ``current_state`` None = gone);
    - everything else (answer sets, ``core_superadmins``, ``viewed``, ``exported``) → False.

    The user's own rights do not change it (the restore endpoints check them).
    """
    if truncated:
        return False
    entity_type, field_name, action = field_change.entity_type, field_change.field, field_change.action
    if entity_type in SETTINGS_AND_PERMISSIONS:
        if entity_type == "core_admin_permissions" and current_state is None:
            return False
        return action in ("changed", "added", "removed")
    allowed = RESTORABLE_FIELDS.get(entity_type)
    if allowed is None or action != "changed" or field_name not in allowed:
        return False
    if entity_type == "onboarding_airports" and field_name == "iata_code":
        return (
            field_change.old_value is not None and current_state is not None and current_state.get("iata_code") is None
        )
    return True


# --- Errors and small helpers -----------------------------------------------------------------------------------------


def not_restorable(message: str = MSG_NOT_RESTORABLE) -> HttpError:
    return HttpError(409, "not_restorable", message)


def _invalid(field_name: str, message: str) -> HttpError:
    return HttpError(422, "validation_failed", MSG_INVALID, [{"field": field_name, "message": message}])


def _validated[M: BaseModel](model: type[M], payload: Mapping[str, Any]) -> M:
    """The edit endpoint's own request model, so a restore gets the same 422s (details never echo a value, B16)."""
    try:
        return model.model_validate(dict(payload))
    except ValidationError as exc:
        raise HttpError(422, "validation_failed", MSG_INVALID, validation_details(exc.errors())) from None


def _camel(values: Mapping[str, Any]) -> dict[str, Any]:
    return {to_camel(name): value for name, value in values.items()}


def _json(value: Any) -> Any:
    """A column value in the form the history stores it (DB §10.6 rule 5)."""
    if isinstance(value, datetime):
        return clock.iso_z(value)
    if isinstance(value, date):
        return value.isoformat()
    return value


def _same(a: Any, b: Any) -> bool:
    """Equal value and the same type (DB §10.6 rule 3)."""
    return type(a) is type(b) and a == b


def _old_value(session: Session, row: CoreFieldChange) -> tuple[Any, bool]:
    """The field change's ``old_value`` (a sensitive one decrypted from its secret, in memory only) and whether it was
    truncated (DB §10.6 rule 4)."""
    if not row.is_sensitive:
        return row.old_value, False
    secret = session.get(CoreFieldChangeSecret, row.id)
    token = secret.old_value_enc if secret is not None else None
    if token is None:
        return None, False
    value = json.loads(crypto.get_crypto().decrypt_bytes(token))
    if isinstance(value, dict) and set(value) == {TRUNCATED_KEY}:
        return value[TRUNCATED_KEY], True
    return value, False


def _first_id(session: Session, change_set_id: str, *, last: bool = False) -> str | None:
    """The first (or last) field change of a change set in recording order (UUIDv7 ids)."""
    aggregate = func.max if last else func.min
    return session.scalar(select(aggregate(CoreFieldChange.id)).where(CoreFieldChange.change_set_id == change_set_id))


def _value_at(
    session: Session, entity_type: str, entity_id: str, column: str, pivot: str, *, inclusive: bool, current: Any
) -> Any:
    """The column's value at a point of the history: the old value of its first recorded change at (``inclusive``) or
    after the field change ``pivot``; the current value when none was recorded since. A truncated value cannot be
    restored (409)."""
    after = CoreFieldChange.id >= pivot if inclusive else CoreFieldChange.id > pivot
    row = session.scalar(
        select(CoreFieldChange)
        .where(
            CoreFieldChange.entity_type == entity_type,
            CoreFieldChange.entity_id == entity_id,
            CoreFieldChange.field == column,
            CoreFieldChange.action.in_(("added", "changed", "removed")),
            after,
        )
        .order_by(CoreFieldChange.id)
        .limit(1)
    )
    if row is None:
        return current
    value, truncated = _old_value(session, row)
    if truncated:
        raise not_restorable()
    return value


_MODELS: Mapping[str, Any] = {
    AIRPORTS: OnboardingAirport,
    RECIPIENTS: OnboardingRecipient,
    MAILING: OnboardingAirportMailing,
}


def _state(session: Session, entity_type: str, entity_id: str) -> dict[str, Any] | None:
    """The business record's restorable columns in history form, or None when it does not exist."""
    row = session.get(_MODELS[entity_type], entity_id)
    if row is None:
        return None
    return {name: _json(getattr(row, name)) for name in FIELD_ORDER[entity_type]}


# --- The request ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RestoreContext:
    """What a preview or restore needs from the request."""

    session: Session
    user: AuthUser
    actor: Actor
    body: RestoreRequest
    settings: Mapping[str, Any]  # the onboarding setting values (load_settings)
    setting_defs: Sequence[SettingDef]  # with the provider choices of the registry (B41)
    permission_defs: Sequence[PermissionDef]
    raw_payload: str  # the request body as received (§11.9 raw_payload of an answer-set restore)
    now: datetime


@dataclass
class _Outcome:
    entity_type: str
    entity_id: str
    fields: list[tuple[str, Any, Any]] = field(default_factory=list)  # (field, current, restored), unmasked
    change_set_id: str | None = None


def preview(ctx: RestoreContext) -> RestorePreview:
    """``POST /restore/preview``: the restore run inside a savepoint that is always rolled back (nothing saved); the
    values masked as §4.8."""
    from pyservices.modules.onboarding.services.history_views import mask_history_value

    savepoint = ctx.session.begin_nested()
    try:
        outcome = _run(ctx)
    finally:
        if savepoint.is_active:
            savepoint.rollback()

    def shown(name: str, value: Any) -> Any:
        return mask_history_value(name, value) if _is_sensitive(outcome.entity_type, name) else value

    return RestorePreview(
        entity_type=outcome.entity_type,
        entity_id=outcome.entity_id,
        fields=[
            RestoredField(field=name, current=shown(name, current), restored=shown(name, restored))
            for name, current, restored in outcome.fields
        ],
    )


def restore(ctx: RestoreContext) -> str:
    """``POST /restore``: applies; returns the restore change set's id."""
    return _run(ctx).change_set_id


def _is_sensitive(entity_type: str, field_name: str) -> bool:
    """The module's registry (DB §10.6 rules 4 and 9); the core rows hold nothing sensitive."""
    from pyservices.modules.onboarding.sensitive import SENSITIVE_FIELDS

    entries = SENSITIVE_FIELDS.get(entity_type, frozenset())
    return any(field_name == entry or (entry.endswith("*") and field_name.startswith(entry[:-1])) for entry in entries)


def _check_superadmin(ctx: RestoreContext, entity_types: set[str]) -> None:
    """B2: settings, permission and superadmin rows need a confirmed superadmin (before any other rule)."""
    if entity_types & SUPERADMIN_ENTITIES and ctx.user.role != "superadmin":
        raise HttpError(403, "superadmin_required", MSG_SUPERADMIN)


def _expected(ctx: RestoreContext) -> int:
    if ctx.body.expected_lock_version is None:
        raise _invalid("expectedLockVersion", "required for this record")
    return ctx.body.expected_lock_version


def _done(ctx: RestoreContext, outcome: _Outcome, recorder: ChangeRecorder) -> _Outcome:
    """A restore that changed nothing has no change set to answer with (409)."""
    if recorder.change_set_id is None:
        raise not_restorable(MSG_NOTHING)
    outcome.change_set_id = recorder.change_set_id
    return outcome


def _run(ctx: RestoreContext) -> _Outcome:
    body = ctx.body
    if body.field_change_ids is not None:
        return _by_field_changes(ctx, list(dict.fromkeys(str(item) for item in body.field_change_ids)))
    entity_type, entity_id, as_of = body.entity_type, str(body.entity_id), str(body.as_of_change_set_id)
    _check_superadmin(ctx, {entity_type})
    if entity_type == ANSWER_SETS:
        return _restore_answer_set(ctx, entity_id, as_of)
    if entity_type not in RESTORABLE_FIELDS:
        raise not_restorable()  # settings and permission rows: by fieldChangeIds only; core_superadmins: §16
    return _business_as_of(ctx, entity_type, entity_id, as_of)


# --- By field changes -------------------------------------------------------------------------------------------------


def _by_field_changes(ctx: RestoreContext, ids: list[str]) -> _Outcome:
    session = ctx.session
    found = session.execute(
        select(CoreFieldChange, CoreChangeSet.module)
        .join(CoreChangeSet, CoreChangeSet.id == CoreFieldChange.change_set_id)
        .where(CoreFieldChange.id.in_(ids))
    ).all()
    rows = {
        row.id: row
        for row, module in found
        if module == MODULE or (module == CORE_MODULE and row.entity_type in SUPERADMIN_ENTITIES)
    }
    _check_superadmin(ctx, {row.entity_type for row in rows.values()})
    if len(rows) != len(ids):
        raise NotFound("field change not found")
    ordered = [rows[item] for item in ids]
    if len({(row.entity_type, row.entity_id) for row in ordered}) > 1:
        raise _invalid("fieldChangeIds", "all field changes must belong to one entity")
    if len({row.field for row in ordered}) != len(ordered):
        raise _invalid("fieldChangeIds", "a field is selected twice")
    first = ordered[0]
    entity_type, entity_id, restore_of = first.entity_type, first.entity_id, first.change_set_id
    if entity_type in SETTINGS_AND_PERMISSIONS:
        if ctx.body.expected_lock_version is not None:
            raise _invalid("expectedLockVersion", "must be null for settings and permission rows")
        return _restore_core_row(ctx, first)
    if entity_type not in RESTORABLE_FIELDS:
        raise not_restorable()  # answer sets (by asOfChangeSetId), core_superadmins (§16), anything else
    expected = _expected(ctx)
    state = _state(session, entity_type, entity_id)
    targets: dict[str, Any] = {}
    for row in ordered:
        value, truncated = _old_value(session, row)
        if not is_restorable(row, state, truncated=truncated):
            raise not_restorable()
        targets[row.field] = value
    if state is None:
        raise NotFound("record not found")

    def pivot_of(columns: Sequence[str]) -> str | None:
        """The change set of the selected rows of a grouped value; all from one change set (else 422)."""
        change_sets = {row.change_set_id for row in ordered if row.field in columns}
        if len(change_sets) > 1:
            raise _invalid("fieldChangeIds", "the columns of one value must come from one change set")
        return _first_id(session, change_sets.pop()) if change_sets else None

    pivots = {columns: pivot_of(columns) for columns in (PAUSE, DO_NOT_CONTACT)}

    def paired(column: str) -> Any:
        """A grouped column not selected: its value just before the selected change set (B41 note 2)."""
        pivot = pivots[PAUSE if column in PAUSE else DO_NOT_CONTACT]
        return _value_at(session, entity_type, entity_id, column, pivot, inclusive=True, current=state[column])

    return _apply_business(ctx, entity_type, entity_id, targets, paired, expected, restore_of)


# --- As of a change set (business records) ----------------------------------------------------------------------------


def _business_as_of(ctx: RestoreContext, entity_type: str, entity_id: str, as_of: str) -> _Outcome:
    """The record's restorable fields as they were right after ``as_of`` (replay of the field changes): for each field
    the old value of its first change after that change set, else its current value."""
    session = ctx.session
    expected = _expected(ctx)
    change_set = session.get(CoreChangeSet, as_of)
    if change_set is None or change_set.module != MODULE:
        raise NotFound("change set not found")
    state = _state(session, entity_type, entity_id)
    if state is None:
        raise NotFound("record not found")
    pivot = _first_id(session, as_of, last=True)
    if pivot is None:
        raise not_restorable()
    values = {
        name: _value_at(session, entity_type, entity_id, name, pivot, inclusive=False, current=state[name])
        for name in FIELD_ORDER[entity_type]
    }
    targets: dict[str, Any] = {}
    for name in FIELD_ORDER[entity_type]:
        if name == "iata_code":  # only back to a non-null value while the current value is NULL
            if state[name] is None and values[name] is not None:
                targets[name] = values[name]
        elif not _same(values[name], state[name]):
            targets[name] = values[name]
    if not targets:
        raise not_restorable(MSG_NOTHING)
    return _apply_business(ctx, entity_type, entity_id, targets, values.__getitem__, expected, as_of)


# --- Business records through their edit services (B41 note 1) --------------------------------------------------------


def _recorder(ctx: RestoreContext, airport_id: str, restore_of: str) -> ChangeRecorder:
    return ChangeRecorder(
        ctx.session,
        module=MODULE,
        actor=ctx.actor,
        source="restore",
        reason=ctx.body.reason,
        timeline=("airport", airport_id),
        restore_of=restore_of,
    )


def _apply_business(
    ctx: RestoreContext,
    entity_type: str,
    entity_id: str,
    targets: dict[str, Any],
    paired: Callable[[str], Any],
    expected: int,
    restore_of: str,
) -> _Outcome:
    for columns in (PAUSE, DO_NOT_CONTACT):  # a grouped value is restored as a whole
        if entity_type in (MAILING, RECIPIENTS) and any(name in targets for name in columns):
            for name in columns:
                if name in FIELD_ORDER[entity_type] and name not in targets:
                    targets[name] = paired(name)
    names = [name for name in FIELD_ORDER[entity_type] if name in targets]
    apply = {AIRPORTS: _apply_airport, RECIPIENTS: _apply_recipient, MAILING: _apply_mailing}[entity_type]
    before, after, recorder = apply(ctx, entity_id, targets, expected, restore_of)
    outcome = _Outcome(entity_type, entity_id, [(name, before[name], after[name]) for name in names])
    return _done(ctx, outcome, recorder)


def _columns(row: Any, names: Sequence[str]) -> dict[str, Any]:
    return {name: _json(getattr(row, name)) for name in names}


def _apply_airport(
    ctx: RestoreContext, airport_id: str, targets: dict[str, Any], expected: int, restore_of: str
) -> tuple[dict[str, Any], dict[str, Any], ChangeRecorder]:
    from pyservices.modules.onboarding.schemas.airports import AirportUpdate
    from pyservices.modules.onboarding.services.airports import lock_airport, update_airport

    session = ctx.session
    airport = lock_airport(session, airport_id)  # 404 for a deleted airport (B26)
    before = _columns(airport, list(targets))
    body = _validated(AirportUpdate, {"lockVersion": expected, **_camel(targets)})
    recorder = _recorder(ctx, airport.id, restore_of)
    airport = update_airport(session, airport.id, body, recorder)
    return before, _columns(airport, list(targets)), recorder


def _apply_recipient(
    ctx: RestoreContext, recipient_id: str, targets: dict[str, Any], expected: int, restore_of: str
) -> tuple[dict[str, Any], dict[str, Any], ChangeRecorder]:
    from pyservices.modules.onboarding.schemas.recipients import DoNotContactChange, MailRoleChange, RecipientUpdate
    from pyservices.modules.onboarding.services import recipients as service

    session, settings, now = ctx.session, ctx.settings, ctx.now
    airport, recipient = service.lock_recipient(session, recipient_id)
    before = _columns(recipient, list(targets))
    recorder = _recorder(ctx, airport.id, restore_of)

    def recorder_for(_: str) -> ChangeRecorder:
        return recorder

    lock = expected
    edit = {name: targets[name] for name in RECIPIENT_EDIT if name in targets}
    if edit:
        body = _validated(RecipientUpdate, {"lockVersion": lock, **_camel(edit)})
        recipient = service.update_recipient(session, recipient_id, body, recorder_for, settings, now)
        lock = recipient.lock_version
    if "mail_role" in targets:
        role = _validated(MailRoleChange, {"mailRole": targets["mail_role"], "lockVersion": lock})
        recipient = service.set_mail_role(session, recipient_id, role.mail_role, lock, recorder_for, settings, now)
        lock = recipient.lock_version
    if "do_not_contact" in targets:
        change = _validated(
            DoNotContactChange,
            {
                "doNotContact": targets["do_not_contact"],
                "reason": targets["do_not_contact_reason"],
                "lockVersion": lock,
            },
        )
        recipient = service.set_do_not_contact(
            session, recipient_id, change.do_not_contact, change.reason, lock, recorder_for, settings, now
        )
    return before, _columns(recipient, list(targets)), recorder


def _apply_mailing(
    ctx: RestoreContext, mailing_id: str, targets: dict[str, Any], expected: int, restore_of: str
) -> tuple[dict[str, Any], dict[str, Any], ChangeRecorder]:
    from pyservices.modules.onboarding.schemas.mailing import MailingPause, MailingUpdate
    from pyservices.modules.onboarding.services import mailing as service
    from pyservices.modules.onboarding.services.airports import lock_airport

    session, settings, now = ctx.session, ctx.settings, ctx.now
    airport_id = session.scalar(
        select(OnboardingAirportMailing.airport_id).where(OnboardingAirportMailing.id == mailing_id)
    )
    if airport_id is None:
        raise NotFound("mailing not found")
    airport = lock_airport(session, airport_id)  # §3.6: the airport first; 404 when deleted
    mailing = service.lock_mailing(session, airport.id)
    before = _columns(mailing, list(targets))
    recorder = _recorder(ctx, airport.id, restore_of)
    pause = {name: targets[name] for name in PAUSE} if "pause_code" in targets else None
    if pause is not None and not _consistent(pause):
        raise _invalid("fieldChangeIds", "the pause columns would be inconsistent")
    lock = expected
    edit = {name: targets[name] for name in MAILING_EDIT if name in targets}
    if edit:
        body = _validated(MailingUpdate, {"lockVersion": lock, **_camel(edit)})
        changes = {name: getattr(body, name) for name in edit}
        mailing = service.update_mailing(session, airport, changes, lock, recorder, settings, now)
        lock = mailing.lock_version
    if pause is not None and pause["pause_code"] is None:
        mailing = service.resume_mailing(session, airport, lock, recorder, settings, now)
    elif pause is not None:
        until = pause["paused_until"]
        if until is not None:
            until = clock.local_date(datetime.fromisoformat(until), settings["mailing.timezone"]).isoformat()
        body = _validated(MailingPause, {"until": until, "reason": pause["pause_reason"], "lockVersion": lock})
        mailing = service.pause_mailing(session, airport, body.until, body.reason, lock, recorder, settings, now)
    return before, _columns(mailing, list(targets)), recorder


def _consistent(pause: Mapping[str, Any]) -> bool:
    """A pause has a code, a source and a reason (``paused_until`` optional); a resume has all four NULL."""
    if pause["pause_code"] is None:
        return all(value is None for value in pause.values())
    return pause["pause_source"] is not None and pause["pause_reason"] is not None


# --- Settings and permission rows (by fieldChangeIds only) ------------------------------------------------------------


def _core_recorder(ctx: RestoreContext, restore_of: str) -> ChangeRecorder:
    """Settings and permission changes are recorded in module ``core`` (DB §10.6 rule 4), as their endpoints do."""
    return ChangeRecorder(
        ctx.session,
        module=CORE_MODULE,
        actor=ctx.actor,
        source="restore",
        reason=ctx.body.reason,
        restore_of=restore_of,
    )


def _restore_core_row(ctx: RestoreContext, row: CoreFieldChange) -> _Outcome:
    """The key gets the old value, or is reset when the old value was the default or absent (``added``)."""
    recorder = _core_recorder(ctx, row.change_set_id)
    outcome = _Outcome(row.entity_type, row.entity_id)
    if row.entity_type == "core_settings":
        name, current, restored = _restore_setting(ctx, row, recorder)
    elif row.entity_type == "core_permission_defaults":
        name, current, restored = _restore_default(ctx, row, recorder)
    else:
        name, current, restored = _restore_override(ctx, row, recorder)
    outcome.fields.append((name, current, restored))
    return _done(ctx, outcome, recorder)


def _restore_setting(ctx: RestoreContext, row: CoreFieldChange, recorder: ChangeRecorder) -> tuple[str, Any, Any]:
    session = ctx.session
    definitions = {definition.key: definition for definition in ctx.setting_defs}
    key = row.field
    if key not in definitions:
        raise not_restorable()
    service = SettingsService(session, MODULE, ctx.setting_defs)
    stored = session.scalar(
        select(CoreSetting)
        .where(CoreSetting.module == MODULE, CoreSetting.setting_key == key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    current = service.get(key)
    lock_version = stored.lock_version if stored is not None else None
    if row.action == "added" or _same(row.old_value, definitions[key].default):
        change = SettingChange(key, reset=True, lock_version=lock_version)
    else:
        change = SettingChange(key, value=row.old_value, lock_version=lock_version)
    service.apply([change], recorder)
    return key, current, service.get(key)


def _permission_key(ctx: RestoreContext, row: CoreFieldChange) -> PermissionDef:
    """The catalogue entry of the row's stored key (``onboarding.<key>``)."""
    prefix = f"{MODULE}."
    stored = row.field or ""
    definition = next((d for d in ctx.permission_defs if prefix + d.key == stored), None)
    if definition is None:
        raise not_restorable()
    return definition


def _restore_default(ctx: RestoreContext, row: CoreFieldChange, recorder: ChangeRecorder) -> tuple[str, Any, Any]:
    session = ctx.session
    definition = _permission_key(ctx, row)

    def stored_row() -> CorePermissionDefault | None:
        return session.scalar(
            select(CorePermissionDefault)
            .where(CorePermissionDefault.module == MODULE, CorePermissionDefault.permission_key == row.field)
            .with_for_update()
            .execution_options(populate_existing=True)
        )

    def effective(stored: CorePermissionDefault | None) -> bool:
        return stored.allowed if stored is not None else definition.admin_default

    stored = stored_row()
    current = effective(stored)
    allowed = None if row.action == "added" or row.old_value == definition.admin_default else row.old_value
    change = PermissionChange(definition.key, allowed, stored.lock_version if stored is not None else None)
    PermissionService(session, MODULE, ctx.permission_defs).set_defaults([change], recorder)
    return definition.key, current, effective(stored_row())


def _restore_override(ctx: RestoreContext, row: CoreFieldChange, recorder: ChangeRecorder) -> tuple[str, Any, Any]:
    """The admin of an override is known only from its row: a deleted row cannot be restored (409)."""
    session = ctx.session
    definition = _permission_key(ctx, row)
    stored = session.get(CoreAdminPermission, row.entity_id, with_for_update=True, populate_existing=True)
    if stored is None:
        raise not_restorable(MSG_OVERRIDE_GONE)
    admin_user_id, current = stored.admin_user_id, stored.allowed
    allowed = None if row.action == "added" else row.old_value
    change = OverrideChange(definition.key, allowed, stored.lock_version)
    PermissionService(session, MODULE, ctx.permission_defs).set_overrides(admin_user_id, [change], recorder)
    after = session.scalar(
        select(CoreAdminPermission.allowed).where(
            CoreAdminPermission.module == MODULE,
            CoreAdminPermission.admin_user_id == admin_user_id,
            CoreAdminPermission.permission_key == row.field,
        )
    )
    return definition.key, current, after


# --- Answer sets (B41 note 3) -----------------------------------------------------------------------------------------


def _restore_answer_set(ctx: RestoreContext, version_id: str, as_of: str) -> _Outcome:
    """A new ``admin_edit`` set copying version N (answers, contacts, live bank accounts with their encrypted values,
    HMAC and ``field_meta``), based on the current set and confirmed as §11.9 (no cycle closed) through the
    ``services/answers.py`` helpers. Acks as §11.9 with B35: an account equal to the current set's account at that
    position keeps its acknowledgement; ``bankMismatchAcks`` name version N's accounts."""
    from pyservices.modules.onboarding.services import answers as service
    from pyservices.modules.onboarding.services.airports import lock_airport, open_cycle_of

    session, now, body = ctx.session, ctx.now, ctx.body
    expected = _expected(ctx)
    version = session.get(OnboardingAnswerSet, version_id)
    change_set = session.get(CoreChangeSet, as_of)
    if version is None or change_set is None or change_set.module != MODULE:
        raise NotFound("answer set not found")
    airport = lock_airport(session, version.airport_id)  # §3.6: airport, cycle, answer sets; 404 when deleted
    open_cycle_of(session, airport.id, for_update=True)
    version = session.get(OnboardingAnswerSet, version_id, with_for_update=True, populate_existing=True)
    confirmed_by = any(
        row.entity_type == ANSWER_SETS
        and row.entity_id == version.id
        and row.field == "status"
        and row.new_value == "confirmed"
        for row in session.scalars(select(CoreFieldChange).where(CoreFieldChange.change_set_id == as_of))
    )
    if version.status != "confirmed" or not confirmed_by:
        raise not_restorable()
    if version.lock_version != expected:
        raise StaleRecord("the answer set was changed; reload it and try again")

    content = service.current_content(session, version.id)
    source_ids = {(account.purpose, account.position): account.id for account in content.bank_accounts}
    acks: dict[str, str] = {}
    for index, ack in enumerate(body.bank_mismatch_acks or []):
        if str(ack.bank_account_id) not in source_ids.values():
            raise _invalid(f"bankMismatchAcks.{index}.bankAccountId", "not a live bank account of that version")
        acks[str(ack.bank_account_id)] = ack.reason
    submission = service.Submission()
    submission.answers.update(content.answers)
    submission.contacts = {category: list(contacts) for category, contacts in content.contacts.items()}
    submission.bank_accounts = [
        service.BankValue(account.purpose, account.position, copy_of=account) for account in content.bank_accounts
    ]
    submission.field_meta = {key: dict(meta) for key, meta in (version.field_meta or {}).items()}
    submission.extra_answers = version.extra_answers

    based_on_id = airport.current_answer_set_id
    answer_set_id = new_id()
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=ctx.actor,
        source="restore",
        reason=body.reason,
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
        restore_of=as_of,
    )
    answer_set = service.create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=airport,
        submission=submission,
        channel="admin_edit",
        parse_method="manual",
        cycle=None,
        email_id=None,
        inbound_email=None,
        submitted_at=now,
        submitted_by_email=None,
        raw_payload=ctx.raw_payload,
        attachment_ids=[],
        recorder=recorder,
        settings=ctx.settings,
        now=now,
        created_by=ctx.actor.user_id,
    )
    current_accounts = (
        {(row.purpose, row.position): row for row in service.live_accounts_of(session, based_on_id)}
        if based_on_id is not None
        else {}
    )
    new_accounts = {(row.purpose, row.position): row for row in service.live_accounts_of(session, answer_set.id)}
    label = f"{airport.icao_code}: answer set"
    for position, new in new_accounts.items():
        current = current_accounts.get(position)
        if current is not None and service._same_identity(current, new):
            for name in service.ACK_FIELDS:
                setattr(new, name, getattr(current, name))
        if source_ids[position] in acks:
            service._store_ack(recorder, answer_set, label, new, acks[source_ids[position]], now)
    session.flush()
    service._mismatch_required([(source_ids[position], new) for position, new in new_accounts.items()])
    bump(answer_set)
    number = service._confirm(session, airport, answer_set, recorder, ctx.settings, now, close_open_cycle=False)
    before = service.flatten(session, based_on_id) if based_on_id is not None else {}
    after = service.flatten(session, answer_set.id)
    if based_on_id is not None:  # with no based-on set, the set's added rows already hold every path
        recorder.diff(ANSWER_SETS, answer_set.id, f"{airport.icao_code}: answers v{number}", before, after)
    paths = [path for path in dict.fromkeys([*before, *after]) if not _same(before.get(path), after.get(path))]
    outcome = _Outcome(ANSWER_SETS, version.id, [(path, before.get(path), after.get(path)) for path in paths])
    outcome.change_set_id = recorder.change_set_id
    return outcome
