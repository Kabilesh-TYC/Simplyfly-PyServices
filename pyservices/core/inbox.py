"""Where the inbox reader gets its messages (B108): one interface, one source per mail provider.

The reader (``modules/onboarding/jobs/inbox_reader.py``) keeps everything that is not provider-specific: the state row
per mailbox and folder, relevance, de-duplication by ``Message-ID``, storing, matching, bounces, forward requests and
the processing phase. A source only answers "which messages are new in this folder since this bookmark", and hands
over their headers and their raw bytes.

A **bookmark** (``read_cursor`` on ``onboarding_inbox_state``) is text the source alone understands: for IMAP
``"<uidvalidity>:<last uid>"``, for Graph a page URL. ``None`` means "read the last 30 days" (B10), on first use and
after a reset.

**Outages.** A source turns every error that means "the mailbox cannot be reached right now" (connection, timeout,
throttling, sign-in) into ``InboxUnavailable``; the reader then stops the folder **without** moving its bookmark. Any
other exception while handling one message is that message's failure and the bookmark moves past it (B10, B33), so an
outage a source forgot to map would skip messages for good.

Nothing here logs, and no exception raised by a source carries a password, a token, an address, a header or a body.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from pyservices.core import clock

if TYPE_CHECKING:
    from pyservices.core.mail_accounts import MailAccount

FIRST_READ_DAYS = 30  # B10: no bookmark → the last 30 days


def first_read_since() -> datetime:
    """Where a read without a bookmark starts (B10), for every source."""
    return clock.utcnow() - timedelta(days=FIRST_READ_DAYS)


@dataclass(frozen=True)
class NewMessage:
    ref: str  # the source's own handle: IMAP the UID, Graph the immutable message id
    cursor_after: str | None  # the folder's bookmark once this message is handled
    imap_uidvalidity: int | None = None  # written on the stored row (IMAP only)
    imap_uid: int | None = None  # written on the stored row (IMAP only)


@dataclass(frozen=True)
class Batch:
    messages: list[NewMessage]  # in the source's order (IMAP: ascending UID), at most ``limit``
    end_cursor: str | None  # the bookmark once every message of the batch is handled


# ``fetch_message``: the message is over ``max_bytes`` and was not downloaded (the reader stores it without its raw
# file and bodies). Not called TOO_LARGE: that name is the reader's ``processing_error`` text.
OVER_SIZE = object()


class InboxUnavailable(Exception):
    """An outage: the folder stops without moving its bookmark. ``error_class`` is the original exception's class
    name (``abort``, ``TimeoutError``, ...), which the reader records instead of this class's name."""

    def __init__(self, error_class: str) -> None:
        self.error_class = error_class
        super().__init__(f"inbox unavailable ({error_class})")


class InboxSource(Protocol):
    received_via: str  # written on each stored row: "imap" or "graph"

    def new_messages(self, folder: str, cursor: str | None, limit: int) -> Batch:
        """The messages of ``folder`` after the bookmark ``cursor`` (``None``: the last 30 days), at most ``limit``."""
        ...

    def fetch_headers(self, folder: str, ref: str) -> bytes | None:
        """The message's headers as RFC 5322 bytes; ``None`` when the message is gone."""
        ...

    def fetch_message(self, folder: str, ref: str, max_bytes: int) -> bytes | object | None:
        """The whole message; ``OVER_SIZE`` when it is over ``max_bytes`` (not downloaded); ``None`` when gone."""
        ...

    def close(self) -> None:
        """Ends the session; a failure here changes nothing."""
        ...


def get_inbox_source(account: "MailAccount") -> InboxSource:
    """Connects to the mailbox of the account in use (B111): Microsoft Graph or IMAP (Gmail)."""
    # Imported here: both modules import this module's types.
    if account.provider == "microsoft":
        from pyservices.core.graph import open_graph_source

        return open_graph_source(account)
    from pyservices.core.imap import ImapSource, open_imap

    return ImapSource(open_imap(account))
