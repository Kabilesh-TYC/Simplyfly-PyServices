"""§3 conventions that MS1 has no endpoint for, on a test-only router added to the app inside the test.

These need no database: the test router takes no session, and the commit tests stub the session factory.
"""

import json
import logging
import re
import uuid
from datetime import date
from typing import Annotated, Literal
from unittest.mock import MagicMock

import pymysql
import pytest
from fastapi import APIRouter, FastAPI, Query
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

import pyservices.core.db as db
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import (
    BlobMissing,
    ConfigMissing,
    DecryptionFailed,
    FileContentDeleted,
    FileTooLarge,
    InvalidBankValue,
    NotFound,
    PermissionInvalid,
    PlaintextTooLong,
    SettingInvalid,
    SettingsInvalid,
    StaleRecord,
    UnknownPermission,
    WrongState,
)
from pyservices.core.http import ApiRoute, CamelModel, Page, RequestModel, Uppercase
from pyservices.core.mail_accounts import MailChoice
from pyservices.core.validators import EmailAddress, validate_email_address
from pyservices.main import create_app
from pyservices.modules.onboarding.dev_router import mail_choice, onboarding_settings, submission_store
from pyservices.modules.onboarding.dev_submissions import SubmissionStore
from pyservices.modules.onboarding.settings import OnboardingSettings

from .conftest import LOCAL, access_lines, make_settings

PREFIX = "/api/v1/test"
ERROR_KEYS = ["error", "message", "code", "requestId"]
ERROR_KEYS_WITH_DETAILS = ["error", "message", "code", "details", "requestId"]


class Contact(RequestModel):
    email_address: EmailAddress
    phone_number: str | None = None


class ItemIn(RequestModel):
    item_name: str
    icao_code: Uppercase | None = None
    note: str | None = None
    contacts: list[Contact] = []
    tags: list[str | None] = []


class ChecksIn(RequestModel):
    ref_id: uuid.UUID | None = None
    due_date: date | None = None
    count: int | None = None
    mail_role: Literal["to", "cc", "none"] | None = None
    extra_answers: dict[str, int] | None = None


class ItemOut(CamelModel):
    item_name: str
    icao_code: str | None
    note: str | None
    contacts: list[dict]
    tags: list[str | None]


def _duplicate(key: str) -> IntegrityError:
    message = f"Duplicate entry 'secret.person@example.org-x' for key '{key}'"  # MySQL 8: '<table>.<key>'
    return IntegrityError("INSERT ...", {}, pymysql.err.IntegrityError(1062, message))


RAISES = {
    "stale": StaleRecord("the record was changed"),
    "wrong_state": WrongState("not allowed now"),
    "not_found": NotFound("no such airport"),
    "too_long": PlaintextTooLong("value is longer than 255 bytes"),
    "bank": InvalidBankValue("IFSC must be 4 letters, 0 and 6 letters or digits"),
    "unknown_permission": UnknownPermission("unknown permission: x.y"),
    "permission_invalid": PermissionInvalid("view is always on"),
    "setting": SettingInvalid("mailing.daily_limit", "must be 1-500"),
    "settings": SettingsInvalid(
        [SettingInvalid("mailing.daily_limit", "must be 1-500"), SettingInvalid("mailing.timezone", "unknown zone")]
    ),
    "file_too_large": FileTooLarge("the file is larger than 5 MB"),
    "content_deleted": FileContentDeleted("the content was deleted"),
    "decryption": DecryptionFailed("value could not be decrypted"),
    "blob": BlobMissing("the stored file is missing"),
    "config": ConfigMissing("ENCRYPTION_KEYS"),
    "dup_icao": _duplicate("onboarding_airports.uq_onboarding_airports_icao"),
    "dup_iata": _duplicate("onboarding_airports.uq_onboarding_airports_iata"),
    "dup_recipient": _duplicate("onboarding_recipients.uq_onboarding_recipients_live_email"),
    "dup_cycle": _duplicate("onboarding_cycles.uq_onboarding_cycles_one_open"),
    "dup_import": _duplicate("onboarding_imports.uq_onboarding_imports_one_open"),
    "dup_other": _duplicate("core_settings.uq_core_settings_module_key"),
    "deadlock": OperationalError("UPDATE ...", {}, pymysql.err.OperationalError(1213, "Deadlock found")),
    "lock_wait": OperationalError("UPDATE ...", {}, pymysql.err.OperationalError(1205, "Lock wait timeout")),
    "fk": IntegrityError("INSERT ...", {}, pymysql.err.IntegrityError(1452, "Cannot add: secret.person@example.org")),
    "gone": OperationalError("SELECT ...", {}, pymysql.err.OperationalError(2006, "MySQL server has gone away")),
    "busy": PoolTimeoutError("QueuePool limit of size 10 overflow 10 reached"),
    "crash": RuntimeError("boom with secret.person@example.org"),
}


def _test_router() -> APIRouter:
    router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

    @router.post("/items", response_model=ItemOut)
    def create_item(body: ItemIn) -> ItemOut:
        return ItemOut(
            item_name=body.item_name,
            icao_code=body.icao_code,
            note=body.note,
            contacts=[c.model_dump(by_alias=True) for c in body.contacts],
            tags=body.tags,
        )

    @router.get("/items/{item_id}")
    def get_item(item_id: uuid.UUID, page: Annotated[int, Query(ge=1)] = 1) -> dict:
        return {"id": str(item_id), "page": page}

    @router.post("/checks")
    def checks(body: ChecksIn, ref: uuid.UUID | None = None) -> dict:
        return {"ok": True}

    @router.get("/raise/{kind}")
    def raise_(kind: str) -> dict:
        raise RAISES[kind]

    @router.post("/commit")
    def commit(session: DbSession) -> dict:
        return {"ok": True}

    @router.get("/page")
    def page(total: int, limit: int) -> Page[str]:
        return Page[str].of(["a"] if total else [], total=total, page=1, limit=limit)

    return router


def make_client(**settings) -> TestClient:
    app: FastAPI = create_app(make_settings(**settings))
    app.include_router(_test_router(), prefix=PREFIX)
    return TestClient(app)


@pytest.fixture
def client() -> TestClient:
    return make_client()


def assert_error(response, status: int, code: str, *, details: bool = False) -> dict:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    body = response.json()
    assert list(body) == (ERROR_KEYS_WITH_DETAILS if details else ERROR_KEYS)
    assert body["code"] == code
    assert body["error"] == body["message"]
    assert body["requestId"] == response.headers["X-Request-ID"]
    assert response.headers["Cache-Control"] == "no-store"
    return body


# --- Request and response format (§3.1) ---------------------------------------------------------------------------


def test_camel_case_in_and_out(client: TestClient) -> None:
    response = client.post(
        f"{PREFIX}/items",
        json={"itemName": "Gate", "icaoCode": "vabb", "contacts": [{"emailAddress": "a@example.org"}]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "itemName": "Gate",
        "icaoCode": "VABB",
        "note": None,
        "contacts": [{"emailAddress": "a@example.org", "phoneNumber": None}],
        "tags": [],
    }
    assert response.headers["Cache-Control"] == "no-store"


def test_input_normalisation(client: TestClient) -> None:
    response = client.post(
        f"{PREFIX}/items",
        json={
            "itemName": "  Gate  ",
            "icaoCode": " vabb ",
            "note": "   ",
            "contacts": [{"emailAddress": "  Asha.Rao@Example.org ", "phoneNumber": ""}],
            "tags": [" a ", ""],
        },
    )
    assert response.json() == {
        "itemName": "Gate",
        "icaoCode": "VABB",
        "note": None,
        "contacts": [{"emailAddress": "Asha.Rao@Example.org", "phoneNumber": None}],  # case kept
        "tags": ["a", None],
    }


@pytest.mark.parametrize("value", ["", "   "])
def test_required_string_that_ends_up_null_is_422(client: TestClient, value: str) -> None:
    body = assert_error(
        client.post(f"{PREFIX}/items", json={"itemName": value}), 422, "validation_failed", details=True
    )
    assert [d["field"] for d in body["details"]] == ["itemName"]


def test_unknown_field_is_422_without_echoing_input(client: TestClient) -> None:
    response = client.post(f"{PREFIX}/items", json={"itemName": "Gate", "bankAccount": "SECRET-9988776655"})
    body = assert_error(response, 422, "validation_failed", details=True)
    assert body["details"] == [{"field": "bankAccount", "message": "Extra inputs are not permitted"}]
    assert "SECRET-9988776655" not in response.text


def test_422_details_are_dotted_camel_paths_with_fixed_messages(client: TestClient) -> None:
    response = client.post(
        f"{PREFIX}/items",
        json={"itemName": "Gate", "contacts": [{"emailAddress": "ok@example.org"}, {"emailAddress": "secret@@x"}]},
    )
    body = assert_error(response, 422, "validation_failed", details=True)
    assert body["details"] == [{"field": "contacts.1.emailAddress", "message": "invalid email address"}]
    assert "secret@@x" not in response.text


# B16: no character of the input in a 422 (non-ASCII input, so no character can occur in the fixed texts).
BAD = "ẞẞ-ẞ"


def assert_no_input(response, value: str) -> dict:
    body = assert_error(response, 422, "validation_failed", details=True)
    assert not set(value) & set(response.text), response.text
    return body


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("refId", BAD, "Input should be a valid UUID"),
        ("refId", "zz-SECRET-1234", "Input should be a valid UUID"),
        ("dueDate", BAD, "Input should be a valid date or datetime"),
        ("count", BAD, "Input should be a valid integer"),
    ],
)
def test_parsing_errors_never_quote_the_input(client: TestClient, field: str, value: str, message: str) -> None:
    response = client.post(f"{PREFIX}/checks", json={field: value})
    body = (
        assert_no_input(response, value)
        if value == BAD
        else assert_error(response, 422, "validation_failed", details=True)
    )
    assert body["details"] == [{"field": field, "message": message}]
    assert value not in response.text and "`z`" not in response.text


def test_bad_uuid_in_a_query_parameter(client: TestClient) -> None:
    body = assert_no_input(client.post(f"{PREFIX}/checks", params={"ref": BAD}, json={}), BAD)
    assert body["details"] == [{"field": "ref", "message": "Input should be a valid UUID"}]


def test_literal_message_lists_every_allowed_value(client: TestClient) -> None:
    body = assert_no_input(client.post(f"{PREFIX}/checks", json={"mailRole": BAD}), BAD)
    assert body["details"] == [{"field": "mailRole", "message": "Input should be 'to', 'cc' or 'none'"}]


def test_dict_key_is_masked_in_the_field_path(client: TestClient) -> None:
    key = "secret.person@example.org"
    response = client.post(f"{PREFIX}/checks", json={"extraAnswers": {key: BAD, "plain_key": 1}})
    body = assert_no_input(response, BAD)
    assert body["details"] == [{"field": "extraAnswers.•••", "message": "Input should be a valid integer"}]
    assert key not in response.text and "secret.person" not in response.text


def test_dev_duplicate_recipient_422_holds_no_address(tmp_path) -> None:
    app = create_app(make_settings(environment="development", dev_api_key="dev-key-for-tests"))
    app.dependency_overrides[onboarding_settings] = lambda: OnboardingSettings(_env_file=None)
    app.dependency_overrides[submission_store] = lambda: SubmissionStore(root=tmp_path / "test-submissions")
    app.dependency_overrides[mail_choice] = lambda: MailChoice("file")  # B111: no database
    response = TestClient(app).post(
        "/api/v1/onboarding/test-email",
        json={"variant": "link", "to": ["Dup.Person@example.org", "dup.person@example.org"]},
        headers={"X-Dev-Key": "dev-key-for-tests"},
    )
    body = assert_error(response, 422, "validation_failed", details=True)
    assert body["details"] == [{"field": "to", "message": "duplicate recipient"}]
    assert "dup.person" not in response.text.lower()


def test_query_errors_are_named_by_parameter(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/items/{uuid.uuid4()}", params={"page": "0"})
    body = assert_error(response, 422, "validation_failed", details=True)
    assert [d["field"] for d in body["details"]] == ["page"]
    assert all(set(d) == {"field", "message"} for d in body["details"])


def test_invalid_path_id_is_400(client: TestClient) -> None:
    assert_error(client.get(f"{PREFIX}/items/not-a-uuid"), 400, "bad_request")


def test_malformed_json_is_400(client: TestClient) -> None:
    response = client.post(f"{PREFIX}/items", content=b'{"itemName": ', headers={"Content-Type": "application/json"})
    assert_error(response, 400, "bad_request")


@pytest.mark.parametrize(
    "content_type", ["text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x", None]
)
def test_other_content_type_is_415(client: TestClient, content_type: str | None) -> None:
    headers = {"Content-Type": content_type} if content_type else {}
    response = client.post(f"{PREFIX}/items", content=b'{"itemName": "Gate"}', headers=headers)
    assert_error(response, 415, "unsupported_media_type")


@pytest.mark.parametrize("content_type", ["application/json", "application/json; charset=utf-8", "application/x+json"])
def test_json_content_types_are_accepted(client: TestClient, content_type: str) -> None:
    response = client.post(f"{PREFIX}/items", content=b'{"itemName": "Gate"}', headers={"Content-Type": content_type})
    assert response.status_code == 200


def test_email_address_rule() -> None:
    assert validate_email_address(" a.b@example.org ") == "a.b@example.org"
    too_long = "a" * 243 + "@example.org"  # 255 characters
    for value in ["user@exämple.org", "üser@example.org", too_long, "a@b", "x@example.org,y@example.org"]:
        with pytest.raises(ValueError) as excinfo:
            validate_email_address(value)
        assert str(excinfo.value) == "invalid email address"
    assert validate_email_address("a" * 242 + "@example.org")  # 254 characters


# --- Errors (§3.3) -------------------------------------------------------------------------------------------------


def test_unknown_path_is_404(client: TestClient) -> None:
    assert_error(client.get("/api/v1/no/such/path"), 404, "not_found")


def test_known_path_other_method_is_405(client: TestClient) -> None:
    response = client.delete(f"{PREFIX}/items")
    assert_error(response, 405, "method_not_allowed")
    assert response.headers["Allow"] == "POST"


@pytest.mark.parametrize(
    ("kind", "status", "code"),
    [
        ("stale", 409, "stale"),
        ("wrong_state", 409, "wrong_state"),
        ("not_found", 404, "not_found"),
        ("file_too_large", 413, "file_too_large"),
        ("content_deleted", 410, "content_deleted"),
    ],
)
def test_domain_exceptions(client: TestClient, kind: str, status: int, code: str) -> None:
    assert_error(client.get(f"{PREFIX}/raise/{kind}"), status, code)


@pytest.mark.parametrize("kind", ["too_long", "bank", "unknown_permission", "permission_invalid"])
def test_domain_validation_exceptions_are_422(client: TestClient, kind: str) -> None:
    body = assert_error(client.get(f"{PREFIX}/raise/{kind}"), 422, "validation_failed", details=True)
    assert body["details"] == [{"field": None, "message": str(RAISES[kind])}]


def test_setting_invalid_is_422_invalid_settings(client: TestClient) -> None:
    body = assert_error(client.get(f"{PREFIX}/raise/setting"), 422, "invalid_settings", details=True)
    assert body["details"] == [{"field": "mailing.daily_limit", "message": "must be 1-500"}]
    body = assert_error(client.get(f"{PREFIX}/raise/settings"), 422, "invalid_settings", details=True)
    assert body["details"] == [
        {"field": "mailing.daily_limit", "message": "must be 1-500"},
        {"field": "mailing.timezone", "message": "unknown zone"},
    ]


@pytest.mark.parametrize("kind", ["decryption", "blob", "config", "crash", "fk", "gone"])
def test_internal_errors_are_500_without_the_exception_text(client: TestClient, kind: str, log_lines) -> None:
    response = client.get(f"{PREFIX}/raise/{kind}")
    body = assert_error(response, 500, "internal_error")
    assert body["message"] == "Internal server error."
    assert str(RAISES[kind].args[0]) not in response.text
    [line] = [json.loads(line) for line in log_lines() if '"msg": "internal_error"' in line]
    assert line["requestId"] == body["requestId"]
    assert line["level"] == "ERROR"
    assert "secret.person@example.org" not in "\n".join(log_lines())


def test_config_missing_is_logged_with_the_key_name(client: TestClient, caplog) -> None:
    caplog.set_level(logging.ERROR)
    client.get(f"{PREFIX}/raise/config")
    [record] = [r for r in caplog.records if r.getMessage() == "internal_error"]
    assert (record.error, record.key) == ("ConfigMissing", "ENCRYPTION_KEYS")


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        ("dup_icao", "icao_exists"),
        ("dup_iata", "iata_exists"),
        ("dup_recipient", "recipient_exists"),
        ("dup_cycle", "cycle_open"),
        ("dup_import", "import_in_progress"),
        ("dup_other", "conflict"),
        ("deadlock", "conflict"),
        ("lock_wait", "conflict"),
    ],
)
def test_database_races_are_409(client: TestClient, kind: str, code: str, log_lines) -> None:
    response = client.get(f"{PREFIX}/raise/{kind}")
    body = assert_error(response, 409, code)
    if code == "conflict":
        assert body["message"] == "The record was changed at the same time. Reload and try again."
    assert "secret.person@example.org" not in response.text
    assert "secret.person@example.org" not in "\n".join(log_lines())


def _stub_sessions(monkeypatch: pytest.MonkeyPatch, commit_error: Exception) -> MagicMock:
    session = MagicMock()
    session.commit.side_effect = commit_error
    monkeypatch.setattr(db, "SessionLocal", lambda: session)
    return session


@pytest.mark.parametrize(("error", "code"), [("dup_recipient", "recipient_exists"), ("deadlock", "conflict")])
def test_failed_commit_is_409_never_200(monkeypatch: pytest.MonkeyPatch, error: str, code: str) -> None:
    session = _stub_sessions(monkeypatch, RAISES[error])
    response = make_client().post(f"{PREFIX}/commit")
    assert_error(response, 409, code)
    session.rollback.assert_called_once_with()  # rolled back first (get_session)
    session.close.assert_called_once_with()


def test_failed_commit_other_error_is_500(monkeypatch: pytest.MonkeyPatch) -> None:
    _stub_sessions(monkeypatch, RAISES["gone"])
    assert_error(make_client().post(f"{PREFIX}/commit"), 500, "internal_error")


def test_no_free_connection_is_503_busy(client: TestClient) -> None:
    body = assert_error(client.get(f"{PREFIX}/raise/busy"), 503, "busy")
    assert body["message"] == "The server is busy. Try again shortly."


def test_dev_routes_keep_their_error_body() -> None:
    client = make_client(environment="development", dev_api_key="dev-key-for-tests")
    response = client.post("/api/v1/onboarding/test-email", json={}, headers={"X-Dev-Key": "wrong"})
    assert response.status_code == 403
    assert response.json() == {"error": "invalid dev key"}
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]


# --- Headers, CORS, logging (§3.7) ---------------------------------------------------------------------------------


def test_incoming_request_id_is_echoed(client: TestClient) -> None:
    response = client.get("/api/v1/no/such/path", headers={"X-Request-ID": "abc-DEF-12345678"})
    assert response.headers["X-Request-ID"] == "abc-DEF-12345678"
    assert response.json()["requestId"] == "abc-DEF-12345678"


@pytest.mark.parametrize("incoming", ["short", "has space 12345", "bad_underscore_123", "x" * 65, "<script>alert</x>"])
def test_invalid_incoming_request_id_is_replaced(client: TestClient, incoming: str) -> None:
    response = client.get(f"{PREFIX}/items/{uuid.uuid4()}", headers={"X-Request-ID": incoming})
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["X-Request-ID"])


def test_every_response_has_request_id_and_no_store(client: TestClient) -> None:
    responses = [
        client.get(f"{PREFIX}/items/{uuid.uuid4()}"),
        client.get("/api/v1/no/such/path"),
        client.delete(f"{PREFIX}/items"),
        client.get(f"{PREFIX}/raise/crash"),
        client.get("/api/v1/health"),
    ]
    for response in responses:
        assert response.headers["Cache-Control"] == "no-store"
        assert response.headers["X-Request-ID"]
    assert len({r.headers["X-Request-ID"] for r in responses}) == len(responses)


def test_every_route_uses_a_method_the_cors_rule_allows() -> None:
    """A browser on the frontend's origin can call only GET, POST and PATCH (B111: a PUT route failed in the browser
    with no test noticing). The dev routes and the accounts login are included."""
    settings = make_settings(environment="development", dev_api_key="dev-key-for-tests", **LOCAL)
    paths = create_app(settings).openapi()["paths"]
    assert len(paths) > 50  # the whole API, not an empty schema
    methods = {method.upper() for operations in paths.values() for method in operations}
    assert methods <= {"GET", "POST", "PATCH"}


def test_cors_for_a_different_frontend_origin(client: TestClient) -> None:
    response = client.options(
        f"{PREFIX}/items",
        headers={
            "Origin": "http://localhost:5174",
            "Access-Control-Request-Method": "PATCH",
            "Access-Control-Request-Headers": "Authorization, Content-Type, X-Request-ID",
        },
    )
    assert response.status_code == 200
    assert response.headers["Access-Control-Allow-Origin"] == "http://localhost:5174"
    assert response.headers["Access-Control-Allow-Credentials"] == "true"
    assert set(response.headers["Access-Control-Allow-Methods"].split(", ")) == {"GET", "POST", "PATCH", "OPTIONS"}
    assert response.headers["Cache-Control"] == "no-store"
    simple = client.get(f"{PREFIX}/items/{uuid.uuid4()}", headers={"Origin": "http://localhost:5174"})
    assert simple.headers["Access-Control-Allow-Origin"] == "http://localhost:5174"
    exposed = {h.strip().lower() for h in simple.headers["Access-Control-Expose-Headers"].split(",")}
    assert exposed == {"x-request-id", "x-export-password", "content-disposition"}


def test_cors_never_allows_other_origins(client: TestClient) -> None:
    response = client.get(f"{PREFIX}/items/{uuid.uuid4()}", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in response.headers
    preflight = client.options(
        f"{PREFIX}/items", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert preflight.headers.get("Access-Control-Allow-Origin") not in ("*", "https://evil.example")


def test_no_cors_on_the_same_origin() -> None:
    client = make_client(frontend_url="https://simplyfly.aero/app", public_base_url="https://SIMPLYFLY.aero")
    response = client.get(f"{PREFIX}/items/{uuid.uuid4()}", headers={"Origin": "https://simplyfly.aero"})
    assert "Access-Control-Allow-Origin" not in response.headers


def test_access_log_uses_the_route_template(client: TestClient, caplog) -> None:
    caplog.set_level(logging.INFO, logger="pyservices.access")
    item_id = uuid.uuid4()
    client.get(f"{PREFIX}/items/{item_id}", headers={"X-Request-ID": "req-template-0001"})
    client.get("/api/v1/no/such/path")
    client.delete(f"{PREFIX}/items")
    client.get(f"{PREFIX}/raise/crash")
    lines = access_lines(caplog)
    assert [(line["route"], line["status"]) for line in lines] == [
        (f"{PREFIX}/items/{{item_id}}", 200),
        (None, 404),
        (f"{PREFIX}/items", 405),
        (f"{PREFIX}/raise/{{kind}}", 500),
    ]
    first = lines[0]
    assert {"ts", "level", "msg", "requestId", "method", "route", "status", "durationMs", "userId"} <= set(first)
    assert (first["msg"], first["level"], first["method"], first["requestId"]) == (
        "request",
        "INFO",
        "GET",
        "req-template-0001",
    )
    assert first["userId"] is None
    assert str(item_id) not in json.dumps(lines)


def test_preflights_are_logged_at_debug(client: TestClient, caplog) -> None:
    caplog.set_level(logging.DEBUG, logger="pyservices.access")
    client.options(
        f"{PREFIX}/items", headers={"Origin": "http://localhost:5174", "Access-Control-Request-Method": "POST"}
    )
    client.get(f"{PREFIX}/items/{uuid.uuid4()}")
    assert [(line["method"], line["level"]) for line in access_lines(caplog)] == [("OPTIONS", "DEBUG"), ("GET", "INFO")]


def test_module_routes_log_their_full_template(client: TestClient, caplog) -> None:
    caplog.set_level(logging.INFO, logger="pyservices.access")
    client.get("/api/v1/onboarding/meta")
    client.get("/api/v1/me")
    assert [line["route"] for line in access_lines(caplog)] == ["/api/v1/onboarding/meta", "/api/v1/me"]


def test_no_token_body_or_query_string_in_any_log_line(client: TestClient, log_lines) -> None:
    token = "eyJTOKEN.SECRETPART.SIGNATURE"
    client.post(
        f"{PREFIX}/items?secretQuery=QUERY-SECRET-1",
        json={"itemName": "BODY-SECRET-2", "contacts": [{"emailAddress": "BODY-SECRET-3@@x"}]},
        headers={"Authorization": f"Bearer {token}"},
    )
    client.get(f"{PREFIX}/items/{uuid.uuid4()}?q=QUERY-SECRET-4", headers={"Authorization": f"Bearer {token}"})
    client.get("/api/v1/me?x=QUERY-SECRET-5", headers={"Authorization": f"Bearer {token}"})
    client.get(f"{PREFIX}/raise/crash?x=QUERY-SECRET-6", headers={"Cookie": "refreshToken=COOKIE-SECRET-7"})
    text = "\n".join(log_lines())
    assert '"msg": "request"' in text  # lines were captured
    for secret in ("SECRETPART", "QUERY-SECRET", "BODY-SECRET", "COOKIE-SECRET", "secretQuery", "secret.person"):
        assert secret not in text


def test_uvicorn_access_log_is_off(client: TestClient) -> None:
    assert logging.getLogger("uvicorn.access").disabled


# --- Page (§3.5) ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("total", "limit", "pages"), [(0, 50, 0), (1, 50, 1), (50, 50, 1), (51, 50, 2), (101, 100, 2)])
def test_page(client: TestClient, total: int, limit: int, pages: int) -> None:
    body = client.get(f"{PREFIX}/page", params={"total": total, "limit": limit}).json()
    assert list(body) == ["items", "total", "page", "limit", "totalPages"]
    assert (body["total"], body["limit"], body["totalPages"]) == (total, limit, pages)
