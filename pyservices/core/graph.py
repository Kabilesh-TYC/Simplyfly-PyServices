"""Microsoft Graph: the app-only token, a client for one mailbox, and the mailer (PRD Graph mail §5, B108, B109).

``MAIL_BACKEND=graph`` sends through ``POST /users/{mailbox}/sendMail`` with the whole MIME that ``build_message``
builds, so the From, Message-ID (B9), Reply-To and parts are the same as the SMTP path. The token comes from the
client-credentials flow with a client secret or a certificate; one ``GraphAuth`` per process keeps it in memory.

Logging rule (as ``core/mailer.py``): never a secret, private key, assertion, token, header value, response body,
address or email body. Failures carry a stage, an HTTP status and an exception class only.
"""

import base64
import hashlib
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from email.policy import SMTP as SMTP_POLICY
from pathlib import Path
from typing import Any, Literal, TypeVar
from urllib.parse import quote

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from pyservices.core import clock
from pyservices.core.config import Settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.inbox import OVER_SIZE, Batch, InboxUnavailable, NewMessage
from pyservices.core.mailer import (
    MailerError,
    MailerNotConfiguredError,
    MailSendError,
    OutgoingEmail,
    build_message,
    recipient_summary,
)

logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO: here the mailbox address, and later delta links (a bookmark that reads the
# mailbox). Only its warnings get through.
logging.getLogger("httpx").setLevel(logging.WARNING)

GRAPH_URL = "https://graph.microsoft.com/v1.0"
TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
SCOPE = "https://graph.microsoft.com/.default"
ASSERTION_TYPE = "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
ASSERTION_LIFETIME_SECONDS = 600
RENEW_BEFORE_SECONDS = 300  # fetch a new token 5 minutes before the old one runs out
IMMUTABLE_IDS = 'IdType="ImmutableId"'  # G8: ids that survive a move between folders; sent on every request

NOT_CONFIGURED = (
    "MAIL_BACKEND=graph needs AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_MAILBOX and AZURE_CLIENT_SECRET or "
    "AZURE_CERTIFICATE_PATH."
)
_PEM_BLOCK = re.compile(rb"-----BEGIN ([A-Z ]+)-----.+?-----END \1-----", re.DOTALL)


class GraphAuthError(MailerError):
    """The token request failed. ``kind``: ``unreachable`` (no answer) or ``refused`` (an error answer: wrong or expired
    credential, unknown tenant). The text holds the kind and the HTTP status only, never the response body."""

    def __init__(self, kind: Literal["unreachable", "refused"], status: int | None) -> None:
        self.kind = kind
        self.status = status
        super().__init__(f"Graph sign-in {kind} ({'no answer' if status is None else f'HTTP {status}'})")


@dataclass(frozen=True)
class Certificate:
    """The private key and the certificate's SHA-256 thumbprint (base64url, the assertion's ``x5t#S256`` header)."""

    key: RSAPrivateKey = field(repr=False)
    thumbprint: str


def load_certificate(path: Path) -> Certificate:
    """Reads a PEM file holding the certificate and its unencrypted RSA private key. ``MailerNotConfiguredError``
    naming the key only (raised outside the ``except`` block, so no parser text or key material rides along)."""
    try:
        blocks = {m.group(1): m.group(0) for m in _PEM_BLOCK.finditer(path.read_bytes())}
        cert = x509.load_pem_x509_certificate(blocks[b"CERTIFICATE"])
        key_block = blocks.get(b"PRIVATE KEY") or blocks[b"RSA PRIVATE KEY"]
        key = serialization.load_pem_private_key(key_block, password=None)
    except (OSError, KeyError, ValueError, TypeError):
        key = None
    if not isinstance(key, RSAPrivateKey):
        raise MailerNotConfiguredError(
            "AZURE_CERTIFICATE_PATH is not a readable PEM file with a certificate and RSA key"
        )
    digest = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).digest()
    return Certificate(key=key, thumbprint=base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii"))


class GraphAuth:
    """App-only token (client credentials, G14), kept in memory until 5 minutes before it runs out. Thread-safe.
    ``credential`` is the client secret or a ``Certificate``."""

    def __init__(
        self,
        tenant_id: str,
        client_id: str,
        credential: str | Certificate,
        timeout: float,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.tenant_id = tenant_id
        self.client_id = client_id
        self._credential = credential
        self._timeout = timeout
        self._transport = transport
        self._lock = threading.Lock()
        self._token: str | None = None
        self._renew_at = 0.0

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
        form = {"grant_type": "client_credentials", "client_id": self.client_id, "scope": SCOPE}
        if isinstance(self._credential, Certificate):
            now = int(time.time())
            claims = {
                "aud": self.token_url,
                "iss": self.client_id,
                "sub": self.client_id,
                "jti": str(uuid.uuid4()),
                "nbf": now,
                "iat": now,
                "exp": now + ASSERTION_LIFETIME_SECONDS,
            }
            headers = {"x5t#S256": self._credential.thumbprint}
            form["client_assertion_type"] = ASSERTION_TYPE
            form["client_assertion"] = jwt.encode(claims, self._credential.key, algorithm="RS256", headers=headers)
        else:
            form["client_secret"] = self._credential
        return form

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


def _token_answer(response: httpx.Response) -> tuple[str | None, int]:
    if response.status_code != 200:
        return None, 0
    try:
        body = response.json()
    except ValueError:
        return None, 0
    token = body.get("access_token") if isinstance(body, dict) else None
    lifetime = body.get("expires_in") if isinstance(body, dict) else None
    if not isinstance(token, str) or not token:
        return None, 0
    return token, lifetime if isinstance(lifetime, int) and lifetime > 0 else 0


_auths: dict[tuple[object, ...], GraphAuth] = {}
_auths_lock = threading.Lock()


def get_graph_auth(settings: Settings) -> GraphAuth:
    """The process-wide ``GraphAuth`` for these settings, built on first use, so the worker's mailer, the inbox reader
    and the dev route share one token. ``MailerNotConfiguredError`` when a key is missing or the certificate cannot be
    read."""
    secret = settings.azure_client_secret.get_secret_value() if settings.azure_client_secret else None
    path = settings.azure_certificate_path
    if not settings.azure_tenant_id or not settings.azure_client_id or not (secret or path):
        raise MailerNotConfiguredError(NOT_CONFIGURED)
    cache_key = (settings.azure_tenant_id, settings.azure_client_id, secret, path, settings.azure_timeout_seconds)
    with _auths_lock:
        auth = _auths.get(cache_key)
        if auth is None:
            credential = secret if secret else load_certificate(path)
            auth = GraphAuth(
                settings.azure_tenant_id, settings.azure_client_id, credential, settings.azure_timeout_seconds
            )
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
    """Meets the ``Mailer`` protocol. Builds nothing at construction: a missing key surfaces on the first send as
    ``MailerNotConfiguredError``. Only that and ``MailSendError`` ever leave ``send`` (B31: anything else would mark the
    email ``unknown``). ``auth`` and ``transport`` are for tests."""

    settings: Settings = field(repr=False)
    auth: GraphAuth | None = None
    transport: httpx.BaseTransport | None = None

    def send(self, email: OutgoingEmail) -> str:
        mailbox = self.settings.azure_mailbox
        if not mailbox:
            raise MailerNotConfiguredError(NOT_CONFIGURED)
        auth = self.auth or get_graph_auth(self.settings)
        msg = build_message(email, self.settings.mail_from_name, mailbox)
        body = base64.b64encode(msg.as_bytes(policy=SMTP_POLICY))
        addresses = [*email.to, *email.cc]
        failure = self._post(auth, mailbox, body)
        if failure is not None:
            logger.warning(
                "graph_send_failed",
                extra={
                    "message_id": email.message_id,
                    "stage": failure.stage,
                    "code": failure.code,
                    "temporary": failure.temporary,
                    "error": failure.error_class,
                    **recipient_summary(addresses),
                },
            )
            raise failure  # outside any except block: no request or response in its context
        logger.info(
            "sent email %s to %d recipient(s)",
            email.message_id,
            len(addresses),
            extra={"subject": email.subject, "message_id": email.message_id, **recipient_summary(addresses)},
        )
        return email.message_id  # G1: Graph answers 202 with no id of its own

    def _post(self, auth: GraphAuth, mailbox: str, body: bytes) -> MailSendError | None:
        try:
            with GraphClient(auth, mailbox, self.settings.azure_timeout_seconds, self.transport) as client:
                response = client.request("POST", "/sendMail", content=body, headers={"Content-Type": "text/plain"})
        except GraphAuthError as exc:
            if exc.kind == "unreachable":
                return MailSendError("connect", None, True, type(exc).__name__)
            return MailSendError("login", exc.status, False, type(exc).__name__)
        except httpx.TransportError as exc:
            return _transport_failure(exc)
        return None if response.is_success else _status_failure(response.status_code)


# --- Reading (§6.4) ------------------------------------------------------------------------------------------------

FIRST_READ_DAYS = 30  # B10: no bookmark → the last 30 days
PAGE_SIZE = 50
_DELTA_HEADERS = {"Prefer": f"{IMMUTABLE_IDS}, odata.maxpagesize={PAGE_SIZE}"}
GRAPH_ORIGIN = "https://graph.microsoft.com/"
# G7: the bookmark no longer works (410 Gone, or one of these codes) → start again with a 30-day read.
RESYNC_CODES = {"syncStateNotFound", "syncStateInvalid", "resyncRequired"}
T = TypeVar("T")


class GraphRequestError(Exception):
    """An answer that is not an outage (a wrong folder name, a bad request): that folder's or message's failure. The
    text holds the HTTP status and Graph's error code only."""

    def __init__(self, status: int, code: str | None) -> None:
        self.status = status
        self.code = code
        super().__init__(f"Graph answered HTTP {status}" + (f" ({code})" if code else ""))


class _Resync(Exception):
    """Internal: the stored bookmark is no longer valid."""


def _error_code(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    error = body.get("error") if isinstance(body, dict) else None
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
    code = _error_code(response)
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
            lines.append(f"{name}: {value.replace(chr(13), ' ').replace(chr(10), ' ')}")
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

    def _call(self, fn: Callable[[], T]) -> T:
        try:
            return fn()
        except GraphAuthError:
            error = InboxUnavailable("GraphAuthError")
        except httpx.TransportError as exc:  # every one: connection, timeouts, protocol and read errors
            error = InboxUnavailable(type(exc).__name__)
        raise error  # outside the except block: no request (it holds the token) in the context

    def _page(self, folder: str, url: str | None) -> tuple[dict[str, Any], str]:
        """One delta page and the URL that re-reads it."""
        if url is None:
            since = (clock.utcnow() - timedelta(days=FIRST_READ_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
            params = {"$select": "id,internetMessageHeaders", "$filter": f"receivedDateTime ge {since}"}
            path = f"/mailFolders/{quote(folder, safe='')}/messages/delta"
            response = self._call(lambda: self._client.request("GET", path, params=params, headers=_DELTA_HEADERS))
        else:
            response = self._call(lambda: self._client.request("GET", url, headers=_DELTA_HEADERS))
        _check(response)
        body = response.json()
        if not isinstance(body, dict):
            raise GraphRequestError(response.status_code, "notAnObject")
        return body, str(response.request.url)

    def new_messages(self, folder: str, cursor: str | None, limit: int) -> Batch:
        # Only Graph's own links are followed; anything else is treated as no bookmark.
        start = cursor if cursor is not None and cursor.startswith(GRAPH_ORIGIN) else None
        for url in (start, None) if start else (None,):  # an invalid bookmark → once more with a 30-day read (B10)
            try:
                return self._round(folder, url, limit)
            except _Resync:
                continue
        raise GraphRequestError(410, "resyncRequired")

    def _round(self, folder: str, url: str | None, limit: int) -> Batch:
        messages: list[NewMessage] = []
        while True:
            body, page_url = self._page(folder, url)
            next_link, delta_link = body.get("@odata.nextLink"), body.get("@odata.deltaLink")
            after_page = next_link or delta_link
            items = [v for v in body.get("value") or () if isinstance(v, dict) and "@removed" not in v and v.get("id")]
            for index, item in enumerate(items):
                if len(messages) == limit:  # stop mid-page: the rest of this page is read next time
                    return Batch(messages, messages[-1].cursor_after)
                ref = str(item["id"])
                if isinstance(item.get("internetMessageHeaders"), list):
                    self._headers[ref] = header_bytes(item["internetMessageHeaders"])
                last = index == len(items) - 1
                messages.append(NewMessage(ref, after_page if last else page_url, None, None))
            if not next_link or len(messages) == limit:
                return Batch(messages, after_page if after_page else (messages[-1].cursor_after if messages else url))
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
        return header_bytes(response.json().get("internetMessageHeaders") or [])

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


def open_graph_source(settings: Settings) -> GraphSource:
    """For ``get_inbox_source``. ``ConfigMissing`` naming the keys when the app registration is not configured."""
    try:
        auth = get_graph_auth(settings)
    except MailerNotConfiguredError:
        auth = None
    if auth is None:  # raised here, outside the except block
        raise ConfigMissing("AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET or AZURE_CERTIFICATE_PATH")
    return GraphSource(GraphClient(auth, settings.azure_mailbox or "", settings.azure_timeout_seconds))
