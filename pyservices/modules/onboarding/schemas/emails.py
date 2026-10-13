"""Models of the emails group (PRD API §4.4, §10)."""

from typing import Any, Literal

from pyservices.core.http import CamelModel, RequestModel
from pyservices.modules.onboarding.schemas.common import DateTimeZ, EmailListItem, Reason, UserRef


class EmailAddress(CamelModel):
    id: str
    role: Literal["to", "cc"]
    email_address: str
    recipient_id: str | None
    bounced_at: DateTimeZ | None
    bounce_reason: str | None


class EmailForward(CamelModel):
    """B66: the recipient a ``forward`` email goes to and the forward request that asked for it."""

    recipient_id: str
    inbound_email_id: str


class EmailDetail(EmailListItem):
    """§4.4 ``EmailDetail`` = ``EmailListItem`` + these keys (F9: the addresses as ``addresses``)."""

    addresses: list[EmailAddress]
    approved_by: UserRef | None
    approved_at: DateTimeZ | None
    discarded_by: UserRef | None
    discarded_at: DateTimeZ | None
    discard_reason: str | None
    message_id: str
    link_expires_at: DateTimeZ
    sending_started_at: DateTimeZ | None
    last_error: str | None
    html_size_bytes: int | None
    settings_snapshot: dict[str, Any]
    forward: EmailForward | None
    lock_version: int


class EmailAction(RequestModel):
    """§10.4 mark-sent and §10.5 requeue."""

    reason: Reason
    lock_version: int


class EmailQueued(CamelModel):
    """202 of §9.8 and §10.5."""

    email_id: str
