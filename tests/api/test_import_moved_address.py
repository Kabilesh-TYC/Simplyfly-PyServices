"""B61 (PRD API §19.5 step 2): an address the file moves between the APD and Terminal Manager columns moves its live
recipient (designation and that designation's default ``mail_role``, recorded, bumped) instead of being set to
``mail_role='none'``. An address in both columns, and a recipient an admin set to ``none``, are left alone."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingRecipient

from .conftest import bearer
from .factory import Data
from .test_imports import IMPORTS, airport_by_icao, apply, field_changes, uploaded
from .workbooks import Row, workbook

pytestmark = pytest.mark.usefixtures("blob_store")

APD = "apd.vxmv@example.com"
TM = "tm.vxmv@example.com"


def airport_with(
    data: Data, *, tm_role: str = "cc"
) -> tuple[OnboardingAirport, OnboardingRecipient, OnboardingRecipient]:
    """``VXMV`` (the file's other values unchanged) with one APD (``to``) and one Terminal Manager."""
    airport = data.airport(icao_code="VXMV", iata_code=None)
    apd = data.recipient(airport, email=APD)
    tm = data.recipient(airport, email=TM, designation="terminal_manager", mail_role=tm_role)
    return airport, apd, tm


def applied_file(client: TestClient, boss: str, row: Row) -> dict:
    response = apply(client, boss, uploaded(client, boss, workbook([row])))
    assert response.status_code == 200 and response.json()["status"] == "applied", response.text
    return response.json()


def stored(db_session: Session, recipient: OnboardingRecipient) -> tuple:
    db_session.expire_all()
    row = db_session.get(OnboardingRecipient, recipient.id)
    return row.designation, row.mail_role, row.deleted_at, row.lock_version


def recorded(db_session: Session, body: dict, recipient: OnboardingRecipient) -> list[tuple]:
    rows = field_changes(db_session, body["changeSetId"]) if body["changeSetId"] else []
    return [(c.field, c.old_value, c.new_value) for c in rows if c.entity_id == recipient.id]


def test_a_terminal_manager_moved_to_the_apd_column(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    _, _, tm = airport_with(data)
    applied_file(client, boss, Row("VXMV", apd=f"{APD}, {TM}", tm=None))
    assert stored(db_session, tm) == ("apd", "to", None, 2)


def test_the_move_is_recorded_in_the_import_change_set(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    _, _, tm = airport_with(data)
    body = applied_file(client, boss, Row("VXMV", apd=f"{APD}, {TM}", tm=None))
    assert recorded(db_session, body, tm) == [
        ("designation", "terminal_manager", "apd"),
        ("mail_role", "cc", "to"),
    ]


def test_the_same_recipient_is_kept(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport, apd, tm = airport_with(data)
    applied_file(client, boss, Row("VXMV", apd=f"{APD}, {TM}", tm=None))
    airport_id = airport_by_icao(db_session, "VXMV").id
    live = db_session.scalars(select(OnboardingRecipient.id).where(OnboardingRecipient.airport_id == airport_id))
    assert sorted(live) == sorted([apd.id, tm.id])


def test_an_apd_moved_to_the_terminal_manager_column(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport, _, _ = airport_with(data)
    second = data.recipient(airport, email="apd2.vxmv@example.com")
    applied_file(client, boss, Row("VXMV", apd=APD, tm=f"{TM}, apd2.vxmv@example.com"))
    assert stored(db_session, second) == ("terminal_manager", "cc", None, 2)


def test_an_apd_address_in_both_columns_is_unchanged(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    _, apd, _ = airport_with(data)
    applied_file(client, boss, Row("VXMV", apd=APD, tm=f"{TM}, {APD}, tm.new@example.com"))
    assert stored(db_session, apd) == ("apd", "to", None, 1)


def test_a_terminal_manager_address_in_both_columns_counts_as_apd(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    """B28 (2): APD wins when an address is in both columns (the TM column is read without it), so B61 moves it."""
    _, _, tm = airport_with(data)
    applied_file(client, boss, Row("VXMV", apd=f"{APD}, {TM}", tm=f"{TM}, tm.new@example.com"))
    assert stored(db_session, tm) == ("apd", "to", None, 2)


def test_a_mail_role_none_recipient_is_not_moved(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    _, _, tm = airport_with(data, tm_role="none")
    applied_file(client, boss, Row("VXMV", apd=f"{APD}, {TM}", tm="tm.new@example.com"))
    assert stored(db_session, tm) == ("terminal_manager", "none", None, 1)


def test_the_preview_shows_only_the_terminal_manager_diff(client: TestClient, boss: str, data: Data) -> None:
    """The move is a diff of the recipient's own column only (the APD column has no new address), so the move runs
    before that column's ``none`` rule."""
    airport_with(data)
    record = uploaded(client, boss, workbook([Row("VXMV", apd=f"{APD}, {TM}", tm=None)]))
    rows = client.get(f"{IMPORTS}/{record['id']}/rows", headers=bearer(boss)).json()["items"]
    assert [d["field"] for d in rows[0]["diffs"]] == ["terminal_manager_emails"]
