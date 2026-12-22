"""Microsoft Graph: the app-only token, a client for one mailbox, and the mailer (PRD Graph mail §5, B108, B109).

With Microsoft 365 in use (B111) mail is sent through ``POST /users/{mailbox}/sendMail`` with the whole MIME that
``build_message`` builds, so the From, Message-ID (B9), Reply-To and parts are the same as the SMTP path. The token
comes from the client-credentials flow with the client secret of the account (``core.mail_accounts``); one
``GraphAuth`` per tenant, client and secret per process keeps it in memory.

Logging rule (as ``core/mailer.py``): never a secret, token, header value, response body,
address or email body. Failures carry a stage, an HTTP status and an exception class only.
"""

import base64
import hmac
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from email.policy import SMTP as SMTP_POLICY
from typing import Any, Literal
from urllib.parse import quote

import httpx

from pyservices.core.inbox import OVER_SIZE, Batch, InboxUnavailable, NewMessage, first_read_since
from pyservices.core.mail_accounts import MailAccount
from pyservices.core.mailer import (
    MailerError,
    MailSendError,
    OutgoingEmail,
    build_message,
    finish_send,
)

GRAPH_ORIGIN = "https://graph.microsoft.com/"
GRAPH_URL = GRAPH_ORIGIN + "v1.0"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
SCOPE = "https://graph.microsoft.com/.default"
TIMEOUT_SECONDS = 30  # per HTTP request
RENEW_BEFORE_SECONDS = 300  # fetch a new token 5 minutes before the old one runs out
IMMUTABLE_IDS = 'IdType="ImmutableId"'  # G8: ids that survive a move between folders; sent on every request


class GraphAuthError(MailerError):
    """The token request failed. ``kind``: ``unreachable`` (no answer) or ``refused`` (an error answer: wrong or expired
    credential, unknown tenant). The text holds the kind and the HTTP status only, never the response body."""

    def __init__(self, kind: Literal["unreachable", "refused"], status: int | None) -> None:
        self.kind = kind
        self.status = status
        super().__init__(f"Graph sign-in {kind} ({'no answer' if status is None else f'HTTP {status}'})")


class GraphAuth:
    """App-only token (client credentials with the client secret, G14), kept in memory until 5 minutes before it runs
    out. Thread-safe."""

    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        secret: str,
        timeout: float = TIMEOUT_SECONDS,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.tenant_id = tenant_id
        self.client_id = client_id
        self._secret = secret
        self._timeout = timeout
        self._transport = transport
        self._lock = threading.Lock()
        self._token: str | None = None
        self._renew_at = 0.0

    def uses(self, secret: str) -> bool:
        return hmac.compare_digest(self._secret, secret)

    def __repr__(self) -> str:  # never the credential or the token
        return f"GraphAuth(client_id={self.client_id!r})"

    @property
    def token_url(self) -> str:
        return TOKEN_URL.format(tenant=quote(self.tenant_id, safe=""))

    def token(self) -> str:
        with self._lock:
            if self._token is None or time.monotonic() >= self._renew_at:
                self._token, lifetime = self._fetch()
                self._renew_at = time.monotonic() + max(lifetime - RENEW_BEFORE_SECONDS, 0)
            return self._token

    def forget(self) -> None:
        """Drops the kept token (after a 401), so the next call fetches a new one."""
        with self._lock:
            self._token = None

    def _form(self) -> dict[str, str]:
        return {
            "grant_type": "client_credentials",
            "client_id": self.client_id,
            "client_secret": self._secret,
            "scope": SCOPE,
        }

    def _fetch(self) -> tuple[str, int]:
        error: GraphAuthError | None = None
        try:
            with httpx.Client(transport=self._transport, timeout=self._timeout) as client:
                response = client.post(self.token_url, data=self._form())
        except httpx.TransportError:
            error = GraphAuthError("unreachable", None)
        if error is not None:
            raise error  # outside the except block: no request (it holds the credential) in the context
        token, lifetime = _token_answer(response)
        if token is None:
            raise GraphAuthError("refused", response.status_code)
        return token, lifetime


def _json_object(response: httpx.Response) -> dict[str, Any] | None:
    """The response body as a JSON object; None when it is not one."""
    try:
        body = response.json()
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


def _token_answer(response: httpx.Response) -> tuple[str | None, int]:
    body = _json_object(response) if response.status_code == 200 else None
    token = body.get("access_token") if body else None
    if not isinstance(token, str) or not token:
        return None, 0
    lifetime = body.get("expires_in")
    return token, lifetime if isinstance(lifetime, int) and lifetime > 0 else 0


_auths: dict[tuple[object, ...], GraphAuth] = {}
_auths_lock = threading.Lock()


def get_graph_auth(account: MailAccount) -> GraphAuth:
    """The process-wide ``GraphAuth`` for this tenant and client, built on first use, so the sender, the inbox reader
    and the check share one token. A new secret replaces it at once (the old secret and token are dropped)."""
    secret = account.secret.get_secret_value()
    cache_key = (account.tenant_id, account.client_id)
    with _auths_lock:
        auth = _auths.get(cache_key)
        if auth is None or not auth.uses(secret):
            auth = GraphAuth(account.tenant_id or "", account.client_id or "", secret)
            _auths[cache_key] = auth
        return auth


class GraphClient:
    """HTTP for one mailbox: base URL ``/users/{mailbox}``, the bearer token and ``Prefer: IdType="ImmutableId"`` on
    every request. Raises ``GraphAuthError`` and ``httpx`` errors as they come; callers map them."""

    def __init__(
        self, auth: GraphAuth, mailbox: str, timeout: float, transport: httpx.BaseTransport | None = None
    ) -> None:
        self.auth = auth
        self._http = httpx.Client(
            base_url=f"{GRAPH_URL}/users/{quote(mailbox, safe='@')}", timeout=timeout, transport=transport
        )

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        content: bytes | None = None,
        headers: dict[str, str] | None = None,
        stream: bool = False,
    ) -> httpx.Response:
        """``url`` is a path under the mailbox, or an absolute Graph URL (a delta link). With ``stream=True`` the
        caller reads and closes the response."""
        sent = {"Authorization": f"Bearer {self.auth.token()}", "Prefer": IMMUTABLE_IDS, **(headers or {})}
        request = self._http.build_request(method, url, params=params, content=content, headers=sent)
        response = self._http.send(request, stream=stream)
        if response.status_code == 401:
            self.auth.forget()  # a revoked or expired token is not reused
        return response

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "GraphClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()


# --- Sending (§5.2, §5.3) ------------------------------------------------------------------------------------------

_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)  # the request never reached Graph


def _transport_failure(exc: httpx.TransportError) -> MailSendError:
    if isinstance(exc, _NOT_SENT):
        return MailSendError("connect", None, True, type(exc).__name__)
    # The request started: Exchange may have sent the email, so the outcome is unknown (B9).
    return MailSendError("data", None, True, type(exc).__name__)


def _status_failure(status: int) -> MailSendError:
    if status in (401, 403, 404):  # permission missing, RBAC not applied yet, mailbox not found
        return MailSendError("login", status, False, f"HTTP{status}")
    if status in (429, 503):  # throttled or unavailable: Exchange refused the request, nothing was sent
        return MailSendError("connect", status, True, f"HTTP{status}")
    if status >= 500:  # the request reached Exchange, which may have sent it: unknown, never retried (B9)
        return MailSendError("data", None, True, f"HTTP{status}")
    return MailSendError("data", status, False, f"HTTP{status}")  # 400 bad request, 413 too large: failed


@dataclass
class GraphMailer:
    """Meets the ``Mailer`` protocol. Only ``MailSendError`` ever leaves ``send`` (B31: anything else would mark the
    email ``unknown``). One HTTP client is kept for the mailer's life (the sender builds one mailer per run), so sends
    reuse the connection. ``auth`` and ``transport`` are for tests."""

    account: MailAccount = field(repr=False)
    from_name: str
    auth: GraphAuth | None = None
    transport: httpx.BaseTransport | None = None
    _client: GraphClient | None = field(default=None, init=False, repr=False)

    def send(self, email: OutgoingEmail) -> str:
        mailbox = self.account.address
        if self._client is None:
            auth = self.auth or get_graph_auth(self.account)
            self._client = GraphClient(auth, mailbox, TIMEOUT_SECONDS, self.transport)
        msg = build_message(email, self.from_name, mailbox)
        failure = self._post(base64.b64encode(msg.as_bytes(policy=SMTP_POLICY)))
        return finish_send(email, failure, "graph_send_failed")  # G1: Graph returns no id of its own

    def close(self) -> None:
        """Ends the HTTP connection (the sender calls it when its run ends)."""
        if self._client is not None:
            self._client.close()
            self._client = None

    def _post(self, body: bytes) -> MailSendError | None:
        try:
            response = self._client.request("POST", "/sendMail", content=body, headers={"Content-Type": "text/plain"})
        except GraphAuthError as exc:
            if exc.kind == "unreachable":
                return MailSendError("connect", None, True, type(exc).__name__)
            return MailSendError("login", exc.status, False, type(exc).__name__)
        except httpx.TransportError as exc:
            return _transport_failure(exc)
        return None if response.is_success else _status_failure(response.status_code)


# --- Reading (§6.4) ------------------------------------------------------------------------------------------------

PAGE_SIZE = 50
_DELTA_HEADERS = {"Prefer": f"{IMMUTABLE_IDS}, odata.maxpagesize={PAGE_SIZE}"}
# G7: the bookmark no longer works (410 Gone, or one of these codes) → start again with a 30-day read.
RESYNC_CODES = {"syncStateNotFound", "syncStateInvalid", "resyncRequired"}


class GraphRequestError(Exception):
    """An answer that is not an outage (a wrong folder name, a bad request): that folder's or message's failure. The
    text holds the HTTP status and Graph's error code only."""

    def __init__(self, status: int, code: str | None) -> None:
        self.status = status
        self.code = code
        super().__init__(f"Graph answered HTTP {status}" + (f" ({code})" if code else ""))


class _Resync(Exception):
    """Internal: the stored bookmark is no longer valid."""


def error_code(response: httpx.Response) -> str | None:
    body = _json_object(response)
    error = body.get("error") if body else None
    code = error.get("code") if isinstance(error, dict) else None
    return code if isinstance(code, str) else None


def _check(response: httpx.Response) -> None:
    """Outages (401, 403, 429, 5xx) → ``InboxUnavailable``; an invalid bookmark → ``_Resync``; another 4xx →
    ``GraphRequestError``. 2xx passes."""
    status = response.status_code
    if response.is_success:
        return
    if status in (401, 403, 429) or status >= 500:
        raise InboxUnavailable(f"HTTP{status}")
    code = error_code(response)
    if status == 410 or code in RESYNC_CODES:
        raise _Resync
    raise GraphRequestError(status, code)


def header_bytes(headers: list[dict[str, Any]]) -> bytes:
    """``internetMessageHeaders`` → ``Name: value`` lines. A CR or LF inside a value becomes a space (a stray line break
    would end the header block early)."""
    lines = []
    for header in headers:
        name, value = str(header.get("name", "")), str(header.get("value", ""))
        if name:
            lines.append(f"{name}: {value.replace('\r', ' ').replace('\n', ' ')}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8", "surrogateescape")


class GraphSource:
    """``InboxSource`` for a Microsoft 365 mailbox (§6.4): delta queries per folder, immutable ids, ``GET`` only, so
    nothing in the mailbox is ever changed. The bookmark is a Graph page URL: a ``nextLink``, a ``deltaLink``, or the
    URL of the page a message came from. The delta call also asks for each message's headers; ``fetch_headers`` uses
    them and asks Graph only when they did not come."""

    received_via = "graph"

    def __init__(self, client: GraphClient) -> None:
        self._client = client
        self._headers: dict[str, bytes] = {}

    def _call[T](self, fn: Callable[[], T]) -> T:
        try:
            return fn()
        except GraphAuthError:
            error = InboxUnavailable("GraphAuthError")
        except httpx.TransportError as exc:  # every one: connection, timeouts, protocol and read errors
            error = InboxUnavailable(type(exc).__name__)
        raise error  # outside the except block: no request (it holds the token) in the context

    def _page(self, folder: str, url: str | None) -> tuple[dict[str, Any], str]:
        """One delta page and the URL that re-reads it."""
        params = None
        if url is None:  # the first page of a round: the options go on this request only (G5)
            since = first_read_since().strftime("%Y-%m-%dT%H:%M:%SZ")
            params = {"$select": "id,internetMessageHeaders", "$filter": f"receivedDateTime ge {since}"}
            url = f"/mailFolders/{quote(folder, safe='')}/messages/delta"
        response = self._call(lambda: self._client.request("GET", url, params=params, headers=_DELTA_HEADERS))
        _check(response)
        body = _json_object(response)
        if body is None:
            raise GraphRequestError(response.status_code, "notAnObject")
        return body, str(response.request.url)

    def new_messages(self, folder: str, cursor: str | None, limit: int) -> Batch:
        # Only Graph's own links are followed; anything else is treated as no bookmark.
        if cursor and cursor.startswith(GRAPH_ORIGIN):
            try:
                return self._round(folder, cursor, limit)
            except _Resync:
                pass  # the bookmark no longer works: once more with a 30-day read (B10)
        try:
            return self._round(folder, None, limit)
        except _Resync:
            raise GraphRequestError(410, "resyncRequired") from None

    def _round(self, folder: str, url: str | None, limit: int) -> Batch:
        messages: list[NewMessage] = []
        while True:
            body, page_url = self._page(folder, url)
            next_link, delta_link = body.get("@odata.nextLink"), body.get("@odata.deltaLink")
            after_page = next_link or delta_link
            items = [v for v in body.get("value") or () if isinstance(v, dict) and "@removed" not in v and v.get("id")]
            room = limit - len(messages)
            for index, item in enumerate(items[:room]):
                ref = str(item["id"])
                if isinstance(item.get("internetMessageHeaders"), list):
                    self._headers[ref] = header_bytes(item["internetMessageHeaders"])
                # A message's bookmark re-reads its page, except the page's last one, which moves past the page.
                messages.append(NewMessage(ref, after_page if index == len(items) - 1 else page_url))
            if len(items) > room:  # stopped mid-page: the rest of this page is read next time
                return Batch(messages, page_url)
            if not next_link or len(messages) == limit:
                return Batch(messages, after_page or page_url)
            url = next_link

    def fetch_headers(self, folder: str, ref: str) -> bytes | None:
        kept = self._headers.pop(ref, None)
        if kept is not None:
            return kept
        params = {"$select": "internetMessageHeaders"}
        response = self._call(lambda: self._client.request("GET", f"/messages/{quote(ref, safe='')}", params=params))
        if response.status_code == 404:
            return None
        _check(response)
        return header_bytes((_json_object(response) or {}).get("internetMessageHeaders") or [])

    def fetch_message(self, folder: str, ref: str, max_bytes: int) -> bytes | object | None:
        """The raw MIME, streamed; ``OVER_SIZE`` once more than ``max_bytes`` arrived (G10: no size to check first)."""
        return self._call(lambda: self._download(ref, max_bytes))

    def _download(self, ref: str, max_bytes: int) -> bytes | object | None:
        response = self._client.request("GET", f"/messages/{quote(ref, safe='')}/$value", stream=True)
        try:
            if response.status_code == 404:
                return None
            if not response.is_success:
                response.read()  # small error body, for the error code
                _check(response)
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > max_bytes:
                    return OVER_SIZE
            return bytes(data)
        finally:
            response.close()

    def close(self) -> None:
        self._client.close()


def open_graph_source(account: MailAccount) -> GraphSource:
    """For ``get_inbox_source``."""
    return GraphSource(GraphClient(get_graph_auth(account), account.address, TIMEOUT_SECONDS))
