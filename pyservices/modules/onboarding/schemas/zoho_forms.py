"""Models of the Zoho Forms group (PRD API §21a, B73)."""

import uuid
from typing import Literal

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import AirportRef, DateTimeZ, Reason, UserRef


class ZohoWebhookOutcome(CamelModel):
    """§21a.1: what was done with the delivery (Zoho ignores the body; it helps tests and the logs)."""

    status: Literal["answer_set_created", "unmatched", "no_answers", "failed", "duplicate"]


class ZohoFile(CamelModel):
    file_id: str
    question_key: str | None
    bank_position: int | None = None  # B78: the account of a bank question's file


class ZohoSubmissionItem(CamelModel):
    """§21a.2. ``error`` is a code (``ref_missing``, ``ref_unknown``, ``airport_deleted``) or an error class name;
    ``warnings`` are codes and ``unknownFields`` field names only, never values."""

    id: str
    received_at: DateTimeZ
    status: str
    error: str | None
    matched_by: str | None
    matched_by_user: UserRef | None
    airport: AirportRef | None
    email_id: str | None
    answer_set_id: str | None
    submitted_by_email: str | None
    files: list[ZohoFile]
    unknown_fields: list[str]
    warnings: list[str]
    payload_deleted: bool
    lock_version: int


class ZohoAssign(RequestModel):
    airport_id: uuid.UUID
    reason: Reason
    lock_version: int
