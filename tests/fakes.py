"""Fakes for external services in tests (PRD API §25). Nothing here opens a network connection."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime

import httpx
from pydantic import SecretStr
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.core.graph import GraphAuth, GraphClient, GraphSource
from pyservices.core.ids import new_id
from pyservices.core.mail_accounts import DEFAULT_FOLDERS, MailAccount, encrypt_secret
from pyservices.core.mailer import MailSendError, OutgoingEmail
from pyservices.core.models.core import CoreMailAccount

_HEADER_FETCH = r"\(RFC822\.SIZE BODY\.PEEK\[HEADER\.FIELDS \([^)]*\)\]\)"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class FakeMailer:
    """The ``Mailer`` interface (§24.3): records every email it accepts; ``fail_next(error)`` makes the next send
    raise that ``MailSendError`` (several calls queue several failures, one per send)."""

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []
        self.attempts: list[OutgoingEmail] = []  # every send call, failed ones included
        self._failures: list[MailSendError] = []

    def fail_next(self, error: MailSendError) -> None:
        self._failures.append(error)

    def send(self, email: OutgoingEmail) -> str:
        self.attempts.append(email)
        if self._failures:
            raise self._failures.pop(0)
        self.sent.append(email)
        return email.message_id


@dataclass
class FakeFolder:
    uidvalidity: int
    messages: dict[int, tuple[bytes, date]] = field(default_factory=dict)  # uid -> (raw message, internal date)
    sizes: dict[int, int] = field(default_factory=dict)  # uid -> the RFC822.SIZE to report (default: the real size)


class FakeImap:
    """Stands in for ``imaplib.IMAP4_SSL`` (PRD API §25): serves ``.eml`` fixtures from folders, records every command
    in ``commands`` (``LOGIN``, ``EXAMINE <folder>``, ``SELECT <folder>``, ``UID SEARCH …``, ``UID FETCH …``,
    ``LOGOUT``) and refuses a FETCH that would mark a message read (anything but ``BODY.PEEK`` / ``RFC822.SIZE``).

    ``fail[command] = exception`` makes that command raise (``LOGIN``, ``EXAMINE``, ``SEARCH``, ``FETCH``);
    ``fail_uid[uid] = exception`` makes a FETCH of that UID raise; a UID in ``no_uid`` gets a ``NO`` answer to its
    FETCH."""

    def __init__(self) -> None:
        self.folders: dict[str, FakeFolder] = {}
        self.commands: list[str] = []
        self.fail: dict[str, BaseException] = {}
        self.fail_uid: dict[int, BaseException] = {}
        self.no_uid: set[int] = set()
        self.login_args: tuple[str, str] | None = None
        self._selected: FakeFolder | None = None
        self._untagged: dict[str, list[bytes | None]] = {}

    # --- Test set-up -----------------------------------------------------------------------------------------------

    def folder(self, name: str, uidvalidity: int = 1) -> FakeFolder:
        return self.folders.setdefault(name, FakeFolder(uidvalidity))

    def add(self, folder: str, raw: bytes, *, uid: int | None = None, on: date | datetime | None = None) -> int:
        """Puts ``raw`` into ``folder`` (created with UIDVALIDITY 1 if new); returns its UID."""
        box = self.folder(folder)
        uid = uid if uid is not None else max(box.messages, default=0) + 1
        day = on.date() if isinstance(on, datetime) else on
        box.messages[uid] = (raw, day or date(2026, 10, 7))
        return uid

    # --- The imaplib interface -------------------------------------------------------------------------------------

    def _raise(self, command: str) -> None:
        if command in self.fail:
            raise self.fail[command]

    def login(self, user: str, password: str) -> tuple[str, list[bytes]]:
        self.commands.append("LOGIN")
        self._raise("LOGIN")
        self.login_args = (user, password)
        return "OK", [b"logged in"]

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list[bytes]]:
        name = mailbox[1:-1].replace('\\"', '"').replace("\\\\", "\\") if mailbox.startswith('"') else mailbox
        self.commands.append(f"{'EXAMINE' if readonly else 'SELECT'} {name}")
        self._raise("EXAMINE")
        box = self.folders.get(name)
        if box is None:
            return "NO", [b"no such folder"]
        self._selected = box
        self._untagged = {"UIDVALIDITY": [str(box.uidvalidity).encode()]}
        return "OK", [str(len(box.messages)).encode()]

    def response(self, code: str) -> tuple[str, list[bytes | None]]:
        return code, self._untagged.pop(code, [None])

    def uid(self, command: str, *args: str) -> tuple[str, list]:
        self.commands.append(" ".join(("UID", command, *args)))
        self._raise(command)
        assert self._selected is not None, "no folder examined"
        if command == "SEARCH":
            return "OK", [self._search(*args).encode()]
        if command == "FETCH":
            uid, items = int(args[0]), args[1]
            peek = items == "(BODY.PEEK[])" or re.fullmatch(_HEADER_FETCH, items)
            assert peek, f"a FETCH that is not BODY.PEEK: {items}"
            if uid in self.fail_uid:
                raise self.fail_uid[uid]
            if uid in self.no_uid:
                return "NO", [b"FETCH failed"]
            if uid not in self._selected.messages:
                return "OK", [None]
            raw = self._selected.messages[uid][0]
            if "HEADER.FIELDS" in items:
                head = raw.split(b"\r\n\r\n", 1)[0] if b"\r\n\r\n" in raw else raw.split(b"\n\n", 1)[0]
                size = self._selected.sizes.get(uid, len(raw))
                meta = f"1 (UID {uid} RFC822.SIZE {size} BODY[HEADER.FIELDS (…)] {{{len(head)}}}".encode()
                return "OK", [(meta, head + b"\r\n\r\n"), b")"]
            return "OK", [(f"1 (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        raise AssertionError(f"unexpected UID command {command}")

    def _search(self, *criteria: str) -> str:
        messages = self._selected.messages
        if criteria[0] == "SINCE":
            day, month, year = criteria[1].split("-")
            since = date(int(year), _MONTHS.index(month) + 1, int(day))
            uids = [uid for uid, (_, on) in messages.items() if on >= since]
        elif criteria[0] == "UID":
            first = int(criteria[1].split(":")[0])
            uids = [uid for uid in messages if uid >= first] or ([max(messages)] if messages else [])
        else:
            raise AssertionError(f"unexpected search {criteria}")
        return " ".join(str(uid) for uid in sorted(uids))

    def logout(self) -> tuple[str, list[bytes]]:
        self.commands.append("LOGOUT")
        return "BYE", [b"bye"]


GRAPH_TENANT = "tenant-id"
GRAPH_CLIENT = "client-id"
GRAPH_SECRET = "client-secret-value-never-shown"
GRAPH_TOKEN = "eyJ0eXAi.token-value-never-shown"
GRAPH_MAILBOX = "desk@simplyfly.test"


def _token(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"access_token": GRAPH_TOKEN, "expires_in": 3599})


class FakeGraph:
    """Microsoft Graph behind an ``httpx.MockTransport`` (B108). The token endpoint answers ``token`` (a callable taking
    the request; default a one-hour token); every other request gets the next of ``answers`` (a response, or a callable
    taking the request), and 202 once they run out. Requests are recorded in ``requests`` (Graph) and
    ``token_requests``."""

    def __init__(self, *answers, token=_token) -> None:
        self.answers = list(answers)
        self.token = token
        self.requests: list[httpx.Request] = []
        self.token_requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            self.token_requests.append(request)
            return self.token(request)
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else httpx.Response(202)
        return answer(request) if callable(answer) else answer

    def auth(self, credential=GRAPH_SECRET) -> GraphAuth:
        return GraphAuth(GRAPH_TENANT, GRAPH_CLIENT, credential, 5, transport=self.transport)

    def source(self, mailbox: str = GRAPH_MAILBOX) -> GraphSource:
        return GraphSource(GraphClient(self.auth(), mailbox, 5, transport=self.transport))


def mail_account(
    provider: str = "gmail",
    address: str = "desk@example.com",
    secret: str | None = "abcdabcdabcdabcd",
    folders: tuple[str, ...] | None = None,
    tenant_id: str | None = None,
    client_id: str | None = None,
) -> MailAccount:
    """A decrypted account (B111) for code that takes one; never a real credential."""
    return MailAccount(
        provider=provider,  # type: ignore[arg-type]
        address=address,
        folders=folders or DEFAULT_FOLDERS[provider],
        secret=SecretStr(secret or ""),
        tenant_id=tenant_id,
        client_id=client_id,
    )


def add_mail_account(
    session: Session,
    cipher: Crypto,
    provider: str = "gmail",
    *,
    address: str | None = "desk@example.com",
    secret: str | None = "abcdabcdabcdabcd",
    folders: list[str] | None = None,
    tenant_id: str | None = None,
    client_id: str | None = None,
    active: bool = True,
) -> CoreMailAccount:
    """A ``core_mail_accounts`` row (B111), its secret encrypted with ``cipher``; in use unless ``active=False``."""
    row = CoreMailAccount(
        id=new_id(),
        provider=provider,
        address=address,
        tenant_id=tenant_id,
        client_id=client_id,
        folders=folders or list(DEFAULT_FOLDERS[provider]),
        active=active,
    )
    if secret is not None:
        encrypt_secret(row, secret, cipher)
        row.secret_set_at = clock.utcnow()
    session.add(row)
    session.flush()
    return row
