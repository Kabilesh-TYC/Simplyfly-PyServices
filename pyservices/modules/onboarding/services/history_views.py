"""History views (PRD API §15.1-§15.4, §15.6): the history list, the airport timeline (F13), the change-set detail,
the reveal of one sensitive value and the bank access log.

Sensitive values are read from ``core_field_change_secrets`` only to be shown masked (§4.8 table, B12); a value that is
shown in full there (organisation, bank and branch names, fee descriptions) is the only exception. The §15.4 reveal is
the only function that returns a sensitive value unmasked (``bank.reveal``, recorded as ``access``).
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, and_, case, exists, func, or_, select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto, masking
from pyservices.core.exceptions import NotFound
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError, Page
from pyservices.core.models.core import CoreAdminPermission, CoreChangeSet, CoreFieldChange, CoreFieldChangeSecret
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.common import AirportRef
from pyservices.modules.onboarding.schemas.history import (
    ActionCounts,
    BankAccessItem,
    ChangeSetActor,
    ChangeSetDetail,
    ChangeSetItem,
    FieldChange,
    RelatedRef,
    RevealedValue,
    TimelineRef,
)
from pyservices.modules.onboarding.services.restore import RESTORABLE_FIELDS, is_restorable

MODULE = "onboarding"
CORE_MODULE = "core"  # B42: settings, permission and superadmin change sets (§16, §17), for confirmed superadmins
MSG_INVALID = "The request is invalid."
SUMMARY_LINES = 5
FIELD_CHANGE_ACTIONS = ("added", "changed", "removed", "viewed", "exported")  # ck_cfc_action; B48
MASK = "••••"
MISSING = "—"
TRUNCATED_KEY = "__truncated__"  # DB §10.6 rule 4
AIRPORT_ACTOR_NAMES = {  # B3; zoho_form: B73
    "email_reply": "Airport reply",
    "hosted_form": "Airport web form",
    "zoho_form": "Airport Zoho form",
}

# §4.8: the last path segment (or the field) decides how a sensitive value is shown.
_MASKS = {
    **dict.fromkeys(("name", "contact_person", "account_holder", "name_at_bank"), masking.mask_name),
    **dict.fromkeys(
        ("email", "billing_email", "submitted_by_email", "apd_email", "terminal_manager_email"), masking.mask_email
    ),
    "phone": masking.mask_phone,
    "account_number": masking.mask_account_number,
    "ifsc": masking.mask_ifsc,
}
_SHOWN_IN_FULL = frozenset({"organization_name", "bank_branch", "fee_description"})


def _segment(field: str | None) -> str:
    return (field or "").rsplit(".", 1)[-1]


def _needs_value(field: str | None) -> bool:
    """Whether showing (or judging) a sensitive value of ``field`` needs its decrypted value."""
    segment = _segment(field)
    return segment in _MASKS or segment in _SHOWN_IN_FULL


def mask_history_value(field: str | None, value: Any) -> Any:
    """§4.8 masking of one decrypted sensitive value (a truncated value is masked the same way)."""
    if value is None:
        return None
    if isinstance(value, dict) and set(value) == {TRUNCATED_KEY}:
        value = value[TRUNCATED_KEY]
    segment = _segment(field)
    if not isinstance(value, str):
        return MASK
    if segment in _SHOWN_IN_FULL:
        return value
    mask = _MASKS.get(segment)
    return mask(value) if mask is not None else MASK


@dataclass
class _Shown:
    """One field change as shown: values masked, and whether a stored value was truncated."""

    row: CoreFieldChange
    old: Any
    new: Any
    truncated: bool


def _decrypt(token: bytes | None) -> Any:
    return None if token is None else json.loads(crypto.get_crypto().decrypt_bytes(token))


def _shown(session: Session, rows: Sequence[CoreFieldChange]) -> list[_Shown]:
    """Masks the sensitive values of ``rows``: decrypts only what the §4.8 table shows in part, or what a restorable
    candidate needs (truncation); every other sensitive value is ``••••`` without decrypting it."""
    sensitive_ids = [row.id for row in rows if row.is_sensitive]
    secrets = (
        {
            secret.field_change_id: secret
            for secret in session.scalars(
                select(CoreFieldChangeSecret).where(CoreFieldChangeSecret.field_change_id.in_(sensitive_ids))
            )
        }
        if sensitive_ids
        else {}
    )
    shown: list[_Shown] = []
    for row in rows:
        secret = secrets.get(row.id)
        if not row.is_sensitive or secret is None:
            shown.append(_Shown(row, row.old_value, row.new_value, truncated=False))
            continue
        candidate = row.action == "changed" and row.field in RESTORABLE_FIELDS.get(row.entity_type, ())
        if _needs_value(row.field) or candidate:
            old, new = _decrypt(secret.old_value_enc), _decrypt(secret.new_value_enc)
            truncated = any(isinstance(value, dict) and TRUNCATED_KEY in value for value in (old, new))
            shown.append(_Shown(row, mask_history_value(row.field, old), mask_history_value(row.field, new), truncated))
        else:
            old = None if secret.old_value_enc is None else MASK
            new = None if secret.new_value_enc is None else MASK
            shown.append(_Shown(row, old, new, truncated=False))
    return shown


def _text(value: Any) -> str:
    if value is None:
        return MISSING
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def summary_line(item: _Shown) -> str:
    """B26: ``<entityLabel>: <field> <old> → <new>``; a missing side is ``—``; a row without a field is
    ``<entityLabel>: <action>``."""
    row = item.row
    label = row.entity_label or row.entity_type
    if row.field is None:
        return f"{label}: {row.action}"
    return f"{label}: {row.field} {_text(item.old)} → {_text(item.new)}"


# --- Change sets -----------------------------------------------------------------------------------------------------


def _on_timeline(airport_id: str) -> ColumnElement[bool]:
    return and_(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id)


def on_deleted_airport() -> ColumnElement[bool]:
    """B59: the change set's timeline is a deleted airport (hidden from users without ``records.delete``, §7.3)."""
    deleted = select(OnboardingAirport.id).where(OnboardingAirport.deleted_at.is_not(None))
    return and_(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id.in_(deleted))


def not_on_deleted_airport() -> ColumnElement[bool]:
    """B59, the list's NULL-safe negation of :func:`on_deleted_airport`: ``NOT EXISTS`` is never NULL, so a change set
    without a timeline (an import apply) is kept."""
    return ~exists().where(
        CoreChangeSet.timeline_type == "airport",
        OnboardingAirport.id == CoreChangeSet.timeline_id,
        OnboardingAirport.deleted_at.is_not(None),
    )


def airport_entities(airport_id: str) -> ColumnElement[bool]:
    """F13 / B48: a field change of the airport row, of one of its recipients (live or deleted) or of its mailing
    row."""
    field_change = CoreFieldChange
    recipients = select(OnboardingRecipient.id).where(OnboardingRecipient.airport_id == airport_id)
    mailing = select(OnboardingAirportMailing.id).where(OnboardingAirportMailing.airport_id == airport_id)
    return or_(
        and_(field_change.entity_type == "onboarding_airports", field_change.entity_id == airport_id),
        and_(field_change.entity_type == "onboarding_recipients", field_change.entity_id.in_(recipients)),
        and_(field_change.entity_type == "onboarding_airport_mailing", field_change.entity_id.in_(mailing)),
    )


def _rows_in_scope(change_sets: Sequence[CoreChangeSet], scope_airport_id: str | None) -> ColumnElement[bool]:
    """The field changes of ``change_sets`` that are shown (B48): all of them without a scope airport, or for a change
    set whose timeline is that airport; otherwise only those of :func:`airport_entities`."""
    ids = [change_set.id for change_set in change_sets]
    if scope_airport_id is None:
        return CoreFieldChange.change_set_id.in_(ids)
    whole = [cs.id for cs in change_sets if (cs.timeline_type, cs.timeline_id) == ("airport", scope_airport_id)]
    reduced = [change_set_id for change_set_id in ids if change_set_id not in whole]
    parts: list[ColumnElement[bool]] = []
    if whole:
        parts.append(CoreFieldChange.change_set_id.in_(whole))
    if reduced:
        parts.append(and_(CoreFieldChange.change_set_id.in_(reduced), airport_entities(scope_airport_id)))
    return or_(*parts)


def _items(
    session: Session, change_sets: Sequence[CoreChangeSet], scope_airport_id: str | None = None
) -> list[ChangeSetItem]:
    """The items of ``change_sets``: count and ``actionCounts`` in one grouped query, the first five summary rows in
    one windowed query (never a query per change set). With ``scope_airport_id`` (B48) both use only the rows in that
    airport's scope (:func:`_rows_in_scope`)."""
    if not change_sets:
        return []
    in_scope = _rows_in_scope(change_sets, scope_airport_id)
    by_action: dict[str, dict[str, int]] = {}
    for change_set_id, action, count in session.execute(
        select(CoreFieldChange.change_set_id, CoreFieldChange.action, func.count())
        .where(in_scope)
        .group_by(CoreFieldChange.change_set_id, CoreFieldChange.action)
    ).all():
        by_action.setdefault(change_set_id, {})[action] = count
    numbered = (
        select(
            CoreFieldChange.id,
            func.row_number().over(partition_by=CoreFieldChange.change_set_id, order_by=CoreFieldChange.id).label("n"),
        )
        .where(in_scope)
        .subquery()
    )
    first_rows = session.scalars(
        select(CoreFieldChange)
        .join(numbered, numbered.c.id == CoreFieldChange.id)
        .where(numbered.c.n <= SUMMARY_LINES)
        .order_by(CoreFieldChange.id)  # UUIDv7: recording order
    ).all()
    summaries: dict[str, list[str]] = {}
    for item in _shown(session, first_rows):
        summaries.setdefault(item.row.change_set_id, []).append(summary_line(item))
    airport_ids = {cs.timeline_id for cs in change_sets if cs.timeline_type == "airport"}
    icaos = (
        dict(
            session.execute(
                select(OnboardingAirport.id, OnboardingAirport.icao_code).where(OnboardingAirport.id.in_(airport_ids))
            ).all()
        )
        if airport_ids
        else {}
    )
    return [
        ChangeSetItem(**_item_fields(session, change_set, icaos, by_action.get(change_set.id, {}), summaries))
        for change_set in change_sets
    ]


def _actor(session: Session, change_set: CoreChangeSet) -> ChangeSetActor:
    if change_set.actor_type != "airport":
        return ChangeSetActor(
            type=change_set.actor_type,
            user_id=change_set.actor_user_id,
            name=change_set.actor_name,
            role=change_set.actor_role,
        )
    # B3: no airport staff data in the history; the display name comes from the related answer set's channel.
    channel = None
    if change_set.related_type == "answer_set":
        channel = session.scalar(
            select(OnboardingAnswerSet.channel).where(OnboardingAnswerSet.id == change_set.related_id)
        )
    return ChangeSetActor(type="airport", user_id=None, name=AIRPORT_ACTOR_NAMES.get(channel), role=None)


def _item_fields(
    session: Session,
    change_set: CoreChangeSet,
    icaos: Mapping[str, str],
    counts: Mapping[str, int],
    summaries: Mapping[str, list[str]],
) -> dict[str, Any]:
    timeline = None
    if change_set.timeline_type is not None:
        label = icaos.get(change_set.timeline_id, change_set.timeline_id)  # timeline.label = the airport's ICAO
        timeline = TimelineRef(type=change_set.timeline_type, id=change_set.timeline_id, label=label)
    related = None
    if change_set.related_type is not None:
        related = RelatedRef(type=change_set.related_type, id=change_set.related_id)
    return {
        "id": change_set.id,
        "occurred_at": change_set.occurred_at,
        "actor": _actor(session, change_set),
        "source": change_set.source,
        "reason": change_set.reason,
        "timeline": timeline,
        "related": related,
        "restore_of": change_set.restore_of_change_set_id,
        "field_change_count": sum(counts.values()),
        "action_counts": ActionCounts(**{action: counts.get(action, 0) for action in FIELD_CHANGE_ACTIONS}),
        "summary": summaries.get(change_set.id, []),
    }


# --- §15.1 / §15.2 ---------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryFilters:
    actor_user_id: str | None = None
    actor_type: str | None = None
    sources: tuple[str, ...] | None = None  # None: every source except "access"
    airport_id: str | None = None
    entity_type: str | None = None
    occurred_from: date | None = None
    occurred_to: date | None = None
    module: str = MODULE  # B42: "onboarding" or "core" (confirmed superadmins, checked by the router)
    actions: tuple[str, ...] | None = None  # B48: at least one field change of these actions (in the airport scope)
    hide_deleted_airports: bool = False  # B59: leave out change sets whose timeline is a deleted airport


def airport_condition(airport_id: str) -> ColumnElement[bool]:
    """F13: the change set's timeline is the airport, or it holds field changes of the airport, its recipients or its
    mailing row."""
    return or_(
        _on_timeline(airport_id),
        exists().where(CoreFieldChange.change_set_id == CoreChangeSet.id, airport_entities(airport_id)),
    )


def list_history(
    session: Session, filters: HistoryFilters, page: int, limit: int, timezone: str
) -> Page[ChangeSetItem]:
    """§15.1: the change sets of ``filters.module`` (``onboarding``, or ``core`` for confirmed superadmins, B42), newest
    first (tie-breaker ``id`` ascending); dates inclusive in ``timezone``. With ``airport_id`` (and on the timeline,
    §15.2) the items and the ``actions`` filter are airport-scoped (B48). ``hide_deleted_airports`` (B59): change sets
    on a deleted airport's timeline are left out."""
    conditions: list[ColumnElement[bool]] = [CoreChangeSet.module == filters.module]
    if filters.hide_deleted_airports:
        conditions.append(not_on_deleted_airport())
    if filters.actor_user_id is not None:
        conditions.append(CoreChangeSet.actor_user_id == filters.actor_user_id)
    if filters.actor_type is not None:
        conditions.append(CoreChangeSet.actor_type == filters.actor_type)
    if filters.sources is not None:
        conditions.append(CoreChangeSet.source.in_(filters.sources))
    else:
        conditions.append(CoreChangeSet.source != "access")  # included only when explicitly listed
    if filters.airport_id is not None:
        conditions.append(airport_condition(filters.airport_id))
    if filters.actions is not None:
        rows = [CoreFieldChange.change_set_id == CoreChangeSet.id, CoreFieldChange.action.in_(filters.actions)]
        if filters.airport_id is not None:
            rows.append(or_(_on_timeline(filters.airport_id), airport_entities(filters.airport_id)))
        conditions.append(exists().where(*rows))
    if filters.entity_type is not None:
        conditions.append(
            exists().where(
                CoreFieldChange.change_set_id == CoreChangeSet.id, CoreFieldChange.entity_type == filters.entity_type
            )
        )
    if filters.occurred_from is not None:
        conditions.append(CoreChangeSet.occurred_at >= clock.day_bounds_utc(filters.occurred_from, timezone)[0])
    if filters.occurred_to is not None:
        conditions.append(CoreChangeSet.occurred_at < clock.day_bounds_utc(filters.occurred_to, timezone)[1])
    total = session.scalar(select(func.count()).select_from(CoreChangeSet).where(*conditions))
    change_sets = session.scalars(
        select(CoreChangeSet)
        .where(*conditions)
        .order_by(CoreChangeSet.occurred_at.desc(), CoreChangeSet.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    items = _items(session, change_sets, filters.airport_id)
    return Page[ChangeSetItem].of(items, total=total, page=page, limit=limit)


# --- §15.3 ---------------------------------------------------------------------------------------------------------

_STATE_MODELS: Mapping[str, Any] = {
    "onboarding_airports": OnboardingAirport,
    "onboarding_recipients": OnboardingRecipient,
    "onboarding_airport_mailing": OnboardingAirportMailing,
    "core_admin_permissions": CoreAdminPermission,  # B42: restorable only while the override row exists
}


def visible_modules(superadmin: bool) -> tuple[str, ...]:
    """B42: §15.3 / §15.4 show module ``core`` change sets to confirmed superadmins only (404 otherwise)."""
    return (MODULE, CORE_MODULE) if superadmin else (MODULE,)


def _current_state(session: Session, entity_type: str, entity_id: str) -> dict[str, Any] | None:
    """The record's current columns by name (None when it no longer exists), for ``is_restorable``."""
    model = _STATE_MODELS.get(entity_type)
    row = session.get(model, entity_id) if model is not None else None
    if row is None:
        return None
    return {column.key: getattr(row, column.key) for column in model.__mapper__.column_attrs}


def change_set_detail(
    session: Session,
    change_set_id: str,
    *,
    superadmin: bool,
    airport_id: str | None = None,
    hide_deleted_airports: bool = False,
) -> ChangeSetDetail:
    """§15.3: ``ChangeSetItem`` + its field changes in recording order, masked, with ``restorable`` (B26). 404 for an
    unknown id or another module's change set; a module ``core`` change set only for a confirmed superadmin (B42).
    With ``airport_id`` (B48; the router checks that the airport is visible): 404 when the change set is not on that
    airport's timeline (F13); the item and the field changes are airport-scoped as in the list. B59:
    ``hide_deleted_airports`` → 404 for a change set whose timeline is a deleted airport."""
    change_set = session.get(CoreChangeSet, change_set_id)
    if change_set is None or change_set.module not in visible_modules(superadmin):
        raise NotFound("change set not found")
    if hide_deleted_airports:
        hidden = select(CoreChangeSet.id).where(CoreChangeSet.id == change_set.id, on_deleted_airport())
        if session.scalar(hidden) is not None:
            raise NotFound("change set not found")
    if airport_id is not None:
        on_timeline = select(CoreChangeSet.id).where(CoreChangeSet.id == change_set.id, airport_condition(airport_id))
        if session.scalar(on_timeline) is None:
            raise NotFound("change set not found")
    [item] = _items(session, [change_set], airport_id)
    rows = session.scalars(
        select(CoreFieldChange).where(_rows_in_scope([change_set], airport_id)).order_by(CoreFieldChange.id)
    ).all()
    states: dict[tuple[str, str], dict[str, Any] | None] = {}
    field_changes = []
    for shown in _shown(session, rows):
        row = shown.row
        key = (row.entity_type, row.entity_id)
        if key not in states:
            states[key] = _current_state(session, *key)
        field_changes.append(
            FieldChange(
                id=row.id,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                entity_label=row.entity_label,
                field=row.field,
                action=row.action,
                old_value=shown.old,
                new_value=shown.new,
                is_sensitive=row.is_sensitive,
                restorable=is_restorable(row, states[key], truncated=shown.truncated),
            )
        )
    return ChangeSetDetail(**item.model_dump(), field_changes=field_changes)


# --- §15.4 ------------------------------------------------------------------------------------------------------------

REVEALED = "core_field_changes"  # the entity of a reveal's viewed row


def reveal_field_change(
    session: Session, field_change_id: str, which: str, actor: Actor, *, superadmin: bool
) -> RevealedValue:
    """§15.4: one side of a sensitive field change in full (in memory only, never logged); a truncated value is the
    shortened text with ``truncated`` true. 404 for an unknown id or another module's field change (a module ``core``
    one only for a confirmed superadmin, B42), 422 for a value that is not sensitive. Recorded as ``access`` /
    ``viewed`` on ``core_field_changes`` (field ``old_value`` / ``new_value``), on the timeline of the change set it
    belongs to."""
    row = session.get(CoreFieldChange, field_change_id)
    change_set = session.get(CoreChangeSet, row.change_set_id) if row is not None else None
    if row is None or change_set is None or change_set.module not in visible_modules(superadmin):
        raise NotFound("field change not found")
    if not row.is_sensitive:
        raise HttpError(
            422, "validation_failed", MSG_INVALID, [{"field": "id", "message": "only a sensitive value is revealed"}]
        )
    secret = session.get(CoreFieldChangeSecret, row.id)
    token = None if secret is None else secret.old_value_enc if which == "old" else secret.new_value_enc
    value = _decrypt(token)
    truncated = isinstance(value, dict) and set(value) == {TRUNCATED_KEY}
    if truncated:
        value = value[TRUNCATED_KEY]
    timeline = (change_set.timeline_type, change_set.timeline_id) if change_set.timeline_type is not None else None
    ChangeRecorder(session, module=MODULE, actor=actor, source="access", timeline=timeline).viewed(
        REVEALED, row.id, row.entity_label, f"{which}_value"
    )
    session.flush()
    return RevealedValue(value=value, truncated=truncated)


# --- §15.6 ------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BankAccessFilters:
    actor_user_id: str | None = None
    airport_id: str | None = None
    occurred_from: date | None = None
    occurred_to: date | None = None


def _bank_access_kinds() -> dict[str, ColumnElement[bool]]:
    """§15.6: the ``access`` field changes that concern bank data, by ``what``."""
    from pyservices.modules.onboarding.services.replies import BANK_QUESTIONS

    row = CoreFieldChange
    viewed = row.action == "viewed"
    bank_attachments = select(OnboardingAttachment.id).where(OnboardingAttachment.question_key.in_(BANK_QUESTIONS))
    what = func.json_unquote(func.json_extract(row.new_value, "$.what"))
    return {
        "bank_reveal": and_(  # B118: also a vendor's
            viewed, row.entity_type.in_(("onboarding_answer_bank_accounts", "onboarding_vendors"))
        ),
        "validation_reveal": and_(viewed, row.entity_type == "onboarding_bank_validations"),
        "attachment_download": and_(
            viewed, row.entity_type == "onboarding_attachments", row.entity_id.in_(bank_attachments)
        ),
        "reply_body": and_(viewed, row.entity_type == "onboarding_inbound_emails", row.field == "body"),
        "reply_raw": and_(viewed, row.entity_type == "onboarding_inbound_emails", row.field == "raw"),
        "history_reveal": and_(viewed, row.entity_type == REVEALED),
        "bank_export": and_(row.action == "exported", row.entity_type == "export", what == "bank_export"),
    }


def list_bank_access(
    session: Session, filters: BankAccessFilters, page: int, limit: int, timezone: str
) -> Page[BankAccessItem]:
    """§15.6: ``access`` change sets whose field changes concern bank accounts, bank validations, bank-question
    attachments, reply bodies / raw messages, sensitive history reveals or bank exports; newest first (tie-breaker
    ``id`` ascending). Never a value: only the kind, the entity id, the field and an export's row count."""
    kinds = _bank_access_kinds()
    kind = case(*((condition, name) for name, condition in kinds.items()))
    conditions: list[ColumnElement[bool]] = [
        CoreChangeSet.module == MODULE,
        CoreChangeSet.source == "access",
        or_(*kinds.values()),
    ]
    if filters.actor_user_id is not None:
        conditions.append(CoreChangeSet.actor_user_id == filters.actor_user_id)
    if filters.airport_id is not None:
        conditions.append(
            and_(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == filters.airport_id)
        )
    if filters.occurred_from is not None:
        conditions.append(CoreChangeSet.occurred_at >= clock.day_bounds_utc(filters.occurred_from, timezone)[0])
    if filters.occurred_to is not None:
        conditions.append(CoreChangeSet.occurred_at < clock.day_bounds_utc(filters.occurred_to, timezone)[1])
    joined = (
        select(func.count())
        .select_from(CoreFieldChange)
        .join(CoreChangeSet, CoreChangeSet.id == CoreFieldChange.change_set_id)
    )
    total = session.scalar(joined.where(*conditions))
    rows = session.execute(
        select(CoreChangeSet, CoreFieldChange, kind)
        .join(CoreFieldChange, CoreFieldChange.change_set_id == CoreChangeSet.id)
        .where(*conditions)
        .order_by(CoreChangeSet.occurred_at.desc(), CoreChangeSet.id, CoreFieldChange.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    airport_ids = {change_set.timeline_id for change_set, _, _ in rows if change_set.timeline_type == "airport"}
    airports = (
        {
            airport.id: AirportRef(id=airport.id, icao_code=airport.icao_code, name=airport.name)
            for airport in session.scalars(select(OnboardingAirport).where(OnboardingAirport.id.in_(airport_ids)))
        }
        if airport_ids
        else {}
    )
    items = []
    for change_set, row, what in rows:
        row_count = None
        if what == "bank_export" and isinstance(row.new_value, dict):
            count = row.new_value.get("rowCount")
            row_count = count if isinstance(count, int) and not isinstance(count, bool) else None
        airport = airports.get(change_set.timeline_id) if change_set.timeline_type == "airport" else None
        items.append(
            BankAccessItem(
                id=change_set.id,
                occurred_at=change_set.occurred_at,
                actor=_actor(session, change_set),
                airport=airport,
                what=what,
                entity_id=row.entity_id,
                field=row.field,
                row_count=row_count,
            )
        )
    return Page[BankAccessItem].of(items, total=total, page=page, limit=limit)
