"""Parsing rules of the Excel import (PRD API §19.2, B28): each step on synthetic workbooks. The file-only rules are
plain function tests; the rules that read the database go through ``POST /imports``."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from pyservices.core.history import Actor
from pyservices.modules.onboarding.models import OnboardingImport
from pyservices.modules.onboarding.services import imports as parser
from pyservices.modules.onboarding.services.imports import ParseError, operator_type_of

from .conftest import bearer
from .factory import Data, recorder
from .workbooks import AIRPORT_HEADERS, CHANGES_HEADERS, Change, Row, upload_files, workbook

IMPORTS = "/api/v1/onboarding/imports"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)


def parse(data: bytes) -> parser.ParsedFile:
    return parser.read_workbook(data)


def raws(data: bytes) -> list[dict]:
    return [row.raw for row in parse(data).airports]


# --- Reading the sheets ---------------------------------------------------------------------------------------------


def test_header_row_within_the_first_10_rows() -> None:
    assert [row.excel_row for row in parse(workbook([Row("VXAA")], leading_rows=9)).airports] == [11]
    with pytest.raises(ParseError, match=r"^Unsupported sheet format\.$"):
        parse(workbook([Row("VXAA")], leading_rows=10))


def test_the_named_sheet_else_the_first_sheet() -> None:
    named = workbook([Row("VXAA")], first_sheet="Notes")  # the airports sheet is the second one
    assert [row.raw["ICAO Code"] for row in parse(named).airports] == ["VXAA"]
    first = workbook([Row("VXAB")], sheet_title="Sheet1")
    assert [row.raw["ICAO Code"] for row in parse(first).airports] == ["VXAB"]


def test_missing_column_names_the_header() -> None:
    headers = [header for header in AIRPORT_HEADERS if header != "IATA Code"]
    with pytest.raises(ParseError, match=r"^Missing column: IATA Code$"):
        parse(workbook([Row("VXAA")], headers=headers))


def test_changes_sheet_columns() -> None:
    headers = [header for header in CHANGES_HEADERS if header != "New Value"]
    with pytest.raises(ParseError, match=r"^Missing column in the Changes sheet: New Value$"):
        parse(workbook([Row("VXAA")], [Change("VXAA")], changes_headers=headers))
    with pytest.raises(ParseError, match=r"^Missing column in the Changes sheet: S\.No$"):
        parse(workbook([Row("VXAA")], [Change("VXAA")], changes_headers=["Number", *CHANGES_HEADERS[1:]]))
    assert parse(workbook([Row("VXAA")])).changes == []  # no Changes sheet -> no changes rows


def test_unreadable_workbook() -> None:
    with pytest.raises(ParseError, match=r"^The workbook cannot be read\.$"):
        parse(b"PK\x03\x04 not really a zip")


def test_rows_numbers_empty_rows_and_raw_values() -> None:
    data = workbook([Row(" vxaa ", iata=123), Row("VXAB")], blank_rows_after=[0])
    rows = parse(data).airports
    assert [row.excel_row for row in rows] == [3, 5]  # 1-based sheet rows; the empty row 4 is ignored
    assert rows[0].raw == {
        "ICAO Code": " vxaa ",
        "IATA Code": "123",
        "Airport Name": "Test Airport",
        "Name of Airport Operator": "Test Operator Ltd",
        "State in which airport is located": "Test State",
        "City in which the airport is located": "Test City",
        "Email ID of APD": "apd.vxaa@example.com",
        "Email ID of Terminal Manager": None,
    }
    assert parser.icao_column({"ICAO Code": "  vxaa-extra-long  "}) == "vxaa-extra"
    assert parser.icao_of({"ICAO Code": " vxaa "}) == "VXAA"


# --- Step 1 and the required cells (B28) ----------------------------------------------------------------------------


def test_invalid_and_duplicate_icao() -> None:
    rows = parse(
        workbook([Row("VXAA"), Row("VXA1"), Row("VXAHJR"), Row("vxdd"), Row("VXDD", name=None), Row(None), Row("VXEE")])
    ).airports
    assert parser.file_skip_reasons(rows) == [
        None,
        "invalid ICAO",
        "invalid ICAO",
        "duplicate ICAO in file",
        "duplicate ICAO in file",  # a row skipped for its ICAO keeps that reason; it counts for the duplicate rule
        "invalid ICAO",
        None,
    ]


def test_required_cells() -> None:
    rows = parse(
        workbook(
            [
                Row("VXAA", name="  "),
                Row("VXAB", operator=None),
                Row("VXAC", state=None),
                Row("VXAD", city=None),
                Row("VXAE", name="N" * 201),
                Row("VXAF", operator="O" * 256),
                Row("VXAG", state="S" * 101),
                Row("VXAH", city="C" * 151),
                Row("VXAI", name="N" * 200, operator="O" * 255, state="S" * 100, city="C" * 150),
                Row("VXA", name=None),
            ]
        )
    ).airports
    assert parser.file_skip_reasons(rows) == [
        "missing Airport Name",
        "missing Name of Airport Operator",
        "missing State in which airport is located",
        "missing City in which the airport is located",
        "Airport Name too long",
        "Name of Airport Operator too long",
        "State in which airport is located too long",
        "City in which the airport is located too long",
        None,
        "invalid ICAO",
    ]


# --- Step 2: IATA ---------------------------------------------------------------------------------------------------


def test_iata_rules_within_the_file() -> None:
    rows = parse(
        workbook(
            [
                Row("VXAA", iata=" xaa "),
                Row("VXAB", iata="None"),
                Row("VXAC", iata="N/A"),
                Row("VXAD", iata=None),
                Row("VXAE", iata="XA1"),
                Row("VXAF", iata="XRP"),
                Row("VXAG", iata="xrp"),
            ]
        )
    ).airports
    parser.add_file_iata_warnings(rows)
    assert [parser.row_values(row.raw).iata for row in rows] == ["XAA", None, None, None, None, None, None]
    assert [row.raw.get("_warnings") for row in rows] == [
        None,
        None,
        None,
        None,
        ["invalid IATA — imported as empty"],
        ["IATA repeated in the file — imported as empty"],
        ["IATA repeated in the file — imported as empty"],
    ]


def test_iata_used_by_another_airport_live_or_deleted(client: TestClient, boss: str, data: Data, blob_store) -> None:
    data.airport(icao_code="VXLV", iata_code="XLV")
    data.airport(icao_code="VXDL", iata_code="XDL", deleted_at=NOW, deleted_by=boss)
    data.airport(icao_code="VXOW", iata_code="XOW")
    response = client.post(
        IMPORTS,
        files=upload_files(
            workbook([Row("VXAA", iata="XLV"), Row("VXAB", iata="XDL"), Row("VXOW", iata="XOW", apd=None)])
        ),
        headers=bearer(boss),
    )
    assert response.status_code == 201, response.text
    rows = client.get(f"{IMPORTS}/{response.json()['id']}/rows", headers=bearer(boss)).json()["items"]
    warning = ["IATA used by another airport — imported as empty"]
    assert [row["rawValues"].get("_warnings") for row in rows] == [warning, warning, None]  # its own IATA is fine
    assert [row["action"] for row in rows] == ["add", "add", "unchanged"]


# --- Steps 3 and 4: emails and contactability ------------------------------------------------------------------------


def test_email_cells() -> None:
    assert parser.emails_of(
        "a@example.com, b@example.com; c@example.com / d@example.com e@example.com\nf@example.com"
    ) == [
        "a@example.com",
        "b@example.com",
        "c@example.com",
        "d@example.com",
        "e@example.com",
        "f@example.com",
    ]
    assert parser.emails_of("N/A (Military Base)") == []
    assert parser.emails_of("A@Example.com, a@example.COM , x@") == ["A@Example.com"]  # repeats compared lower-cased
    assert parser.emails_of("dévé@example.com, ok@example.com") == ["ok@example.com"]  # non-ASCII is not an address
    assert parser.emails_of(None) == []


def test_an_address_in_both_columns_stays_in_apd() -> None:
    values = parser.row_values(
        {
            "ICAO Code": "VXAA",
            "Email ID of APD": "Same@example.com",
            "Email ID of Terminal Manager": "same@example.com, tm@example.com",
        }
    )
    assert (values.apd, values.tm) == (("Same@example.com",), ("tm@example.com",))


def test_contactable_and_reason() -> None:
    military = parser.row_values({"ICAO Code": "VXAA", "Email ID of APD": "  N/A (Military Base) "})
    assert (military.email_contactable, military.not_contactable_reason) == (False, "N/A (Military Base)")
    empty = parser.row_values({"ICAO Code": "VXAA"})
    assert (empty.email_contactable, empty.not_contactable_reason) == (False, "No email address in the master list")
    long_text = parser.row_values({"ICAO Code": "VXAA", "Email ID of APD": "x" * 300})
    assert long_text.not_contactable_reason == "x" * 255
    tm_only = parser.row_values({"ICAO Code": "VXAA", "Email ID of Terminal Manager": "tm@example.com"})
    assert (tm_only.email_contactable, tm_only.not_contactable_reason) == (True, None)


# --- Step 5: operator type ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("operator", "expected"),
    [
        ("IAF / AAI", "civil_defence_joint"),  # rule 1
        ("Indian Navy / GMR", "civil_defence_joint"),  # rule 1
        ("Indian Army", "defence"),  # rule 2
        ("Ministry of Defence", "defence"),  # rule 2
        ("Airports Authority of India", "aai"),  # rule 3
        ("aai", "aai"),  # rule 3: the whole text
        ("Govt of Test State", "state_govt"),  # rule 4: starts with Govt
        ("Government Aviation Wing", "state_govt"),  # rule 4
        ("KSIIDC", "state_govt"),  # rule 4
        ("Test State Aviation Corp", "state_govt"),  # rule 4: contains State
        ("Hindustan Aeronautics Limited (PSU)", "psu"),  # rule 5 before rule 6
        ("ONGC", "psu"),  # rule 5
        ("Test Airport Pvt Ltd", "private"),  # rule 6
        ("GMR Test Airport", "private"),  # rule 6
        ("Test Flying Club", "other"),  # rule 7
    ],
)
def test_operator_rules(operator: str, expected: str) -> None:
    assert operator_type_of(f"  {operator}  ") == expected


@pytest.mark.parametrize(
    ("operator", "expected"),
    [
        ("Bhalla Aviation", "other"),  # HAL is not in Bhalla
        ("Statesman Air", "other"),  # State is not in Statesman
        ("KAAI Holdings", "other"),  # AAI is not in KAAI
        ("GUJSAIL", "state_govt"),  # a STATE token; SAIL (PSU) is not in GUJSAIL
        ("Govtech Aviation", "other"),  # Govt is not at the start as a whole word
        ("INSTITUTE OF FLYING", "other"),  # INS is not in INSTITUTE
        ("airports authority of india", "aai"),  # case-insensitive
    ],
)
def test_operator_tokens_are_whole_words(operator: str, expected: str) -> None:
    assert operator_type_of(operator) == expected
    assert not parser.contains("GUJSAIL", "SAIL") and not parser.contains("Bhalla", "HAL")


def test_atc_satco_from_the_operator_type(client: TestClient, boss: str, blob_store, db_session: Session) -> None:
    from sqlalchemy import select

    from pyservices.modules.onboarding.models import OnboardingAirport

    response = client.post(
        IMPORTS,
        files=upload_files(workbook([Row("VXDF", operator="Indian Air Force"), Row("VXPV")])),
        headers=bearer(boss),
    )
    record = response.json()
    client.post(
        f"{IMPORTS}/{record['id']}/apply",
        json={"reason": "Seed", "startMailing": False, "lockVersion": record["lockVersion"]},
        headers=bearer(boss),
    )
    airports = {a.icao_code: a for a in db_session.scalars(select(OnboardingAirport))}
    assert (airports["VXDF"].operator_type, airports["VXDF"].atc_satco_applicable) == ("defence", True)
    assert (airports["VXPV"].operator_type, airports["VXPV"].atc_satco_applicable) == ("private", False)


# --- Steps 6 and 7 against the database -----------------------------------------------------------------------------


@pytest.fixture
def upload(client: TestClient, boss: str, blob_store) -> Callable[[bytes], tuple[dict, list[dict]]]:
    def run(data: bytes) -> tuple[dict, list[dict]]:
        response = client.post(IMPORTS, files=upload_files(data), headers=bearer(boss))
        assert response.status_code == 201, response.text
        rows = client.get(f"{IMPORTS}/{response.json()['id']}/rows", params={"limit": 100}, headers=bearer(boss))
        return response.json(), rows.json()["items"]

    return run


def test_deleted_airport_and_changes_resolution(upload, data: Data, boss: str) -> None:
    deleted = data.airport(icao_code="VXDL", deleted_at=NOW, deleted_by=boss)
    live = data.airport(icao_code="VXLV")
    changes = [
        Change("VXNW / XNW"),  # an `add` row of this file
        Change("VXLV"),  # a live airport not in the file
        Change("VXDL"),  # a deleted airport
        Change("VXDP"),  # only on skipped (duplicate) rows, no airport
        Change("VXNO"),  # nowhere
        Change(" vxnw "),
    ]
    record, rows = upload(workbook([Row("VXNW"), Row("VXDL"), Row("VXDP"), Row("VXDP")], changes))
    airports = [row for row in rows if row["sheet"] == "airports"]
    assert [(row["action"], row["skipReason"], row["airportId"]) for row in airports] == [
        ("add", None, None),
        ("skip", "airport is deleted — restore it first", deleted.id),
        ("skip", "duplicate ICAO in file", None),
        ("skip", "duplicate ICAO in file", None),
    ]
    log = [row for row in rows if row["sheet"] == "changes"]
    assert [(row["icaoCode"], row["action"], row["skipReason"], row["airportId"]) for row in log] == [
        ("VXNW", "add", None, None),
        ("VXLV", "add", None, live.id),
        ("VXDL", "skip", "airport is deleted — restore it first", deleted.id),
        ("VXDP", "skip", "airport not found", None),
        ("VXNO", "skip", "airport not found", None),
        ("VXNW", "add", None, None),
    ]
    assert record["counts"] == {"total": 4, "added": 1, "updated": 0, "unchanged": 0, "skipped": 3, "conflicts": 0}
    assert record["changesSheetRows"] == 6


def test_conflicts_only_from_changes_outside_the_import(upload, client: TestClient, boss: str, data: Data) -> None:
    # An airport the import itself created, changed by a later file -> update (its history source is excel_import).
    first, _ = upload(workbook([Row("VXIM", name="Imported Name")]))
    client.post(
        f"{IMPORTS}/{first['id']}/apply",
        json={"reason": "Seed", "startMailing": False, "lockVersion": first["lockVersion"]},
        headers=bearer(boss),
    )
    # An airport whose state was edited in PyServices (a changed row, source admin_edit) -> conflict on that field.
    edited = data.airport(icao_code="VXED", state="Edited State")
    recorder(data.session, Actor(type="admin", user_id=boss, name="Mira Sen"), edited.id).changed(
        "onboarding_airports", edited.id, "VXED", "state", "Test State", "Edited State"
    )
    data.commit()
    _, rows = upload(workbook([Row("VXIM", name="Renamed In Excel"), Row("VXED", name="Renamed Too", apd=None)]))
    by_icao = {row["icaoCode"]: row for row in rows}
    assert by_icao["VXIM"]["action"] == "update"
    assert by_icao["VXED"]["action"] == "conflict"
    assert [(d["field"], d["decision"]) for d in by_icao["VXED"]["diffs"]] == [
        ("name", "use_excel"),
        ("state", "keep_current"),
    ]


def test_email_set_rules(upload, client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(icao_code="VXEM")
    data.recipient(airport, email="APD.Kept@example.com")
    data.recipient(airport, email="apd.off@example.com", mail_role="none")
    data.recipient(airport, designation="terminal_manager", email="tm@example.com")
    data.recipient(airport, designation="other", email="duty@example.com")
    record, rows = upload(
        workbook(
            [
                # the APD set equals (case ignored); the TM column holds a live recipient of another designation
                Row("VXEM", apd="apd.kept@example.com", tm="tm@example.com, duty@example.com"),
            ]
        )
    )
    assert rows[0]["action"] == "unchanged"
    client.post(f"{IMPORTS}/{record['id']}/cancel", json={"reason": "Checked only"}, headers=bearer(boss))
    _, rows = upload(workbook([Row("VXEM", apd="apd.kept@example.com, apd.off@example.com", tm=None)]))
    assert rows[0]["diffs"] == [
        {
            "field": "terminal_manager_emails",
            "excelValue": [],
            "currentValue": ["tm@example.com"],
            "decision": "use_excel",
        }
    ]


def test_fingerprint_is_stable_and_changes_with_the_airport(
    upload, client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport(icao_code="VXFP")
    record, _ = upload(workbook([Row("VXFP"), Row("VXNW")]))
    first = db_session.get(OnboardingImport, record["id"]).preview_fingerprint
    client.post(f"{IMPORTS}/{record['id']}/preview", headers=bearer(boss))
    db_session.expire_all()
    assert db_session.get(OnboardingImport, record["id"]).preview_fingerprint == first
    data.recipient(airport, designation="terminal_manager", email="new.tm@example.com", mail_role="cc")
    rows = parser._rows_of(db_session, record["id"])
    assert parser.fingerprint(db_session, rows) != first


def test_missing_column_fails_the_import(upload) -> None:
    headers = [header for header in AIRPORT_HEADERS if header != "Airport Name"]
    record, rows = upload(workbook([Row("VXAA", apd="secret.apd@example.com")], headers=headers))
    assert (record["status"], record["error"], rows) == ("failed", "Missing column: Airport Name", [])
