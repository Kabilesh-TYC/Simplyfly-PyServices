"""Synthetic Excel files for the import tests (PRD API §19.2, sheet format ``2026-10-v1``), built with openpyxl in
memory. Every airport is invented and every address is ``@example.com``; the real master file is never used here."""

import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from openpyxl import Workbook

AIRPORTS_SHEET = "Airports & Landing Strips"
AIRPORT_HEADERS = (
    "Serial Number",
    "ICAO Code",
    "IATA Code",
    "Airport Name",
    "Name of Airport Operator",
    "State in which airport is located",
    "City in which the airport is located",
    "Email ID of APD",
    "Email ID of Terminal Manager",
)
CHANGES_HEADERS = (
    "S.No",
    "Airport Name",
    "ICAO / IATA",
    "State",
    "Change Type",
    "Field / Column Changed",
    "Previous Value",
    "New Value",
    "Description / Reason",
)
_DEFAULT = object()


@dataclass
class Row:
    """One airports-sheet row; ``apd`` defaults to ``apd.<icao>@example.com``."""

    icao: Any
    iata: Any = None
    name: Any = "Test Airport"
    operator: Any = "Test Operator Ltd"
    state: Any = "Test State"
    city: Any = "Test City"
    apd: Any = _DEFAULT
    tm: Any = None

    def cells(self, serial: int) -> list[Any]:
        apd = f"apd.{str(self.icao).strip().lower()}@example.com" if self.apd is _DEFAULT else self.apd
        return [serial, self.icao, self.iata, self.name, self.operator, self.state, self.city, apd, self.tm]


@dataclass
class Change:
    """One Changes-sheet row."""

    icao_iata: Any
    field: Any = "Airport Name"
    previous: Any = None
    new: Any = None
    description: Any = None
    airport_name: Any = "Test Airport"
    state: Any = "Test State"
    change_type: Any = "Modified"

    def cells(self, serial: int) -> list[Any]:
        return [
            serial,
            self.airport_name,
            self.icao_iata,
            self.state,
            self.change_type,
            self.field,
            self.previous,
            self.new,
            self.description,
        ]


def workbook(
    rows: Sequence[Row],
    changes: Sequence[Change] | None = None,
    *,
    sheet_title: str = AIRPORTS_SHEET,
    leading_rows: int = 1,
    headers: Sequence[str] = AIRPORT_HEADERS,
    changes_headers: Sequence[str] = CHANGES_HEADERS,
    blank_rows_after: Sequence[int] = (),
    first_sheet: str | None = None,
) -> bytes:
    """An .xlsx: an optional first sheet, the airports sheet (``leading_rows`` title rows before the header), and a
    ``Changes`` sheet when ``changes`` is given. ``blank_rows_after`` = data-row indexes followed by an empty row."""
    book = Workbook()
    if first_sheet is not None:
        book.active.title = first_sheet
        sheet = book.create_sheet(sheet_title)
    else:
        sheet = book.active
        sheet.title = sheet_title
    for _ in range(leading_rows):
        sheet.append(["India Airports and Landing Strips (test data)"])
    sheet.append(list(headers))
    for index, row in enumerate(rows):
        sheet.append(row.cells(index + 1))
        if index in blank_rows_after:
            sheet.append([])
    if changes is not None:
        log = book.create_sheet("Changes")
        log.append(list(changes_headers))
        for index, change in enumerate(changes):
            log.append(change.cells(index + 1))
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()


def upload_files(data: bytes, filename: str = "airports.xlsx") -> dict[str, Any]:
    return {"file": (filename, data, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")}
