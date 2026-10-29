"""Exports (PRD API §20): the masked datasets as CSV or XLSX (§20.1) and the full bank export, an XLSX encrypted with a
random password (§20.2, B42).

Everything is built in the request, in memory, before the route returns (§3.6 streaming rule). A cell whose text
starts with ``=``, ``+``, ``-``, ``@``, a tab or a carriage return gets a leading ``'`` (formula injection). The
access change set holds counts, the dataset, the format and the filters — never a value; the bank export's password
is never stored or logged.
"""

import csv
import io
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from types import UnionType
from typing import Any, Union, get_args, get_origin

from msoffcrypto.format.ooxml import OOXMLFile
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock, masking
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.ids import new_id
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services.answers import (
    ANSWER_KEYS,
    BANK_PURPOSES,
    CONTACT_CATEGORIES,
    contacts_of,
    live_accounts_of,
    plain_values,
)

MODULE = "onboarding"
MAX_ROWS = 50_000
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
CSV = "text/csv; charset=utf-8"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EXTENSIONS = {"csv": "csv", "xlsx": "xlsx"}
MSG_INVALID = "The request is invalid."
BANK_HEADERS = (
    "ICAO",
    "Airport",
    "Purpose",
    "Position",
    "Account holder",
    "Bank & branch",
    "Account number",
    "IFSC",
    "Billing email",
    "Fee description",
    "Validation status",
)

Cell = str | int | float | bool | None


# --- Cells, CSV and XLSX ---------------------------------------------------------------------------------------------


def safe_cell(value: Any) -> Cell:
    """A text starting with ``= + - @``, a tab or a CR gets a leading ``'``; lists become one line per item."""
    if isinstance(value, list | tuple):
        value = "\n".join("" if item is None else str(item) for item in value)
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        return "'" + value
    return value


def _csv_text(value: Cell) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def csv_bytes(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> bytes:
    """UTF-8 with BOM."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow([_csv_text(safe_cell(header)) for header in headers])
    for row in rows:
        writer.writerow([_csv_text(safe_cell(value)) for value in row])
    return "﻿".encode() + buffer.getvalue().encode("utf-8")


def xlsx_bytes(headers: Sequence[str], rows: Sequence[Sequence[Any]], title: str) -> bytes:
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet(title=title)
    sheet.append([safe_cell(header) for header in headers])
    for row in rows:
        sheet.append([safe_cell(value) for value in row])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


@dataclass(frozen=True)
class Table:
    headers: list[str]
    rows: list[list[Any]]


# --- Flattening response models --------------------------------------------------------------------------------------


def _model_of(annotation: Any) -> type[BaseModel] | None:
    """The model class of a field annotation (``Model`` or ``Model | None``), else None."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    if get_origin(annotation) in (Union, UnionType):
        models = [arg for arg in get_args(annotation) if isinstance(arg, type) and issubclass(arg, BaseModel)]
        return models[0] if len(models) == 1 else None
    return None


def columns(model: type[BaseModel], prefix: str = "") -> list[tuple[str, tuple[str, ...]]]:
    """``(header, path)`` per leaf field of ``model``: camelCase aliases, nested models as ``parent.child``."""
    result = []
    for name, info in model.model_fields.items():
        alias = info.alias or name
        nested = _model_of(info.annotation)
        if nested is not None:
            result += [(f"{alias}.{header}", (alias, *path)) for header, path in columns(nested)]
        else:
            result.append((f"{prefix}{alias}", (alias,)))
    return result


def _pick(data: Any, path: tuple[str, ...]) -> Any:
    for part in path:
        if not isinstance(data, Mapping):
            return None
        data = data.get(part)
    return data


def table_of(model: type[BaseModel], items: Sequence[BaseModel]) -> Table:
    """One row per item, one column per leaf field (values as the API serialises them)."""
    spec = columns(model)
    rows = []
    for item in items:
        data = item.model_dump(by_alias=True, mode="json")
        rows.append([_pick(data, path) for _, path in spec])
    return Table([header for header, _ in spec], rows)


def check_row_count(total: int) -> None:
    """§20.1: at most 50 000 rows (422 above)."""
    if total > MAX_ROWS:
        raise HttpError(
            422,
            "validation_failed",
            MSG_INVALID,
            [{"field": "dataset", "message": f"more than {MAX_ROWS} rows; narrow the filters"}],
        )


# --- The answers dataset ---------------------------------------------------------------------------------------------


def _contact_line(contact: Any) -> str:
    parts = (contact.organization_name, contact.contact_person, contact.email, contact.phone)
    return " / ".join("" if part is None else part for part in parts)


def _masked(name: str, value: str | None) -> str:
    """§4.7 masks: account number, IFSC, holder and billing email masked; bank / branch and fee in full."""
    if value is None:
        return ""
    masks: dict[str, Callable[[str], str]] = {
        "account_holder": masking.mask_name,
        "account_number": masking.mask_account_number,
        "ifsc": masking.mask_ifsc,
        "billing_email": masking.mask_email,
    }
    mask = masks.get(name)
    return mask(value) if mask is not None else value


def _account_line(account: Any) -> str:
    values = plain_values(account)
    fields = ("account_holder", "bank_branch", "account_number", "ifsc", "billing_email", "fee_description")
    masked = " / ".join(_masked(name, values[name]) for name in fields)
    return f"{account.position}: {masked} / {account.validation_status}"


def answers_table(session: Session) -> Table:
    """§20.1 ``answers``: the current answers of live airports, one row per airport (ICAO order); contacts as
    ``org / person / email / phone`` lines per category; bank accounts masked, one line per account per purpose."""
    airports = session.scalars(
        select(OnboardingAirport)
        .where(OnboardingAirport.deleted_at.is_(None), OnboardingAirport.current_answer_set_id.is_not(None))
        .order_by(OnboardingAirport.icao_code, OnboardingAirport.id)
    ).all()
    check_row_count(len(airports))
    headers = ["icaoCode", "airportName", "answerSetId", "versionNumber", "confirmedAt", *ANSWER_KEYS]
    headers += [f"contacts.{category}" for category in CONTACT_CATEGORIES]
    headers += [f"bankAccounts.{purpose}" for purpose in BANK_PURPOSES]
    rows = []
    for airport in airports:
        answer_set = session.get(OnboardingAnswerSet, airport.current_answer_set_id)
        answers = session.get(OnboardingAnswer, answer_set.id)
        contacts = contacts_of(session, answer_set.id)
        accounts = live_accounts_of(session, answer_set.id)
        row: list[Any] = [
            airport.icao_code,
            airport.name,
            answer_set.id,
            answer_set.version_number,
            clock.iso_z(answer_set.reviewed_at),
        ]
        row += [getattr(answers, key) if answers is not None else None for key in ANSWER_KEYS]
        row += [
            [_contact_line(contact) for contact in contacts if contact.category == category] or None
            for category in CONTACT_CATEGORIES
        ]
        row += [
            [_account_line(account) for account in accounts if account.purpose == purpose] or None
            for purpose in BANK_PURPOSES
        ]
        rows.append(row)
    return Table(headers, rows)


# --- The airports dataset as the master list (B87) -------------------------------------------------------------------

MASTER_SHEET = "Airports & Landing Strips"  # the import's sheet format 2026-10-v1 (§19.2)
MASTER_TITLE = "MASTER DATABASE OF INDIAN AIRPORTS & LANDING STRIPS"
# (header, width): the import's columns, then the other recipients (read only; the import ignores that column)
MASTER_COLUMNS = (
    ("Serial Number", 15),
    ("ICAO Code", 14),
    ("IATA Code", 12),
    ("Airport Name", 45),
    ("Name of Airport Operator", 48),
    ("State in which airport is located", 30),
    ("City in which the airport is located", 28),
    ("Email ID of APD", 32),
    ("Email ID of Terminal Manager", 35),
    ("Email ID of Other Recipients", 35),
)
MASTER_CENTRED = 3  # Serial Number, ICAO and IATA are centred; the rest left-aligned
NO_IATA_TEXT = "None"  # as the master list writes it; the import reads it as no IATA
_LINE = Side(style="thin", color="FFD3D3D3")
_BORDER = Border(left=_LINE, right=_LINE, top=_LINE, bottom=_LINE)


def _master_emails(session: Session, airport_ids: Sequence[str]) -> dict[tuple[str, str], list[str]]:
    """(airport id, designation) -> the live recipients' addresses with ``mail_role <> 'none'`` (the sets the import
    compares, B28), oldest first."""
    found: dict[tuple[str, str], list[str]] = {}
    for start in range(0, len(airport_ids), 1000):
        rows = session.execute(
            select(OnboardingRecipient.airport_id, OnboardingRecipient.designation, OnboardingRecipient.email)
            .where(
                OnboardingRecipient.airport_id.in_(airport_ids[start : start + 1000]),
                OnboardingRecipient.deleted_at.is_(None),
                OnboardingRecipient.mail_role != "none",
            )
            .order_by(OnboardingRecipient.id)
        ).all()
        for airport_id, designation, email in rows:
            found.setdefault((airport_id, designation), []).append(email)
    return found


def master_list_xlsx(session: Session, airport_ids: Sequence[str]) -> bytes:
    """B87: §20.1 ``airports`` as XLSX in the master list's layout, so it can be edited and imported again: a merged
    title row, the headers on row 2 (frozen, with a filter), one row per airport by state then name. No IATA ->
    ``None``; an airport without APD or terminal manager addresses gets its not-contactable reason in both columns.
    No Changes sheet, so importing the file back records nothing."""
    airports: list[OnboardingAirport] = []
    for start in range(0, len(airport_ids), 1000):
        chunk = airport_ids[start : start + 1000]
        airports += session.scalars(select(OnboardingAirport).where(OnboardingAirport.id.in_(chunk)))
    airports.sort(
        key=lambda airport: ((airport.state or "").casefold(), (airport.name or "").casefold(), airport.icao_code)
    )
    emails = _master_emails(session, [airport.id for airport in airports])

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = MASTER_SHEET
    last = len(MASTER_COLUMNS)
    sheet.append([MASTER_TITLE])
    sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=last)
    sheet.append([header for header, _ in MASTER_COLUMNS])
    for serial, airport in enumerate(airports, 1):
        apd = emails.get((airport.id, "apd"), [])
        manager = emails.get((airport.id, "terminal_manager"), [])
        reason = None if apd or manager else airport.not_contactable_reason
        row = [
            serial,
            airport.icao_code,
            airport.iata_code or NO_IATA_TEXT,
            airport.name,
            airport.operator_name,
            airport.state,
            airport.city,
            apd or reason,
            manager or reason,
            emails.get((airport.id, "other"), []) or None,
        ]
        sheet.append([safe_cell(value) for value in row])

    title = sheet.cell(1, 1)
    title.font = Font(bold=True, size=12)
    title.fill = PatternFill("solid", fgColor="FFD9E1F2")
    title.alignment = Alignment(horizontal="center", vertical="center")
    sheet.row_dimensions[1].height = 25
    sheet.row_dimensions[2].height = 28
    for column, (_, width) in enumerate(MASTER_COLUMNS, 1):
        header = sheet.cell(2, column)
        sheet.column_dimensions[header.column_letter].width = width
        header.font = Font(bold=True, color="FFFFFFFF")
        header.fill = PatternFill("solid", fgColor="FF2F5597")
        header.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        header.border = _BORDER
    for cells in sheet.iter_rows(min_row=3, max_row=sheet.max_row):
        for cell in cells:
            centred = cell.column <= MASTER_CENTRED
            cell.alignment = Alignment(horizontal="center" if centred else "left", vertical="center", wrap_text=True)
            cell.border = _BORDER
    sheet.freeze_panes = "A3"
    sheet.auto_filter.ref = f"A2:{sheet.cell(2, last).column_letter}{max(sheet.max_row, 2)}"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# --- Files and the access record -------------------------------------------------------------------------------------


def file_name(prefix: str, now: datetime, timezone: str, extension: str) -> str:
    """``onboarding-<dataset>-<local date>.<ext>``."""
    return f"onboarding-{prefix}-{clock.local_date(now, timezone).isoformat()}.{extension}"


def render(table: Table, file_format: str, title: str) -> tuple[bytes, str]:
    if file_format == "csv":
        return csv_bytes(table.headers, table.rows), CSV
    return xlsx_bytes(table.headers, table.rows, title), XLSX


def record_export(
    session: Session, actor: Actor, dataset: str, file_format: str, row_count: int, filters: Mapping[str, Any]
) -> None:
    """§20.1: change set ``access`` with ``exported`` (entity ``export``, details ``{dataset, format, rowCount,
    filters}``; never ``what``, B42)."""
    details = {"dataset": dataset, "format": file_format, "rowCount": row_count, "filters": dict(filters)}
    ChangeRecorder(session, module=MODULE, actor=actor, source="access").exported(
        "export", new_id(), f"{dataset} export", details
    )
    session.flush()


# --- §20.2 The full bank export --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class BankExport:
    content: bytes  # the encrypted XLSX
    password: str  # shown once in the response header; never stored or logged
    row_count: int


def _bank_airports(session: Session, airport_ids: Sequence[str] | None) -> list[OnboardingAirport]:
    """B42: null = all live airports with a current set; else each id must be one (422 naming the bad ones)."""
    live = select(OnboardingAirport).where(
        OnboardingAirport.deleted_at.is_(None), OnboardingAirport.current_answer_set_id.is_not(None)
    )
    if airport_ids is None:
        return list(session.scalars(live.order_by(OnboardingAirport.icao_code, OnboardingAirport.id)))
    found = {airport.id: airport for airport in session.scalars(live.where(OnboardingAirport.id.in_(airport_ids)))}
    bad = [
        {"field": f"airportIds.{index}", "message": "not a live airport with a current answer set", "airportId": item}
        for index, item in enumerate(airport_ids)
        if item not in found
    ]
    if bad:
        raise HttpError(422, "validation_failed", MSG_INVALID, bad)
    return sorted(found.values(), key=lambda airport: (airport.icao_code, airport.id))


def bank_export(
    session: Session, airport_ids: Sequence[str] | None, reason: str, actor: Actor
) -> tuple[BankExport, list[str]]:
    """§20.2 with B42: one row per live bank account (``removed_at`` NULL) of the current sets, unmasked; validation
    status = the account's latest validation, else empty. The XLSX is encrypted with ``secrets.token_urlsafe(12)``
    (``msoffcrypto-tool``). Change set ``access`` (timeline NULL, the reason) with one ``exported`` row
    ``{"what": "bank_export", "rowCount": n, "airportIds": [ids]}``."""
    airports = _bank_airports(session, list(dict.fromkeys(airport_ids)) if airport_ids is not None else None)
    rows = []
    for airport in airports:
        for account in live_accounts_of(session, airport.current_answer_set_id):
            values = plain_values(account)
            latest = (
                session.get(OnboardingBankValidation, account.latest_validation_id)
                if account.latest_validation_id is not None
                else None
            )
            rows.append(
                [
                    airport.icao_code,
                    airport.name,
                    account.purpose,
                    account.position,
                    values["account_holder"],
                    values["bank_branch"],
                    values["account_number"],
                    values["ifsc"],
                    values["billing_email"],
                    values["fee_description"],
                    latest.status if latest is not None else None,
                ]
            )
    plain = xlsx_bytes(BANK_HEADERS, rows, "Bank accounts")
    password = secrets.token_urlsafe(12)
    encrypted = io.BytesIO()
    OOXMLFile(io.BytesIO(plain)).encrypt(password, encrypted)
    ids = [airport.id for airport in airports]
    ChangeRecorder(session, module=MODULE, actor=actor, source="access", reason=reason).exported(
        "export", new_id(), "bank export", {"what": "bank_export", "rowCount": len(rows), "airportIds": ids}
    )
    session.flush()
    return BankExport(encrypted.getvalue(), password, len(rows)), ids
