"""Group 1 — Platform (PRD API §5): ``/api/v1/health``, ``/api/v1/me``, ``/my-permissions``, ``/meta``, start-up."""

import importlib.metadata
import logging
from collections.abc import Callable, Iterator
from datetime import timedelta

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import pyservices.main as main
from pyservices.core import clock
from pyservices.core.auth import get_node_admins
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreJobRun
from pyservices.core.node_admins import NodeAdminDirectory
from pyservices.main import create_app
from pyservices.modules.onboarding import options

from .conftest import bearer, make_settings

HEALTH = "/api/v1/health"
ME = "/api/v1/me"
MY_PERMISSIONS = "/api/v1/onboarding/my-permissions"
META = "/api/v1/onboarding/meta"
VERSION = importlib.metadata.version("pyservices")


def assert_headers(response) -> None:
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]


def assert_forbidden(response) -> None:
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "forbidden"
    assert_headers(response)


# --- /api/v1/health (§5.1) ------------------------------------------------------------------------------------------


@pytest.fixture
def scheduler_runs(test_engine: Engine) -> Iterator[Callable[..., None]]:
    """Committed ``core_job_runs`` rows (job runs have no trigger), removed after the test (DB §14.1)."""
    added: list[str] = []

    def add(*, finished_ago: timedelta, status: str = "succeeded", job: str = "scheduler") -> None:
        finished = clock.utcnow() - finished_ago
        row = CoreJobRun(
            id=new_id(),
            module="onboarding",
            job=job,
            run_trigger="schedule",
            status=status,
            started_at=finished,
            finished_at=finished,
        )
        added.append(row.id)
        with Session(test_engine) as session:
            session.add(row)
            session.commit()

    yield add
    if added:
        with Session(test_engine) as session:
            session.execute(delete(CoreJobRun).where(CoreJobRun.id.in_(added)))
            session.commit()


@pytest.fixture
def health_app(db_app: FastAPI, test_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The app engine is the test engine (never DATABASE_URL); Node admins are the stand-in table."""
    monkeypatch.setattr(main, "get_engine", lambda: test_engine)
    return db_app


def serve(directory: NodeAdminDirectory) -> Callable[[Request], NodeAdminDirectory]:
    """A ``get_node_admins`` override (annotated, so FastAPI does not read ``request`` as a query parameter)."""

    def override(request: Request) -> NodeAdminDirectory:
        return directory

    return override


def health_body(database: str, node_admins: str, worker: str) -> dict:
    ok = database == node_admins == worker == "ok"
    return {
        "status": "ok" if ok else "fail",
        "version": VERSION,
        "checks": {"database": database, "nodeAdmins": node_admins, "worker": worker},
    }


def test_health_all_ok(health_app: FastAPI, scheduler_runs: Callable[..., None]) -> None:
    scheduler_runs(finished_ago=timedelta(minutes=14))
    response = TestClient(health_app).get(HEALTH)
    assert response.status_code == 200
    assert response.json() == health_body("ok", "ok", "ok")
    assert_headers(response)


def test_health_database_fails_alone(
    health_app: FastAPI, scheduler_runs: Callable[..., None], monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    scheduler_runs(finished_ago=timedelta(minutes=1))

    def broken() -> bool:
        raise OperationalError("SELECT 1", {}, Exception("server has gone away: secret-detail"))

    monkeypatch.setattr(main, "_database_ok", broken)
    caplog.set_level(logging.WARNING)
    response = TestClient(health_app).get(HEALTH)
    assert response.status_code == 503
    assert response.json() == health_body("fail", "ok", "ok")
    assert "secret-detail" not in response.text and "secret-detail" not in caplog.text
    [record] = [r for r in caplog.records if r.getMessage() == "health_check_failed"]
    assert (record.check, record.error) == ("database", "OperationalError")


def test_health_node_admins_fails_alone(
    health_app: FastAPI, scheduler_runs: Callable[..., None], test_engine: Engine
) -> None:
    scheduler_runs(finished_ago=timedelta(minutes=1))
    missing = NodeAdminDirectory(test_engine, "pyservices_no_such_node_db")
    health_app.dependency_overrides[get_node_admins] = serve(missing)
    response = TestClient(health_app).get(HEALTH)
    assert response.status_code == 503
    assert response.json() == health_body("ok", "fail", "ok")


@pytest.mark.parametrize(
    "run",
    [
        None,
        {"finished_ago": timedelta(minutes=16)},
        {"finished_ago": timedelta(minutes=1), "status": "failed"},
        {"finished_ago": timedelta(minutes=1), "job": "sender"},
    ],
    ids=["no-run", "too-old", "failed", "other-job"],
)
def test_health_worker_fails_alone(
    health_app: FastAPI, scheduler_runs: Callable[..., None], monkeypatch: pytest.MonkeyPatch, run: dict | None
) -> None:
    # Shift time so that rows of any other test run are older than 15 minutes too.
    later = clock.utcnow() + timedelta(days=1)
    monkeypatch.setattr(clock, "utcnow", lambda: later)
    if run is not None:
        scheduler_runs(**run)
    response = TestClient(health_app).get(HEALTH)
    assert response.status_code == 503
    assert response.json() == health_body("ok", "ok", "fail")


def test_health_without_database_url_or_node_db_name_fails_never_500(caplog) -> None:
    caplog.set_level(logging.WARNING)
    client = TestClient(create_app(make_settings()))  # no overrides: get_engine sees no DATABASE_URL
    response = client.get(HEALTH)
    assert response.status_code == 503
    assert response.json() == health_body("fail", "fail", "fail")
    assert_headers(response)
    errors = {r.check: r.error for r in caplog.records if r.getMessage() == "health_check_failed"}
    assert errors == {"database": "ConfigMissing", "nodeAdmins": "ConfigMissing", "worker": "ConfigMissing"}


def test_health_with_node_db_name_but_no_database_url_fails(caplog) -> None:
    client = TestClient(create_app(make_settings(node_db_name="node_db")))
    response = client.get(HEALTH)
    assert response.status_code == 503
    assert response.json()["checks"]["nodeAdmins"] == "fail"


def test_health_needs_no_login_and_ignores_a_bad_token() -> None:
    client = TestClient(create_app(make_settings()))
    response = client.get(HEALTH, headers={"Authorization": "Bearer nonsense"})
    assert response.status_code == 503  # the health result, not 403


# --- /api/v1/me (§5.2) --------------------------------------------------------------------------------------------


def test_me_success(client: TestClient, admin: str) -> None:
    response = client.get(ME, headers=bearer(admin))
    assert response.status_code == 200
    assert set(response.json()) == {
        "userId",
        "firstName",
        "lastName",
        "email",
        "role",
        "nodeRole",
        "superadminConfirmed",
    }
    assert_headers(response)


def test_me_null_names(client: TestClient, node_admins: Callable[..., str]) -> None:
    user_id = node_admins(first_name=None, last_name=None, email=None)
    body = client.get(ME, headers=bearer(user_id)).json()
    assert (body["firstName"], body["lastName"], body["email"]) == (None, None, None)


def test_me_without_token_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(ME))


def test_me_expired_token_is_401(client: TestClient, admin: str) -> None:
    response = client.get(ME, headers=bearer(admin, expires_in=-1))
    assert response.status_code == 401 and response.json() == {"error": "expired token"}
    assert_headers(response)


# --- /my-permissions (§5.3) ---------------------------------------------------------------------------------------

# The code defaults an admin has besides `view` (DB §12); listed only with `view` (B44).
ADMIN_DEFAULTS = ["answers.review", "bank_notices.approve", "history.view", "reminders.send", "replies.match"]


@pytest.mark.without_view_default
def test_my_permissions_admin_defaults(client: TestClient, admin: str) -> None:
    """`view` is off by default: the list is empty (not gated itself, §5.3)."""
    response = client.get(MY_PERMISSIONS, headers=bearer(admin))
    assert response.status_code == 200
    assert response.json() == {"permissions": [], "superadminCapabilities": []}
    assert_headers(response)


@pytest.mark.without_view_default
def test_my_permissions_with_override(client: TestClient, admin: str, grant: Callable[..., None]) -> None:
    grant(admin, "onboarding.bank.reveal")
    grant(admin, "onboarding.history.view", allowed=False)
    assert client.get(MY_PERMISSIONS, headers=bearer(admin)).json()["permissions"] == []  # still no `view`
    grant(admin, "onboarding.view")
    permissions = client.get(MY_PERMISSIONS, headers=bearer(admin)).json()["permissions"]
    assert permissions == sorted({*ADMIN_DEFAULTS, "view", "bank.reveal"} - {"history.view"})


def test_my_permissions_confirmed_superadmin(
    client: TestClient, node_admins: Callable[..., str], confirm_superadmin: Callable[..., None]
) -> None:
    user_id = node_admins(role="superadmin")
    confirm_superadmin(user_id)
    body = client.get(MY_PERMISSIONS, headers=bearer(user_id)).json()
    assert len(body["permissions"]) == 20 and body["permissions"] == sorted(body["permissions"])
    assert not any(key.startswith("onboarding.") for key in body["permissions"])
    assert body["superadminCapabilities"] == [
        "permissions.manage",
        "superadmins.manage",
        "bank.export_full",
        "jobs.run",
    ]


def test_my_permissions_without_token_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(MY_PERMISSIONS))


def test_my_permissions_invalid_token_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(MY_PERMISSIONS, headers={"Authorization": "Bearer invalid"}))


def test_onboarding_router_expired_token_is_401(client: TestClient, admin: str) -> None:
    response = client.get(MY_PERMISSIONS, headers=bearer(admin, expires_in=-1))
    assert response.status_code == 401 and response.json() == {"error": "expired token"}


# --- /meta (§5.4) ---------------------------------------------------------------------------------------------------


@pytest.fixture
def meta(client: TestClient, admin: str) -> dict:
    response = client.get(META, headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    return response.json()


def test_meta_shape(meta: dict) -> None:
    assert list(meta) == [
        "questionnaireVersion",
        "sections",
        "questions",
        "answerKeys",
        *options.OPTION_LISTS,
    ]
    assert meta["questionnaireVersion"] == "v3"


def test_meta_sections(meta: dict) -> None:
    assert [(s["number"], s["title"]) for s in meta["sections"]] == [
        (1, "Slot Management & Clearances"),
        (2, "Airport Operations & Security"),
        (3, "Authorized Ground Support Partners"),
        (4, "Financial & Banking Information"),
    ]
    assert [s["intro"] is None for s in meta["sections"]] == [True, True, False, False]
    assert meta["sections"][2]["intro"] == "Please provide the official email IDs and phone numbers for the following:"


def test_meta_questions(meta: dict) -> None:
    rows = [
        (q["section"], q["number"], q["key"], q["answerKeys"], q["contactCategories"], q["bankPurpose"])
        + (q["maxAccounts"], q["attachments"])
        for q in meta["questions"]
    ]
    assert rows == [
        (1, "1.1", "slot_format", ["slot_format"], [], None, None, True),
        (1, "1.2", "slot_request_emails", [], ["slot_request"], None, None, False),
        (1, "1.3", "slot_followup", ["slot_followup"], ["slot_followup"], None, None, False),
        (1, "1.4", "ppr_mandatory", ["ppr_mandatory"], [], None, None, False),
        (2, "2.1", "aocc_contacts", [], ["aocc"], None, None, False),
        (2, "2.2", "landing_parking_restrictions", ["landing_parking_restrictions"], [], None, None, False),
        (2, "2.3", "atc_satco_contacts", ["atc_satco_not_applicable"], ["atc", "satco"], None, None, False),
        (2, "2.4", "security_team_required", ["security_team_required"], ["security_org"], None, None, False),
        (3, "3.1", "gha_contacts", ["gha_none_available"], ["gha"], None, None, False),
        (3, "3.2", "catering_contacts", ["catering_none_available"], ["catering"], None, None, False),
        (3, "3.3", "mro_contacts", ["mro_none_available"], ["mro"], None, None, False),
        (4, "4.1", "bank_aai_ans", [], [], "bank_aai_ans", 3, True),
        (4, "4.2", "bank_landing_parking_housing", [], [], "bank_landing_parking_housing", 3, True),
        (4, "4.3", "other_agency_fees", [], [], "other_agency_fees", 10, True),
    ]
    first = meta["questions"][0]
    assert first["label"].startswith("Is there a specific format required for applying for slots")
    assert first["shortLabel"] == "1.1 Slot format (Yes/No, attach if specific)"
    assert first["answerTypes"] == ["yes_no", "attachment"]
    for question in meta["questions"]:
        assert question["shortLabel"].startswith(question["number"] + " ")


def test_meta_answer_keys(meta: dict) -> None:
    assert meta["answerKeys"] == [
        {"key": "slot_format", "label": "Specific slot format required", "type": "yes_no", "maxLength": None,
         "question": "slot_format"},
        {"key": "slot_followup", "label": "Slot approval follow-up needed", "type": "yes_no", "maxLength": None,
         "question": "slot_followup"},
        {"key": "ppr_mandatory", "label": "PPR mandatory", "type": "yes_no", "maxLength": None,
         "question": "ppr_mandatory"},
        {"key": "landing_parking_restrictions", "label": "Landing / parking restrictions", "type": "text",
         "maxLength": 500, "question": "landing_parking_restrictions"},
        {"key": "atc_satco_not_applicable", "label": "ATC / SATCO not applicable", "type": "yes_no",
         "maxLength": None, "question": "atc_satco_contacts"},
        {"key": "security_team_required", "label": "Approved security team required", "type": "yes_no",
         "maxLength": None, "question": "security_team_required"},
        {"key": "gha_none_available", "label": "No approved GHAs", "type": "yes_no", "maxLength": None,
         "question": "gha_contacts"},
        {"key": "catering_none_available", "label": "No approved catering providers", "type": "yes_no",
         "maxLength": None, "question": "catering_contacts"},
        {"key": "mro_none_available", "label": "No approved MRO providers", "type": "yes_no", "maxLength": None,
         "question": "mro_contacts"},
    ]  # fmt: skip


def test_meta_fixed_labels(meta: dict) -> None:
    def labels(name: str) -> list[str]:
        return [option["label"] for option in meta[name]]

    assert labels("contactCategories") == [
        "Slot request email",
        "Slot follow-up phone",
        "AOCC",
        "ATC",
        "SATCO",
        "Security organisation",
        "Ground handling agency",
        "Catering provider",
        "MRO provider",
    ]
    assert labels("bankPurposes") == ["AAI & ANS charges", "Landing, parking & housing charges", "Other agency fees"]
    assert labels("operatorTypes") == [
        "AAI",
        "Private",
        "State government",
        "Public sector",
        "Defence",
        "Civil–defence joint",
        "Other",
    ]
    assert labels("designations") == ["Airport Director (APD)", "Terminal Manager", "Other"]
    assert labels("mailRoles") == ["To", "CC", "Not included"]


def test_meta_option_lists_hold_every_value_in_order(meta: dict) -> None:
    for name, values in options.OPTION_LISTS.items():
        assert [option["value"] for option in meta[name]] == list(values), name
    assert {"value": "awaiting_answer", "label": "Awaiting answer"} in meta["answerStatuses"]
    assert {"value": "not_validated", "label": "Not validated"} in meta["validationStatuses"]
    assert {"value": "retention_cleanup", "label": "Retention cleanup"} in meta["jobs"]


def test_meta_without_token_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(META))


def test_meta_invalid_token_is_403(client: TestClient) -> None:
    assert_forbidden(client.get(META, headers={"Authorization": "Bearer invalid"}))


# --- Start-up (§5.1, B23, B24) --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("setting", "value", "key"),
    [
        ("encryption_keys", "k1:not-a-fernet-key-SENSITIVE", "ENCRYPTION_KEYS"),
        ("hmac_keys", "h1:c2hvcnQ=SENSITIVE", "HMAC_KEYS"),
        ("node_db_name", "bad-name;SENSITIVE", "NODE_DB_NAME"),
    ],
)
def test_malformed_key_refuses_the_start(
    setting: str, value: str, key: str, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    checked: list[bool] = []
    monkeypatch.setattr(main, "resolve_node_admins", lambda app: checked.append(True))
    app = create_app(make_settings(**{setting: value}))
    with pytest.raises(ValueError) as excinfo, TestClient(app):
        pass
    assert str(excinfo.value) == f"{key} is malformed"
    assert excinfo.value.__cause__ is None and excinfo.value.__context__ is None
    assert "SENSITIVE" not in caplog.text
    assert checked == []  # check_settings runs first


def test_unreadable_node_schema_without_node_db_name_logs_and_starts(caplog) -> None:
    caplog.set_level(logging.INFO)
    with TestClient(create_app(make_settings())) as client:
        assert client.get(HEALTH).status_code == 503  # the app serves requests
    [record] = [r for r in caplog.records if r.getMessage() == "node_admins_schema_unreadable"]
    assert record.levelno == logging.ERROR
    assert record.error == "ConfigMissing"


def test_unreadable_node_schema_logs_and_starts(make_db_app: Callable[..., FastAPI], test_engine: Engine, caplog):
    app = make_db_app()
    missing = NodeAdminDirectory(test_engine, "pyservices_no_such_node_db")
    app.dependency_overrides[get_node_admins] = serve(missing)
    caplog.set_level(logging.INFO)
    with TestClient(app) as client:
        assert client.get(ME).status_code == 403  # started
    [record] = [r for r in caplog.records if r.getMessage() == "node_admins_schema_unreadable"]
    assert record.levelno == logging.ERROR


def test_readable_node_schema_logs_nothing(db_app: FastAPI, caplog) -> None:
    called: list[Request | None] = []
    original = db_app.dependency_overrides[get_node_admins]

    def spy(request: Request) -> NodeAdminDirectory:
        called.append(request)
        return original(request)

    db_app.dependency_overrides[get_node_admins] = spy
    caplog.set_level(logging.INFO)
    with TestClient(db_app):
        pass
    assert len(called) == 1  # through get_node_admins (its override here)
    assert not [r for r in caplog.records if r.getMessage() == "node_admins_schema_unreadable"]
