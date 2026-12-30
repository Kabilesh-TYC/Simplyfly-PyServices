"""Airports (PRD API §7): list, facets, detail, create, edit, delete, restore; and the airport loading every
``/airports/{id}/…`` endpoint uses (deleted airports, §7.3, B26)."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, Select, and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from pyservices.core.exceptions import NotFound, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError, Page
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.core.node_admins import NodeAdminDirectory
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerSet,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.airports import (
    Airport,
    AirportCreate,
    AirportListItem,
    AirportUpdate,
    CurrentAnswerSet,
    Facets,
    FacetValue,
    ListMailing,
)
from pyservices.modules.onboarding.schemas.common import AirportRef, RecipientCounts, UserRef
from pyservices.modules.onboarding.services import mailing as mailing_service
from pyservices.modules.onboarding.services import status
from pyservices.modules.onboarding.services.answers import reject_answer_set

AIRPORTS = "onboarding_airports"
MAILING = mailing_service.MAILING
RECIPIENTS = "onboarding_recipients"
CYCLES = "onboarding_cycles"
EMAILS = "onboarding_emails"
DEFENCE_OPERATOR_TYPES = ("defence", "civil_defence_joint")  # atc_satco_applicable defaults to TRUE (DB §8.2)
AIRPORT_DELETED = "airport deleted"
MSG_INVALID = "The request is invalid."
# Airport id -> the recorder of the request's one change set (timeline = that airport), for services that learn the
# airport only while they run.
RecorderFor = Callable[[str], ChangeRecorder]
# Columns a person edits through §7.5, in body order.
EDITABLE_FIELDS = (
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
)


class UserRefs:
    """§3.8 ``UserRef`` by user id (cached per instance, i.e. per request); None = done by the system."""

    def __init__(self, directory: NodeAdminDirectory) -> None:
        self._directory = directory
        self._names: dict[str, str | None] = {}

    def __call__(self, user_id: str | None) -> UserRef | None:
        if user_id is None:
            return None
        if user_id not in self._names:
            admin = self._directory.lookup_any(user_id)
            self._names[user_id] = admin.display_name if admin is not None else None
        return UserRef(user_id=user_id, name=self._names[user_id])


def invalid(field: str, message: str) -> HttpError:
    """422 ``validation_failed`` for one field (a fixed message, never the value)."""
    return HttpError(422, "validation_failed", MSG_INVALID, [{"field": field, "message": message}])


# --- Loading (§7.3 deleted airports, §3.6 lock order) ---------------------------------------------------------------


def visible_airport(session: Session, airport_id: str, *, can_see_deleted: bool) -> OnboardingAirport:
    """Reads: 404 for an unknown airport, and for a deleted one unless the user has ``records.delete``."""
    airport = session.get(OnboardingAirport, airport_id)
    if airport is None or (airport.deleted_at is not None and not can_see_deleted):
        raise NotFound("airport not found")
    return airport


def airport_refs(session: Session, airport_ids: set[str]) -> dict[str, AirportRef]:
    """The airports by id, as the lists show them (deleted ones too)."""
    if not airport_ids:
        return {}
    return {
        airport.id: AirportRef(id=airport.id, icao_code=airport.icao_code, name=airport.name)
        for airport in session.scalars(select(OnboardingAirport).where(OnboardingAirport.id.in_(airport_ids)))
    }


def lock_airport(session: Session, airport_id: str, *, deleted_ok: bool = False) -> OnboardingAirport:
    """``SELECT … FROM onboarding_airports WHERE id = :id FOR UPDATE`` (the first lock, §3.6). Writes: 404 for an
    unknown airport and, unless ``deleted_ok`` (§7.6, §7.7), for a deleted one (for everyone, B26)."""
    airport = session.get(OnboardingAirport, airport_id, with_for_update=True, populate_existing=True)
    if airport is None or (airport.deleted_at is not None and not deleted_ok):
        raise NotFound("airport not found")
    return airport


def open_cycle_of(session: Session, airport_id: str, *, for_update: bool = False) -> OnboardingCycle | None:
    query = select(OnboardingCycle).where(
        OnboardingCycle.airport_id == airport_id, OnboardingCycle.status.in_(status.OPEN_CYCLE_STATUSES)
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    return session.scalar(query)


# --- Lists and facets (§7.1, §7.2) ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class AirportFilters:
    q: str | None = None
    icao_code: str | None = None
    state: tuple[str, ...] | None = None
    operator_type: tuple[str, ...] | None = None
    answer_status: tuple[str, ...] | None = None
    mailing_state: tuple[str, ...] | None = None
    is_active: bool | None = None
    email_contactable: bool | None = None
    deleted: str = "exclude"  # "exclude" | "only"


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _conditions(
    filters: AirportFilters, now: datetime, use_cc: bool, *, without: str | None = None
) -> list[ColumnElement[bool]]:
    """The WHERE conditions of the filters; ``without`` leaves one facet's own filter out (§7.2)."""
    airport = OnboardingAirport
    conditions: list[ColumnElement[bool]] = [
        airport.deleted_at.is_not(None) if filters.deleted == "only" else airport.deleted_at.is_(None)
    ]
    if filters.q is not None:
        upper = _like(filters.q.upper())
        conditions.append(
            or_(
                airport.icao_code.like(upper),
                airport.iata_code.like(upper),
                airport.name.like(_like(filters.q)),  # utf8mb4_0900_ai_ci: case-insensitive
                airport.city.like(_like(filters.q)),
            )
        )
    if filters.icao_code is not None:
        conditions.append(airport.icao_code == filters.icao_code.upper())
    if filters.state is not None and without != "state":
        conditions.append(airport.state.in_(filters.state))
    if filters.operator_type is not None and without != "operatorType":
        conditions.append(airport.operator_type.in_(filters.operator_type))
    if filters.answer_status is not None and without != "answerStatus":
        conditions.append(status.answer_status_expr().in_(filters.answer_status))
    if filters.mailing_state is not None and without != "mailingState":
        conditions.append(status.mailing_state_expr(now, use_cc).in_(filters.mailing_state))
    if filters.is_active is not None:
        conditions.append(airport.is_active.is_(filters.is_active))
    if filters.email_contactable is not None:
        conditions.append(airport.email_contactable.is_(filters.email_contactable))
    return conditions


def _joined(query: Select) -> Select:
    return query.join(OnboardingAirportMailing, OnboardingAirportMailing.airport_id == OnboardingAirport.id)


def _count(role: str | None) -> Any:
    """Correlated count: usable recipients with ``role``, or (None) live recipients with an uncleared bounce."""
    recipient = aliased(OnboardingRecipient)
    condition = (
        and_(status.usable(recipient), recipient.mail_role == role)
        if role is not None
        else and_(recipient.deleted_at.is_(None), recipient.bounced_at.is_not(None))
    )
    return (
        select(func.count())
        .select_from(recipient)
        .where(recipient.airport_id == OnboardingAirport.id, condition)
        .scalar_subquery()
    )


SORT_COLUMNS: Mapping[str, Any] = {
    "icaoCode": OnboardingAirport.icao_code,
    "name": OnboardingAirport.name,
    "state": OnboardingAirport.state,
    "lastConfirmedAt": OnboardingAirport.last_confirmed_at,
    "nextSendDueAt": OnboardingAirportMailing.next_send_due_at,
}


def list_airports(
    session: Session,
    filters: AirportFilters,
    sort: str,
    page: int,
    limit: int,
    settings: Mapping[str, Any],
    now: datetime,
) -> Page[AirportListItem]:
    """§7.1: filtered, sorted (NULLs last, tie-breaker ``id`` ascending) and paged in the database."""
    use_cc = status.uses_cc(settings)
    conditions = _conditions(filters, now, use_cc)
    total = session.scalar(_joined(select(func.count()).select_from(OnboardingAirport)).where(*conditions))
    column = SORT_COLUMNS[sort.removeprefix("-")]
    ordered = column.desc() if sort.startswith("-") else column.asc()
    rows = session.execute(
        _joined(
            select(
                OnboardingAirport,
                OnboardingAirportMailing,
                status.answer_status_expr(),
                status.mailing_state_expr(now, use_cc),
                _count("to"),
                _count("cc"),
                _count(None),
            ).select_from(OnboardingAirport)
        )
        .where(*conditions)
        .order_by(column.is_(None), ordered, OnboardingAirport.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    items = [
        AirportListItem(
            **_base(airport, answer_status, RecipientCounts(to=to, cc=cc, bounced=bounced)),
            mailing=ListMailing(
                state=mailing_state,
                next_send_due_at=mailing.next_send_due_at,
                next_send_kind=mailing.next_send_kind,
                paused_until=mailing.paused_until,
                pause_code=mailing.pause_code,
            ),
        )
        for airport, mailing, answer_status, mailing_state, to, cc, bounced in rows
    ]
    return Page[AirportListItem].of(items, total=total, page=page, limit=limit)


def facets(session: Session, filters: AirportFilters, settings: Mapping[str, Any], now: datetime) -> Facets:
    """§7.2: per facet, the counts under the other filters; values with count 0 omitted; sorted by value."""
    use_cc = status.uses_cc(settings)
    expressions = {
        "state": OnboardingAirport.state,
        "operatorType": OnboardingAirport.operator_type,
        "answerStatus": status.answer_status_expr(),
        "mailingState": status.mailing_state_expr(now, use_cc),
    }
    result: dict[str, list[FacetValue]] = {}
    for name, expression in expressions.items():
        inner = (
            _joined(select(expression.label("value")).select_from(OnboardingAirport))
            .where(*_conditions(filters, now, use_cc, without=name))
            .subquery()
        )
        rows = session.execute(
            select(inner.c.value, func.count()).group_by(inner.c.value).order_by(inner.c.value)
        ).all()
        result[name] = [FacetValue(value=value, count=count) for value, count in rows]
    return Facets(
        state=result["state"],
        operator_type=result["operatorType"],
        answer_status=result["answerStatus"],
        mailing_state=result["mailingState"],
    )


# --- Detail (§7.3) --------------------------------------------------------------------------------------------------


def _base(airport: OnboardingAirport, answer_status: str, counts: RecipientCounts) -> dict[str, Any]:
    return {
        "id": airport.id,
        "icao_code": airport.icao_code,
        "iata_code": airport.iata_code,
        "name": airport.name,
        "city": airport.city,
        "state": airport.state,
        "operator_type": airport.operator_type,
        "operator_name": airport.operator_name,
        "is_active": airport.is_active,
        "email_contactable": airport.email_contactable,
        "answer_status": answer_status,
        "last_confirmed_at": airport.last_confirmed_at,
        "recipients": counts,
        "deleted_at": airport.deleted_at,
    }


def recipient_counts(session: Session, airport_id: str) -> RecipientCounts:
    usable = status.usable_counts(session, airport_id)
    bounced = session.scalar(
        select(func.count()).where(
            OnboardingRecipient.airport_id == airport_id,
            OnboardingRecipient.deleted_at.is_(None),
            OnboardingRecipient.bounced_at.is_not(None),
        )
    )
    return RecipientCounts(to=usable["to"], cc=usable["cc"], bounced=bounced)


def airport_detail(
    session: Session, airport: OnboardingAirport, settings: Mapping[str, Any], now: datetime, users: UserRefs
) -> Airport:
    """§4.3 ``Airport``."""
    session.flush()
    answer_status, _ = status.statuses_of(session, airport.id, settings, now)
    mailing = mailing_service.mailing_of(session, airport.id)
    current = None
    if airport.current_answer_set_id is not None:
        answer_set = session.get(OnboardingAnswerSet, airport.current_answer_set_id)
        current = CurrentAnswerSet(
            id=answer_set.id, version_number=answer_set.version_number, confirmed_at=answer_set.reviewed_at
        )
    cycle = open_cycle_of(session, airport.id)
    return Airport(
        **_base(airport, answer_status, recipient_counts(session, airport.id)),
        not_contactable_reason=airport.not_contactable_reason,
        atc_satco_applicable=airport.atc_satco_applicable,
        source=airport.source,
        source_import_id=airport.source_import_id,
        mailing=mailing_service.mailing_view(session, airport, mailing, settings, now),
        current_answer_set=current,
        open_cycle=None if cycle is None else mailing_service.cycle_view(session, cycle),
        created_at=airport.created_at,
        created_by=users(airport.created_by),
        updated_at=airport.updated_at,
        updated_by=users(airport.updated_by),
        deleted_by=users(airport.deleted_by),
        lock_version=airport.lock_version,
    )


# --- Create (§7.4) --------------------------------------------------------------------------------------------------


def check_iata_free(session: Session, iata_code: str) -> None:
    """409 ``iata_exists`` when any airport, deleted ones included, holds the IATA code."""
    if session.scalar(select(OnboardingAirport.id).where(OnboardingAirport.iata_code == iata_code)) is not None:
        raise HttpError(409, "iata_exists", "An airport with this IATA code already exists.")


def default_mail_role(designation: str) -> str:
    """DB §8.4: ``apd`` → ``to``, others → ``cc``."""
    return "to" if designation == "apd" else "cc"


def recipient_values(recipient: OnboardingRecipient) -> dict[str, Any]:
    """The recorded columns of a new recipient (``added``; name, email and phone are sensitive)."""
    return {
        "name": recipient.name,
        "designation": recipient.designation,
        "designation_other": recipient.designation_other,
        "email": recipient.email,
        "phone": recipient.phone,
        "mail_role": recipient.mail_role,
        "do_not_contact": recipient.do_not_contact,
        "source": recipient.source,
    }


def create_airport(
    session: Session, body: AirportCreate, recorder_for: RecorderFor, now: datetime
) -> OnboardingAirport:
    """§7.4 effects 1-3 in the caller's transaction (409 ``icao_exists`` / ``airport_deleted`` / ``iata_exists``)."""
    airport_id = new_id()
    recorder = recorder_for(airport_id)
    user_id = recorder.actor.user_id
    existing = session.scalar(select(OnboardingAirport).where(OnboardingAirport.icao_code == body.icao_code))
    if existing is not None and existing.deleted_at is None:
        raise HttpError(409, "icao_exists", "An airport with this ICAO code already exists.")
    if existing is not None:
        raise HttpError(
            409,
            "airport_deleted",
            "A deleted airport has this ICAO code; restore it instead.",
            [{"airportId": existing.id}],
        )
    if body.iata_code is not None:
        check_iata_free(session, body.iata_code)

    atc = body.atc_satco_applicable
    airport = OnboardingAirport(
        id=airport_id,
        icao_code=body.icao_code,
        iata_code=body.iata_code,
        name=body.name,
        operator_name=body.operator_name,
        operator_type=body.operator_type,
        state=body.state,
        city=body.city,
        atc_satco_applicable=atc if atc is not None else body.operator_type in DEFENCE_OPERATOR_TYPES,
        email_contactable=body.email_contactable,
        not_contactable_reason=body.not_contactable_reason,
        is_active=body.is_active,
        source="manual",
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(airport)
    session.flush()  # the recipients and the mailing row refer to it

    recipients = [
        OnboardingRecipient(
            id=new_id(),
            airport_id=airport.id,
            name=item.name,
            designation=item.designation,
            designation_other=item.designation_other,
            email=item.email,
            phone=item.phone,
            mail_role=item.mail_role or default_mail_role(item.designation),
            do_not_contact=False,
            source="manual",
            created_by=user_id,
            updated_by=user_id,
        )
        for item in body.recipients
    ]
    session.add_all(recipients)
    has_usable_to = any(recipient.mail_role == "to" for recipient in recipients)
    auto = body.mailing.auto_mailing_enabled if body.mailing is not None else has_usable_to
    mailing = OnboardingAirportMailing(
        id=new_id(),
        airport_id=airport.id,
        auto_mailing_enabled=auto,
        created_by=user_id,
        updated_by=user_id,
    )
    if auto and airport.email_contactable and airport.is_active and has_usable_to:
        mailing.next_send_due_at, mailing.next_send_kind = now, "request"  # the scheduler queues it on its next run
    session.add(mailing)
    session.flush()

    recorder.added(
        AIRPORTS,
        airport.id,
        airport.icao_code,
        {
            "icao_code": airport.icao_code,
            "iata_code": airport.iata_code,
            "name": airport.name,
            "operator_name": airport.operator_name,
            "operator_type": airport.operator_type,
            "state": airport.state,
            "city": airport.city,
            "atc_satco_applicable": airport.atc_satco_applicable,
            "email_contactable": airport.email_contactable,
            "not_contactable_reason": airport.not_contactable_reason,
            "is_active": airport.is_active,
            "source": airport.source,
        },
    )
    recorder.added(
        MAILING,
        mailing.id,
        f"{airport.icao_code}: mailing",
        {"auto_mailing_enabled": mailing.auto_mailing_enabled},
    )
    for recipient in recipients:
        recorder.added(RECIPIENTS, recipient.id, recipient_label(airport), recipient_values(recipient))
    return airport


def recipient_label(airport: OnboardingAirport) -> str:
    return f"{airport.icao_code}: recipient"  # never the name or address (the label is stored in plain text)


# --- Edit (§7.5) ----------------------------------------------------------------------------------------------------


def update_airport(
    session: Session, airport_id: str, body: AirportUpdate, recorder: ChangeRecorder
) -> OnboardingAirport:
    """§7.5: ``changed`` per field; ``iataCode`` only while the stored value is NULL; ``notContactableReason``
    required when the result is not contactable and cleared (NULL) when it is contactable (B26)."""
    airport = lock_airport(session, airport_id)
    check_and_bump(airport, body.lock_version)
    sent = body.model_fields_set
    values = {field: getattr(body, field) for field in EDITABLE_FIELDS if field in sent}
    if "iata_code" in values:
        if airport.iata_code is not None:
            raise invalid("iataCode", "IATA cannot be changed")
        if values["iata_code"] is not None:
            check_iata_free(session, values["iata_code"])
    contactable = values.get("email_contactable", airport.email_contactable)
    if contactable:
        values["not_contactable_reason"] = None
    elif values.get("not_contactable_reason", airport.not_contactable_reason) is None:
        raise invalid("notContactableReason", "required when emailContactable is false")
    for field, value in values.items():
        recorder.changed(AIRPORTS, airport.id, airport.icao_code, field, getattr(airport, field), value)
        setattr(airport, field, value)
    airport.updated_by = recorder.actor.user_id
    session.flush()
    return airport


# --- Delete and restore (§7.6, §7.7) ----------------------------------------------------------------------------------


def delete_airport(
    session: Session, airport_id: str, lock_version: int, recorder: ChangeRecorder, now: datetime
) -> OnboardingAirport:
    """§7.6 in the §3.6 lock order -- airport, cycle, emails ``FOR UPDATE`` (the ``email_sending`` check runs after
    the lock), answer sets -- then steps 1-6 in one change set."""
    user_id = recorder.actor.user_id
    airport = lock_airport(session, airport_id, deleted_ok=True)
    check_and_bump(airport, lock_version)
    if airport.deleted_at is not None:
        raise WrongState("The airport is already deleted.")
    cycle = open_cycle_of(session, airport.id, for_update=True)
    emails = session.scalars(
        select(OnboardingEmail)
        .where(
            OnboardingEmail.airport_id == airport.id,
            OnboardingEmail.status.in_(("queued", "sending", "awaiting_approval")),
        )
        .order_by(OnboardingEmail.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    if any(email.status == "sending" for email in emails):
        raise HttpError(409, "email_sending", "An email of this airport is being sent. Try again shortly.")
    answer_sets = session.scalars(
        select(OnboardingAnswerSet)
        .where(OnboardingAnswerSet.airport_id == airport.id, OnboardingAnswerSet.status == "needs_review")
        .order_by(OnboardingAnswerSet.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()

    # 1. deleted_at / deleted_by.
    for field, value in (("deleted_at", now), ("deleted_by", user_id)):
        recorder.changed(AIRPORTS, airport.id, airport.icao_code, field, getattr(airport, field), value)
        setattr(airport, field, value)
    airport.updated_by = user_id
    # 2. Sets waiting for review → rejected through the one helper (§11.6).
    for answer_set in answer_sets:
        reject_answer_set(answer_set, AIRPORT_DELETED, user_id, recorder)
    # 3. The open cycle (now awaiting_answer, step 2) → cancelled.
    if cycle is not None and cycle.status == "awaiting_answer":
        label = f"{airport.icao_code}: cycle {cycle.cycle_number}"
        for field, value in (("status", "cancelled"), ("cancel_reason", AIRPORT_DELETED), ("closed_at", now)):
            recorder.changed(CYCLES, cycle.id, label, field, getattr(cycle, field), value)
            setattr(cycle, field, value)
        cycle.updated_by = user_id
    for email in emails:
        if email.status == "awaiting_approval":  # 4. notices → discarded
            label = f"{airport.icao_code}: email"
            for field, value in (("status", "discarded"), ("discard_reason", AIRPORT_DELETED)):
                recorder.changed(EMAILS, email.id, label, field, getattr(email, field), value)
                setattr(email, field, value)
            email.discarded_at, email.discarded_by_user_id = now, user_id
        elif email.status == "queued":  # 5. withdrawn (an email status change is not recorded, DB §10.6)
            email.status, email.failed_at, email.last_error = "failed", now, "withdrawn: airport deleted"
    # 6. Mailing: next_send_due_at / next_send_kind cleared (scheduler fields, not recorded). Recipients untouched.
    mailing = mailing_service.mailing_of(session, airport.id)
    mailing_service.clear_next_send(mailing)
    session.flush()
    return airport


def restore_airport(
    session: Session, airport_id: str, lock_version: int, reason: str, recorder: ChangeRecorder
) -> OnboardingAirport:
    """§7.7: ``deleted_at/by`` cleared; mailing paused (``restored``, no date, source ``system``, the reason)."""
    airport = lock_airport(session, airport_id, deleted_ok=True)
    check_and_bump(airport, lock_version)
    if airport.deleted_at is None:
        raise WrongState("The airport is not deleted.")
    for field in ("deleted_at", "deleted_by"):
        recorder.changed(AIRPORTS, airport.id, airport.icao_code, field, getattr(airport, field), None)
        setattr(airport, field, None)
    airport.updated_by = recorder.actor.user_id
    mailing = mailing_service.lock_mailing(session, airport.id)
    pause = {"pause_code": "restored", "paused_until": None, "pause_source": "system", "pause_reason": reason}
    for field, value in pause.items():
        recorder.changed(MAILING, mailing.id, f"{airport.icao_code}: mailing", field, getattr(mailing, field), value)
        setattr(mailing, field, value)
    session.flush()
    return airport
