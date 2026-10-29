"""Group 16 — Exports (PRD API §20, B42, §25): every dataset with its filters, CSV with BOM and XLSX, the formula
prefix, masked answers, the 50 000 row limit, the file name, the access row; the full bank export opens only with the
password from ``X-Export-Password``, which is in no row and no log line. Fake bank values, example.com addresses."""

import csv
import io
import logging
from collections.abc import Callable
from datetime import UTC, datetime

import msoffcrypto
import openpyxl
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingAnswerSet
from pyservices.modules.onboarding.services import exports as export_service

from .answer_data import accounts_of, bank, give_status, make_set, submission
from .conftest import bearer
from .factory import Data
from .test_airports import assert_error, assert_headers
from .workbooks import upload_files

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
CR, LF = chr(13), chr(10)
FORMULA_STARTS = ["=SUM(A1)", "+1 risk", "-1 risk", "@risk", "\trisk", "\rrisk"]


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


@pytest.fixture
def exporter(admin: str, grant: Callable) -> str:
    grant(admin, "onboarding.data.export")
    return admin


def csv_rows(response) -> list[list[str]]:
    assert response.content.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM
    return list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"), newline="")))


def xlsx_rows(content: bytes) -> list[list]:
    workbook = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    return [list(row) for row in workbook.active.iter_rows(values_only=True)]


def export_rows(db_session: Session) -> list[CoreFieldChange]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(CoreFieldChange)
            .join(CoreChangeSet, CoreChangeSet.id == CoreFieldChange.change_set_id)
            .where(CoreChangeSet.source == "access", CoreFieldChange.action == "exported")
            .order_by(CoreFieldChange.id)
        )
    )


def current_set(db_session: Session, airport: OnboardingAirport, content=None) -> OnboardingAnswerSet:
    answer_set = make_set(db_session, airport, content)
    answer_set.status, answer_set.version_number, answer_set.reviewed_at = "confirmed", 1, NOW
    db_session.get(OnboardingAirport, airport.id).current_answer_set_id = answer_set.id
    db_session.commit()
    return answer_set


def assert_download(response, name: str) -> None:
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.headers["Content-Disposition"] == f'attachment; filename="{name}"'
    assert response.headers["X-Content-Type-Options"] == "nosniff"


# --- §20.1 ---------------------------------------------------------------------------------------------------------


def test_airports_csv_and_xlsx_with_filters(client: TestClient, exporter: str, data: Data, db_session: Session) -> None:
    data.airport(icao_code="VAAA", state="Kerala")
    data.airport(icao_code="VAAB", state="Goa")
    response = client.get(f"{BASE}/exports/airports?format=csv&state=Kerala", headers=bearer(exporter))
    assert_download(response, "onboarding-airports-2026-10-07.csv")
    assert response.headers["Content-Type"].startswith("text/csv")
    header, *rows = csv_rows(response)
    assert header[:3] == ["id", "icaoCode", "iataCode"] and "mailing.state" in header and "recipients.to" in header
    assert [row[1] for row in rows] == ["VAAA"]
    [row] = export_rows(db_session)
    assert (row.entity_type, row.field, row.is_sensitive) == ("export", None, False)
    assert row.new_value == {"dataset": "airports", "format": "csv", "rowCount": 1, "filters": {"state": "Kerala"}}
    change_set = db_session.get(CoreChangeSet, row.change_set_id)
    assert (change_set.source, change_set.actor_user_id, change_set.timeline_type) == ("access", exporter, None)

    response = client.get(f"{BASE}/exports/airports?format=xlsx", headers=bearer(exporter))
    assert_download(response, "onboarding-airports-2026-10-07.xlsx")
    _, header, *rows = xlsx_rows(response.content)
    assert [row[1] for row in rows] == ["VAAB", "VAAA"]  # B87: by state (Goa, Kerala)
    assert export_rows(db_session)[-1].new_value["format"] == "xlsx"


def test_formula_injection_prefix(client: TestClient, exporter: str, data: Data) -> None:
    for index, name in enumerate(FORMULA_STARTS):
        data.airport(icao_code=f"VAB{chr(65 + index)}", name=name)
    _, *rows = csv_rows(client.get(f"{BASE}/exports/airports?format=csv", headers=bearer(exporter)))
    assert [row[3] for row in rows] == ["'" + name for name in FORMULA_STARTS]
    _, _, *rows = xlsx_rows(client.get(f"{BASE}/exports/airports?format=xlsx", headers=bearer(exporter)).content)
    # XML reads a stored CR back as LF; the prefix is what counts. B87: rows by name (one state).
    assert sorted(row[3] for row in rows) == sorted("'" + name.replace(CR, LF) for name in FORMULA_STARTS)


def test_row_limit(client: TestClient, exporter: str, data: Data, monkeypatch: pytest.MonkeyPatch) -> None:
    data.airport()
    data.airport()
    monkeypatch.setattr(export_service, "MAX_ROWS", 1)
    body = assert_error(
        client.get(f"{BASE}/exports/airports?format=csv", headers=bearer(exporter)), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "dataset", "message": "more than 1 rows; narrow the filters"}]


def test_recipients(client: TestClient, exporter: str, data: Data, grant: Callable, db_session: Session) -> None:
    airport = data.airport(icao_code="VACC")
    data.recipient(airport, email="apd@example.org")
    gone = data.recipient(airport, email="old@example.org", mail_role="cc", designation="other")
    gone.deleted_at = NOW
    data.commit()
    data.recipient(data.airport(icao_code="VACD"), email="other@example.org")
    header, *rows = csv_rows(client.get(f"{BASE}/exports/recipients?format=csv", headers=bearer(exporter)))
    assert header[:2] == ["icaoCode", "id"] and "bounce.count" in header
    assert [(row[0], row[header.index("email")]) for row in rows] == [
        ("VACC", "apd@example.org"),
        ("VACD", "other@example.org"),
    ]
    one = csv_rows(client.get(f"{BASE}/exports/recipients?format=csv&airportId={airport.id}", headers=bearer(exporter)))
    assert len(one) == 2
    url = f"{BASE}/exports/recipients?format=csv&airportId={airport.id}&deleted=include"
    assert_error(client.get(url, headers=bearer(exporter)), 403, "forbidden")
    grant(exporter, "onboarding.records.delete")
    assert len(csv_rows(client.get(url, headers=bearer(exporter)))) == 3
    assert_error(
        client.get(f"{BASE}/exports/recipients?format=csv&airportId={new_id()}", headers=bearer(exporter)),
        404,
        "not_found",
    )
    assert export_rows(db_session)[0].new_value["dataset"] == "recipients"


def test_answers_masked(client: TestClient, exporter: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VADD")
    current_set(db_session, airport)
    data.airport(icao_code="VADE")  # no current set: no row
    response = client.get(f"{BASE}/exports/answers?format=csv", headers=bearer(exporter))
    assert_download(response, "onboarding-answers-2026-10-07.csv")
    header, *rows = csv_rows(response)
    assert len(rows) == 1
    row = dict(zip(header, rows[0], strict=True))
    assert (row["icaoCode"], row["versionNumber"], row["slot_format"], row["ppr_mandatory"]) == (
        "VADD",
        "1",
        "true",
        "false",
    )
    assert row["contacts.aocc"] == "AOCC /  / aocc@example.com / 044 1234 5678"
    account = row["bankAccounts.bank_aai_ans"]
    assert account.startswith(
        "1: T•••• A•••• A•••• / Test Bank, Main Branch / ••••7890 / ABCD0•••••• / b•••@example.com"
    )
    assert "1234567890" not in response.text and "ABCD0123456" not in response.text
    assert "billing@example.com" not in response.text


def test_emails_with_filters(client: TestClient, exporter: str, data: Data) -> None:
    airport = data.airport(icao_code="VAEE")
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="sent")
    data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    header, *rows = csv_rows(client.get(f"{BASE}/exports/emails?format=csv&status=sent", headers=bearer(exporter)))
    assert "airport.icaoCode" in header and [row[header.index("status")] for row in rows] == ["sent"]
    body = assert_error(
        client.get(f"{BASE}/exports/emails?format=csv&status=lost", headers=bearer(exporter)), 422, "validation_failed"
    )
    assert body["details"][0]["field"] == "status"


def test_history_needs_history_view_and_core_needs_a_superadmin(
    client: TestClient, exporter: str, boss: str, grant: Callable, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    changes = ChangeRecorder(
        db_session, module="onboarding", actor=SYSTEM, source="system", timeline=("airport", airport.id)
    )
    changes.changed("onboarding_airports", airport.id, "label", "city", "Old City", "Test City")
    core = ChangeRecorder(db_session, module="core", actor=SYSTEM, source="settings")
    core.added("core_settings", new_id(), "mailing.enabled", {"mailing.enabled": True})
    data.commit()
    grant(exporter, "onboarding.history.view")
    header, *rows = csv_rows(client.get(f"{BASE}/exports/history?format=csv", headers=bearer(exporter)))
    assert [row[0] for row in rows] == [changes.change_set_id] and "summary" in header
    assert rows[0][header.index("summary")] == "label: city Old City → Test City"
    body = assert_error(
        client.get(f"{BASE}/exports/history?format=csv&module=core", headers=bearer(exporter)),
        403,
        "superadmin_required",
    )
    assert body["code"] == "superadmin_required"
    _, *rows = csv_rows(client.get(f"{BASE}/exports/history?format=csv&module=core", headers=bearer(boss)))
    assert [row[0] for row in rows] == [core.change_set_id]
    assert export_rows(db_session)[-1].new_value["filters"] == {"module": "core"}


def test_errors_and_permissions(client: TestClient, admin: str, exporter: str, grant: Callable) -> None:
    assert_error(client.get(f"{BASE}/exports/answers?format=csv", headers=bearer(admin + "x")), 403, "forbidden")
    assert_error(client.get(f"{BASE}/exports/nothing?format=csv", headers=bearer(exporter)), 404, "not_found")
    for query in ("", "?format=pdf"):
        body = assert_error(
            client.get(f"{BASE}/exports/answers{query}", headers=bearer(exporter)), 422, "validation_failed"
        )
        assert body["details"][0]["field"] == "format"
    grant(exporter, "onboarding.history.view", False)  # on by default for admins
    assert_error(client.get(f"{BASE}/exports/history?format=csv", headers=bearer(exporter)), 403, "forbidden")
    assert_error(client.get(f"{BASE}/exports/answers?format=csv"), 403, "forbidden")
    expired = client.get(f"{BASE}/exports/answers?format=csv", headers=bearer(exporter, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


def test_without_data_export(client: TestClient, admin: str) -> None:
    for dataset in ("airports", "recipients", "answers", "emails", "history"):
        assert_error(client.get(f"{BASE}/exports/{dataset}?format=csv", headers=bearer(admin)), 403, "forbidden")


# --- §20.2 ---------------------------------------------------------------------------------------------------------


def open_with(content: bytes, password: str) -> list[list]:
    office = msoffcrypto.OfficeFile(io.BytesIO(content))
    office.load_key(password=password)
    plain = io.BytesIO()
    office.decrypt(plain)
    return xlsx_rows(plain.getvalue())


def bank_body(**values) -> dict:
    return {"airportIds": None, "reason": "Payment set-up"} | values


def test_bank_export_opens_only_with_the_password(
    client: TestClient,
    boss: str,
    data: Data,
    db_session: Session,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    first = data.airport(icao_code="VAFA", name="First Test Airport")
    content = submission(accounts=[bank(), bank("other_agency_fees", 1, fee_description="Fuel throughput fee")])
    answer_set = current_set(db_session, first, content)
    accounts = accounts_of(db_session, answer_set.id)
    give_status(db_session, accounts[0], "valid")
    second = data.airport(icao_code="VAFB")
    removed = current_set(
        db_session, second, submission(accounts=[bank(), bank(position=2, account_number="999988887777")])
    )
    gone = accounts_of(db_session, removed.id)[1]
    gone.removed_at, gone.removed_by_user_id = NOW, boss
    data.commit()
    data.airport(icao_code="VAFC")  # no current set: not exported

    response = client.post(f"{BASE}/exports/bank", json=bank_body(), headers=bearer(boss))
    assert_download(response, "onboarding-bank-2026-10-07.xlsx")
    password = response.headers["X-Export-Password"]
    assert len(password) == 16  # secrets.token_urlsafe(12)
    with pytest.raises(Exception):  # noqa: B017 - encrypted: openpyxl cannot read it
        xlsx_rows(response.content)
    with pytest.raises(Exception):  # noqa: B017 - a wrong password does not open it
        open_with(response.content, "wrong-password")
    header, *rows = open_with(response.content, password)
    assert header == list(export_service.BANK_HEADERS)
    assert rows == [
        [
            "VAFA",
            "First Test Airport",
            "bank_aai_ans",
            1,
            "Test Airport Authority",
            "Test Bank, Main Branch",
            "1234567890",
            "ABCD0123456",
            "billing@example.com",
            None,
            "valid",
        ],
        [
            "VAFA",
            "First Test Airport",
            "other_agency_fees",
            1,
            "Test Airport Authority",
            "Test Bank, Main Branch",
            "1234567890",
            "ABCD0123456",
            "billing@example.com",
            "Fuel throughput fee",
            rows[1][10],
        ],
        ["VAFB", "Test Airport", "bank_aai_ans", 1, *rows[2][4:]],
    ]
    assert "999988887777" not in str(rows)  # a removed account is left out

    # The exported row (B42) as §15.6 reads it; the password is in no row and no log line.
    [row] = export_rows(db_session)
    assert row.new_value == {"what": "bank_export", "rowCount": 3, "airportIds": [first.id, second.id]}
    change_set = db_session.get(CoreChangeSet, row.change_set_id)
    assert (change_set.source, change_set.reason, change_set.timeline_type) == ("access", "Payment set-up", None)
    log = client.get(f"{BASE}/history/bank-access", headers=bearer(boss)).json()["items"]
    assert [(item["what"], item["rowCount"], item["entityId"]) for item in log] == [("bank_export", 3, row.entity_id)]
    stored = " ".join(
        str(value) for item in db_session.scalars(select(CoreFieldChange)) for value in (item.old_value, item.new_value)
    )
    assert password not in stored and password not in str(change_set.reason)
    assert all(
        password not in record.getMessage() and password not in str(record.__dict__) for record in caplog.records
    )


def test_bank_export_airport_ids(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    first = data.airport(icao_code="VAGA")
    current_set(db_session, first)
    second = data.airport(icao_code="VAGB")
    current_set(db_session, second)
    no_set = data.airport(icao_code="VAGC")
    deleted = data.airport(icao_code="VAGD", deleted_at=NOW)

    response = client.post(f"{BASE}/exports/bank", json=bank_body(airportIds=[second.id]), headers=bearer(boss))
    _, *rows = open_with(response.content, response.headers["X-Export-Password"])
    assert [row[0] for row in rows] == ["VAGB"]
    assert export_rows(db_session)[-1].new_value["airportIds"] == [second.id]

    unknown = new_id()
    body = assert_error(
        client.post(
            f"{BASE}/exports/bank",
            json=bank_body(airportIds=[first.id, no_set.id, deleted.id, unknown]),
            headers=bearer(boss),
        ),
        422,
        "validation_failed",
    )
    assert [(detail["field"], detail["airportId"]) for detail in body["details"]] == [
        ("airportIds.1", no_set.id),
        ("airportIds.2", deleted.id),
        ("airportIds.3", unknown),
    ]
    assert len(export_rows(db_session)) == 1  # nothing written for the refused request


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"airportIds": [], "reason": "x"}, "airportIds"),
        ({"airportIds": None, "reason": "x" * 256}, "reason"),
        ({"reason": "x"}, "airportIds"),
        ({"airportIds": None}, "reason"),
    ],
)
def test_bank_export_422(client: TestClient, boss: str, body: dict, field: str) -> None:
    response = assert_error(
        client.post(f"{BASE}/exports/bank", json=body, headers=bearer(boss)), 422, "validation_failed"
    )
    assert [detail["field"] for detail in response["details"]] == [field]


def test_bank_export_needs_a_confirmed_superadmin(
    client: TestClient, admin: str, grant: Callable, node_admins: Callable
) -> None:
    for key in ("data.export", "bank.reveal", "bank_access_log.view"):
        grant(admin, f"onboarding.{key}")
    unconfirmed = node_admins(role="superadmin")
    for user in (admin, unconfirmed):
        assert_error(client.post(f"{BASE}/exports/bank", json=bank_body(), headers=bearer(user)), 403, "forbidden")
    assert_error(client.post(f"{BASE}/exports/bank", json=bank_body()), 403, "forbidden")
    expired = client.post(f"{BASE}/exports/bank", json=bank_body(), headers=bearer(admin, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})


# --- B87: the airports XLSX in the master list's layout ------------------------------------------------------------

MASTER_HEADERS = [
    "Serial Number",
    "ICAO Code",
    "IATA Code",
    "Airport Name",
    "Name of Airport Operator",
    "State in which airport is located",
    "City in which the airport is located",
    "Email ID of APD",
    "Email ID of Terminal Manager",
    "Email ID of Other Recipients",
]


def master_airports(data: Data) -> None:
    """Three airports: emails of every designation, none at all (with a reason), and an IATA code."""
    full = data.airport(icao_code="VOMM", iata_code="MAA", name="Chennai", state="Tamil Nadu", city="Chennai")
    data.recipient(full, designation="apd", email="apd1@maa.example")
    data.recipient(full, designation="apd", email="apd2@maa.example")
    data.recipient(full, designation="terminal_manager", email="tm@maa.example")
    data.recipient(full, designation="other", email="duty@maa.example")
    data.recipient(full, designation="apd", email="quiet@maa.example", mail_role="none")
    data.recipient(full, designation="apd", email="gone@maa.example", deleted_at=NOW)
    data.airport(
        icao_code="VOBX",
        name="INS Baaz",
        operator_name="Indian Navy",
        state="Andaman and Nicobar Islands",
        city="Campbell Bay",
        email_contactable=False,
        not_contactable_reason="N/A (Naval Air Station)",
    )
    data.airport(icao_code="VOAA", name="Adyar", state="Tamil Nadu", city="Chennai")


def test_airports_xlsx_is_the_master_list(client: TestClient, exporter: str, data: Data, db_session: Session) -> None:
    master_airports(data)
    response = client.get(f"{BASE}/exports/airports?format=xlsx", headers=bearer(exporter))
    assert_download(response, "onboarding-airports-2026-10-07.xlsx")
    workbook = openpyxl.load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ["Airports & Landing Strips"]  # no Changes sheet
    sheet = workbook.active
    assert sheet["A1"].value == "MASTER DATABASE OF INDIAN AIRPORTS & LANDING STRIPS"
    assert [str(cells) for cells in sheet.merged_cells.ranges] == ["A1:J1"]
    assert (sheet.freeze_panes, sheet.auto_filter.ref) == ("A3", "A2:J5")
    title, header, *rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    assert header == MASTER_HEADERS
    assert rows == [
        [1, "VOBX", "None", "INS Baaz", "Indian Navy", "Andaman and Nicobar Islands", "Campbell Bay",
         "N/A (Naval Air Station)", "N/A (Naval Air Station)", None],
        [2, "VOAA", "None", "Adyar", "Test Operator Ltd", "Tamil Nadu", "Chennai", None, None, None],
        [3, "VOMM", "MAA", "Chennai", "Test Operator Ltd", "Tamil Nadu", "Chennai",
         "apd1@maa.example\napd2@maa.example", "tm@maa.example", "duty@maa.example"],
    ]  # fmt: skip
    assert export_rows(db_session)[-1].new_value["rowCount"] == 3

    # The filters of the list still apply; CSV keeps the list's columns.
    response = client.get(f"{BASE}/exports/airports?format=xlsx&state=Tamil Nadu", headers=bearer(exporter))
    assert [row[1] for row in xlsx_rows(response.content)[2:]] == ["VOAA", "VOMM"]
    header, *_ = csv_rows(client.get(f"{BASE}/exports/airports?format=csv", headers=bearer(exporter)))
    assert header[:3] == ["id", "icaoCode", "iataCode"]


@pytest.mark.usefixtures("blob_store")
def test_airports_xlsx_imports_back_unchanged(client: TestClient, exporter: str, data: Data, grant: Callable) -> None:
    master_airports(data)
    data.commit()
    grant(exporter, "onboarding.import.upload")
    content = client.get(f"{BASE}/exports/airports?format=xlsx", headers=bearer(exporter)).content
    response = client.post(f"{BASE}/imports", files=upload_files(content), headers=bearer(exporter))
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["status"] == "preview_ready"
    assert body["counts"] == {"total": 3, "added": 0, "updated": 0, "unchanged": 3, "skipped": 0, "conflicts": 0}
    assert (body["changesSheetRows"], body["warnings"]) == (0, [])
