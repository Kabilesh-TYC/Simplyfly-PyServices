"""Models of the replies group (PRD API §4.8 ``ReplyListItem``, ``ReplyDetail``, §14)."""

import uuid
from typing import Literal

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import AirportRef, DateTimeZ, Reason, UserRef
from pyservices.modules.onboarding.schemas.files import Attachment


class ReplyListItem(CamelModel):
    """B88: a row is an inbound email (``source`` ``email``), a hosted form submission (``web_form``: its answer set)
    or a Zoho Forms delivery (``zoho_form``); ``kind`` and ``processingStatus`` are an email's only, ``fromAddress``
    is a form's typed address (if any), ``zohoStatus`` / ``zohoError`` a Zoho delivery's (§21a.2), ``replaced`` a form
    set replaced by a newer submission (A33). B124: ``answerSetStatus`` is the status of ``answerSetId``;
    ``possibleAirports`` (the first ones by ICAO code, ``possibleAirportCount`` all of them) are the airports the
    sender is a contact of, while the row waits to be matched."""

    id: str
    source: Literal["email", "web_form", "zoho_form"] = "email"
    received_at: DateTimeZ
    kind: str | None
    from_address: str | None
    from_name: str | None
    subject: str | None
    match_status: str
    matched_by: str | None
    airport: AirportRef | None
    matched_email_id: str | None
    processing_status: str | None
    answer_set_id: str | None  # F15: the newest answer set created from the reply
    attachment_count: int
    content_deleted: bool
    zoho_status: str | None = None
    zoho_error: str | None = None
    replaced: bool = False
    answer_set_status: str | None = None
    possible_airports: list[AirportRef] = []
    possible_airport_count: int = 0


class AiCall(CamelModel):
    provider: str
    model: str
    status: str
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost_usd: float | None


class SkippedAttachment(CamelModel):
    filename: str
    size_bytes: int
    reason: str


class ReplyAnswerSet(CamelModel):
    id: str
    status: str
    created_at: DateTimeZ


class ForwardAddress(CamelModel):
    """B66: one address typed in a forward request and what was done with it."""

    address: str
    outcome: Literal["forwarded", "already_recipient", "invalid", "limit_reached"]
    recipient_id: str | None
    email_id: str | None


class ForwardResult(CamelModel):
    """B66: the outcome of a forward request; ``refused`` names why nothing was forwarded."""

    refused: Literal["forwarding_off", "airport_not_mailable", "no_open_cycle", "no_address"] | None
    addresses: list[ForwardAddress]


class ReplyIgnored(CamelModel):
    """B84: the §14.6 change set that ignored the reply (``by`` null: the system)."""

    reason: str | None
    at: DateTimeZ
    by: UserRef | None


class ReplyDetail(ReplyListItem):
    """§4.8 ``ReplyDetail`` = ``ReplyListItem`` + these keys; ``+onb-<token>`` addresses shown as ``+onb-••••``."""

    to_addresses: list[str]
    cc_addresses: list[str]
    message_id: str
    in_reply_to: str | None
    folder: str | None
    matched_by_user: UserRef | None
    processing_error: str | None
    parse_method: str | None
    rules_fields_found: int | None
    ai_call: AiCall | None
    attachments: list[Attachment]
    skipped_attachments: list[SkippedAttachment]
    answer_sets: list[ReplyAnswerSet]
    forward_result: ForwardResult | None  # B66: forward requests only
    ignored: ReplyIgnored | None  # B84: while ignored
    lock_version: int


class ReplyWarning(CamelModel):
    code: str
    airport_id: str
    answer_set_id: str


class ReplyAssigned(ReplyDetail):
    """§14.5: ``ReplyDetail`` + ``warnings`` (the key is omitted when there is none)."""

    warnings: list[ReplyWarning] | None = None


class ReplyAssign(RequestModel):
    airport_id: uuid.UUID
    email_id: uuid.UUID | None
    reason: Reason
    lock_version: int


class ReplyIgnore(RequestModel):
    reason: Reason
    lock_version: int


class ReplyReprocess(RequestModel):
    kind: Literal["reply"] | None = None
    reason: Reason
    lock_version: int


class InboxFolder(CamelModel):
    mailbox: str
    folder: str
    last_checked_at: DateTimeZ | None
    last_success_at: DateTimeZ | None
    consecutive_failures: int
    last_error: str | None


class InboxList(CamelModel):
    items: list[InboxFolder]
