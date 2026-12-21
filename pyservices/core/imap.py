"""IMAP client wrapper (PRD API §23.4): read-only access to the inbox.

``open_imap`` connects with ``imaplib.IMAP4_SSL`` (``IMAP_HOST``, ``IMAP_PORT``, timeout 60 s) and logs in with
``IMAP_USERNAME`` / ``IMAP_PASSWORD`` (which default to the SMTP values, ``core.config``). Folders are opened with
**EXAMINE** only (``select(..., readonly=True)``), and messages are read with ``BODY.PEEK`` only, so nothing is ever
marked read or changed in the mailbox.

``ImapSource`` is the inbox reader's IMAP source (``core.inbox``, B108): it holds the UIDVALIDITY / UID logic of
§23.4 steps 2-3 and keeps each folder's place as the bookmark ``"<uidvalidity>:<last uid>"``.

Nothing here logs, and no exception raised here carries the password, a header or a message body.
"""

import contextlib
import imaplib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

from pyservices.core import clock
from pyservices.core.config import Settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.inbox import OVER_SIZE, Batch, InboxUnavailable, NewMessage

TIMEOUT_SECONDS = 60
FIRST_READ_DAYS = 30  # B10
# §23.4 step 4: the headers read for every message, before deciding whether it is relevant.
HEADER_FIELDS = (
    "Message-ID",
    "In-Reply-To",
    "References",
    "From",
    "To",
    "Cc",
    "Delivered-To",
    "X-Original-To",
    "Subject",
    "Date",
    "Auto-Submitted",
    "X-Autoreply",
    "X-Autorespond",
    "Precedence",
    "Content-Type",
)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_SIZE_RE = re.compile(rb"RFC822\.SIZE (\d+)")
_CURSOR_RE = re.compile(r"(\d*):(\d*)")


class ImapError(Exception):
    """The server answered NO or BAD; the message names the command only (never the server's text)."""


@dataclass(frozen=True)
class FetchedHeaders:
    uid: int
    size: int  # RFC822.SIZE
    headers: bytes


def _quote(folder: str) -> str:
    """A folder name as an IMAP quoted string (``[Gmail]/All Mail`` has a space)."""
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _imap_date(day: date) -> str:
    """``08-Sep-2026`` (IMAP date; month names fixed, never the locale's)."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def _check(status: str, command: str) -> None:
    if status != "OK":
        raise ImapError(f"IMAP {command} failed")


def _literal(data: list) -> tuple[bytes, bytes] | None:
    """The first ``(meta, literal)`` pair of a FETCH response and every other byte string after it (where some
    servers put ``RFC822.SIZE``); None when the message is gone."""
    for index, item in enumerate(data):
        if isinstance(item, tuple) and len(item) == 2:
            meta, literal = item
            rest = b" ".join(part for part in data[index + 1 :] if isinstance(part, bytes))
            return meta + b" " + rest, literal
    return None


class ImapClient:
    """Read-only operations on one connection (an ``imaplib.IMAP4_SSL`` or a test stand-in)."""

    def __init__(self, connection: imaplib.IMAP4) -> None:
        self._connection = connection

    def examine(self, folder: str) -> int | None:
        """Opens ``folder`` read-only (EXAMINE) and returns its UIDVALIDITY (None when the server sends none)."""
        status, _ = self._connection.select(_quote(folder), readonly=True)
        _check(status, "EXAMINE")
        _, values = self._connection.response("UIDVALIDITY")
        value = values[0] if values else None
        return int(value) if value else None

    def _search(self, *criteria: str) -> list[int]:
        status, data = self._connection.uid("SEARCH", *criteria)
        _check(status, "SEARCH")
        found = b" ".join(part for part in data if isinstance(part, bytes))
        return sorted(int(uid) for uid in found.split())

    def uids_since(self, day: date) -> list[int]:
        """``UID SEARCH SINCE <day>``, ascending."""
        return self._search("SINCE", _imap_date(day))

    def uids_after(self, last_uid: int) -> list[int]:
        """``UID SEARCH UID <last+1>:*``, ascending, without UIDs ≤ ``last_uid`` (``n:*`` always matches the newest
        message, even one below ``n``)."""
        return [uid for uid in self._search("UID", f"{last_uid + 1}:*") if uid > last_uid]

    def fetch_headers(self, uid: int) -> FetchedHeaders | None:
        """The §23.4 step 4 headers and ``RFC822.SIZE`` (``BODY.PEEK``); None when the message is gone."""
        fields = " ".join(name.upper() for name in HEADER_FIELDS)
        status, data = self._connection.uid("FETCH", str(uid), f"(RFC822.SIZE BODY.PEEK[HEADER.FIELDS ({fields})])")
        _check(status, "FETCH")
        found = _literal(data)
        if found is None:
            return None
        meta, headers = found
        size = _SIZE_RE.search(meta)
        return FetchedHeaders(uid=uid, size=int(size.group(1)) if size else len(headers), headers=headers)

    def fetch_message(self, uid: int) -> bytes | None:
        """The whole message (``BODY.PEEK[]``); None when the message is gone."""
        status, data = self._connection.uid("FETCH", str(uid), "(BODY.PEEK[])")
        _check(status, "FETCH")
        found = _literal(data)
        return None if found is None else found[1]

    def close(self) -> None:
        """Logs out; a failure here changes nothing (the connection is dropped either way)."""
        with contextlib.suppress(Exception):
            self._connection.logout()


def open_imap(settings: Settings) -> ImapClient:
    """Connects and logs in (§23.4). ``ConfigMissing`` when the username or password is not set."""
    if settings.imap_username is None:
        raise ConfigMissing("IMAP_USERNAME")
    if settings.imap_password is None:
        raise ConfigMissing("IMAP_PASSWORD")
    connection = imaplib.IMAP4_SSL(settings.imap_host, settings.imap_port, timeout=TIMEOUT_SECONDS)
    client = ImapClient(connection)
    try:
        connection.login(settings.imap_username, settings.imap_password.get_secret_value())
    except BaseException:
        client.close()
        raise
    return client


# --- The inbox reader's IMAP source (core.inbox, B108) -------------------------------------------------------------


def parse_cursor(cursor: str | None) -> tuple[int | None, int | None]:
    """``"<uidvalidity>:<last uid>"`` → ``(uidvalidity, last uid)``; either side may be empty. A malformed bookmark
    counts as none (the folder is read from 30 days back; stored messages are skipped by ``Message-ID``)."""
    found = _CURSOR_RE.fullmatch(cursor or "")
    if found is None:
        return None, None
    uidvalidity, last_uid = found.groups()
    return (int(uidvalidity) if uidvalidity else None), (int(last_uid) if last_uid else None)


def make_cursor(uidvalidity: int | None, last_uid: int | None) -> str | None:
    if uidvalidity is None and last_uid is None:
        return None
    return f"{'' if uidvalidity is None else uidvalidity}:{'' if last_uid is None else last_uid}"


@contextlib.contextmanager
def _outages() -> Iterator[None]:
    """A lost connection (``imaplib.IMAP4.abort``) is an outage. ``OSError`` (timeouts, resets) is one already for
    the reader; NO / BAD answers (``ImapError``, ``imaplib.IMAP4.error``) are not."""
    try:
        yield
    except imaplib.IMAP4.abort as exc:
        raise InboxUnavailable(type(exc).__name__) from exc


class ImapSource:
    """§23.4 steps 2-4 on one IMAP connection. Only EXAMINE and ``BODY.PEEK``: nothing is marked read or changed."""

    received_via = "imap"

    def __init__(self, client: ImapClient) -> None:
        self._client = client
        self._sizes: dict[str, int] = {}  # RFC822.SIZE from the header fetch, so the size check costs no extra command

    def new_messages(self, folder: str, cursor: str | None, limit: int) -> Batch:
        """EXAMINE ``folder``. A stored UIDVALIDITY that differs from the folder's → read 30 days again (stored
        messages are skipped by ``Message-ID``); a stored empty one is filled in. Then ``UID SEARCH SINCE <today − 30
        days>`` without a last UID (never ``1:*``), else ``UID <last+1>:*``; ascending, at most ``limit``."""
        stored, last_uid = parse_cursor(cursor)
        with _outages():
            uidvalidity = self._client.examine(folder)
            if stored is not None and uidvalidity is not None and stored != uidvalidity:  # renumbered: re-read
                last_uid = None
            current = uidvalidity if uidvalidity is not None else stored
            if last_uid is None:
                uids = self._client.uids_since((clock.utcnow() - timedelta(days=FIRST_READ_DAYS)).date())
            else:
                uids = self._client.uids_after(last_uid)
        uids = uids[:limit]
        messages = [
            NewMessage(ref=str(uid), cursor_after=make_cursor(current, uid), imap_uidvalidity=uidvalidity, imap_uid=uid)
            for uid in uids
        ]
        return Batch(messages=messages, end_cursor=make_cursor(current, uids[-1] if uids else last_uid))

    def fetch_headers(self, folder: str, ref: str) -> bytes | None:
        """The §23.4 step 4 headers of the folder ``new_messages`` opened; keeps the size for ``fetch_message``."""
        with _outages():
            fetched = self._client.fetch_headers(int(ref))
        if fetched is None:
            return None
        self._sizes[ref] = fetched.size
        return fetched.headers

    def fetch_message(self, folder: str, ref: str, max_bytes: int) -> bytes | object | None:
        size = self._sizes.pop(ref, None)
        if size is not None and size > max_bytes:
            return OVER_SIZE
        with _outages():
            return self._client.fetch_message(int(ref))

    def close(self) -> None:
        self._client.close()
