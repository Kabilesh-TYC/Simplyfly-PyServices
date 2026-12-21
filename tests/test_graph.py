"""Microsoft Graph sending (PRD Graph mail §5, §11.3, B108, B109): the token (secret and certificate), its cache, the
MIME posted to ``sendMail``, every failure row of §5.3, and no secret in an exception or a log record. Offline:
every request goes to an ``httpx.MockTransport``."""

import base64
import datetime as dt
import json
import logging
from email import message_from_bytes
from email.policy import default as default_policy
from email.utils import parseaddr
from urllib.parse import parse_qs

import httpx
import jwt
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from pyservices.core import graph
from pyservices.core.config import Settings, check_settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.graph import (
    GraphAuth,
    GraphAuthError,
    GraphClient,
    GraphMailer,
    GraphRequestError,
    GraphSource,
    get_graph_auth,
    load_certificate,
)
from pyservices.core.inbox import OVER_SIZE, InboxUnavailable, get_inbox_source
from pyservices.core.mailer import MailerNotConfiguredError, MailSendError, OutgoingEmail, get_mailer

SECRET = "client-secret-value-never-shown"
TOKEN = "eyJ0eXAi.token-value-never-shown"
MAILBOX = "desk@simplyfly.test"
TENANT = "tenant-id"
CLIENT = "client-id"
EMAIL = OutgoingEmail(
    to=["one@airport.test"],
    cc=["cc@Example.test"],
    subject="Partnering in India’s Aviation Boom",
    html="<p>Hello</p>",
    text="Hello",
    message_id="<0123456789abcdef@pyservices.simplyfly>",
    reply_to="desk+onb-abc@simplyfly.test",
)


@pytest.fixture(autouse=True)
def _fresh_auth_cache():
    graph._auths.clear()
    yield
    graph._auths.clear()


def _settings(**overrides) -> Settings:
    values = {
        "mail_backend": "graph",
        "azure_tenant_id": TENANT,
        "azure_client_id": CLIENT,
        "azure_client_secret": SECRET,
        "azure_mailbox": MAILBOX,
        "mail_from_address": "gmail-sender@gmail.test",
        "smtp_username": "gmail-sender@gmail.test",
    }
    return Settings(_env_file=None, **(values | overrides))


class Recorder:
    """A mock transport: answers the token endpoint with ``token`` and ``sendMail`` with ``send``; records requests."""

    def __init__(self, send=None, token=None) -> None:
        self.requests: list[httpx.Request] = []
        self.send = send or (lambda request: httpx.Response(202))
        self.token = token or (lambda request: httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3599}))
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.token(request) if request.url.host == "login.microsoftonline.com" else self.send(request)

    def of(self, host: str) -> list[httpx.Request]:
        return [r for r in self.requests if r.url.host == host]


def _mailer(recorder: Recorder, settings: Settings | None = None) -> GraphMailer:
    settings = settings or _settings()
    auth = GraphAuth(TENANT, CLIENT, SECRET, 5, transport=recorder.transport)
    return GraphMailer(settings, auth=auth, transport=recorder.transport)


# --- Settings ------------------------------------------------------------------------------------------------------


def test_graph_mode_uses_the_azure_mailbox_for_sending_and_reading():
    settings = _settings()
    assert settings.sender_address == MAILBOX  # MAIL_FROM_ADDRESS stays Gmail's (B109)
    assert settings.mailbox_address == MAILBOX
    assert settings.sender_address_keys == "AZURE_MAILBOX"
    gmail = _settings(mail_backend="smtp")
    assert gmail.sender_address == "gmail-sender@gmail.test"
    assert gmail.mailbox_address == "gmail-sender@gmail.test"


def test_check_settings_refuses_a_secret_and_a_certificate_together(tmp_path):
    with pytest.raises(ValueError, match="AZURE_CLIENT_SECRET and AZURE_CERTIFICATE_PATH") as info:
        check_settings(_settings(azure_certificate_path=tmp_path / "cert.pem"))
    assert SECRET not in str(info.value)
    check_settings(_settings())  # one credential is fine


def test_get_mailer_returns_the_graph_mailer():
    assert isinstance(get_mailer(_settings()), GraphMailer)


def test_get_inbox_source_returns_the_graph_source():
    source = get_inbox_source(_settings())
    assert isinstance(source, GraphSource) and source.received_via == "graph"
    source.close()
    with pytest.raises(ConfigMissing, match="AZURE_TENANT_ID"):
        get_inbox_source(_settings(azure_client_secret=""))


# --- Token ---------------------------------------------------------------------------------------------------------


def test_secret_token_request_and_cache():
    recorder = Recorder()
    auth = GraphAuth(TENANT, CLIENT, SECRET, 5, transport=recorder.transport)
    assert auth.token() == TOKEN
    assert auth.token() == TOKEN  # kept in memory
    (request,) = recorder.requests
    assert str(request.url) == f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
    assert form == {
        "grant_type": "client_credentials",
        "client_id": CLIENT,
        "scope": "https://graph.microsoft.com/.default",
        "client_secret": SECRET,
    }
    assert SECRET not in repr(auth) and TOKEN not in repr(auth)


def test_token_renewed_five_minutes_before_expiry_and_after_forget(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(graph.time, "monotonic", lambda: clock[0])
    recorder = Recorder()
    auth = GraphAuth(TENANT, CLIENT, SECRET, 5, transport=recorder.transport)
    auth.token()
    clock[0] += 3599 - 300 - 1
    auth.token()
    assert len(recorder.requests) == 1
    clock[0] += 1
    auth.token()
    assert len(recorder.requests) == 2
    auth.forget()
    auth.token()
    assert len(recorder.requests) == 3


def _cert_file(tmp_path, key_first: bool = True):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PyServices test")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    path = tmp_path / "graph.pem"
    path.write_bytes(key_pem + cert_pem if key_first else cert_pem + key_pem)
    return path, key, cert


@pytest.mark.parametrize("key_first", [True, False])
def test_certificate_assertion(tmp_path, key_first):
    path, key, cert = _cert_file(tmp_path, key_first)
    recorder = Recorder()
    auth = GraphAuth(TENANT, CLIENT, load_certificate(path), 5, transport=recorder.transport)
    assert auth.token() == TOKEN
    form = {k: v[0] for k, v in parse_qs(recorder.requests[0].content.decode()).items()}
    assert form["client_assertion_type"] == "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    assert "client_secret" not in form
    assertion = form["client_assertion"]
    token_url = f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    claims = jwt.decode(assertion, key.public_key(), algorithms=["RS256"], audience=token_url)
    assert claims["iss"] == claims["sub"] == CLIENT
    assert claims["exp"] - claims["iat"] == 600 and claims["nbf"] == claims["iat"] and claims["jti"]
    thumbprint = base64.urlsafe_b64encode(cert.fingerprint(hashes.SHA256())).rstrip(b"=").decode()
    assert jwt.get_unverified_header(assertion)["x5t#S256"] == thumbprint


def test_unreadable_certificate_names_the_key_only(tmp_path):
    path = tmp_path / "bad.pem"
    path.write_text("-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----\n")
    for candidate in (path, tmp_path / "missing.pem"):
        with pytest.raises(MailerNotConfiguredError, match="AZURE_CERTIFICATE_PATH") as info:
            load_certificate(candidate)
        assert info.value.__context__ is None


@pytest.mark.parametrize(
    ("answer", "kind", "status"),
    [
        (lambda r: (_ for _ in ()).throw(httpx.ConnectError("down", request=r)), "unreachable", None),
        (lambda r: httpx.Response(401, json={"error_description": f"bad {SECRET}"}), "refused", 401),
        (lambda r: httpx.Response(400, text="AADSTS700016 unknown app"), "refused", 400),
        (lambda r: httpx.Response(200, text="not json"), "refused", 200),
        (lambda r: httpx.Response(200, json={"expires_in": 3599}), "refused", 200),
    ],
)
def test_token_failures(answer, kind, status):
    auth = GraphAuth(TENANT, CLIENT, SECRET, 5, transport=Recorder(token=answer).transport)
    with pytest.raises(GraphAuthError) as info:
        auth.token()
    assert (info.value.kind, info.value.status) == (kind, status)
    assert SECRET not in str(info.value) and "AADSTS" not in str(info.value)
    assert info.value.__context__ is None


def test_get_graph_auth_is_shared_and_needs_its_keys(tmp_path):
    settings = _settings()
    assert get_graph_auth(settings) is get_graph_auth(_settings())
    for missing in ("azure_tenant_id", "azure_client_id", "azure_client_secret"):
        with pytest.raises(MailerNotConfiguredError, match="AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_MAILBOX"):
            get_graph_auth(_settings(**{missing: ""}))
    path, _, _ = _cert_file(tmp_path)
    auth = get_graph_auth(_settings(azure_client_secret=None, azure_certificate_path=path))
    assert isinstance(auth._credential, graph.Certificate)


# --- Sending -------------------------------------------------------------------------------------------------------


def test_send_posts_our_mime_from_the_mailbox():
    recorder = Recorder()
    assert _mailer(recorder).send(EMAIL) == EMAIL.message_id
    (request,) = recorder.of("graph.microsoft.com")
    assert request.method == "POST"
    assert str(request.url) == f"https://graph.microsoft.com/v1.0/users/{MAILBOX}/sendMail"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["Prefer"] == 'IdType="ImmutableId"'
    assert request.headers["Content-Type"] == "text/plain"
    msg = message_from_bytes(base64.b64decode(request.content), policy=default_policy)
    assert parseaddr(msg["From"]) == ("SIMPLYFLY.AERO", MAILBOX)  # not the Gmail MAIL_FROM_ADDRESS
    assert msg["Message-ID"] == EMAIL.message_id
    assert msg["Reply-To"] == EMAIL.reply_to
    assert msg["To"] == "one@airport.test" and msg["Cc"] == "cc@Example.test"
    assert msg.get_body(("plain",)).get_content().strip() == "Hello"


def test_send_needs_a_mailbox():
    with pytest.raises(MailerNotConfiguredError, match="AZURE_MAILBOX"):
        _mailer(Recorder(), _settings(azure_mailbox="")).send(EMAIL)


def test_send_without_keys_is_not_configured():
    with pytest.raises(MailerNotConfiguredError):
        GraphMailer(_settings(azure_client_secret="")).send(EMAIL)


def _raise(exc_class):
    def answer(request):
        raise exc_class("boom", request=request)

    return answer


@pytest.mark.parametrize(
    ("send", "stage", "code", "temporary", "error_class"),
    [
        (_raise(httpx.ConnectError), "connect", None, True, "ConnectError"),
        (_raise(httpx.ConnectTimeout), "connect", None, True, "ConnectTimeout"),
        (_raise(httpx.PoolTimeout), "connect", None, True, "PoolTimeout"),
        (lambda r: httpx.Response(401), "login", 401, False, "HTTP401"),
        (lambda r: httpx.Response(403, text=f"no access to {MAILBOX}"), "login", 403, False, "HTTP403"),
        (lambda r: httpx.Response(404), "login", 404, False, "HTTP404"),
        (lambda r: httpx.Response(429, headers={"Retry-After": "30"}), "connect", 429, True, "HTTP429"),
        (lambda r: httpx.Response(503), "connect", 503, True, "HTTP503"),
        (lambda r: httpx.Response(400), "data", 400, False, "HTTP400"),
        (lambda r: httpx.Response(413), "data", 413, False, "HTTP413"),
        (lambda r: httpx.Response(500), "data", None, True, "HTTP500"),
        (lambda r: httpx.Response(502), "data", None, True, "HTTP502"),
        (lambda r: httpx.Response(504), "data", None, True, "HTTP504"),
        (_raise(httpx.ReadTimeout), "data", None, True, "ReadTimeout"),
        (_raise(httpx.WriteTimeout), "data", None, True, "WriteTimeout"),
        (_raise(httpx.RemoteProtocolError), "data", None, True, "RemoteProtocolError"),
        (_raise(httpx.ReadError), "data", None, True, "ReadError"),
    ],
)
def test_send_failures(send, stage, code, temporary, error_class, caplog):
    mailer = _mailer(Recorder(send=send))
    with caplog.at_level(logging.WARNING), pytest.raises(MailSendError) as info:
        mailer.send(EMAIL)
    error = info.value
    assert (error.stage, error.code, error.temporary, error.error_class) == (stage, code, temporary, error_class)
    assert error.__context__ is None
    (record,) = [r for r in caplog.records if r.msg == "graph_send_failed"]
    assert record.recipient_count == 2 and record.recipient_domains == ["airport.test", "example.test"]
    logged = json.dumps([r.__dict__ for r in caplog.records], default=str)
    for secret in (SECRET, TOKEN, MAILBOX, "one@airport.test"):
        assert secret not in logged and secret not in str(error)


@pytest.mark.parametrize(
    ("token", "stage", "code", "temporary"),
    [
        (_raise(httpx.ConnectError), "connect", None, True),
        (lambda r: httpx.Response(401), "login", 401, False),
    ],
)
def test_token_failure_while_sending_is_a_send_error(token, stage, code, temporary):
    """A ``GraphAuthError`` never leaves ``send`` (B31: the sender would mark the email ``unknown``)."""
    recorder = Recorder(token=token)
    with pytest.raises(MailSendError) as info:
        _mailer(recorder).send(EMAIL)
    assert (info.value.stage, info.value.code, info.value.temporary) == (stage, code, temporary)
    assert info.value.error_class == "GraphAuthError"
    assert recorder.of("graph.microsoft.com") == []


def test_a_401_forgets_the_token():
    answers = iter([httpx.Response(401), httpx.Response(202)])
    recorder = Recorder(send=lambda r: next(answers))
    mailer = _mailer(recorder)
    with pytest.raises(MailSendError):
        mailer.send(EMAIL)
    mailer.send(EMAIL)
    assert len(recorder.of("login.microsoftonline.com")) == 2


def test_success_log_has_no_addresses(caplog):
    with caplog.at_level(logging.INFO):
        _mailer(Recorder()).send(EMAIL)
    logged = json.dumps([r.__dict__ for r in caplog.records], default=str)
    assert "sent email" in logged
    for secret in (SECRET, TOKEN, MAILBOX, "one@airport.test", "Hello"):
        assert secret not in logged


# --- Reading (§6.4) ------------------------------------------------------------------------------------------------

BASE = f"https://graph.microsoft.com/v1.0/users/{MAILBOX}"
NEXT = f"{BASE}/mailFolders/inbox/messages/delta?$skiptoken=page2"
DELTA = f"{BASE}/mailFolders/inbox/messages/delta?$deltatoken=round-end"
HEADERS = [{"name": "Message-ID", "value": "<a@x>"}, {"name": "Subject", "value": "line one\r\n line two"}]


def page(*ids, next_link=None, delta_link=None, removed=(), headers=True):
    value = [{"id": i, **({"internetMessageHeaders": HEADERS} if headers else {})} for i in ids]
    value += [{"id": i, "@removed": {"reason": "deleted"}} for i in removed]
    body = {"value": value}
    if next_link:
        body["@odata.nextLink"] = next_link
    if delta_link:
        body["@odata.deltaLink"] = delta_link
    return httpx.Response(200, json=body)


class Graph:
    """Answers Graph requests in order from ``answers`` (callables or responses); records every request."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []
        self.transport = httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "login.microsoftonline.com":
            return httpx.Response(200, json={"access_token": TOKEN, "expires_in": 3599})
        self.requests.append(request)
        answer = self.answers.pop(0)
        return answer(request) if callable(answer) else answer

    def source(self) -> GraphSource:
        auth = GraphAuth(TENANT, CLIENT, SECRET, 5, transport=self.transport)
        return GraphSource(GraphClient(auth, MAILBOX, 5, transport=self.transport))


def test_first_read_asks_for_30_days_with_headers():
    graph_ = Graph(page("m1", delta_link=DELTA))
    batch = graph_.source().new_messages("inbox", None, 500)
    (request,) = graph_.requests
    assert request.url.path == f"/v1.0/users/{MAILBOX}/mailFolders/inbox/messages/delta"
    assert request.url.params["$select"] == "id,internetMessageHeaders"
    assert request.url.params["$filter"].startswith("receivedDateTime ge 20")
    assert request.headers["Prefer"] == 'IdType="ImmutableId", odata.maxpagesize=50'
    assert [m.ref for m in batch.messages] == ["m1"] and batch.end_cursor == DELTA
    assert batch.messages[0].imap_uid is None and batch.messages[0].imap_uidvalidity is None


def test_paging_and_bookmarks():
    graph_ = Graph(page("m1", "m2", next_link=NEXT, removed=["gone"]), page("m3", delta_link=DELTA))
    batch = graph_.source().new_messages("inbox", None, 500)
    first_page = str(graph_.requests[0].url)
    assert [(m.ref, m.cursor_after) for m in batch.messages] == [("m1", first_page), ("m2", NEXT), ("m3", DELTA)]
    assert batch.end_cursor == DELTA
    assert str(graph_.requests[1].url) == NEXT


def test_limit_mid_page_rereads_that_page():
    graph_ = Graph(page("m1", "m2", next_link=NEXT))
    batch = graph_.source().new_messages("inbox", DELTA, 1)
    assert str(graph_.requests[0].url) == DELTA
    assert [m.ref for m in batch.messages] == ["m1"] and batch.end_cursor == DELTA


def test_limit_at_the_end_of_a_page_continues_from_the_next_link():
    graph_ = Graph(page("m1", "m2", next_link=NEXT))
    batch = graph_.source().new_messages("inbox", DELTA, 2)
    assert batch.end_cursor == NEXT and len(graph_.requests) == 1


def test_nothing_new_keeps_the_new_delta_link():
    graph_ = Graph(page(delta_link=DELTA + "2"))
    batch = graph_.source().new_messages("inbox", DELTA, 500)
    assert batch.messages == [] and batch.end_cursor == DELTA + "2"


def test_a_foreign_cursor_is_ignored():
    graph_ = Graph(page(delta_link=DELTA))
    graph_.source().new_messages("inbox", "https://evil.example/steal", 500)
    assert graph_.requests[0].url.host == "graph.microsoft.com"
    assert graph_.requests[0].url.path.endswith("/mailFolders/inbox/messages/delta")


@pytest.mark.parametrize(
    "invalid",
    [httpx.Response(410), httpx.Response(400, json={"error": {"code": "syncStateNotFound"}})],
)
def test_an_invalid_bookmark_restarts_once_with_a_30_day_read(invalid):
    graph_ = Graph(invalid, page("m1", delta_link=DELTA))
    batch = graph_.source().new_messages("inbox", DELTA, 500)
    assert "$filter" in graph_.requests[1].url.params and batch.end_cursor == DELTA
    again = Graph(httpx.Response(410), httpx.Response(410))
    with pytest.raises(GraphRequestError):
        again.source().new_messages("inbox", DELTA, 500)


def test_a_wrong_folder_is_that_folders_failure():
    graph_ = Graph(httpx.Response(404, json={"error": {"code": "ErrorInvalidIdMalformed", "message": MAILBOX}}))
    with pytest.raises(GraphRequestError) as info:
        graph_.source().new_messages("nofolder", None, 500)
    assert info.value.status == 404 and MAILBOX not in str(info.value)


@pytest.mark.parametrize(
    ("answer", "error_class"),
    [
        (httpx.Response(429), "HTTP429"),
        (httpx.Response(503), "HTTP503"),
        (httpx.Response(500), "HTTP500"),
        (httpx.Response(401), "HTTP401"),
        (httpx.Response(403), "HTTP403"),
        (_raise(httpx.ConnectTimeout), "ConnectTimeout"),
        (_raise(httpx.ReadTimeout), "ReadTimeout"),
        (_raise(httpx.RemoteProtocolError), "RemoteProtocolError"),
    ],
)
def test_outages_are_inbox_unavailable(answer, error_class):
    with pytest.raises(InboxUnavailable) as info:
        Graph(answer).source().new_messages("inbox", DELTA, 500)
    assert info.value.error_class == error_class
    assert info.value.__context__ is None


def test_a_sign_in_failure_is_an_outage():
    graph_ = Graph()
    auth = GraphAuth(TENANT, CLIENT, SECRET, 5, transport=Recorder(token=lambda r: httpx.Response(401)).transport)
    source = GraphSource(GraphClient(auth, MAILBOX, 5, transport=graph_.transport))
    with pytest.raises(InboxUnavailable) as info:
        source.new_messages("inbox", None, 500)
    assert info.value.error_class == "GraphAuthError"


def test_headers_come_from_the_delta_call():
    graph_ = Graph(page("m1", delta_link=DELTA))
    source = graph_.source()
    source.new_messages("inbox", None, 500)
    data = source.fetch_headers("inbox", "m1")
    assert len(graph_.requests) == 1  # no extra request
    assert data == b"Message-ID: <a@x>\r\nSubject: line one   line two\r\n\r\n"


def test_headers_fetched_when_the_delta_call_had_none():
    graph_ = Graph(
        page("m1", delta_link=DELTA, headers=False),
        httpx.Response(200, json={"internetMessageHeaders": HEADERS}),
        httpx.Response(404),
    )
    source = graph_.source()
    source.new_messages("inbox", None, 500)
    assert source.fetch_headers("inbox", "m1").startswith(b"Message-ID: <a@x>")
    request = graph_.requests[1]
    assert request.url.path == f"/v1.0/users/{MAILBOX}/messages/m1"
    assert request.url.params["$select"] == "internetMessageHeaders"
    assert request.headers["Prefer"] == 'IdType="ImmutableId"'
    assert source.fetch_headers("inbox", "m2") is None  # gone


def test_fetch_message_streams_and_stops_over_the_limit():
    answers = (httpx.Response(200, content=b"x" * 100), httpx.Response(200, content=b"x" * 101), httpx.Response(404))
    graph_ = Graph(*answers)
    source = graph_.source()
    assert source.fetch_message("inbox", "m1", 100) == b"x" * 100
    assert source.fetch_message("inbox", "m1", 100) is OVER_SIZE
    assert source.fetch_message("inbox", "m1", 100) is None
    assert graph_.requests[0].url.path == f"/v1.0/users/{MAILBOX}/messages/m1/$value"
    assert all(r.method == "GET" for r in graph_.requests)  # never changes the mailbox


def test_fetch_message_outage():
    with pytest.raises(InboxUnavailable) as info:
        Graph(httpx.Response(503)).source().fetch_message("inbox", "m1", 100)
    assert info.value.error_class == "HTTP503"
