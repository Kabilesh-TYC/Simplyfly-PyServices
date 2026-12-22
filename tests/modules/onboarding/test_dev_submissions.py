import json
import re
from datetime import UTC, datetime, timedelta
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from pyservices.core.config import Settings
from pyservices.core.mail_accounts import MailChoice
from pyservices.main import create_app
from pyservices.modules.onboarding.dev_router import (
    MAX_SUBMISSION_BYTES,
    mail_choice,
    onboarding_settings,
    submission_store,
)
from pyservices.modules.onboarding.dev_submissions import TOKEN_TTL, SubmissionStore
from pyservices.modules.onboarding.questions import QUESTIONNAIRE
from pyservices.modules.onboarding.settings import OnboardingSettings

KEY = "test-dev-key-123"
BASE = "http://localhost:8080"
SEND_URL = "/api/v1/onboarding/test-email"
LIST_URL = "/api/v1/onboarding/test-email/submissions"
EXPECTED = QUESTIONNAIRE.form_field_names


class Clock:
    def __init__(self):
        self.now = datetime(2026, 9, 30, 10, 0, tzinfo=UTC)

    def __call__(self):
        self.now += timedelta(microseconds=1)  # distinct submission timestamps
        return self.now


@pytest.fixture(autouse=True)
def _keep_caplog(monkeypatch):
    monkeypatch.setattr("pyservices.main.setup_logging", lambda *args, **kwargs: None)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(tmp_path, clock):
    return SubmissionStore(root=tmp_path / "test-submissions", clock=clock)


def make_client(tmp_path: Path, store: SubmissionStore, **settings) -> TestClient:
    values = {
        "environment": "development",
        "dev_api_key": KEY,
        "public_base_url": BASE,
        "mail_file_dir": tmp_path / "mail",
        **settings,
    }
    app = create_app(Settings(_env_file=None, **values))
    app.dependency_overrides[onboarding_settings] = lambda: OnboardingSettings(_env_file=None)
    app.dependency_overrides[submission_store] = lambda: store
    app.dependency_overrides[mail_choice] = lambda: MailChoice("file")  # B111: no database
    return TestClient(app)


@pytest.fixture
def client(tmp_path, store):
    return make_client(tmp_path, store)


def send(client: TestClient, variant: str = "form", **extra) -> dict:
    response = client.post(
        SEND_URL, json={"variant": variant, "to": ["a@example.com"], **extra}, headers={"X-Dev-Key": KEY}
    )
    assert response.status_code == 200, response.text
    return response.json()


def capture_path(token: str) -> str:
    return f"{LIST_URL}/{token}"


def saved(store: SubmissionStore, token: str) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((store.root / token).glob("*.json"))]


# --- Tokens -------------------------------------------------------------------------------------


def test_form_variant_issues_token_and_points_form_at_capture_url(client, store):
    data = send(client, airport_name="Test Airport")
    token = data["token"]
    assert token and len(token) >= 32
    assert data["form_action_url"] == f"{BASE}/api/v1/onboarding/test-email/submissions/{token}"

    msg = message_from_bytes(Path(data["eml_path"]).read_bytes(), policy=default_policy)
    [action] = re.findall(r'<form action="([^"]+)"', msg.get_content())
    assert action == data["form_action_url"]

    record = json.loads(store.tokens_file.read_text(encoding="utf-8"))[token]
    assert record["variant"] == "form"
    assert record["recipients"] == ["a@example.com"]
    assert record["airport_name"] == "Test Airport"
    assert datetime.fromisoformat(record["expires_at"]) - datetime.fromisoformat(record["created_at"]) == TOKEN_TTL


def test_link_variant_has_no_token(client, store):
    data = send(client, variant="link")
    assert data["token"] is None
    assert data["form_action_url"] is None
    assert not store.tokens_file.exists()


def test_tokens_survive_a_new_store_instance(client, store):
    token = send(client)["token"]
    # A second store on the same folder, e.g. after a --reload restart (same fake clock: the token is not expired).
    assert SubmissionStore(root=store.root, clock=store.clock).get_token(token) is not None


# --- Capture ------------------------------------------------------------------------------------


def test_multipart_submission_recorded(client, store):
    token = send(client)["token"]
    response = client.post(
        capture_path(token),
        data={
            "slot_request_email_1": "ops@airport.test",
            "ppr_mandatory": "yes",
            "gha_1_name": ["First GHA", "Second GHA"],  # repeated name
            "landing_parking_restrictions": "",
            "not_a_field": "x",
        },
        files={"slot_format_file": ("format.pdf", b"%PDF-1.4 test", "application/pdf")},
        headers={"User-Agent": "TestMail/1.0"},
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert "Submission received (development test)" in response.text
    assert "ops@airport.test" in response.text

    [sub] = saved(store, token)
    assert sub["method"] == "POST"
    assert sub["content_type"].startswith("multipart/form-data; boundary=")
    assert sub["user_agent"] == "TestMail/1.0"
    assert sub["received_at"]
    assert sub["fields"]["slot_request_email_1"] == "ops@airport.test"
    assert sub["fields"]["ppr_mandatory"] == "yes"
    assert sub["fields"]["gha_1_name"] == ["First GHA", "Second GHA"]
    assert sub["fields"]["landing_parking_restrictions"] == ""
    assert sub["fields"]["slot_format_file"] == {
        "filename": "format.pdf",
        "content_type": "application/pdf",
        "size": 13,
    }
    sent = {"slot_request_email_1", "ppr_mandatory", "gha_1_name", "landing_parking_restrictions", "slot_format_file"}
    assert sub["missing"] == [name for name in EXPECTED if name not in sent]
    assert sub["unexpected"] == ["not_a_field"]
    assert not list((store.root / token).glob("*.pdf"))  # the file itself is not stored


def test_urlencoded_submission_recorded(client, store):
    token = send(client)["token"]
    response = client.post(capture_path(token), data={"aocc_1_email": "aocc@airport.test", "aocc_1_phone": "+91 1"})
    assert response.status_code == 200
    [sub] = saved(store, token)
    assert sub["content_type"] == "application/x-www-form-urlencoded"
    assert sub["fields"] == {"aocc_1_email": "aocc@airport.test", "aocc_1_phone": "+91 1"}
    assert sub["unexpected"] == []
    assert "aocc_1_email" not in sub["missing"] and len(sub["missing"]) == len(EXPECTED) - 2


def test_page_escapes_values(client):
    token = send(client)["token"]
    response = client.post(capture_path(token), data={"gha_1_name": "<script>alert(1)</script>"})
    assert "<script>alert(1)</script>" not in response.text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "<script" not in response.text  # the page itself has no JS either


@pytest.mark.parametrize("method", ["post", "get"])
def test_unknown_token_404(client, method):
    send(client)
    response = getattr(client, method)(capture_path("not-a-real-token"))
    assert response.status_code == 404
    assert response.json() == {"error": "unknown or expired test token"}


def test_path_like_token_404(client):
    assert client.get(capture_path("..%2F..%2Ftokens")).status_code == 404


def test_expired_token_404(client, store, clock):
    token = send(client)["token"]
    clock.now += TOKEN_TTL + timedelta(seconds=1)
    assert client.post(capture_path(token), data={"ppr_mandatory": "no"}).status_code == 404
    assert client.get(capture_path(token)).status_code == 404
    assert not (store.root / token).exists()


def test_body_over_5mb_is_413(client, store):
    token = send(client)["token"]
    big = b"x" * (MAX_SUBMISSION_BYTES + 1)
    response = client.post(capture_path(token), files={"slot_format_file": ("big.pdf", big, "application/pdf")})
    assert response.status_code == 413
    assert not (store.root / token).exists()


def test_streamed_body_over_5mb_is_413(client, store):
    token = send(client)["token"]

    def chunks():  # no Content-Length: the cap is enforced while streaming
        for _ in range(6):
            yield b"a=" + b"x" * (1024 * 1024)

    response = client.post(
        capture_path(token), content=chunks(), headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    assert response.status_code == 413
    assert not (store.root / token).exists()


def test_non_form_content_type_is_415(client):
    token = send(client)["token"]
    assert client.post(capture_path(token), json={"ppr_mandatory": "yes"}).status_code == 415


# --- GET page -----------------------------------------------------------------------------------


def test_get_page_before_and_after_submissions(client, store):
    token = send(client, airport_name="Test Airport")["token"]
    page = client.get(capture_path(token))
    assert page.status_code == 200
    assert "No submission received yet for this test email." in page.text
    assert "Test Airport" in page.text

    client.post(capture_path(token), data={"ppr_mandatory": "yes", "gha_1_name": "Older"})
    client.post(capture_path(token), data={"ppr_mandatory": "no", "gha_1_name": "Newer"})
    page = client.get(capture_path(token)).text
    assert "No submission received yet" not in page
    assert page.index("Newer") < page.index("Older")  # newest first
    assert len(saved(store, token)) == 2


def test_get_with_query_string_is_recorded(client, store):
    token = send(client)["token"]
    page = client.get(capture_path(token), params={"ppr_mandatory": "yes"})
    assert page.status_code == 200
    [sub] = saved(store, token)
    assert sub["method"] == "GET"
    assert sub["fields"] == {"ppr_mandatory": "yes"}


# --- List (X-Dev-Key) ---------------------------------------------------------------------------


def test_list_requires_dev_key(client):
    response = client.get(LIST_URL)
    assert response.status_code == 403
    assert response.json() == {"error": "invalid dev key"}
    assert client.get(LIST_URL, headers={"X-Dev-Key": "wrong"}).status_code == 403


def test_list_counts(client):
    first = send(client)["token"]
    second = send(client)["token"]
    client.post(capture_path(second), data={"ppr_mandatory": "yes"})
    client.post(capture_path(second), data={"ppr_mandatory": "no"})

    rows = client.get(LIST_URL, headers={"X-Dev-Key": KEY}).json()
    by_token = {row["token"]: row for row in rows}
    assert [row["token"] for row in rows] == [second, first]  # newest token first
    assert by_token[first]["submission_count"] == 0 and by_token[first]["latest_received_at"] is None
    assert by_token[second]["submission_count"] == 2 and by_token[second]["latest_received_at"]
    assert by_token[second]["expired"] is False
    assert by_token[second]["recipients"] == ["a@example.com"]


# --- Mounting -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "settings", [{"environment": "production"}, {"dev_api_key": None}], ids=["production", "no-key"]
)
def test_routes_absent_unless_dev_routes_enabled(tmp_path, store, settings):
    token = store.issue_token(variant="form", recipients=["a@example.com"], airport_name=None)
    client = make_client(tmp_path, store, **settings)
    assert client.post(capture_path(token), data={"ppr_mandatory": "yes"}).status_code == 404
    assert client.get(capture_path(token)).status_code == 404
    assert client.get(LIST_URL, headers={"X-Dev-Key": KEY}).status_code == 404
    paths = client.app.openapi()["paths"]
    assert not any(p.startswith(LIST_URL) for p in paths)
    assert not (store.root / token).exists()


def test_capture_routes_not_key_protected_in_openapi(client):
    paths = client.get("/api/v1/openapi.json").json()["paths"]
    capture = paths[LIST_URL + "/{token}"]
    assert "security" not in capture["post"] and "security" not in capture["get"]
    assert paths[LIST_URL]["get"]["security"] == [{"DevKey": []}]


def test_issue_token_with_given_token(store):
    token = store.issue_token(
        variant="reply",
        recipients=["a@example.com"],
        airport_name=None,
        token="0123456789abcdef0123",
        reply_to="r@x.test",
    )
    assert token == "0123456789abcdef0123"
    assert store.get_token(token)["reply_to"] == "r@x.test"
    with pytest.raises(ValueError, match="already issued"):
        store.issue_token(variant="reply", recipients=["a@example.com"], airport_name=None, token=token)
    with pytest.raises(ValueError, match="invalid token"):
        store.issue_token(variant="reply", recipients=["a@example.com"], airport_name=None, token="../x")
