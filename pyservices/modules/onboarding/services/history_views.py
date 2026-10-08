"""History read views (PRD API §15.1-§15.3): the history list, the airport timeline (F13) and the change-set detail.

Sensitive values are read from ``core_field_change_secrets`` only to be shown masked (§4.8 table, B12); a value that is
shown in full there (organisation, bank and branch names, fee descriptions) is the only exception. Nothing here
returns a sensitive value unmasked.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, func, or_, select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto, masking
from pyservices.core.exceptions import NotFound
from pyservices.core.http import Page
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFieldChangeSecret
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerSet,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.history import (
    ChangeSetActor,
    ChangeSetDetail,
    ChangeSetItem,
    FieldChange,
    RelatedRef,
    TimelineRef,
)
from pyservices.modules.onboarding.services.restore import RESTORABLE_FIELDS, is_restorable

MODULE = "onboarding"
SUMMARY_LINES = 5
MASK = "••••"
MISSING = "—"
TRUNCATED_KEY = "__truncated__"  # DB §10.6 rule 4
AIRPORT_ACTOR_NAMES = {"email_reply": "Airport reply", "hosted_form": "Airport web form"}  # B3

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


def _items(session: Session, change_sets: Sequence[CoreChangeSet]) -> list[ChangeSetItem]:
    if not change_sets:
        return []
    ids = [change_set.id for change_set in change_sets]
    counts = dict(
        session.execute(
            select(CoreFieldChange.change_set_id, func.count())
            .where(CoreFieldChange.change_set_id.in_(ids))
            .group_by(CoreFieldChange.change_set_id)
        ).all()
    )
    numbered = (
        select(
            CoreFieldChange.id,
            func.row_number().over(partition_by=CoreFieldChange.change_set_id, order_by=CoreFieldChange.id).label("n"),
        )
        .where(CoreFieldChange.change_set_id.in_(ids))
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
        ChangeSetItem(**_item_fields(session, change_set, icaos, counts.get(change_set.id, 0), summaries))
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
    count: int,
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
        "field_change_count": count,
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


def airport_condition(airport_id: str) -> ColumnElement[bool]:
    """F13: the change set's timeline is the airport, or it holds field changes of the airport, its recipients or its
    mailing row."""
    field_change = CoreFieldChange
    recipients = select(OnboardingRecipient.id).where(OnboardingRecipient.airport_id == airport_id)
    mailing = select(OnboardingAirportMailing.id).where(OnboardingAirportMailing.airport_id == airport_id)
    return or_(
        and_(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id),
        exists().where(
            field_change.change_set_id == CoreChangeSet.id,
            or_(
                and_(field_change.entity_type == "onboarding_airports", field_change.entity_id == airport_id),
                and_(field_change.entity_type == "onboarding_recipients", field_change.entity_id.in_(recipients)),
                and_(field_change.entity_type == "onboarding_airport_mailing", field_change.entity_id.in_(mailing)),
            ),
        ),
    )


def list_history(
    session: Session, filters: HistoryFilters, page: int, limit: int, timezone: str
) -> Page[ChangeSetItem]:
    """§15.1: module ``onboarding``, newest first (tie-breaker ``id`` ascending); dates inclusive in ``timezone``."""
    conditions: list[ColumnElement[bool]] = [CoreChangeSet.module == MODULE]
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
    return Page[ChangeSetItem].of(_items(session, change_sets), total=total, page=page, limit=limit)


# --- §15.3 ---------------------------------------------------------------------------------------------------------

_STATE_MODELS: Mapping[str, Any] = {
    "onboarding_airports": OnboardingAirport,
    "onboarding_recipients": OnboardingRecipient,
    "onboarding_airport_mailing": OnboardingAirportMailing,
}


def _current_state(session: Session, entity_type: str, entity_id: str) -> dict[str, Any] | None:
    """The record's current columns by name (None when it no longer exists), for ``is_restorable``."""
    model = _STATE_MODELS.get(entity_type)
    row = session.get(model, entity_id) if model is not None else None
    if row is None:
        return None
    return {column.key: getattr(row, column.key) for column in model.__mapper__.column_attrs}


def change_set_detail(session: Session, change_set_id: str) -> ChangeSetDetail:
    """§15.3: ``ChangeSetItem`` + its field changes in recording order, masked, with ``restorable`` (B26). 404 for an
    unknown id or another module's change set."""
    change_set = session.get(CoreChangeSet, change_set_id)
    if change_set is None or change_set.module != MODULE:
        raise NotFound("change set not found")
    [item] = _items(session, [change_set])
    rows = session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set.id).order_by(CoreFieldChange.id)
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
