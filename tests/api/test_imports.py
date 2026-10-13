"""Group 15 — Excel import (PRD API §19, §25): every endpoint, and the B3, B4, B6, H3, B19 and B28 rule tests."""

import io
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingImport,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services import imports as import_service

from .conftest import bearer, make_token
from .factory import Data
from .test_airports import assert_error, assert_headers, assert_sensitive_only_in_secrets, new_airport_body
from .workbooks import Change, Row, upload_files, workbook

BASE = "/api/v1/onboarding"
IMPORTS = f"{BASE}/imports"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
IMPORT_KEYS = {
    "id",
    "status",
    "sheetFormatVersion",
    "file",
    "uploadedBy",
    "uploadedAt",
    "appliedBy",
    "appliedAt",
    "cancelledBy",
    "cancelledAt",
    "counts",
    "changesSheetRows",
    "changesSheetImported",
    "changeSetId",
    "error",
    "warnings",
    "lockVersion",
}
ROW_KEYS = {"id", "sheet", "excelRow", "icaoCode", "action", "skipReason", "diffs", "airportId", "rawValues"}

pytestmark = pytest.mark.usefixtures("blob_store")


class Clock:
    def __init__(self) -> None:
        self.now = NOW


@pytest.fixture(autouse=True)
def now(monkeypatch: pytest.MonkeyPatch) -> Clock:
    current = Clock()
    monkeypatch.setattr(clock, "utcnow", lambda: current.now)
    return current


@pytest.fixture
def uploader(admin: str, grant: Callable[..., None]) -> str:
    """An admin with ``import.upload`` only."""
    grant(admin, "onboarding.import.upload")
    return admin


# --- Helpers -------------------------------------------------------------------------------------------------------


def upload(client: TestClient, user: str, data: bytes, filename: str = "airports.xlsx"):
    return client.post(IMPORTS, files=upload_files(data, filename), headers=bearer(user))


def uploaded(client: TestClient, user: str, data: bytes) -> dict:
    response = upload(client, user, data)
    assert response.status_code == 201, response.text
    return response.json()


def rows_of(client: TestClient, user: str, import_id: str, **params) -> list[dict]:
    response = client.get(f"{IMPORTS}/{import_id}/rows", params={"limit": 100, **params}, headers=bearer(user))
    assert response.status_code == 200, response.text
    return response.json()["items"]


def row_for(client: TestClient, user: str, import_id: str, icao: str, sheet: str = "airports") -> dict:
    return next(row for row in rows_of(client, user, import_id, sheet=sheet) if row["icaoCode"] == icao)


def apply(client: TestClient, user: str, record: dict, *, reason: str = "Initial seed", start: bool = False):
    body = {"reason": reason, "startMailing": start, "lockVersion": record["lockVersion"]}
    return client.post(f"{IMPORTS}/{record['id']}/apply", json=body, headers=bearer(user))


def reloaded(client: TestClient, user: str, record: dict) -> dict:
    """The import as stored now (B60: every decision bumps its ``lockVersion``)."""
    return client.get(f"{IMPORTS}/{record['id']}", headers=bearer(user)).json()


def applied(client: TestClient, user: str, data: bytes, **kwargs) -> dict:
    response = apply(client, user, uploaded(client, user, data), **kwargs)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied", response.text
    return response.json()


def import_change_sets(session: Session, import_id: str) -> list[CoreChangeSet]:
    session.flush()
    return list(
        session.scalars(
            select(CoreChangeSet)
            .where(CoreChangeSet.related_type == "import", CoreChangeSet.related_id == import_id)
            .order_by(CoreChangeSet.id)
        )
    )


def field_changes(session: Session, change_set_id: str) -> list[CoreFieldChange]:
    return list(
        session.scalars(
            select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set_id).order_by(CoreFieldChange.id)
        )
    )


def airport_by_icao(session: Session, icao: str) -> OnboardingAirport:
    session.expire_all()
    return session.scalars(select(OnboardingAirport).where(OnboardingAirport.icao_code == icao)).one()


def recipients_of(session: Session, airport: OnboardingAirport) -> list[OnboardingRecipient]:
    return list(
        session.scalars(
            select(OnboardingRecipient)
            .where(OnboardingRecipient.airport_id == airport.id)
            .order_by(OnboardingRecipient.id)
        )
    )


def mailing_of(session: Session, airport: OnboardingAirport) -> OnboardingAirportMailing:
    return session.scalars(
        select(OnboardingAirportMailing).where(OnboardingAirportMailing.airport_id == airport.id)
    ).one()


def secret_of(session: Session, crypto: Crypto, change: CoreFieldChange, side: str = "new"):
    import json

    from pyservices.core.models.core import CoreFieldChangeSecret

    secret = session.get(CoreFieldChangeSecret, change.id)
    return json.loads(crypto.decrypt_bytes(getattr(secret, f"{side}_value_enc")))


SIMPLE = workbook(
    [Row("VXAA", iata="XAA"), Row("VXAB", apd="apd.one@example.com, apd.two@example.com", tm="tm@example.com")]
)


# --- POST /imports (§19.1) -----------------------------------------------------------------------------------------


def test_upload_success_and_shape(client: TestClient, boss: str, db_session: Session, tmp_path: Path) -> None:
    response = upload(client, boss, SIMPLE, filename="Master list.xlsx")
    assert response.status_code == 201, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == IMPORT_KEYS
    assert body["status"] == "preview_ready"
    assert body["sheetFormatVersion"] == "2026-10-v1"
    assert body["file"] == {"id": body["file"]["id"], "originalFilename": "Master list.xlsx", "sizeBytes": len(SIMPLE)}
    assert body["uploadedBy"] == {"userId": boss, "name": "Mira Sen"}
    assert body["uploadedAt"] == "2026-10-07T06:30:00.000Z"
    assert (body["appliedBy"], body["appliedAt"], body["cancelledBy"], body["cancelledAt"]) == (None, None, None, None)
    assert body["counts"] == {"total": 2, "added": 2, "updated": 0, "unchanged": 0, "skipped": 0, "conflicts": 0}
    assert (body["changesSheetRows"], body["changesSheetImported"], body["changeSetId"]) == (0, False, None)
    assert (body["error"], body["warnings"], body["lockVersion"]) == (None, [], 1)
    record = db_session.get(OnboardingImport, body["id"])
    assert record.preview_fingerprint is not None and len(record.preview_fingerprint) == 32
    assert record.uploaded_by_user_id == boss
    # The stored blob is encrypted; the upload writes no change set (§19.1 lists none).
    stored = [path for path in (tmp_path / "blobs").rglob("*") if path.is_file()]
    assert len(stored) == 1 and stored[0].read_bytes() != SIMPLE
    assert import_change_sets(db_session, body["id"]) == []


def test_upload_permissions(client: TestClient, admin: str, db_app) -> None:
    assert_error(upload(client, admin, SIMPLE), 403, "forbidden")
    assert_error(client.post(IMPORTS, files=upload_files(SIMPLE)), 403, "forbidden")
    expired = {"Authorization": f"Bearer {make_token(admin, expires_in=-60)}"}
    response = client.post(IMPORTS, files=upload_files(SIMPLE), headers=expired)
    assert (response.status_code, response.json()) == (401, {"error": "expired token"})


def test_upload_by_an_admin_with_the_permission(client: TestClient, uploader: str) -> None:
    assert upload(client, uploader, SIMPLE).status_code == 201


def test_upload_not_an_xlsx_is_422(client: TestClient, boss: str) -> None:
    body = assert_error(upload(client, boss, b"%PDF-1.7 not a workbook", "airports.xlsx"), 422, "validation_failed")
    assert body["details"] == [{"field": "file", "message": "not an .xlsx file"}]
    plain_zip = io.BytesIO()
    with zipfile.ZipFile(plain_zip, "w") as archive:
        archive.writestr("readme.txt", "hello")
    assert_error(upload(client, boss, plain_zip.getvalue()), 422, "validation_failed")
    missing = client.post(IMPORTS, files={"other": ("a.xlsx", SIMPLE)}, headers=bearer(boss))
    assert assert_error(missing, 422, "validation_failed")["details"][0]["field"] == "file"


def test_upload_over_5_mib_is_413(client: TestClient, boss: str) -> None:
    assert_error(upload(client, boss, b"x" * (5 * 1024 * 1024 + 1)), 413, "file_too_large")


def test_upload_while_an_import_is_open_is_409(client: TestClient, boss: str, db_session: Session) -> None:
    first = uploaded(client, boss, SIMPLE)
    assert_error(upload(client, boss, SIMPLE), 409, "import_in_progress")
    record = db_session.get(OnboardingImport, first["id"])
    record.status = "applying"
    db_session.commit()
    assert_error(upload(client, boss, SIMPLE), 409, "import_in_progress")


def _broken_xlsx() -> bytes:
    """Sniffs as an .xlsx (a zip with ``[Content_Types].xml`` and ``xl/``) but is no workbook."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "not xml")
    return buffer.getvalue()


def test_parse_errors_return_201_failed_with_a_safe_text(client: TestClient, boss: str) -> None:
    from .workbooks import AIRPORT_HEADERS

    secret = "apd.secret@example.com"
    no_tm = workbook([Row("VXAA", apd=secret)], headers=AIRPORT_HEADERS[:-1])
    for data, error in (
        (_broken_xlsx(), "The workbook cannot be read."),
        (no_tm, "Missing column: Email ID of Terminal Manager"),
        (workbook([Row("VXAA", apd=secret)], leading_rows=10), "Unsupported sheet format."),
    ):
        response = upload(client, boss, data)
        assert response.status_code == 201, response.text
        body = response.json()
        assert (body["status"], body["error"]) == ("failed", error)
        assert body["counts"]["total"] == 0 and secret not in response.text
    # A failed import is not open: the next upload is accepted.
    assert upload(client, boss, SIMPLE).json()["status"] == "preview_ready"


# --- GET /imports, GET /imports/{id} -------------------------------------------------------------------------------


def test_list_newest_first(client: TestClient, boss: str, now: Clock) -> None:
    first = applied(client, boss, SIMPLE)
    now.now = NOW + timedelta(minutes=5)
    second = uploaded(client, boss, workbook([Row("VXAC")]))
    response = client.get(IMPORTS, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (2, 1, 50, 1)
    assert [item["id"] for item in body["items"]] == [second["id"], first["id"]]
    assert set(body["items"][0]) == IMPORT_KEYS
    assert (
        client.get(IMPORTS, params={"limit": 1, "page": 2}, headers=bearer(boss)).json()["items"][0]["id"]
        == first["id"]
    )
    assert_error(client.get(IMPORTS, params={"limit": 101}, headers=bearer(boss)), 422, "validation_failed")


def test_list_and_get_need_the_permission(client: TestClient, boss: str, admin: str) -> None:
    record = uploaded(client, boss, SIMPLE)
    assert_error(client.get(IMPORTS, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.get(f"{IMPORTS}/{record['id']}", headers=bearer(admin)), 403, "forbidden")


def test_get_one(client: TestClient, boss: str) -> None:
    record = uploaded(client, boss, SIMPLE)
    response = client.get(f"{IMPORTS}/{record['id']}", headers=bearer(boss))
    assert response.status_code == 200 and response.json() == record
    assert_headers(response)
    assert_error(client.get(f"{IMPORTS}/{MISSING_ID}", headers=bearer(boss)), 404, "not_found")
    assert_error(client.get(f"{IMPORTS}/not-an-id", headers=bearer(boss)), 400, "bad_request")


# --- GET /imports/{id}/rows ----------------------------------------------------------------------------------------


def test_rows_shape_order_and_filters(client: TestClient, boss: str, admin: str) -> None:
    data = workbook(
        [Row("VXAA"), Row("bad"), Row("VXAB")],
        [Change("VXAA / XAA", "Airport Name", "Old", "New"), Change("VZZZ", "Airport Name")],
    )
    record = uploaded(client, boss, data)
    response = client.get(f"{IMPORTS}/{record['id']}/rows", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert body["total"] == 5
    first = body["items"][0]
    assert set(first) == ROW_KEYS
    assert [(item["sheet"], item["excelRow"]) for item in body["items"]] == [
        ("airports", 3),
        ("airports", 4),
        ("airports", 5),
        ("changes", 2),
        ("changes", 3),
    ]
    assert first["rawValues"]["ICAO Code"] == "VXAA" and first["icaoCode"] == "VXAA"
    assert [item["action"] for item in rows_of(client, boss, record["id"], sheet="changes")] == ["add", "skip"]
    skipped = rows_of(client, boss, record["id"], action="skip")
    assert [(item["sheet"], item["skipReason"]) for item in skipped] == [
        ("airports", "invalid ICAO"),
        ("changes", "airport not found"),
    ]
    assert len(rows_of(client, boss, record["id"], action="add,skip", sheet="airports")) == 3
    assert_error(
        client.get(f"{IMPORTS}/{record['id']}/rows", params={"action": "add,maybe"}, headers=bearer(boss)),
        422,
        "validation_failed",
    )
    assert_error(client.get(f"{IMPORTS}/{MISSING_ID}/rows", headers=bearer(boss)), 404, "not_found")
    assert_error(client.get(f"{IMPORTS}/{record['id']}/rows", headers=bearer(admin)), 403, "forbidden")


# --- PATCH /imports/{id}/rows/{rowId}, POST decide-all (§19.3) -----------------------------------------------------


@pytest.fixture
def conflict_import(client: TestClient, boss: str) -> dict:
    """An airport created in PyServices (history source ``admin_edit``) that the file changes: a conflict on name and
    city, plus a new APD address; and a new airport with an unrecognised operator (B6)."""
    created = client.post(
        f"{BASE}/airports",
        json=new_airport_body(icaoCode="VXCF", iataCode=None, name="Manual Name", city="Manual City"),
        headers=bearer(boss),
    )
    assert created.status_code == 201, created.text
    data = workbook(
        [
            Row("VXCF", name="Excel Name", city="Excel City", apd="apd@example.org, apd.new@example.com"),
            Row("VXNW", operator="Bhalla Aviation"),
        ]
    )
    return uploaded(client, boss, data)


def test_conflict_rows_start_as_keep_current(client: TestClient, boss: str, conflict_import: dict) -> None:
    assert conflict_import["counts"]["conflicts"] == 1 and conflict_import["counts"]["added"] == 1
    row = row_for(client, boss, conflict_import["id"], "VXCF")
    assert row["action"] == "conflict"
    assert row["diffs"] == [
        {"field": "name", "excelValue": "Excel Name", "currentValue": "Manual Name", "decision": "keep_current"},
        {"field": "city", "excelValue": "Excel City", "currentValue": "Manual City", "decision": "keep_current"},
        {
            "field": "apd_emails",
            "excelValue": ["apd.new@example.com", "apd@example.org"],
            "currentValue": ["apd@example.org"],
            "decision": "use_excel",
        },
    ]


def test_patch_row_decisions(
    client: TestClient, boss: str, admin: str, conflict_import: dict, db_session: Session
) -> None:
    row = row_for(client, boss, conflict_import["id"], "VXCF")
    url = f"{IMPORTS}/{conflict_import['id']}/rows/{row['id']}"
    response = client.patch(url, json={"decisions": {"name": "use_excel"}}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert set(response.json()) == ROW_KEYS
    assert [entry["decision"] for entry in response.json()["diffs"]] == ["use_excel", "keep_current", "use_excel"]
    assert import_change_sets(db_session, conflict_import["id"]) == []  # operational data, no change set
    for body, field in (
        ({"decisions": {"apd_emails": "keep_current"}}, "decisions.apd_emails"),
        ({"decisions": {"state": "use_excel"}}, "decisions.state"),  # not a diff of this row
        ({"operatorType": "private"}, "operatorType"),  # no operator type entry on this row
    ):
        assert assert_error(client.patch(url, json=body, headers=bearer(boss)), 422, "validation_failed")[
            "details"
        ] == [{"field": field, "message": body and _message(field)}]
    assert_error(client.patch(url, json={}, headers=bearer(boss)), 422, "validation_failed")
    assert_error(
        client.patch(url, json={"decisions": {"name": "maybe"}}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert_error(client.patch(url, json={"decisions": {"name": "use_excel"}}, headers=bearer(admin)), 403, "forbidden")
    assert_error(
        client.patch(
            f"{IMPORTS}/{conflict_import['id']}/rows/{MISSING_ID}", json={"operatorType": "aai"}, headers=bearer(boss)
        ),
        404,
        "not_found",
    )
    assert_error(
        client.patch(f"{IMPORTS}/{MISSING_ID}/rows/{row['id']}", json={"operatorType": "aai"}, headers=bearer(boss)),
        404,
        "not_found",
    )


def _message(field: str) -> str:
    return "this row has no operator type choice" if field == "operatorType" else "not a decidable field of this row"


def test_patch_on_an_update_row_is_422(client: TestClient, boss: str, data: Data) -> None:
    data.airport(icao_code="VXUP", name="Old Name")  # no history: an update, not a conflict
    record = uploaded(client, boss, workbook([Row("VXUP", name="New Name")]))
    row = row_for(client, boss, record["id"], "VXUP")
    assert row["action"] == "update"
    response = client.patch(
        f"{IMPORTS}/{record['id']}/rows/{row['id']}", json={"decisions": {"name": "keep_current"}}, headers=bearer(boss)
    )
    assert_error(response, 422, "validation_failed")


def test_patch_and_decide_all_only_while_preview_ready(client: TestClient, boss: str, conflict_import: dict) -> None:
    row = row_for(client, boss, conflict_import["id"], "VXCF")
    cancelled = client.post(
        f"{IMPORTS}/{conflict_import['id']}/cancel", json={"reason": "Wrong file"}, headers=bearer(boss)
    )
    assert cancelled.status_code == 200, cancelled.text
    url = f"{IMPORTS}/{conflict_import['id']}"
    assert_error(
        client.patch(f"{url}/rows/{row['id']}", json={"decisions": {"name": "use_excel"}}, headers=bearer(boss)),
        409,
        "wrong_state",
    )
    assert_error(
        client.post(f"{url}/decide-all", json={"decision": "use_excel"}, headers=bearer(boss)), 409, "wrong_state"
    )
    assert_error(client.post(f"{url}/preview", headers=bearer(boss)), 409, "wrong_state")


def test_decide_all(client: TestClient, boss: str, admin: str, conflict_import: dict, db_session: Session) -> None:
    url = f"{IMPORTS}/{conflict_import['id']}/decide-all"
    response = client.post(url, json={"decision": "use_excel"}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert set(response.json()) == IMPORT_KEYS
    row = row_for(client, boss, conflict_import["id"], "VXCF")
    assert [entry["decision"] for entry in row["diffs"]] == ["use_excel", "use_excel", "use_excel"]
    client.post(url, json={"decision": "keep_current"}, headers=bearer(boss))
    row = row_for(client, boss, conflict_import["id"], "VXCF")
    assert [entry["decision"] for entry in row["diffs"]] == ["keep_current", "keep_current", "use_excel"]
    new_row = row_for(client, boss, conflict_import["id"], "VXNW")
    assert new_row["diffs"][0]["decision"] == "other"  # the operator type entry is never touched
    assert import_change_sets(db_session, conflict_import["id"]) == []
    assert_error(client.post(url, json={"decision": "both"}, headers=bearer(boss)), 422, "validation_failed")
    assert_error(client.post(url, json={"decision": "use_excel"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(
        client.post(f"{IMPORTS}/{MISSING_ID}/decide-all", json={"decision": "use_excel"}, headers=bearer(boss)),
        404,
        "not_found",
    )


# --- POST /imports/{id}/preview (§19.4) ----------------------------------------------------------------------------


def test_rebuild_keeps_matching_decisions(
    client: TestClient, boss: str, admin: str, conflict_import: dict, data: Data, db_session: Session
) -> None:
    import_id = conflict_import["id"]
    row = row_for(client, boss, import_id, "VXCF")
    client.patch(
        f"{IMPORTS}/{import_id}/rows/{row['id']}", json={"decisions": {"name": "use_excel"}}, headers=bearer(boss)
    )
    new_row = row_for(client, boss, import_id, "VXNW")
    client.patch(f"{IMPORTS}/{import_id}/rows/{new_row['id']}", json={"operatorType": "private"}, headers=bearer(boss))
    # The city changes in PyServices meanwhile: that conflict's current value differs, so it starts over.
    airport = airport_by_icao(db_session, "VXCF")
    airport.city = "Changed City"
    data.commit()
    response = client.post(f"{IMPORTS}/{import_id}/preview", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json()["lockVersion"] == conflict_import["lockVersion"] + 3  # two decisions (B60) and the rebuild
    row = row_for(client, boss, import_id, "VXCF")
    assert [(entry["field"], entry["decision"]) for entry in row["diffs"]] == [
        ("name", "use_excel"),
        ("city", "keep_current"),
        ("apd_emails", "use_excel"),
    ]
    assert row["diffs"][1]["currentValue"] == "Changed City"
    assert row_for(client, boss, import_id, "VXNW")["diffs"][0]["decision"] == "private"
    assert import_change_sets(db_session, import_id) == []
    assert_error(client.post(f"{IMPORTS}/{import_id}/preview", headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(f"{IMPORTS}/{MISSING_ID}/preview", headers=bearer(boss)), 404, "not_found")


# --- POST /imports/{id}/apply (§19.5) ------------------------------------------------------------------------------


def test_apply_adds_airports_with_history(client: TestClient, boss: str, db_session: Session, crypto: Crypto) -> None:
    record = uploaded(client, boss, SIMPLE)
    response = apply(client, boss, record, reason="Initial seed from the master list")
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == IMPORT_KEYS
    assert body["status"] == "applied"
    assert body["appliedBy"] == {"userId": boss, "name": "Mira Sen"}
    assert body["appliedAt"] == "2026-10-07T06:30:00.000Z"
    assert body["counts"] == record["counts"]  # apply keeps the preview counts (B28)
    assert body["lockVersion"] == record["lockVersion"] + 1

    airport = airport_by_icao(db_session, "VXAB")
    assert (airport.source, airport.source_import_id, airport.operator_type) == (
        "excel_import",
        record["id"],
        "private",
    )
    assert (airport.email_contactable, airport.is_active, airport.atc_satco_applicable) == (True, True, False)
    people = recipients_of(db_session, airport)
    assert [(r.email, r.designation, r.mail_role, r.name, r.source) for r in people] == [
        ("apd.one@example.com", "apd", "to", None, "excel_import"),
        ("apd.two@example.com", "apd", "to", None, "excel_import"),
        ("tm@example.com", "terminal_manager", "cc", None, "excel_import"),
    ]
    assert all(r.source_import_id == record["id"] for r in people)
    mailing = mailing_of(db_session, airport)
    assert (mailing.auto_mailing_enabled, mailing.next_send_due_at, mailing.next_send_kind) == (False, None, None)
    assert airport_by_icao(db_session, "VXAA").iata_code == "XAA"

    (change_set,) = import_change_sets(db_session, record["id"])
    assert body["changeSetId"] == change_set.id
    assert (change_set.source, change_set.reason) == ("excel_import", "Initial seed from the master list")
    assert (change_set.timeline_type, change_set.timeline_id) == (None, None)
    assert (change_set.related_type, change_set.actor_user_id) == ("import", boss)
    changes = field_changes(db_session, change_set.id)
    assert {change.action for change in changes} == {"added"}
    assert {change.entity_type for change in changes} == {
        "onboarding_airports",
        "onboarding_airport_mailing",
        "onboarding_recipients",
    }
    added_airport = {c.field: c.new_value for c in changes if c.entity_id == airport.id}
    assert added_airport["source"] == "excel_import" and added_airport["icao_code"] == "VXAB"
    emails = [c for c in changes if c.field == "email"]
    assert len(emails) == 4 and all(c.is_sensitive for c in emails)
    assert_sensitive_only_in_secrets(db_session, crypto, changes)
    # F13: the import's change set appears on each airport's timeline.
    timeline = client.get(f"{BASE}/airports/{airport.id}/timeline", headers=bearer(boss)).json()
    assert [item["id"] for item in timeline["items"]] == [change_set.id]


def test_apply_with_start_mailing(client: TestClient, boss: str, db_session: Session) -> None:
    data = workbook([Row("VXAA"), Row("VXAB", apd=None, tm="tm@example.com"), Row("VXAC", apd="N/A (Military Base)")])
    applied(client, boss, data, start=True)
    with_to = mailing_of(db_session, airport_by_icao(db_session, "VXAA"))
    assert (with_to.auto_mailing_enabled, with_to.next_send_due_at, with_to.next_send_kind) == (True, NOW, "request")
    for icao in ("VXAB", "VXAC"):  # no usable To recipient
        mailing = mailing_of(db_session, airport_by_icao(db_session, icao))
        assert (mailing.auto_mailing_enabled, mailing.next_send_due_at) == (False, None)
    airport = airport_by_icao(db_session, "VXAC")
    assert (airport.email_contactable, airport.not_contactable_reason) == (False, "N/A (Military Base)")


def test_apply_errors(client: TestClient, boss: str, admin: str, data: Data, db_session: Session) -> None:
    existing = data.airport(icao_code="VXEX", name="Same Name")
    record = uploaded(client, boss, workbook([Row("VXEX", name="Same Name", apd=None), Row("VXNE")]))
    url = f"{IMPORTS}/{record['id']}/apply"
    assert_error(
        client.post(url, json={"startMailing": False, "lockVersion": 1}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert_error(apply(client, admin, record), 403, "forbidden")
    assert_error(
        client.post(
            f"{IMPORTS}/{MISSING_ID}/apply",
            json={"reason": "x", "startMailing": False, "lockVersion": 1},
            headers=bearer(boss),
        ),
        404,
        "not_found",
    )
    assert_error(apply(client, boss, record | {"lockVersion": 7}), 409, "stale")
    # The touched airport changed after the preview -> data_changed (rebuild).
    existing.lock_version += 1
    data.commit()
    assert_error(apply(client, boss, record), 409, "data_changed")
    assert db_session.get(OnboardingImport, record["id"]).status == "preview_ready"
    rebuilt = client.post(f"{IMPORTS}/{record['id']}/preview", headers=bearer(boss)).json()
    assert apply(client, boss, rebuilt).status_code == 200
    assert_error(apply(client, boss, rebuilt | {"lockVersion": rebuilt["lockVersion"] + 1}), 409, "wrong_state")


def test_apply_with_nothing_changed_writes_no_change_set(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    data.airport(icao_code="VXEX", name="Same Name")
    body = applied(client, boss, workbook([Row("VXEX", name="Same Name", apd=None)]))
    assert body["counts"]["unchanged"] == 1
    assert body["changeSetId"] is None
    assert import_change_sets(db_session, body["id"]) == []


def test_apply_that_fails_returns_200_with_status_failed_committed(
    client: TestClient, boss: str, db_session: Session, monkeypatch: pytest.MonkeyPatch, session_calls: list[int]
) -> None:
    """B19: the failure rolls back steps 1-5 only; the ``failed`` status is committed by the request."""
    record = uploaded(client, boss, SIMPLE)

    def broken(*args, **kwargs):
        raise RuntimeError("apd.secret@example.com")  # the message is never stored or returned

    monkeypatch.setattr(import_service, "_update_airport", broken)
    monkeypatch.setattr(import_service, "_add_airport", broken)
    response = apply(client, boss, record)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["status"], body["error"]) == ("failed", "RuntimeError")
    assert "apd.secret" not in response.text
    db_session.rollback()  # back to the request's last commit: the failed status is there, no airport
    db_session.expire_all()
    assert db_session.get(OnboardingImport, record["id"]).status == "failed"
    assert db_session.scalars(select(OnboardingAirport)).all() == []
    assert import_change_sets(db_session, record["id"]) == []
    assert upload(client, boss, SIMPLE).status_code == 201  # no longer open


# --- POST /imports/{id}/cancel (§19.6) -----------------------------------------------------------------------------


def test_cancel_writes_one_excel_import_change_set(
    client: TestClient, boss: str, admin: str, db_session: Session
) -> None:
    record = uploaded(client, boss, SIMPLE)
    url = f"{IMPORTS}/{record['id']}/cancel"
    assert_error(client.post(url, json={}, headers=bearer(boss)), 422, "validation_failed")
    assert_error(client.post(url, json={"reason": "Wrong file"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(
        client.post(f"{IMPORTS}/{MISSING_ID}/cancel", json={"reason": "x"}, headers=bearer(boss)), 404, "not_found"
    )
    response = client.post(url, json={"reason": "Wrong file"}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert body["status"] == "cancelled"
    assert body["cancelledBy"] == {"userId": boss, "name": "Mira Sen"}
    assert body["cancelledAt"] == "2026-10-07T06:30:00.000Z"
    (change_set,) = import_change_sets(db_session, record["id"])
    assert (change_set.source, change_set.reason, change_set.timeline_type) == ("excel_import", "Wrong file", None)
    (change,) = field_changes(db_session, change_set.id)
    assert (change.entity_type, change.entity_id, change.entity_label) == (
        "onboarding_imports",
        record["id"],
        "Excel import",
    )
    assert (change.field, change.action, change.old_value, change.new_value) == (
        "status",
        "changed",
        "preview_ready",
        "cancelled",
    )
    assert not change.is_sensitive
    assert_error(client.post(url, json={"reason": "Again"}, headers=bearer(boss)), 409, "wrong_state")
    applied_import = applied(client, boss, SIMPLE)
    assert_error(
        client.post(f"{IMPORTS}/{applied_import['id']}/cancel", json={"reason": "x"}, headers=bearer(boss)),
        409,
        "wrong_state",
    )


def test_cancel_a_crashed_apply_after_30_minutes(
    client: TestClient, boss: str, db_session: Session, now: Clock
) -> None:
    record = uploaded(client, boss, SIMPLE)
    row = db_session.get(OnboardingImport, record["id"])
    row.status = "applying"
    db_session.commit()
    url = f"{IMPORTS}/{record['id']}/cancel"
    now.now = NOW + timedelta(minutes=30)
    assert_error(client.post(url, json={"reason": "Stuck"}, headers=bearer(boss)), 409, "wrong_state")
    now.now = NOW + timedelta(minutes=30, seconds=1)
    response = client.post(url, json={"reason": "Stuck"}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    (change_set,) = import_change_sets(db_session, record["id"])
    assert field_changes(db_session, change_set.id)[0].old_value == "applying"


# --- GET /imports/{id}/file ----------------------------------------------------------------------------------------


def test_download_the_file_is_logged_as_access(client: TestClient, boss: str, admin: str, db_session: Session) -> None:
    record = uploaded(client, boss, SIMPLE)
    response = client.get(f"{IMPORTS}/{record['id']}/file", headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.content == SIMPLE
    assert response.headers["Content-Type"] == XLSX
    assert response.headers["Content-Disposition"] == (
        "attachment; filename=\"airports.xlsx\"; filename*=UTF-8''airports.xlsx"
    )
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    (change_set,) = import_change_sets(db_session, record["id"])
    assert (change_set.source, change_set.reason, change_set.timeline_type) == ("access", None, None)
    (change,) = field_changes(db_session, change_set.id)
    assert (change.entity_type, change.entity_id, change.field, change.action) == (
        "onboarding_imports",
        record["id"],
        "file",
        "viewed",
    )
    assert_error(client.get(f"{IMPORTS}/{record['id']}/file", headers=bearer(admin)), 403, "forbidden")
    assert_error(client.get(f"{IMPORTS}/{MISSING_ID}/file", headers=bearer(boss)), 404, "not_found")


# --- B4: conflicts -------------------------------------------------------------------------------------------------


def test_b4_untouched_conflict_keeps_the_pyservices_value(
    client: TestClient, boss: str, conflict_import: dict, db_session: Session
) -> None:
    response = apply(client, boss, conflict_import)
    assert response.status_code == 200 and response.json()["status"] == "applied", response.text
    airport = airport_by_icao(db_session, "VXCF")
    assert (airport.name, airport.city) == ("Manual Name", "Manual City")
    # The email change is always applied: the new address is a new To recipient.
    assert sorted(r.email for r in recipients_of(db_session, airport)) == ["apd.new@example.com", "apd@example.org"]


def test_b4_use_excel_applies_the_file_value(
    client: TestClient, boss: str, conflict_import: dict, db_session: Session
) -> None:
    row = row_for(client, boss, conflict_import["id"], "VXCF")
    client.patch(
        f"{IMPORTS}/{conflict_import['id']}/rows/{row['id']}",
        json={"decisions": {"city": "use_excel"}},
        headers=bearer(boss),
    )
    body = apply(client, boss, reloaded(client, boss, conflict_import)).json()
    airport = airport_by_icao(db_session, "VXCF")
    assert (airport.name, airport.city, airport.lock_version) == ("Manual Name", "Excel City", 2)
    changes = field_changes(db_session, body["changeSetId"])
    city = [c for c in changes if c.entity_id == airport.id and c.field == "city"]
    assert [(c.action, c.old_value, c.new_value) for c in city] == [("changed", "Manual City", "Excel City")]
    assert not [c for c in changes if c.entity_id == airport.id and c.field == "name"]


def test_b4_decide_all_use_excel(client: TestClient, boss: str, conflict_import: dict, db_session: Session) -> None:
    client.post(f"{IMPORTS}/{conflict_import['id']}/decide-all", json={"decision": "use_excel"}, headers=bearer(boss))
    apply(client, boss, reloaded(client, boss, conflict_import))
    airport = airport_by_icao(db_session, "VXCF")
    assert (airport.name, airport.city) == ("Excel Name", "Excel City")


def test_b4_no_decisions_missing_code() -> None:
    from pyservices.core.http import UNIQUE_KEY_CODES

    assert "decisions_missing" not in str(UNIQUE_KEY_CODES)
    assert "decisions_missing" not in Path(import_service.__file__).read_text(encoding="utf-8")


# --- B6: unrecognised operator ------------------------------------------------------------------------------------


def test_b6_operator_type_choice(client: TestClient, boss: str, conflict_import: dict, db_session: Session) -> None:
    row = row_for(client, boss, conflict_import["id"], "VXNW")
    assert row["action"] == "add"
    assert row["diffs"] == [
        {"field": "operator_type", "excelValue": "Bhalla Aviation", "currentValue": None, "decision": "other"}
    ]
    url = f"{IMPORTS}/{conflict_import['id']}/rows/{row['id']}"
    assert_error(client.patch(url, json={"operatorType": "airline"}, headers=bearer(boss)), 422, "validation_failed")
    response = client.patch(url, json={"operatorType": "defence"}, headers=bearer(boss))
    assert response.json()["diffs"][0]["decision"] == "defence"
    client.patch(url, json={"operatorType": "private"}, headers=bearer(boss))
    apply(client, boss, reloaded(client, boss, conflict_import))
    airport = airport_by_icao(db_session, "VXNW")
    assert (airport.operator_type, airport.atc_satco_applicable) == ("private", False)


def test_b6_untouched_choice_stays_other(client: TestClient, boss: str, db_session: Session) -> None:
    applied(client, boss, workbook([Row("VXOT", operator="Statesman Air")]))
    assert airport_by_icao(db_session, "VXOT").operator_type == "other"


# --- B3: the Changes sheet -----------------------------------------------------------------------------------------


def test_b3_changes_sheet(client: TestClient, boss: str, data: Data, db_session: Session, crypto: Crypto) -> None:
    existing = data.airport(icao_code="VXLV", name="Live Airport")
    changes = [
        Change("VXAA / XAA", "Airport Name", "Old Name", "Test Airport", "Renamed by the operator"),
        Change("VXAA", "Email ID of APD", "old@example.com", "apd.vxaa@example.com"),
        Change("vxlv", "All Fields (New Entry)", None, "Live Airport, Test State", "Added in 2024"),
        Change("VXLV / -", "Runway Length", "2000", "2400", "Extended"),
        Change("VXZZ", "Airport Name", "a", "b"),
    ]
    record = uploaded(client, boss, workbook([Row("VXAA", iata="XAA")], changes))
    assert record["changesSheetRows"] == 5
    assert record["counts"]["total"] == 1  # the airports sheet only (B28)
    rows = rows_of(client, boss, record["id"], sheet="changes")
    assert [row["action"] for row in rows] == ["add", "add", "add", "add", "skip"]
    assert rows[3]["rawValues"]["_warnings"] == ["field not mapped — recorded as description only"]
    assert "_warnings" not in rows[0]["rawValues"]
    assert rows[2]["airportId"] == existing.id and rows[0]["airportId"] is None
    body = apply(client, boss, record).json()
    assert body["changesSheetImported"] is True

    airport = airport_by_icao(db_session, "VXAA")
    log_sets = [
        cs
        for cs in import_change_sets(db_session, record["id"])
        if cs.reason == "From Excel change log (original date unknown)"
    ]
    assert len(log_sets) == 4  # one change set per Changes row (F17)
    assert all(cs.source == "excel_import" and cs.timeline_type == "airport" for cs in log_sets)
    assert all(cs.occurred_at == NOW for cs in log_sets)
    first, second, third, fourth = (field_changes(db_session, cs.id) for cs in log_sets)
    assert log_sets[0].timeline_id == airport.id and log_sets[2].timeline_id == existing.id
    assert [(c.field, c.action, c.old_value, c.new_value, c.is_sensitive) for c in first[:1]] == [
        ("name", "changed", "Old Name", "Test Airport", False)
    ]
    assert (first[1].field, first[1].is_sensitive) == ("excel_description", True)
    assert secret_of(db_session, crypto, first[1]) == "Renamed by the operator"
    assert [(c.field, c.is_sensitive) for c in second] == [("apd_email", True)]
    assert (secret_of(db_session, crypto, second[0], "old"), secret_of(db_session, crypto, second[0])) == (
        "old@example.com",
        "apd.vxaa@example.com",
    )
    assert [(c.field, c.action, c.is_sensitive) for c in third] == [
        ("excel_new_value", "added", True),
        ("excel_description", "added", True),
    ]
    assert secret_of(db_session, crypto, third[0]) == "Live Airport, Test State"
    # A field outside the mapping: no change on a real column, one sensitive description only.
    assert [(c.entity_type, c.field, c.action, c.is_sensitive) for c in fourth] == [
        ("onboarding_airports", "excel_description", "added", True)
    ]
    assert secret_of(db_session, crypto, fourth[0]) == "Runway Length: 2000 → 2400 — Extended"
    for changes_of_row in (first, second, third, fourth):
        assert_sensitive_only_in_secrets(db_session, crypto, changes_of_row)
    # History masking (§4.8): excel_description is shown as ••••.
    detail = client.get(f"{BASE}/change-sets/{log_sets[3].id}", headers=bearer(boss)).json()
    assert detail["fieldChanges"][0]["newValue"] == "••••"

    # The change log is imported once: a later file's Changes rows are skipped.
    later = uploaded(client, boss, workbook([Row("VXAA", iata="XAA")], [Change("VXAA", "Airport Name", "x", "y")]))
    assert [(r["action"], r["skipReason"]) for r in rows_of(client, boss, later["id"], sheet="changes")] == [
        ("skip", "change log already imported")
    ]


def test_changes_sheet_imported_only_with_an_add_row(client: TestClient, boss: str) -> None:
    body = applied(client, boss, workbook([Row("VXAA")], [Change("VXZZ")]))
    assert (body["changesSheetRows"], body["changesSheetImported"]) == (1, False)
    later = uploaded(client, boss, workbook([Row("VXAB")], [Change("VXAA", "Airport Name", "x", "Test Airport")]))
    assert rows_of(client, boss, later["id"], sheet="changes")[0]["action"] == "add"


# --- H3: same file -------------------------------------------------------------------------------------------------


def test_h3_same_file_warning(client: TestClient, boss: str) -> None:
    first = applied(client, boss, SIMPLE)
    again = uploaded(client, boss, SIMPLE)
    assert again["status"] == "preview_ready"
    assert again["warnings"] == [
        {"code": "same_file_already_imported", "importId": first["id"], "appliedAt": "2026-10-07T06:30:00.000Z"}
    ]
    assert again["counts"]["unchanged"] == 2


# --- Updates, §8.8, re-import stability (B28) ----------------------------------------------------------------------


def test_update_applies_fields_and_emails_then_rule_8_8(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport(icao_code="VXUP", name="Old Name", iata_code=None)
    to = data.recipient(airport, email="apd.old@example.com")
    record = uploaded(
        client, boss, workbook([Row("VXUP", iata="XUP", name="New Name", apd=None, tm="TM.New@example.com")])
    )
    row = row_for(client, boss, record["id"], "VXUP")
    assert row["action"] == "update"
    assert [(d["field"], d["decision"]) for d in row["diffs"]] == [
        ("name", "use_excel"),
        ("iata_code", "use_excel"),
        ("apd_emails", "use_excel"),
        ("terminal_manager_emails", "use_excel"),
    ]
    body = apply(client, boss, record).json()
    airport = airport_by_icao(db_session, "VXUP")
    assert (airport.name, airport.iata_code, airport.lock_version) == ("New Name", "XUP", 2)
    db_session.refresh(to)
    assert (to.mail_role, to.deleted_at, to.lock_version) == ("none", None, 2)
    new = [r for r in recipients_of(db_session, airport) if r.id != to.id]
    assert [(r.email, r.designation, r.mail_role) for r in new] == [("TM.New@example.com", "terminal_manager", "cc")]
    mailing = mailing_of(db_session, airport)
    assert (mailing.pause_code, mailing.pause_source) == ("no_to_recipient", "system")  # §8.8: no usable To left
    changes = field_changes(db_session, body["changeSetId"])
    assert ("onboarding_airport_mailing", "pause_code") in {(c.entity_type, c.field) for c in changes}
    assert ("onboarding_recipients", "mail_role", "to", "none") in {
        (c.entity_type, c.field, c.old_value, c.new_value) for c in changes
    }


def test_reimport_after_a_removal_is_stable(client: TestClient, boss: str, db_session: Session) -> None:
    applied(client, boss, workbook([Row("VXRS", apd="a@example.com; b@example.com")]))
    second = workbook([Row("VXRS", apd="a@example.com")])
    body = applied(client, boss, second)
    assert body["counts"]["updated"] == 1
    airport = airport_by_icao(db_session, "VXRS")
    roles = {r.email: r.mail_role for r in recipients_of(db_session, airport)}
    assert roles == {"a@example.com": "to", "b@example.com": "none"}
    again = uploaded(client, boss, second)
    assert row_for(client, boss, again["id"], "VXRS")["action"] == "unchanged"
    client.post(f"{IMPORTS}/{again['id']}/cancel", json={"reason": "Checked only"}, headers=bearer(boss))
    # An address that is a live recipient (even with role none) is not added again.
    back = uploaded(client, boss, workbook([Row("VXRS", apd="a@example.com, B@example.com")]))
    assert row_for(client, boss, back["id"], "VXRS")["action"] == "unchanged"


def test_airports_missing_from_the_file_are_untouched(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    other = data.airport(icao_code="VXOT")
    data.recipient(other)
    before = (other.lock_version, other.name, other.updated_at)
    applied(client, boss, workbook([Row("VXAA")]))
    db_session.refresh(other)
    assert (other.lock_version, other.name, other.updated_at) == before
    assert mailing_of(db_session, other).pause_code is None
    assert [r.mail_role for r in recipients_of(db_session, other)] == ["to"]


def test_logs_hold_no_cell_content(client: TestClient, boss: str, log_lines: Callable[[], list[str]]) -> None:
    data = workbook([Row("VXLG", name="Secret Field Airport", apd="apd.private@example.com")])
    record = uploaded(client, boss, data)
    apply(client, boss, record)
    lines = "\n".join(log_lines())
    assert "/api/v1/onboarding/imports/{import_id}/apply" in lines
    for secret in ("apd.private@example.com", "Secret Field Airport"):
        assert secret not in lines


# --- B29: the fingerprint covers every file ICAO and IATA -----------------------------------------------------------


def _rebuilt_and_applied(client: TestClient, user: str, record: dict) -> dict:
    assert_error(apply(client, user, record), 409, "data_changed")
    rebuilt = client.post(f"{IMPORTS}/{record['id']}/preview", headers=bearer(user))
    assert rebuilt.status_code == 200, rebuilt.text
    response = apply(client, user, rebuilt.json())
    assert response.status_code == 200 and response.json()["status"] == "applied", response.text
    return response.json()


def test_b29_airport_created_with_an_add_rows_icao(client: TestClient, boss: str, db_session: Session) -> None:
    record = uploaded(client, boss, workbook([Row("VXQA")]))
    created = client.post(
        f"{BASE}/airports", json=new_airport_body(icaoCode="VXQA", iataCode=None), headers=bearer(boss)
    )
    assert created.status_code == 201, created.text
    body = _rebuilt_and_applied(client, boss, record)
    assert body["counts"]["added"] == 0  # the rebuilt preview compares with the new airport instead
    assert airport_by_icao(db_session, "VXQA").source == "manual"


def test_b29_airport_created_with_an_add_rows_iata(client: TestClient, boss: str, db_session: Session) -> None:
    record = uploaded(client, boss, workbook([Row("VXQB", iata="XQB")]))
    created = client.post(
        f"{BASE}/airports", json=new_airport_body(icaoCode="VXQC", iataCode="XQB"), headers=bearer(boss)
    )
    assert created.status_code == 201, created.text
    _rebuilt_and_applied(client, boss, record)
    assert airport_by_icao(db_session, "VXQB").iata_code is None  # the rebuilt preview warned: used by another airport


def test_b29_changes_row_airport_deleted_after_the_preview(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    live = data.airport(icao_code="VXQD")
    record = uploaded(client, boss, workbook([Row("VXQE")], [Change("VXQD", "Airport Name", "Old", "Test Airport")]))
    assert row_for(client, boss, record["id"], "VXQD", sheet="changes")["action"] == "add"
    deleted = client.post(
        f"{BASE}/airports/{live.id}/delete",
        json={"reason": "Closed", "lockVersion": live.lock_version},
        headers=bearer(boss),
    )
    assert deleted.status_code == 200, deleted.text
    body = _rebuilt_and_applied(client, boss, record)
    assert (body["changesSheetRows"], body["changesSheetImported"]) == (1, False)  # the rebuilt row is a skip
    reasons = {cs.reason for cs in import_change_sets(db_session, record["id"])}
    assert "From Excel change log (original date unknown)" not in reasons


def test_b29_change_log_row_refuses_a_deleted_airport(
    client: TestClient, boss: str, data: Data, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Backstop: even when the fingerprint check is passed, a deleted airport fails the apply (B19 path)."""
    live = data.airport(icao_code="VXQF")
    record = uploaded(client, boss, workbook([Row("VXQG")], [Change("VXQF", "Airport Name", "Old", "Test Airport")]))
    stored = db_session.get(OnboardingImport, record["id"]).preview_fingerprint
    monkeypatch.setattr(import_service, "fingerprint", lambda session, rows: stored)
    live.deleted_at, live.deleted_by = NOW, boss
    data.commit()
    response = apply(client, boss, record)
    assert response.status_code == 200, response.text
    assert (response.json()["status"], response.json()["error"]) == ("failed", "WrongState")
    assert import_change_sets(db_session, record["id"]) == []
