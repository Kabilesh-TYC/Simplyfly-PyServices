import json
import logging
import re
import smtplib
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

import pytest
from fakes import mail_account
from fastapi.testclient import TestClient

from pyservices.core.config import Settings
from pyservices.core.mail_accounts import MailChoice
from pyservices.main import create_app
from pyservices.modules.onboarding.dev_router import mail_choice, onboarding_settings, submission_store
from pyservices.modules.onboarding.dev_submissions import SubmissionStore
from pyservices.modules.onboarding.emails import SUBJECT
from pyservices.modules.onboarding.samples import SAMPLE
from pyservices.modules.onboarding.settings import OnboardingSettings

URL = "/api/v1/onboarding/test-email"
KEY = "test-dev-key-123"
PASSWORD = "wxyz abcd efgh ijkl"
BODY = {"variant": "link", "to": ["a@example.com"]}


FILE = MailChoice("file")
NOT_SET_UP = MailChoice("not_set_up", reason="no provider in use")


def gmail(address: str = "sender@simplyfly.test") -> MailChoice:
    """The Gmail account in use (B111)."""
    account = mail_account(address=address, secret=PASSWORD)
    return MailChoice("account", provider="gmail", address=address, account=account)


def make_client(tmp_path: Path, choice: MailChoice = FILE, **settings) -> TestClient:
    values = {"environment": "development", "dev_api_key": KEY, "mail_file_dir": tmp_path / "mail", **settings}
    # _env_file=None and the dependency overrides: never read the developer's .env or a database in tests.
    app = create_app(Settings(_env_file=None, **values))
    app.dependency_overrides[mail_choice] = lambda: choice
    app.dependency_overrides[onboarding_settings] = lambda: OnboardingSettings(_env_file=None)
    # Never write tokens/submissions into the real PyServices/out/.
    app.dependency_overrides[submission_store] = lambda: SubmissionStore(root=tmp_path / "test-submissions")
    return TestClient(app)


@pytest.fixture(autouse=True)
def _keep_caplog(monkeypatch):
    # create_app's setup_logging() replaces the root handlers, which would detach caplog and make
    # the "password never logged" assertions pass vacuously.
    monkeypatch.setattr("pyservices.main.setup_logging", lambda *args, **kwargs: None)


@pytest.fixture
def client(tmp_path):
    return make_client(tmp_path)


def post(client: TestClient, body=None, key: str | None = KEY):
    headers = {"X-Dev-Key": key} if key is not None else {}
    return client.post(URL, json=BODY if body is None else body, headers=headers)


# --- Mounting -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [{"environment": "production"}, {"environment": "staging"}, {"dev_api_key": None}, {"dev_api_key": "  "}],
    ids=["production", "staging", "no-key", "blank-key"],
)
def test_dev_route_absent_unless_development_with_key(tmp_path, settings):
    client = make_client(tmp_path, **settings)
    assert post(client).status_code == 404
    assert URL not in client.app.openapi()["paths"]  # built directly; works even when /openapi.json is off


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_docs_disabled_outside_development(tmp_path, environment):
    client = make_client(tmp_path, environment=environment)
    for path in ("/api/v1/docs", "/api/v1/openapi.json", "/docs", "/openapi.json", "/redoc"):
        assert client.get(path).status_code == 404, path
    assert client.get("/api/v1/health").status_code == 503  # §5.1: no database in this test


def test_docs_and_schema_in_development(client):
    assert client.get("/api/v1/docs").status_code == 200
    schema = client.get("/api/v1/openapi.json").json()
    assert URL in schema["paths"]
    assert schema["components"]["securitySchemes"]["DevKey"] == {
        "type": "apiKey",
        "in": "header",
        "name": "X-Dev-Key",
        "description": "Development-only key (DEV_API_KEY).",
    }
    assert {"DevKey": []} in schema["paths"][URL]["post"]["security"]
    assert client.get("/redoc").status_code == 404


def test_docs_in_development_without_key_hide_dev_route(tmp_path):
    client = make_client(tmp_path, dev_api_key=None)
    assert URL not in client.get("/api/v1/openapi.json").json()["paths"]


def test_startup_logs_dev_route_state_without_key(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="pyservices.main"):
        make_client(tmp_path)
        make_client(tmp_path, environment="production")
    messages = [r.getMessage() for r in caplog.records if r.name == "pyservices.main"]
    assert "dev routes mounted for: onboarding" in messages
    assert "dev routes not mounted (ENVIRONMENT=production)" in messages
    assert KEY not in caplog.text


# --- Key check ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "key", [None, "", "wrong", KEY + "x", KEY.upper()], ids=["missing", "empty", "wrong", "longer", "case"]
)
def test_bad_dev_key_is_403(client, key):
    response = post(client, key=key)
    assert response.status_code == 403
    assert response.json() == {"error": "invalid dev key"}
    assert response.headers["content-type"] == "application/json; charset=utf-8"


def test_bad_key_checked_before_body_validation(client):
    response = post(client, body={"variant": "nope"}, key="wrong")
    assert response.status_code == 403


# --- Validation ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"variant": "link", "to": []},
        {"variant": "link"},
        {"variant": "link", "to": [f"u{i}@example.com" for i in range(6)]},
        {"variant": "link", "to": ["not-an-email"]},
        {"variant": "link", "to": ["a@b"]},
        {"variant": "link", "to": ["x@example.com,y@example.com"]},
        {"variant": "link", "to": ["A@Example.com", "a@example.COM"]},
        {"variant": "pdf", "to": ["a@example.com"]},
        {"variant": "link", "to": ["a@example.com"], "cc": ["b@example.com"]},
        {"variant": "link", "to": ["a@example.com"], "icao_code": "VO1"},
        {"variant": "link", "to": ["a@example.com"], "airport_name": "  "},
    ],
    ids=[
        "empty-to",
        "no-to",
        "six",
        "invalid",
        "no-tld",
        "list-in-one",
        "duplicate-case",
        "variant",
        "extra-field",
        "icao",
        "blank-airport",
    ],
)
def test_invalid_body_is_422(client, body):
    response = post(client, body=body)
    assert response.status_code == 422, response.text


# --- Sending ------------------------------------------------------------------------------------


@pytest.mark.parametrize("variant", ["link", "form", "reply"])
def test_file_backend_success(client, variant):
    response = post(
        client,
        body={
            "variant": variant,
            "to": ["a@example.com", "b@example.org"],
            "airport_name": "Test Airport",
            "icao_code": "vabb",
            "recipient_name": "Ms. Director",
        },
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {
        "message_id",
        "backend",
        "variant",
        "recipients",
        "subject",
        "size_bytes",
        "eml_path",
        "token",
        "form_action_url",
        "reply_to",
    }
    assert data["backend"] == "file"
    assert data["variant"] == variant
    assert data["recipients"] == ["a@example.com", "b@example.org"]
    assert data["subject"] == "[TEST] " + SUBJECT
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert 10_000 < data["size_bytes"] < 90_000

    path = Path(data["eml_path"])
    assert path.is_file()
    msg = message_from_bytes(path.read_bytes(), policy=default_policy)
    assert msg["Message-ID"] == data["message_id"]
    assert msg["Subject"] == data["subject"]
    assert msg["To"] == "a@example.com, b@example.org"
    html = msg.get_content()
    assert "Test Airport (VABB)" in html and "Dear Ms. Director," in html
    if variant != "reply":  # the reply variant links only to the reply address
        assert SAMPLE["form_url"] in html  # links point to the sample hosted-form URL
    assert msg["From"].addresses[0].addr_spec == "no-reply@localhost"
    if variant == "reply":
        assert re.fullmatch(r"[0-9a-f]{20}", data["token"])
        assert data["reply_to"] == msg["Reply-To"] == f"no-reply+onb-{data['token']}@localhost"
    else:
        assert data["reply_to"] is None
        assert msg["Reply-To"] is None
        assert (data["token"] is None) == (variant == "link")  # form keeps its capture token


def smtp_client(tmp_path, **settings) -> TestClient:
    return make_client(tmp_path, gmail(), **settings)


def test_smtp_backend_success(tmp_path, fake_smtp, caplog):
    client = smtp_client(tmp_path)
    with caplog.at_level(logging.DEBUG):
        response = post(client)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["backend"] == "gmail"
    assert data["eml_path"] is None
    [conn] = fake_smtp.instances
    assert conn.login_args == ("sender@simplyfly.test", PASSWORD)
    [msg] = conn.sent
    assert msg["Message-ID"] == data["message_id"]
    assert msg["Subject"].startswith("[TEST] ")
    assert "sent email" in caplog.text  # logs were captured, so the checks below are meaningful
    assert PASSWORD not in response.text
    assert PASSWORD not in caplog.text
    assert "<!DOCTYPE" not in caplog.text  # no HTML body in logs


def test_smtp_failure_is_502(tmp_path, fake_smtp, caplog):
    # One attempt (B9): a 4xx reply to the message data is a 502 at once; the text is stage, code and class only.
    fake_smtp.replies["data"] = 421
    with caplog.at_level(logging.DEBUG):
        response = post(smtp_client(tmp_path))

    assert response.status_code == 502
    assert len(fake_smtp.instances) == 1
    assert "smtp_send_failed" in caplog.text  # logs were captured
    body = response.json()
    assert set(body) == {"error"}
    assert body["error"] == "send data failed (temporary, code 421, SMTPDataError)"
    assert "Traceback" not in response.text
    assert PASSWORD not in response.text and PASSWORD not in caplog.text


def test_smtp_auth_failure_is_502(tmp_path, fake_smtp, caplog):
    fake_smtp.login_error = smtplib.SMTPAuthenticationError(535, b"Username and Password not accepted")
    with caplog.at_level(logging.DEBUG):
        response = post(smtp_client(tmp_path))
    assert response.status_code == 502
    assert response.json()["error"] == "send login failed (permanent, code 535, SMTPAuthenticationError)"
    assert "not accepted" not in response.text and "not accepted" not in caplog.text  # no server text
    assert PASSWORD not in response.text and PASSWORD not in caplog.text


def test_message_id_is_generated_as_queued_emails(client):
    data = post(client).json()
    assert re.fullmatch(r"<[0-9a-f]{32}@pyservices\.simplyfly>", data["message_id"])


def test_mail_not_set_up_is_503(tmp_path, fake_smtp):
    client = make_client(tmp_path, NOT_SET_UP)
    response = post(client)
    assert response.status_code == 503
    assert response.json()["error"].startswith("mail backend not configured: ")
    assert fake_smtp.instances == []


# --- Reply variant ------------------------------------------------------------------------------


def test_reply_variant_uses_plus_address_of_the_account_in_use(tmp_path, fake_smtp):
    client = make_client(tmp_path, gmail("postsmtp23@gmail.com"))
    response = post(client, body={"variant": "reply", "to": ["a@example.com"], "airport_name": "Test Airport"})
    assert response.status_code == 200, response.text
    data = response.json()
    token = data["token"]
    assert re.fullmatch(r"[0-9a-f]{20}", token)
    assert data["reply_to"] == f"postsmtp23+onb-{token}@gmail.com"
    assert data["form_action_url"] is None

    [msg] = fake_smtp.instances[0].sent
    assert msg["Reply-To"] == data["reply_to"]
    assert msg["From"].addresses[0].addr_spec == "postsmtp23@gmail.com"  # From stays the plain sender
    html = msg.get_content()
    assert f"mailto:{data['reply_to']}?subject=Re%3A%20" in html
    assert "<form" not in html and "<input" not in html

    record = json.loads((tmp_path / "test-submissions" / "tokens.json").read_text(encoding="utf-8"))[token]
    assert record["variant"] == "reply"
    assert record["recipients"] == ["a@example.com"]
    assert record["airport_name"] == "Test Airport"
    assert record["reply_to"] == data["reply_to"]


def test_reply_tokens_differ_per_email(tmp_path):
    client = make_client(tmp_path)
    first, second = (post(client, body={"variant": "reply", "to": ["a@example.com"]}).json() for _ in range(2))
    assert first["token"] != second["token"] and first["reply_to"] != second["reply_to"]


def test_reply_variant_over_smtp_sets_reply_to(tmp_path, fake_smtp):
    response = post(smtp_client(tmp_path), body={"variant": "reply", "to": ["a@example.com"]})
    assert response.status_code == 200, response.text
    [conn] = fake_smtp.instances
    [msg] = conn.sent
    assert msg["From"].addresses[0].addr_spec == "sender@simplyfly.test"
    assert msg["Reply-To"] == response.json()["reply_to"]
    assert msg["Reply-To"].startswith("sender+onb-") and msg["Reply-To"].endswith("@simplyfly.test")


def test_reply_variant_without_mail_set_up_is_503(tmp_path, fake_smtp):
    client = make_client(tmp_path, NOT_SET_UP)
    response = post(client, body={"variant": "reply", "to": ["a@example.com"]})
    assert response.status_code == 503
    assert "mail is not set up (no provider in use)" in response.json()["error"]
    assert not (tmp_path / "test-submissions" / "tokens.json").exists()


def test_microsoft_account_success(tmp_path, monkeypatch):
    """``backend="microsoft"`` (B111); the reply address is built on the Microsoft mailbox."""
    sent = []

    def send(self, email):
        sent.append(email)
        return email.message_id

    monkeypatch.setattr("pyservices.core.graph.GraphMailer.send", send)
    account = mail_account("microsoft", address="desk@simplyfly.test", tenant_id="t", client_id="c")
    choice = MailChoice("account", provider="microsoft", address=account.address, account=account)
    response = post(make_client(tmp_path, choice), {**BODY, "variant": "reply"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["backend"] == "microsoft"
    assert data["reply_to"] == f"desk+onb-{data['token']}@simplyfly.test"
    assert [email.message_id for email in sent] == [data["message_id"]]
