"""Excel import (PRD API §19; DB §8.1, §8.2, §8.16): upload and preview, parsing (sheet format ``2026-10-v1``),
decisions, rebuild, apply and cancel.

Parsing reads the workbook only (no database) and fails with a fixed safe text, never a cell's content (B28). The
preview compares the parsed rows with the stored airports. Apply derives every value it writes again from the stored
``raw_values`` of the rows (the same functions as the preview), so a preview and its apply cannot drift apart; the
fingerprint (§19.2 step 8) refuses an apply when the touched airports changed in between.
"""

import hashlib
import io
import json
import logging
import re
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from openpyxl import load_workbook
from sqlalchemy import and_, case, delete, func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.exceptions import FileTooLarge, NotFound, WrongState
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError, Page
from pyservices.core.ids import new_id
from pyservices.core.locking import bump, check_and_bump
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFile
from pyservices.core.storage import MIB, SIZE_LIMITS, XLSX, FileService, sniff_content_type
from pyservices.core.validators import validate_email_address
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingImport,
    OnboardingImportRow,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.imports import (
    Import,
    ImportCounts,
    ImportDiff,
    ImportFile,
    ImportRow,
    ImportWarning,
)
from pyservices.modules.onboarding.services.airports import (
    AIRPORTS,
    DEFENCE_OPERATOR_TYPES,
    MAILING,
    RECIPIENTS,
    UserRefs,
    default_mail_role,
    invalid,
    lock_airport,
    recipient_label,
    recipient_values,
)
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.services.recipients import apply_recipient_rules

logger = logging.getLogger(__name__)

MODULE = "onboarding"
IMPORTS = "onboarding_imports"
IMPORT_LABEL = "Excel import"  # entity label of the import's own history rows
SHEET_FORMAT_VERSION = "2026-10-v1"
OPEN_STATUSES = ("uploaded", "preview_ready", "applying")
CRASHED_APPLY_AFTER = timedelta(minutes=30)  # §19.6
CHANGE_LOG_REASON = "From Excel change log (original date unknown)"  # exact text (B3)

# --- Sheet format 2026-10-v1 (§19.2) --------------------------------------------------------------------------------

AIRPORTS_SHEET = "Airports & Landing Strips"
AIRPORTS_HEADER_MARK = "Serial Number"
HEADER_SEARCH_ROWS = 10
ICAO = "ICAO Code"
IATA = "IATA Code"
NAME = "Airport Name"
OPERATOR = "Name of Airport Operator"
STATE = "State in which airport is located"
CITY = "City in which the airport is located"
APD = "Email ID of APD"
TM = "Email ID of Terminal Manager"
AIRPORT_COLUMNS = (ICAO, IATA, NAME, OPERATOR, STATE, CITY, APD, TM)
# Required cells (B28): header -> column length.
REQUIRED_CELLS = {NAME: 200, OPERATOR: 255, STATE: 100, CITY: 150}

CHANGES_SHEET = "Changes"
CHANGES_HEADER_MARK = "S.No"
CH_ICAO = "ICAO / IATA"
CH_FIELD = "Field / Column Changed"
CH_PREVIOUS = "Previous Value"
CH_NEW = "New Value"
CH_DESCRIPTION = "Description / Reason"
CHANGES_COLUMNS = (
    CHANGES_HEADER_MARK,
    "Airport Name",
    CH_ICAO,
    "State",
    "Change Type",
    CH_FIELD,
    CH_PREVIOUS,
    CH_NEW,
    CH_DESCRIPTION,
)
# §19.5 step 4: `Field / Column Changed` (the airports-sheet header, trimmed) -> recorded field.
CHANGE_FIELDS = {
    IATA: "iata_code",
    NAME: "name",
    OPERATOR: "operator_name",
    STATE: "state",
    CITY: "city",
    APD: "apd_email",
    TM: "terminal_manager_email",
}
NEW_ENTRY = "All Fields (New Entry)"

# Fixed texts (B28: never a cell's content).
MSG_UNREADABLE = "The workbook cannot be read."
MSG_UNSUPPORTED = "Unsupported sheet format."
MSG_DATA_CHANGED = "The data changed since the preview; rebuild it."
WARN_IATA_INVALID = "invalid IATA — imported as empty"
WARN_IATA_REPEATED = "IATA repeated in the file — imported as empty"
WARN_IATA_TAKEN = "IATA used by another airport — imported as empty"
IATA_WARNINGS = (WARN_IATA_INVALID, WARN_IATA_REPEATED, WARN_IATA_TAKEN)
WARN_FIELD_NOT_MAPPED = "field not mapped — recorded as description only"
SKIP_INVALID_ICAO = "invalid ICAO"
SKIP_DUPLICATE_ICAO = "duplicate ICAO in file"
SKIP_DELETED = "airport is deleted — restore it first"
SKIP_NOT_FOUND = "airport not found"
SKIP_LOG_IMPORTED = "change log already imported"
NO_EMAIL_REASON = "No email address in the master list"
WARNINGS_KEY = "_warnings"

_ICAO_RE = re.compile(r"^[A-Z]{4}$")
_IATA_RE = re.compile(r"^[A-Z]{3}$")
_EMAIL_SPLIT_RE = re.compile(r"[,;/\s]+")
NO_IATA = ("", "NONE", "N/A")

# Compared airport fields (§19.2 step 6), in diff order; the only decidable ones (§19.3, B28 answer 4).
COMPARED_FIELDS = ("name", "operator_name", "state", "city", "iata_code")
EMAIL_DIFFS = {"apd_emails": "apd", "terminal_manager_emails": "terminal_manager"}
OPERATOR_ENTRY = "operator_type"
ACTIONS = ("add", "update", "unchanged", "skip", "conflict")


class ParseError(Exception):
    """A file that cannot be imported; the message is one of the fixed safe texts (B28)."""


class ImportDataChanged(Exception):
    """B55: the fingerprint computed again under the airport locks differs from the preview's."""


# --- Operator type (§19.2 step 5, DB §8.2) --------------------------------------------------------------------------

JOINT_DEFENCE = ("IAF", "Air Force", "Navy", "INS", "Coast Guard")
DEFENCE = (*JOINT_DEFENCE, "Army", "Defence")
AAI = ("AAI", "Airports Authority")
STATE_TOKENS = ("Govt", "Government", "MADC", "GUJSAIL", "KSIIDC", "PSCA", "APADCL", "State")
PSU = ("SAIL", "HAL", "NLC", "BPCL", "ONGC", "Limited (PSU)")
PRIVATE = ("Ltd", "Limited", "Private", "GMR", "Adani", "BIAL", "CIAL", "Tata", "MIAL", "DIAL", "HIAL")
CIVIL = (*AAI, *STATE_TOKENS, *PRIVATE)


def _token(token: str) -> re.Pattern[str]:
    return re.compile(r"(?<![A-Za-z0-9])" + re.escape(token) + r"(?![A-Za-z0-9])", re.IGNORECASE)


def contains(text: str, *tokens: str) -> bool:
    """A token as a whole word, case-insensitively (never a substring: ``HAL`` is not in ``Bhalla``)."""
    return any(_token(token).search(text) for token in tokens)


def starts_with(text: str, *tokens: str) -> bool:
    """The same whole-word match at position 0."""
    return any(_token(token).match(text) for token in tokens)


def operator_type_of(operator_name: str) -> str:
    """§19.2 step 5 on the trimmed ``Name of Airport Operator``; the first rule that matches wins."""
    text = operator_name.strip()
    civil = contains(text, *CIVIL)
    if contains(text, *JOINT_DEFENCE) and civil:
        return "civil_defence_joint"
    if contains(text, *DEFENCE) and not civil:
        return "defence"
    if contains(text, "Airports Authority of India") or text.casefold() == "aai":
        return "aai"
    if starts_with(text, "Govt", "Government") or contains(
        text, "MADC", "GUJSAIL", "KSIIDC", "PSCA", "APADCL", "State"
    ):
        return "state_govt"
    if contains(text, *PSU):
        return "psu"
    if contains(text, *PRIVATE):
        return "private"
    return "other"


# --- Reading the workbook -------------------------------------------------------------------------------------------


def cell_text(value: Any) -> str | None:
    """A cell as a string (``raw_values``); ``None`` for an empty cell."""
    if value is None:
        return None
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def _trimmed(value: str | None) -> str | None:
    return value.strip() or None if value is not None else None


@dataclass
class SheetRow:
    excel_row: int  # 1-based sheet row number
    raw: dict[str, Any]  # header -> cell text (+ "_warnings")


@dataclass
class ParsedFile:
    airports: list[SheetRow] = field(default_factory=list)
    changes: list[SheetRow] = field(default_factory=list)


def _header(rows: Iterator[tuple[Any, ...]], mark: str, limit: int | None) -> tuple[int, dict[str, int]] | None:
    """The first row (within ``limit`` rows) whose first cell is ``mark``: its row number and header -> column."""
    for number, values in enumerate(rows, start=1):
        if limit is not None and number > limit:
            return None
        if values and _trimmed(cell_text(values[0])) == mark:
            columns: dict[str, int] = {}
            for index, value in enumerate(values):
                text = _trimmed(cell_text(value))
                if text is not None:
                    columns.setdefault(text, index)
            return number, columns
    return None


def _data_rows(
    rows: Iterator[tuple[Any, ...]], start: int, columns: dict[str, int], headers: Sequence[str]
) -> Iterator[SheetRow]:
    for number, values in enumerate(rows, start=start):
        raw = {
            header: cell_text(values[columns[header]]) if columns[header] < len(values) else None for header in headers
        }
        if any(value is not None for value in raw.values()):  # empty rows are ignored
            yield SheetRow(number, raw)


def read_workbook(data: bytes) -> ParsedFile:
    """The two sheets as rows of cell texts (§19.2 header rules). ``ParseError`` with a safe text (B28)."""
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:
        raise ParseError(MSG_UNREADABLE) from exc
    try:
        return _read_sheets(workbook)
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(MSG_UNSUPPORTED) from exc
    finally:
        workbook.close()


def _read_sheets(workbook: Any) -> ParsedFile:
    sheet = workbook[AIRPORTS_SHEET] if AIRPORTS_SHEET in workbook.sheetnames else workbook.worksheets[0]
    rows = sheet.iter_rows(values_only=True)
    found = _header(rows, AIRPORTS_HEADER_MARK, HEADER_SEARCH_ROWS)
    if found is None:
        raise ParseError(MSG_UNSUPPORTED)
    number, columns = found
    for header in AIRPORT_COLUMNS:
        if header not in columns:
            raise ParseError(f"Missing column: {header}")
    parsed = ParsedFile(airports=list(_data_rows(rows, number + 1, columns, AIRPORT_COLUMNS)))

    if CHANGES_SHEET in workbook.sheetnames:  # sheet missing -> no changes rows
        rows = workbook[CHANGES_SHEET].iter_rows(values_only=True)
        found = _header(rows, CHANGES_HEADER_MARK, None)
        if found is None:
            raise ParseError(f"Missing column in the Changes sheet: {CHANGES_HEADER_MARK}")
        number, columns = found
        for header in CHANGES_COLUMNS:
            if header not in columns:
                raise ParseError(f"Missing column in the Changes sheet: {header}")
        parsed.changes = list(_data_rows(rows, number + 1, columns, CHANGES_COLUMNS))
    return parsed


# --- Row values (§19.2 steps 1-5), from raw_values alone ------------------------------------------------------------


def icao_of(raw: Mapping[str, Any]) -> str:
    """Step 1: trimmed, uppercased."""
    return (raw.get(ICAO) or "").strip().upper()


def icao_column(raw: Mapping[str, Any]) -> str | None:
    """``onboarding_import_rows.icao_code``: the trimmed cell cut to 10 characters."""
    value = _trimmed(raw.get(ICAO))
    return value[:10] if value is not None else None


def iata_of(raw: Mapping[str, Any]) -> tuple[str | None, bool]:
    """Step 2 without the uniqueness rules: (IATA or None, whether the cell held an invalid code)."""
    value = (raw.get(IATA) or "").strip().upper()
    if value in NO_IATA:
        return None, False
    if not _IATA_RE.fullmatch(value):
        return None, True
    return value, False


def emails_of(cell: str | None) -> list[str]:
    """Step 3: the valid addresses of a cell, as written (trimmed), repeats (compared lower-cased) dropped."""
    found: dict[str, str] = {}
    for part in _EMAIL_SPLIT_RE.split(cell or ""):
        if not part:
            continue
        try:
            address = validate_email_address(part)
        except ValueError:
            continue
        found.setdefault(address.lower(), address)
    return list(found.values())


@dataclass(frozen=True)
class RowValues:
    """The airport values of one airports-sheet row (steps 1-5)."""

    icao: str
    iata: str | None
    name: str | None
    operator_name: str | None
    state: str | None
    city: str | None
    apd: tuple[str, ...]  # addresses as written
    tm: tuple[str, ...]  # without the addresses that are also in APD (B28)
    email_contactable: bool
    not_contactable_reason: str | None
    operator_type: str

    def compared(self) -> dict[str, Any]:
        return {"name": self.name, "operator_name": self.operator_name, "state": self.state, "city": self.city}


def row_values(raw: Mapping[str, Any]) -> RowValues:
    """Steps 1-5 of one row. The IATA is NULL when a step 2 warning is in ``_warnings``."""
    iata, _ = iata_of(raw)
    if any(warning in IATA_WARNINGS for warning in raw.get(WARNINGS_KEY) or ()):
        iata = None
    apd = emails_of(raw.get(APD))
    apd_keys = {address.lower() for address in apd}
    tm = [address for address in emails_of(raw.get(TM)) if address.lower() not in apd_keys]
    contactable = bool(apd or tm)
    reason = None if contactable else ((_trimmed(raw.get(APD)) or NO_EMAIL_REASON)[:255])
    operator_name = _trimmed(raw.get(OPERATOR))
    return RowValues(
        icao=icao_of(raw),
        iata=iata,
        name=_trimmed(raw.get(NAME)),
        operator_name=operator_name,
        state=_trimmed(raw.get(STATE)),
        city=_trimmed(raw.get(CITY)),
        apd=tuple(apd),
        tm=tuple(tm),
        email_contactable=contactable,
        not_contactable_reason=reason,
        operator_type=operator_type_of(operator_name or ""),
    )


def file_skip_reasons(rows: Sequence[SheetRow]) -> list[str | None]:
    """Step 1 and the required cells (B28), per airports-sheet row; None = not skipped by the file alone."""
    counts = Counter(icao_of(row.raw) for row in rows)
    reasons: list[str | None] = []
    for row in rows:
        icao = icao_of(row.raw)
        if not _ICAO_RE.fullmatch(icao):
            reasons.append(SKIP_INVALID_ICAO)
        elif counts[icao] > 1:
            reasons.append(SKIP_DUPLICATE_ICAO)
        else:
            reasons.append(_required_cell_reason(row.raw))
    return reasons


def _required_cell_reason(raw: Mapping[str, Any]) -> str | None:
    for header, length in REQUIRED_CELLS.items():
        value = _trimmed(raw.get(header))
        if value is None:
            return f"missing {header}"
        if len(value) > length:
            return f"{header} too long"
    return None


def add_file_iata_warnings(rows: Sequence[SheetRow]) -> None:
    """Step 2 within the file: an invalid code, or one on more than one row -> NULL + warning on each such row."""
    codes = [iata_of(row.raw) for row in rows]
    counts = Counter(code for code, _ in codes if code is not None)
    for row, (code, bad) in zip(rows, codes, strict=True):
        if bad:
            _warn(row.raw, WARN_IATA_INVALID)
        elif code is not None and counts[code] > 1:
            _warn(row.raw, WARN_IATA_REPEATED)


def _warn(raw: dict[str, Any], warning: str) -> None:
    raw.setdefault(WARNINGS_KEY, []).append(warning)


def change_icao_of(raw: Mapping[str, Any]) -> str:
    """Step 7: the text before `` / `` in ``ICAO / IATA`` (the whole cell without one), trimmed and uppercased."""
    cell = raw.get(CH_ICAO) or ""
    return cell.split(" / ", 1)[0].strip().upper()


# --- Preview (§19.2 steps 2, 6, 7, 8) -------------------------------------------------------------------------------


def _airports_by_icao(session: Session, icaos: Iterable[str]) -> dict[str, OnboardingAirport]:
    icaos = sorted({icao for icao in icaos if icao})
    if not icaos:
        return {}
    rows = session.scalars(select(OnboardingAirport).where(OnboardingAirport.icao_code.in_(icaos)))
    return {airport.icao_code: airport for airport in rows}


def email_sets(session: Session, airport_id: str) -> tuple[dict[str, list[str]], set[str]]:
    """B28: the stored sets (live recipients of the designation with ``mail_role <> 'none'``, ``email_normalized``)
    by designation, and every live recipient's normalised address."""
    rows = session.execute(
        select(OnboardingRecipient.designation, OnboardingRecipient.mail_role, OnboardingRecipient.email_normalized)
        .where(OnboardingRecipient.airport_id == airport_id, OnboardingRecipient.deleted_at.is_(None))
        .order_by(OnboardingRecipient.id)
    ).all()
    stored = {
        designation: sorted({e for d, role, e in rows if d == designation and role != "none"})
        for designation in EMAIL_DIFFS.values()
    }
    return stored, {email for _, _, email in rows}


def _changed_in_pyservices(session: Session, airport_ids: Sequence[str]) -> set[tuple[str, str]]:
    """(airport id, field) of the compared fields that have a field change whose change set source is not
    ``excel_import`` (§19.2 step 6)."""
    if not airport_ids:
        return set()
    rows = session.execute(
        select(CoreFieldChange.entity_id, CoreFieldChange.field)
        .join(CoreChangeSet, CoreChangeSet.id == CoreFieldChange.change_set_id)
        .where(
            CoreFieldChange.entity_type == AIRPORTS,
            CoreFieldChange.entity_id.in_(airport_ids),
            CoreFieldChange.field.in_(COMPARED_FIELDS),
            CoreChangeSet.source != "excel_import",
        )
        .distinct()
    ).all()
    return {(entity_id, field_name) for entity_id, field_name in rows}


def _compare(
    session: Session, airport: OnboardingAirport, values: RowValues, history: set[tuple[str, str]]
) -> tuple[str, list[dict[str, Any]]]:
    """Step 6 for a live airport: the action and the diff entries."""
    diffs: list[dict[str, Any]] = []
    conflict = False
    excel = values.compared() | {"iata_code": values.iata}
    for name in COMPARED_FIELDS:
        current = getattr(airport, name)
        if name == "iata_code" and current is not None:
            continue  # compared only when stored NULL
        if excel[name] == current:
            continue
        in_history = (airport.id, name) in history
        conflict = conflict or in_history
        decision = "keep_current" if in_history else "use_excel"
        diffs.append({"field": name, "excelValue": excel[name], "currentValue": current, "decision": decision})
    stored, live = email_sets(session, airport.id)
    for diff_field, designation, addresses in (
        ("apd_emails", "apd", values.apd),
        ("terminal_manager_emails", "terminal_manager", values.tm),
    ):
        in_file = sorted({address.lower() for address in addresses})
        if any(address not in live for address in in_file) or any(a not in in_file for a in stored[designation]):
            diffs.append(
                {
                    "field": diff_field,
                    "excelValue": in_file,
                    "currentValue": stored[designation],
                    "decision": "use_excel",
                }
            )
    if conflict:
        return "conflict", diffs
    return ("update" if diffs else "unchanged"), diffs


def build_rows(session: Session, import_id: str, parsed: ParsedFile) -> list[OnboardingImportRow]:
    """§19.2 for every row of the file; the rows are not added to the session."""
    airports = parsed.airports
    add_file_iata_warnings(airports)
    reasons = file_skip_reasons(airports)
    known = _airports_by_icao(session, [icao_of(row.raw) for row in airports])

    # Step 2: an IATA held by any other airport, live or deleted (B28).
    codes = {code for code, _ in (iata_of(row.raw) for row in airports) if code is not None}
    holders = (
        dict(
            session.execute(
                select(OnboardingAirport.iata_code, OnboardingAirport.icao_code).where(
                    OnboardingAirport.iata_code.in_(sorted(codes))
                )
            ).all()
        )
        if codes
        else {}
    )
    for row in airports:
        code, _ = iata_of(row.raw)
        repeated = WARN_IATA_REPEATED in row.raw.get(WARNINGS_KEY, ())
        if code is not None and not repeated and code in holders and holders[code] != icao_of(row.raw):
            _warn(row.raw, WARN_IATA_TAKEN)

    live_ids = [
        known[icao_of(row.raw)].id
        for row, reason in zip(airports, reasons, strict=True)
        if reason is None and icao_of(row.raw) in known and known[icao_of(row.raw)].deleted_at is None
    ]
    history = _changed_in_pyservices(session, live_ids)

    result: list[OnboardingImportRow] = []
    imported_icaos: dict[str, str | None] = {}  # non-skipped airports-sheet ICAO -> airport id (None: added)
    for row, reason in zip(airports, reasons, strict=True):
        values = row_values(row.raw)
        airport = known.get(values.icao)
        diffs: list[dict[str, Any]] = []
        airport_id = airport.id if airport is not None else None
        if reason is not None:
            action = "skip"
        elif airport is None:
            action = "add"
            if values.operator_type == "other":  # B6
                diffs.append(
                    {
                        "field": OPERATOR_ENTRY,
                        "excelValue": values.operator_name,
                        "currentValue": None,
                        "decision": "other",
                    }
                )
        elif airport.deleted_at is not None:
            action, reason = "skip", SKIP_DELETED
        else:
            action, diffs = _compare(session, airport, values, history)
        if action != "skip":
            imported_icaos[values.icao] = airport_id
        result.append(_row(import_id, "airports", row, icao_column(row.raw), action, reason, diffs, airport_id))

    log_imported = (
        session.scalar(
            select(OnboardingImport.id)
            .where(OnboardingImport.status == "applied", OnboardingImport.changes_sheet_imported.is_(True))
            .limit(1)
        )
        is not None
    )
    change_known = _airports_by_icao(session, [change_icao_of(row.raw) for row in parsed.changes])
    for row in parsed.changes:
        icao = change_icao_of(row.raw)
        airport = change_known.get(icao)
        airport_id = airport.id if airport is not None and airport.deleted_at is None else None
        reason = None
        if log_imported:
            reason = SKIP_LOG_IMPORTED
        elif icao in imported_icaos:
            airport_id = imported_icaos[icao]
        elif airport is not None and airport.deleted_at is not None:
            reason, airport_id = SKIP_DELETED, airport.id
        elif airport is None:
            reason = SKIP_NOT_FOUND
        field_name = _trimmed(row.raw.get(CH_FIELD))
        if reason is None and field_name not in CHANGE_FIELDS and field_name != NEW_ENTRY:
            _warn(row.raw, WARN_FIELD_NOT_MAPPED)
        action = "skip" if reason is not None else "add"
        result.append(_row(import_id, "changes", row, icao[:10] or None, action, reason, [], airport_id))
    return result


def _row(
    import_id: str,
    sheet: str,
    row: SheetRow,
    icao_code: str | None,
    action: str,
    reason: str | None,
    diffs: list[dict[str, Any]],
    airport_id: str | None,
) -> OnboardingImportRow:
    return OnboardingImportRow(
        id=new_id(),
        import_id=import_id,
        sheet=sheet,
        excel_row=row.excel_row,
        icao_code=icao_code,
        action=action,
        skip_reason=reason,
        diffs=diffs,
        raw_values=row.raw,
        airport_id=airport_id,
    )


def fingerprint(session: Session, rows: Sequence[OnboardingImportRow]) -> bytes:
    """Step 8 (B29): SHA-256 of the canonical JSON (sorted keys) of every row's ``raw_values``; every airport (live or
    deleted) whose ICAO is on a row of either sheet, with its id, ``deleted_at``, compared values, email sets and
    ``lock_version``; and, for every ICAO of either sheet and every IATA of the airports sheet, the id of the airport
    that holds it (null when none). An airport added with a file ICAO or IATA, deleted or restored after the preview
    therefore changes it (409 ``data_changed``)."""
    ordered = sorted(rows, key=lambda row: (row.sheet, row.excel_row))
    icaos = sorted(
        {icao_of(row.raw_values) if row.sheet == "airports" else change_icao_of(row.raw_values) for row in ordered}
        - {""}
    )
    iatas = sorted({iata_of(row.raw_values)[0] for row in ordered if row.sheet == "airports"} - {None})
    holders = _airports_by_icao(session, icaos)
    iata_holders = (
        dict(
            session.execute(
                select(OnboardingAirport.iata_code, OnboardingAirport.id).where(OnboardingAirport.iata_code.in_(iatas))
            ).all()
        )
        if iatas
        else {}
    )
    airports: dict[str, Any] = {}
    for airport in holders.values():
        session.refresh(airport)
        stored, _ = email_sets(session, airport.id)
        airports[airport.id] = {
            **{name: getattr(airport, name) for name in COMPARED_FIELDS},
            "deletedAt": clock.iso_z(airport.deleted_at),
            "emails": stored,
            "lockVersion": airport.lock_version,
        }
    document = {
        "rows": [[row.sheet, row.excel_row, row.raw_values] for row in ordered],
        "airports": airports,
        "icaoHolders": {icao: holders[icao].id if icao in holders else None for icao in icaos},
        "iataHolders": {iata: iata_holders.get(iata) for iata in iatas},
    }
    canonical = json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).digest()


def _set_counts(record: OnboardingImport, rows: Sequence[OnboardingImportRow]) -> None:
    """B28: the airports sheet only."""
    actions = Counter(row.action for row in rows if row.sheet == "airports")
    record.rows_total = sum(actions.values())
    record.rows_added = actions["add"]
    record.rows_updated = actions["update"]
    record.rows_unchanged = actions["unchanged"]
    record.rows_skipped = actions["skip"]
    record.rows_conflicts = actions["conflict"]


def build_preview(
    session: Session,
    record: OnboardingImport,
    data: bytes,
    keep: Mapping[tuple[str, int], list[dict[str, Any]]] | None = None,
) -> None:
    """Parses the file and stores the rows, counts and fingerprint (``preview_ready``); a file that cannot be parsed
    -> ``failed`` with the safe text (§19.1). ``keep``: the earlier diffs by (sheet, row), whose decisions survive
    where the field's excel and current values are the same (§19.4)."""
    try:
        parsed = read_workbook(data)
    except ParseError as exc:
        record.status, record.error = "failed", str(exc)
        return
    rows = build_rows(session, record.id, parsed)
    for row in rows:
        _keep_decisions(row, (keep or {}).get((row.sheet, row.excel_row)))
    session.add_all(rows)
    session.flush()
    _set_counts(record, rows)
    record.preview_fingerprint = fingerprint(session, rows)
    record.status = "preview_ready"


def _keep_decisions(row: OnboardingImportRow, earlier: list[dict[str, Any]] | None) -> None:
    if not earlier or not row.diffs:
        return
    before = {entry["field"]: entry for entry in earlier}
    for entry in row.diffs:
        old = before.get(entry["field"])
        if old is not None and (old["excelValue"], old["currentValue"]) == (entry["excelValue"], entry["currentValue"]):
            entry["decision"] = old["decision"]


# --- Loading and views ----------------------------------------------------------------------------------------------


def get_import(session: Session, import_id: str) -> OnboardingImport:
    record = session.get(OnboardingImport, import_id)
    if record is None:
        raise NotFound("import not found")
    return record


def lock_import(session: Session, import_id: str) -> OnboardingImport:
    record = session.get(OnboardingImport, import_id, with_for_update=True, populate_existing=True)
    if record is None:
        raise NotFound("import not found")
    return record


def import_view(session: Session, record: OnboardingImport, users: UserRefs) -> Import:
    file = session.get(CoreFile, record.file_id)
    changes_rows = session.scalar(
        select(func.count())
        .select_from(OnboardingImportRow)
        .where(OnboardingImportRow.import_id == record.id, OnboardingImportRow.sheet == "changes")
    )
    return Import(
        id=record.id,
        status=record.status,
        sheet_format_version=record.sheet_format_version,
        file=ImportFile(id=file.id, original_filename=file.original_filename, size_bytes=file.size_bytes),
        uploaded_by=users(record.uploaded_by_user_id),
        uploaded_at=record.created_at,
        applied_by=users(record.applied_by_user_id),
        applied_at=record.applied_at,
        cancelled_by=users(record.cancelled_by_user_id),
        cancelled_at=record.cancelled_at,
        counts=ImportCounts(
            total=record.rows_total,
            added=record.rows_added,
            updated=record.rows_updated,
            unchanged=record.rows_unchanged,
            skipped=record.rows_skipped,
            conflicts=record.rows_conflicts,
        ),
        changes_sheet_rows=changes_rows,
        changes_sheet_imported=record.changes_sheet_imported,
        change_set_id=record.change_set_id,
        error=record.error,
        warnings=_warnings(session, record, file),
        lock_version=record.lock_version,
    )


def _warnings(session: Session, record: OnboardingImport, file: CoreFile) -> list[ImportWarning]:
    """§19.1 same-file warning: the newest other applied import whose file has the same SHA-256."""
    earlier = session.execute(
        select(OnboardingImport.id, OnboardingImport.applied_at)
        .join(CoreFile, CoreFile.id == OnboardingImport.file_id)
        .where(CoreFile.sha256 == file.sha256, OnboardingImport.status == "applied", OnboardingImport.id != record.id)
        .order_by(OnboardingImport.applied_at.desc(), OnboardingImport.id.desc())
        .limit(1)
    ).first()
    if earlier is None:
        return []
    return [ImportWarning(code="same_file_already_imported", import_id=earlier.id, applied_at=earlier.applied_at)]


def row_view(row: OnboardingImportRow) -> ImportRow:
    return ImportRow(
        id=row.id,
        sheet=row.sheet,
        excel_row=row.excel_row,
        icao_code=row.icao_code,
        action=row.action,
        skip_reason=row.skip_reason,
        diffs=[ImportDiff.model_validate(entry) for entry in row.diffs or []],
        airport_id=row.airport_id,
        raw_values=row.raw_values,
    )


def list_imports(session: Session, page: int, limit: int, users: UserRefs) -> Page[Import]:
    """Newest first (tie-breaker ``id`` ascending, §3.5)."""
    total = session.scalar(select(func.count()).select_from(OnboardingImport))
    records = session.scalars(
        select(OnboardingImport)
        .order_by(OnboardingImport.created_at.desc(), OnboardingImport.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    return Page.of([import_view(session, record, users) for record in records], total=total, page=page, limit=limit)


def list_rows(
    session: Session,
    import_id: str,
    sheet: str | None,
    actions: Sequence[str] | None,
    page: int,
    limit: int,
) -> Page[ImportRow]:
    """The airports sheet first, then file order."""
    get_import(session, import_id)
    conditions = [OnboardingImportRow.import_id == import_id]
    if sheet is not None:
        conditions.append(OnboardingImportRow.sheet == sheet)
    if actions:
        conditions.append(OnboardingImportRow.action.in_(actions))
    total = session.scalar(select(func.count()).select_from(OnboardingImportRow).where(and_(*conditions)))
    sheet_order = case((OnboardingImportRow.sheet == "airports", 0), else_=1)
    rows = session.scalars(
        select(OnboardingImportRow)
        .where(*conditions)
        .order_by(sheet_order, OnboardingImportRow.excel_row, OnboardingImportRow.id)
        .offset((page - 1) * limit)
        .limit(limit)
    ).all()
    return Page.of([row_view(row) for row in rows], total=total, page=page, limit=limit)


# --- Upload (§19.1) -------------------------------------------------------------------------------------------------


def upload(session: Session, files: FileService, filename: str, data: bytes, user_id: str | None) -> OnboardingImport:
    """413 over 5 MiB, 422 when not an .xlsx (sniffed), 409 ``import_in_progress`` while one is open; then stores the
    file, inserts the import and builds the preview in the caller's transaction."""
    limit = SIZE_LIMITS["excel_import"]
    if len(data) > limit:
        raise FileTooLarge(f"the file is larger than {limit // MIB} MiB")
    if sniff_content_type(data, filename) != XLSX:
        raise invalid("file", "not an .xlsx file")
    if session.scalar(select(OnboardingImport.id).where(OnboardingImport.status.in_(OPEN_STATUSES))) is not None:
        raise HttpError(409, "import_in_progress", "Another import is in progress.")
    stored = files.save(module=MODULE, purpose="excel_import", filename=filename, data=data, created_by=user_id)
    record = OnboardingImport(
        id=new_id(),
        file_id=stored.id,
        sheet_format_version=SHEET_FORMAT_VERSION,
        status="uploaded",
        uploaded_by_user_id=user_id,
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(record)
    session.flush()  # the uniqueness of the open import (uq_onboarding_imports_one_open) -> import_in_progress
    build_preview(session, record, data)
    session.flush()
    return record


# --- Decisions (§19.3), rebuild (§19.4) -----------------------------------------------------------------------------


def _require_preview(record: OnboardingImport) -> None:
    if record.status != "preview_ready":
        raise WrongState("The import is not awaiting a decision.")


def decide_row(
    session: Session,
    import_id: str,
    row_id: str,
    decisions: Mapping[str, str] | None,
    operator_type: str | None,
    *,
    user_id: str | None,
) -> OnboardingImportRow:
    """§19.3; B60: bumps the import's ``lock_version`` (an apply sent with an earlier version gets 409 ``stale``)."""
    record = lock_import(session, import_id)
    row = session.get(OnboardingImportRow, row_id, populate_existing=True)
    if row is None or row.import_id != record.id:
        raise NotFound("import row not found")
    _require_preview(record)
    diffs = [dict(entry) for entry in row.diffs or []]
    by_field = {entry["field"]: entry for entry in diffs}
    for name, decision in (decisions or {}).items():
        if row.action != "conflict" or name not in COMPARED_FIELDS or name not in by_field:
            raise invalid(f"decisions.{name}", "not a decidable field of this row")
        by_field[name]["decision"] = decision
    if operator_type is not None:
        if OPERATOR_ENTRY not in by_field:
            raise invalid("operatorType", "this row has no operator type choice")
        by_field[OPERATOR_ENTRY]["decision"] = operator_type
    row.diffs = diffs
    bump(record)
    record.updated_by = user_id
    session.flush()
    return row


def decide_all(session: Session, import_id: str, decision: str, *, user_id: str | None) -> OnboardingImport:
    """§19.3; B60: bumps the import's ``lock_version`` as ``decide_row``."""
    record = lock_import(session, import_id)
    _require_preview(record)
    rows = session.scalars(
        select(OnboardingImportRow).where(
            OnboardingImportRow.import_id == record.id, OnboardingImportRow.action == "conflict"
        )
    ).all()
    for row in rows:
        row.diffs = [
            dict(entry) | ({"decision": decision} if entry["field"] in COMPARED_FIELDS else {})
            for entry in row.diffs or []
        ]
    bump(record)
    record.updated_by = user_id
    session.flush()
    return record


def rebuild_preview(session: Session, files: FileService, import_id: str, user_id: str | None) -> OnboardingImport:
    record = lock_import(session, import_id)
    _require_preview(record)
    earlier = session.scalars(select(OnboardingImportRow).where(OnboardingImportRow.import_id == record.id)).all()
    keep = {(row.sheet, row.excel_row): row.diffs or [] for row in earlier}
    session.execute(delete(OnboardingImportRow).where(OnboardingImportRow.import_id == record.id))
    data = files.read(session.get(CoreFile, record.file_id))
    build_preview(session, record, data, keep)
    bump(record)
    record.updated_by = user_id
    session.flush()
    return record


# --- Apply (§19.5) --------------------------------------------------------------------------------------------------


def apply_import(
    session: Session,
    import_id: str,
    *,
    reason: str,
    start_mailing: bool,
    lock_version: int,
    actor: Actor,
    now: datetime,
) -> OnboardingImport:
    """409 ``wrong_state`` unless ``preview_ready``, ``stale``, ``data_changed``; then ``applying`` is committed in its
    own short transaction, and steps 1-5 run in one transaction. That transaction checks the preview again under the
    airport locks (B55): a difference -> rolled back, the import back to ``preview_ready`` (committed), 409
    ``data_changed``. On any other exception it is rolled back and the import set ``failed`` (the exception class
    name) on the same session, which the caller's commit keeps (B19)."""
    record = lock_import(session, import_id)
    _require_preview(record)
    check_and_bump(record, lock_version)
    rows = _rows_of(session, record.id)
    if fingerprint(session, rows) != record.preview_fingerprint:
        raise HttpError(409, "data_changed", MSG_DATA_CHANGED)
    record.status, record.updated_by = "applying", actor.user_id
    session.commit()
    try:
        _apply(session, import_id, reason=reason, start_mailing=start_mailing, actor=actor, now=now)
    except ImportDataChanged:
        session.rollback()
        record = session.get(OnboardingImport, import_id, populate_existing=True)
        record.status, record.updated_by = "preview_ready", actor.user_id
        session.commit()
        raise HttpError(409, "data_changed", MSG_DATA_CHANGED) from None
    except Exception as exc:
        session.rollback()
        logger.warning("import_apply_failed", extra={"importId": import_id, "error": type(exc).__name__})
        record = session.get(OnboardingImport, import_id, populate_existing=True)
        record.status, record.error, record.updated_by = "failed", type(exc).__name__, actor.user_id
        session.flush()
    return session.get(OnboardingImport, import_id)


def _rows_of(session: Session, import_id: str) -> list[OnboardingImportRow]:
    return list(
        session.scalars(
            select(OnboardingImportRow)
            .where(OnboardingImportRow.import_id == import_id)
            .order_by(OnboardingImportRow.sheet, OnboardingImportRow.excel_row)
        )
    )


def _apply(session: Session, import_id: str, *, reason: str, start_mailing: bool, actor: Actor, now: datetime) -> None:
    record = lock_import(session, import_id)
    rows = _rows_of(session, import_id)
    # B55: the airports of the update / conflict rows locked in id order (deleted ones too), then the preview checked
    # again, so nothing committed since the first check is overwritten. The loop below re-locks them (a no-op).
    updated = {row.airport_id for row in rows if row.sheet == "airports" and row.action in ("update", "conflict")}
    for airport_id in sorted(updated):
        lock_airport(session, airport_id, deleted_ok=True)
    if fingerprint(session, rows) != record.preview_fingerprint:
        raise ImportDataChanged()
    changes = ChangeRecorder(
        session, module=MODULE, actor=actor, source="excel_import", reason=reason, related=("import", import_id)
    )
    added: dict[str, str] = {}  # ICAO -> new airport id
    for row in rows:
        if row.sheet == "airports" and row.action == "add":
            airport = _add_airport(session, record, row, start_mailing, changes, now)
            row.airport_id = airport.id
            added[airport.icao_code] = airport.id
    settings = load_settings(session)
    for row in rows:
        if row.sheet == "airports" and row.action in ("update", "conflict"):
            airport = lock_airport(session, row.airport_id)
            _update_airport(session, record, airport, row, changes)
            apply_recipient_rules(session, airport, changes, settings, now)
    record.change_set_id = changes.change_set_id  # None when nothing changed (B28)

    change_rows = [row for row in rows if row.sheet == "changes" and row.action == "add"]
    for row in change_rows:
        _record_change_log_row(session, row, added, actor, import_id)
    if change_rows:
        record.changes_sheet_imported = True
    record.status = "applied"
    record.applied_by_user_id = actor.user_id
    record.applied_at = now
    record.updated_by = actor.user_id
    session.flush()


def _new_recipient(
    airport: OnboardingAirport, record: OnboardingImport, address: str, designation: str
) -> OnboardingRecipient:
    user_id = record.updated_by
    return OnboardingRecipient(
        id=new_id(),
        airport_id=airport.id,
        name=None,
        designation=designation,
        designation_other=None,
        email=address,
        phone=None,
        mail_role="to" if designation == "apd" else "cc",
        do_not_contact=False,
        source="excel_import",
        source_import_id=record.id,
        created_by=user_id,
        updated_by=user_id,
    )


def _add_airport(
    session: Session,
    record: OnboardingImport,
    row: OnboardingImportRow,
    start_mailing: bool,
    changes: ChangeRecorder,
    now: datetime,
) -> OnboardingAirport:
    """Step 1: the airport, its mailing row and its recipients, with the §7.4 history rows."""
    values = row_values(row.raw_values)
    choice = next((entry["decision"] for entry in row.diffs or [] if entry["field"] == OPERATOR_ENTRY), None)
    operator_type = choice or values.operator_type
    user_id = record.updated_by
    airport = OnboardingAirport(
        id=new_id(),
        icao_code=values.icao,
        iata_code=values.iata,
        name=values.name,
        operator_name=values.operator_name,
        operator_type=operator_type,
        state=values.state,
        city=values.city,
        atc_satco_applicable=operator_type in DEFENCE_OPERATOR_TYPES,
        email_contactable=values.email_contactable,
        not_contactable_reason=values.not_contactable_reason,
        is_active=True,
        source="excel_import",
        source_import_id=record.id,
        created_by=user_id,
        updated_by=user_id,
    )
    session.add(airport)
    session.flush()
    recipients = [_new_recipient(airport, record, address, "apd") for address in values.apd]
    recipients += [_new_recipient(airport, record, address, "terminal_manager") for address in values.tm]
    session.add_all(recipients)
    has_to = bool(values.apd)
    mailing = OnboardingAirportMailing(
        id=new_id(),
        airport_id=airport.id,
        auto_mailing_enabled=start_mailing and has_to,
        created_by=user_id,
        updated_by=user_id,
    )
    if mailing.auto_mailing_enabled and airport.email_contactable:
        mailing.next_send_due_at, mailing.next_send_kind = now, "request"
    session.add(mailing)
    session.flush()

    changes.added(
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
    changes.added(
        MAILING, mailing.id, f"{airport.icao_code}: mailing", {"auto_mailing_enabled": mailing.auto_mailing_enabled}
    )
    for recipient in recipients:
        changes.added(RECIPIENTS, recipient.id, recipient_label(airport), recipient_values(recipient))
    return airport


def _update_airport(
    session: Session,
    record: OnboardingImport,
    airport: OnboardingAirport,
    row: OnboardingImportRow,
    changes: ChangeRecorder,
) -> None:
    """Step 2: the ``use_excel`` fields, then the email changes (B28): new addresses added, B61 moves, then the
    ``mail_role='none'`` rule."""
    user_id = record.updated_by
    diffs = {entry["field"]: entry for entry in row.diffs or []}
    edited = False
    for name in COMPARED_FIELDS:
        entry = diffs.get(name)
        if entry is None or entry["decision"] != "use_excel":
            continue  # keep_current (or a null decision) keeps the PyServices value
        changes.changed(AIRPORTS, airport.id, airport.icao_code, name, getattr(airport, name), entry["excelValue"])
        setattr(airport, name, entry["excelValue"])
        edited = True
    if edited:
        bump(airport)
        airport.updated_by = user_id

    values = row_values(row.raw_values)
    columns = {"apd_emails": values.apd, "terminal_manager_emails": values.tm}
    if not any(name in diffs for name in EMAIL_DIFFS):
        session.flush()
        return
    live = list(
        session.scalars(
            select(OnboardingRecipient)
            .where(OnboardingRecipient.airport_id == airport.id, OnboardingRecipient.deleted_at.is_(None))
            .order_by(OnboardingRecipient.id)
            .with_for_update()
        )
    )
    live_addresses = {recipient.email.strip().lower() for recipient in live}
    new: list[OnboardingRecipient] = []
    for diff_field, designation in EMAIL_DIFFS.items():
        if diff_field not in diffs:
            continue
        in_file = {address.lower() for address in columns[diff_field]}
        for address in columns[diff_field]:
            if address.lower() not in live_addresses:
                new.append(_new_recipient(airport, record, address, designation))
                live_addresses.add(address.lower())
        _move_recipients(airport, live, designation, columns, changes, user_id)
        for recipient in live:
            stored = recipient.designation == designation and recipient.mail_role != "none"
            if stored and recipient.email.strip().lower() not in in_file:
                changes.changed(
                    RECIPIENTS, recipient.id, recipient_label(airport), "mail_role", recipient.mail_role, "none"
                )
                recipient.mail_role = "none"
                bump(recipient)
                recipient.updated_by = user_id
    session.add_all(new)
    session.flush()
    for recipient in new:
        changes.added(RECIPIENTS, recipient.id, recipient_label(airport), recipient_values(recipient))


def _move_recipients(
    airport: OnboardingAirport,
    live: Sequence[OnboardingRecipient],
    designation: str,
    columns: Mapping[str, Sequence[str]],
    changes: ChangeRecorder,
    user_id: str | None,
) -> None:
    """B61, before the ``none`` rule of ``designation``'s column (a column with a diff): a live recipient of
    ``designation`` (``apd`` / ``terminal_manager``) with ``mail_role <> 'none'`` whose address is not in its own file
    column but is in the other one (designation D) → ``designation = D``, ``mail_role`` = D's default, recorded
    ``changed``, bumped; the ``none`` rule then leaves it alone."""
    own_field = next(field for field, value in EMAIL_DIFFS.items() if value == designation)
    other_field = next(field for field in EMAIL_DIFFS if field != own_field)
    in_own = {address.lower() for address in columns[own_field]}
    in_other = {address.lower() for address in columns[other_field]}
    target = EMAIL_DIFFS[other_field]
    role = default_mail_role(target)
    for recipient in live:
        if recipient.designation != designation or recipient.mail_role == "none":
            continue
        address = recipient.email.strip().lower()
        if address in in_own or address not in in_other:
            continue
        label = recipient_label(airport)
        changes.changed(RECIPIENTS, recipient.id, label, "designation", recipient.designation, target)
        if recipient.mail_role != role:
            changes.changed(RECIPIENTS, recipient.id, label, "mail_role", recipient.mail_role, role)
        recipient.designation, recipient.mail_role = target, role
        bump(recipient)
        recipient.updated_by = user_id


def _record_change_log_row(
    session: Session, row: OnboardingImportRow, added: Mapping[str, str], actor: Actor, import_id: str
) -> None:
    """Step 4: one change set per Changes-sheet row (F17), the fixed reason (B3), sensitive texts (F14)."""
    icao = change_icao_of(row.raw_values)
    airport_id = row.airport_id or added.get(icao)
    if airport_id is None:
        airport_id = session.scalar(
            select(OnboardingAirport.id).where(
                OnboardingAirport.icao_code == icao, OnboardingAirport.deleted_at.is_(None)
            )
        )
    if airport_id is None:
        raise NotFound("airport not found")
    airport = session.get(OnboardingAirport, airport_id, populate_existing=True)
    if airport.deleted_at is not None:  # backstop (B29): never change-log history onto a deleted airport
        raise WrongState("The airport is deleted.")
    label = airport.icao_code
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=actor,
        source="excel_import",
        reason=CHANGE_LOG_REASON,
        timeline=("airport", airport_id),
        related=("import", import_id),
    )
    raw = row.raw_values
    field_name = _trimmed(raw.get(CH_FIELD))
    previous, new, description = (_trimmed(raw.get(key)) for key in (CH_PREVIOUS, CH_NEW, CH_DESCRIPTION))
    if field_name in CHANGE_FIELDS:
        recorder.changed(AIRPORTS, airport_id, label, CHANGE_FIELDS[field_name], previous, new)
    elif field_name == NEW_ENTRY:
        recorder.added(AIRPORTS, airport_id, label, {"excel_new_value": new})
    else:
        text = f"{field_name or ''}: {previous or ''} → {new or ''}"
        recorder.added(
            AIRPORTS, airport_id, label, {"excel_description": f"{text} — {description}" if description else text}
        )
        return
    if description is not None:
        recorder.added(AIRPORTS, airport_id, label, {"excel_description": description})


# --- Cancel (§19.6), file download ----------------------------------------------------------------------------------


def cancel_import(session: Session, import_id: str, reason: str, actor: Actor, now: datetime) -> OnboardingImport:
    record = lock_import(session, import_id)
    crashed = record.status == "applying" and record.updated_at < now - CRASHED_APPLY_AFTER
    if record.status not in ("uploaded", "preview_ready") and not crashed:
        raise WrongState("The import cannot be cancelled in its current state.")
    changes = ChangeRecorder(
        session, module=MODULE, actor=actor, source="excel_import", reason=reason, related=("import", import_id)
    )
    changes.changed(IMPORTS, record.id, IMPORT_LABEL, "status", record.status, "cancelled")
    record.status = "cancelled"
    record.cancelled_by_user_id = actor.user_id
    record.cancelled_at = now
    record.updated_by = actor.user_id
    bump(record)
    session.flush()
    return record


def read_file(session: Session, files: FileService, import_id: str, actor: Actor) -> tuple[CoreFile, bytes]:
    """The stored bytes; logs a ``source='access'`` change set with one ``viewed`` row (B28)."""
    record = get_import(session, import_id)
    stored = session.get(CoreFile, record.file_id)
    data = files.read(stored)
    ChangeRecorder(session, module=MODULE, actor=actor, source="access", related=("import", import_id)).viewed(
        IMPORTS, record.id, IMPORT_LABEL, "file"
    )
    session.flush()
    return stored, data
