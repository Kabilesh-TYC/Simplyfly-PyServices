"""The MS3 demo, end to end (PRD API §27, §19.5 H3): a synthetic file shaped like the master list previews with the
rows of four duplicate ICAOs and two invalid ICAOs skipped and the rest ``add``; apply with ``startMailing=false``;
airports missing from a later file stay untouched. The real master file (``local/master.xlsx``, git-ignored, real
addresses) is checked only when present, and only by counts and ICAO codes."""

from collections import Counter
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.config import PROJECT_ROOT
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingAirportMailing, OnboardingRecipient

from .conftest import bearer
from .workbooks import Change, Row, upload_files, workbook

IMPORTS = "/api/v1/onboarding/imports"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)
MASTER_FILE = PROJECT_ROOT / "local" / "master.xlsx"
MASTER_SKIPPED = {"VOKN", "VEPU", "VOHS", "VIKG", "VAHJR", "VEKQI"}  # §19.5 H3
DUPLICATES = ("VXDA", "VXDB", "VXDC", "VXDD")
INVALID = ("VXHJR", "VXKQI")

pytestmark = pytest.mark.usefixtures("blob_store")


def master_shaped_rows() -> list[Row]:
    """30 airports with the master list's quirks: duplicates, invalid codes, `N/A` IATA and email cells, several
    addresses in one cell, a defence operator, an unrecognised operator."""
    rows = [
        Row(f"VX{chr(65 + i // 26)}{chr(65 + i % 26)}", iata=f"X{chr(65 + i // 26)}{chr(65 + i % 26)}")
        for i in range(24)
    ]
    rows[1].iata = "N/A"
    rows[2].apd, rows[2].operator = "N/A (Military Base)", "Indian Air Force"
    rows[3].apd, rows[3].tm = "apd.a@example.com; apd.b@example.com", "tm.a@example.com / tm.b@example.com"
    rows[4].operator = "Test Flying Club"
    rows[5].operator = "Airports Authority of India"
    for icao in DUPLICATES:
        rows += [Row(icao), Row(icao.lower(), name="Same airport again")]
    rows += [Row(code) for code in INVALID]
    return rows


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def _upload(client: TestClient, user: str, data: bytes) -> dict:
    response = client.post(IMPORTS, files=upload_files(data), headers=bearer(user))
    assert response.status_code == 201, response.text
    return response.json()


def _rows(client: TestClient, user: str, import_id: str) -> list[dict]:
    items, page = [], 1
    while True:
        body = client.get(
            f"{IMPORTS}/{import_id}/rows",
            params={"page": page, "limit": 100, "sheet": "airports"},
            headers=bearer(user),
        ).json()
        items += body["items"]
        if page >= body["totalPages"]:
            return items
        page += 1


def _apply(client: TestClient, user: str, record: dict, reason: str) -> dict:
    body = {"reason": reason, "startMailing": False, "lockVersion": record["lockVersion"]}
    response = client.post(f"{IMPORTS}/{record['id']}/apply", json=body, headers=bearer(user))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "applied", response.text
    return response.json()


def test_ms3_demo(client: TestClient, boss: str, db_session: Session) -> None:
    rows = master_shaped_rows()
    changes = [Change("VXAD / XAD", "Airport Name", "Old Test Airport", "Test Airport", "Renamed")]
    record = _upload(client, boss, workbook(rows, changes, leading_rows=2))
    assert record["status"] == "preview_ready"
    assert record["counts"] == {"total": 34, "added": 24, "updated": 0, "unchanged": 0, "skipped": 10, "conflicts": 0}
    preview = _rows(client, boss, record["id"])
    skipped = Counter((row["icaoCode"].upper(), row["skipReason"]) for row in preview if row["action"] == "skip")
    assert skipped == Counter(
        {**{(icao, "duplicate ICAO in file"): 2 for icao in DUPLICATES}, **{(c, "invalid ICAO"): 1 for c in INVALID}}
    )
    assert {row["action"] for row in preview if row["action"] != "skip"} == {"add"}

    body = _apply(client, boss, record, "Initial seed from the master list")
    assert body["changesSheetImported"] is True
    db_session.expire_all()
    airports = db_session.scalars(select(OnboardingAirport).order_by(OnboardingAirport.icao_code)).all()
    assert len(airports) == 24 and all(a.source == "excel_import" for a in airports)
    mailings = db_session.scalars(select(OnboardingAirportMailing)).all()
    assert len(mailings) == 24
    assert all(not m.auto_mailing_enabled and m.next_send_due_at is None for m in mailings)  # nothing due
    by_icao = {a.icao_code: a for a in airports}
    assert by_icao["VXAB"].iata_code is None
    assert (by_icao["VXAC"].operator_type, by_icao["VXAC"].email_contactable) == ("defence", False)
    assert (by_icao["VXAE"].operator_type, by_icao["VXAF"].operator_type) == ("other", "aai")
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(OnboardingRecipient)
            .where(OnboardingRecipient.airport_id == by_icao["VXAD"].id)
        )
        == 4
    )

    # A later file without VXAA-VXAJ (and a changed name for VXAK): the missing airports are not touched.
    before = {a.icao_code: (a.lock_version, a.updated_at, a.name, a.is_active, a.deleted_at) for a in airports}
    change_sets_before = db_session.scalar(select(func.count()).select_from(CoreChangeSet))
    later_rows = master_shaped_rows()[10:24]
    later_rows[0].name = "Renamed Test Airport"
    later = _upload(client, boss, workbook(later_rows))
    assert later["counts"] == {"total": 14, "added": 0, "updated": 1, "unchanged": 13, "skipped": 0, "conflicts": 0}
    _apply(client, boss, later, "Second list")
    db_session.expire_all()
    for airport in db_session.scalars(select(OnboardingAirport).where(OnboardingAirport.icao_code < "VXAK")):
        assert (
            airport.lock_version,
            airport.updated_at,
            airport.name,
            airport.is_active,
            airport.deleted_at,
        ) == before[airport.icao_code]
        mailing = db_session.scalars(
            select(OnboardingAirportMailing).where(OnboardingAirportMailing.airport_id == airport.id)
        ).one()
        assert (mailing.pause_code, mailing.auto_mailing_enabled) == (None, False)
    assert db_session.scalar(select(func.count()).select_from(CoreChangeSet)) == change_sets_before + 1
    touched = db_session.scalars(
        select(CoreFieldChange.entity_id)
        .join(CoreChangeSet, CoreChangeSet.id == CoreFieldChange.change_set_id)
        .where(CoreChangeSet.id == later_change_set(db_session, later["id"]))
    ).all()
    assert set(touched) == {by_icao["VXAK"].id}


def later_change_set(session: Session, import_id: str) -> str:
    return session.scalar(
        select(CoreChangeSet.id).where(CoreChangeSet.related_type == "import", CoreChangeSet.related_id == import_id)
    )


@pytest.mark.skipif(not MASTER_FILE.is_file(), reason="local/master.xlsx is not present (git-ignored, never committed)")
def test_master_file_preview(client: TestClient, boss: str) -> None:
    """H3: 209 data rows; every row of VOKN, VEPU, VOHS, VIKG (duplicates) and VAHJR, VEKQI (invalid) skipped, all
    others ``add`` on a first import. Asserts counts and ICAO codes only (the file holds real addresses)."""
    record = _upload(client, boss, MASTER_FILE.read_bytes())
    assert record["status"] == "preview_ready", record["error"]
    rows = _rows(client, boss, record["id"])
    skipped_icaos = {(row["icaoCode"] or "").upper() for row in rows if row["action"] == "skip"}
    assert record["counts"]["total"] == 209
    assert skipped_icaos == MASTER_SKIPPED
    assert {row["action"] for row in rows if row["action"] != "skip"} == {"add"}
    assert record["counts"]["added"] + record["counts"]["skipped"] == 209
