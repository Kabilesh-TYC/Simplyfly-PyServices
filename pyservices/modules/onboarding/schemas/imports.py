"""Group 15 — Excel import (PRD API §19): ``Import``, ``ImportRow`` and the request bodies."""

from typing import Any, Literal

from pydantic import model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding import options
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Reason, UserRef

Decision = Literal["use_excel", "keep_current"]
OperatorType = Literal[options.OPERATOR_TYPES]

# --- Responses -----------------------------------------------------------------------------------------------------


class ImportFile(CamelModel):
    id: str
    original_filename: str
    size_bytes: int


class ImportCounts(CamelModel):
    """The airports sheet only (B28): ``total`` = its data rows, then one count per action."""

    total: int
    added: int
    updated: int
    unchanged: int
    skipped: int
    conflicts: int


class ImportWarning(CamelModel):
    code: Literal["same_file_already_imported"]
    import_id: str
    applied_at: DateTimeZ


class Import(CamelModel):
    id: str
    status: str
    sheet_format_version: str
    file: ImportFile
    uploaded_by: UserRef | None
    uploaded_at: DateTimeZ
    applied_by: UserRef | None
    applied_at: DateTimeZ | None
    cancelled_by: UserRef | None
    cancelled_at: DateTimeZ | None
    counts: ImportCounts
    changes_sheet_rows: int
    changes_sheet_imported: bool
    change_set_id: str | None
    error: str | None
    warnings: list[ImportWarning]
    lock_version: int


class ImportDiff(CamelModel):
    field: str
    excel_value: Any
    current_value: Any
    decision: str | None


class ImportRow(CamelModel):
    id: str
    sheet: Literal["airports", "changes"]
    excel_row: int
    icao_code: str | None
    action: str
    skip_reason: str | None
    diffs: list[ImportDiff]
    airport_id: str | None
    raw_values: dict[str, Any]


# --- Requests ------------------------------------------------------------------------------------------------------


class RowDecisions(RequestModel):
    """§19.3 ``PATCH /imports/{id}/rows/{rowId}``: at least one key."""

    decisions: dict[str, Decision] | None = None
    operator_type: OperatorType | None = None

    @model_validator(mode="after")
    def _at_least_one(self) -> "RowDecisions":
        if not self.decisions and self.operator_type is None:
            raise ValueError("send decisions or operatorType")
        return self


class DecideAll(RequestModel):
    decision: Decision


class ImportApply(RequestModel):
    reason: Reason
    start_mailing: bool
    lock_version: int


class ImportCancel(RequestModel):
    reason: Reason
