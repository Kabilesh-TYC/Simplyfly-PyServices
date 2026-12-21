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
from dataclasses import dataclass, field
from email.policy import SMTP as SMTP_POLICY
from pathlib import Path
from typing import Literal
from urllib.parse import quote

import httpx
import jwt
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from pyservices.core.config import Settings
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

    def request(self, method: str, url: str, **kwargs: object) -> httpx.Response:
        headers = {"Authorization": f"Bearer {self.auth.token()}", "Prefer": IMMUTABLE_IDS}
        headers.update(kwargs.pop("headers", None) or {})  # type: ignore[arg-type]
        response = self._http.request(method, url, headers=headers, **kwargs)  # type: ignore[arg-type]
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
