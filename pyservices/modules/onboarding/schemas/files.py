"""Models of the files group (PRD API §4.8 ``Attachment``, §13)."""

import uuid
from typing import Literal

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, Reason


class Attachment(CamelModel):
    id: str
    original_filename: str
    content_type: str
    size_bytes: int
    scan_status: str
    source: Literal["form_upload", "email_attachment", "zoho_upload"]
    question_key: str | None
    answer_set_id: str | None
    inbound_email_id: str | None
    delete_after: DateTimeZ | None
    content_deleted: bool
    created_at: DateTimeZ
    lock_version: int


class AttachmentAssign(RequestModel):
    """§13.3."""

    answer_set_id: uuid.UUID
    question_key: str | None
    lock_version: int
    reason: Reason | None = None
