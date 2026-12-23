"""Group 3 — Airports (PRD API §7, §25), with the B17 delete, the B26 deleted-airport rule and the §3.6 lock order."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import Crypto
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFieldChangeSecret

from .conftest import bearer
from .factory import Data

BASE = "/api/v1/onboarding"
AIRPORTS = f"{BASE}/airports"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata
LIST_ITEM_KEYS = {
    "id",
    "icaoCode",
    "iataCode",
    "name",
    "city",
    "state",
    "operatorType",
    "operatorName",
    "isActive",
    "emailContactable",
    "answerStatus",
    "lastConfirmedAt",
    "mailing",
    "recipients",
    "deletedAt",
}
DETAIL_KEYS = (LIST_ITEM_KEYS - {"mailing"}) | {
    "notContactableReason",
    "atcSatcoApplicable",
    "source",
    "sourceImportId",
    "mailing",
    "currentAnswerSet",
    "openCycle",
    "createdAt",
    "createdBy",
    "updatedAt",
    "updatedBy",
    "deletedBy",
    "lockVersion",
}
MAILING_KEYS = {
    "autoMailingEnabled",
    "intervalDaysOverride",
    "effectiveIntervalDays",
    "reminderDaysOverride",
    "reminderDaysDefault",
    "remindersSentAt",
    "remindersCountFrom",
    "pausedUntil",
    "pauseCode",
    "pauseReason",
    "pauseSource",
    "nextSendDueAt",
    "nextSendKind",
    "nextSendManual",
    "sendingDays",
    "daysOff",
    "lastSentAt",
    "state",
    "blockers",
    "lockVersion",
}


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def assert_headers(response) -> None:
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Request-ID"]


def assert_error(response, status: int, code: str) -> dict:
    assert response.status_code == status, response.text
    body = response.json()
    assert body["code"] == code
    assert_headers(response)
    return body


def new_airport_body(**values) -> dict:
    return {
        "icaoCode": "vaxx",
        "iataCode": "axx",
        "name": "  Test Airport  ",
        "operatorName": "Test Operator Ltd",
        "operatorType": "private",
        "state": "Test State",
        "city": "Test City",
        "emailContactable": True,
        **values,
    } | ({} if "recipients" in values else {"recipients": [{"designation": "apd", "email": "apd@example.org"}]})


def history(session: Session, airport_id: str) -> list[tuple[CoreChangeSet, list[CoreFieldChange]]]:
    session.flush()
    change_sets = session.scalars(
        select(CoreChangeSet)
        .where(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id)
        .order_by(CoreChangeSet.id)
    ).all()
    return [
        (
            change_set,
            list(
                session.scalars(
                    select(CoreFieldChange)
                    .where(CoreFieldChange.change_set_id == change_set.id)
                    .order_by(CoreFieldChange.id)
                )
            ),
        )
        for change_set in change_sets
    ]


def assert_sensitive_only_in_secrets(session: Session, crypto: Crypto, changes: list[CoreFieldChange]) -> None:
    """Sensitive rows hold no value; their secret decrypts; non-sensitive rows have no secret."""
    for change in changes:
        secret = session.get(CoreFieldChangeSecret, change.id)
        if change.is_sensitive:
            assert change.old_value is None and change.new_value is None
            assert secret is not None
            for token in (secret.old_value_enc, secret.new_value_enc):
                if token is not None:
                    crypto.decrypt_bytes(token)
        else:
            assert secret is None


# --- GET /airports (§7.1) ---------------------------------------------------------------------------------------


def test_list_success_and_shape(client: TestClient, admin: str, data: Data) -> None:
    airport = data.airport(icao_code="VABB", iata_code="BOM")
    data.recipient(airport)
    data.recipient(airport, designation="terminal_manager")
    data.recipient(airport, designation="other", bounced_at=NOW)
    response = client.get(AIRPORTS, headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"items", "total", "page", "limit", "totalPages"}
    assert (body["total"], body["page"], body["limit"], body["totalPages"]) == (1, 1, 50, 1)
    [item] = body["items"]
    assert set(item) == LIST_ITEM_KEYS
    assert item["recipients"] == {"to": 1, "cc": 1, "bounced": 1}
    assert item["answerStatus"] == "never_asked"
    assert set(item["mailing"]) == {"state", "nextSendDueAt", "nextSendKind", "pausedUntil", "pauseCode"}
    assert item["mailing"]["state"] == "idle"


def test_list_filters_sort_and_paging(client: TestClient, admin: str, data: Data) -> None:
    a = data.airport(icao_code="VAAA", name="Zeta Field", city="Pune", state="Maharashtra", iata_code="AAA")
    b = data.airport(icao_code="VOBB", name="Alpha Base", city="Chennai", state="Tamil Nadu", operator_type="aai")
    c = data.airport(icao_code="VECC", name="Mid Point", city="Kolkata", state="West Bengal", is_active=False)
    data.recipient(a)
    data.recipient(b)
    due = data.mailing(b)
    due.next_send_due_at, due.next_send_kind = NOW, "request"
    data.commit()

    def icaos(**params) -> list[str]:
        response = client.get(AIRPORTS, params=params, headers=bearer(admin))
        assert response.status_code == 200, response.text
        return [item["icaoCode"] for item in response.json()["items"]]

    assert icaos() == ["VAAA", "VECC", "VOBB"]
    assert icaos(sort="-name") == ["VAAA", "VECC", "VOBB"]
    assert icaos(sort="name") == ["VOBB", "VECC", "VAAA"]
    assert icaos(q="chen") == ["VOBB"]  # city, case-insensitive
    assert icaos(q="aaa") == ["VAAA"]  # ICAO / IATA, case-insensitive
    assert icaos(icaoCode="vecc") == ["VECC"]
    assert icaos(state="Tamil Nadu,West Bengal") == ["VECC", "VOBB"]
    assert icaos(operatorType="aai") == ["VOBB"]
    assert icaos(isActive="false") == ["VECC"]
    assert icaos(mailingState="inactive") == ["VECC"]
    assert icaos(mailingState="scheduled,idle") == ["VAAA", "VOBB"]
    assert icaos(sort="nextSendDueAt") == ["VOBB", "VAAA", "VECC"]  # NULLs last
    assert icaos(sort="-nextSendDueAt") == ["VOBB", "VAAA", "VECC"]  # NULLs last either way
    page = client.get(AIRPORTS, params={"limit": 2, "page": 2}, headers=bearer(admin)).json()
    assert (page["total"], page["totalPages"], [i["icaoCode"] for i in page["items"]]) == (3, 2, ["VOBB"])
    assert a.id and c.id


def test_list_answer_status_filter(client: TestClient, admin: str, data: Data) -> None:
    data.airport(icao_code="VAAA", email_contactable=False, not_contactable_reason="No email")
    review = data.airport(icao_code="VABB")
    data.answer_set(review)
    response = client.get(AIRPORTS, params={"answerStatus": "in_review"}, headers=bearer(admin))
    assert [item["icaoCode"] for item in response.json()["items"]] == ["VABB"]


@pytest.mark.parametrize(
    "params, field",
    [
        ({"operatorType": "airline"}, "operatorType"),
        ({"answerStatus": "done"}, "answerStatus"),
        ({"mailingState": "busy"}, "mailingState"),
        ({"limit": 0}, "limit"),
        ({"sort": "city"}, "sort"),
        ({"q": "x" * 101}, "q"),
    ],
)
def test_list_invalid_query_is_422(client: TestClient, admin: str, params: dict, field: str) -> None:
    body = assert_error(client.get(AIRPORTS, params=params, headers=bearer(admin)), 422, "validation_failed")
    assert [detail["field"] for detail in body["details"]] == [field]


def test_list_deleted_only_needs_records_delete(
    client: TestClient, admin: str, data: Data, grant: Callable[..., None]
) -> None:
    data.airport(icao_code="VAAA")
    data.airport(icao_code="VABB", deleted_at=NOW, deleted_by=admin)
    assert_error(client.get(AIRPORTS, params={"deleted": "only"}, headers=bearer(admin)), 403, "forbidden")
    assert [i["icaoCode"] for i in client.get(AIRPORTS, headers=bearer(admin)).json()["items"]] == ["VAAA"]
    grant(admin, "onboarding.records.delete")
    response = client.get(AIRPORTS, params={"deleted": "only"}, headers=bearer(admin))
    assert [item["icaoCode"] for item in response.json()["items"]] == ["VABB"]
    assert response.json()["items"][0]["mailing"]["state"] == "deleted"


def test_list_without_token_is_403_and_expired_is_401(client: TestClient, admin: str) -> None:
    assert_error(client.get(AIRPORTS), 403, "forbidden")
    response = client.get(AIRPORTS, headers=bearer(admin, expires_in=-10))
    assert response.status_code == 401
    assert response.json() == {"error": "expired token"}


# --- GET /airports/facets (§7.2) ----------------------------------------------------------------------------------


def test_facets_counts_under_the_other_filters(client: TestClient, admin: str, data: Data) -> None:
    data.airport(icao_code="VAAA", state="Goa", operator_type="aai")
    data.airport(icao_code="VABB", state="Goa", operator_type="private")
    data.airport(icao_code="VACC", state="Kerala", operator_type="private")
    response = client.get(f"{AIRPORTS}/facets", params={"state": "Goa"}, headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == {"state", "operatorType", "answerStatus", "mailingState"}
    # The state facet ignores its own filter; the others count Goa only. Zero counts are omitted, sorted by value.
    assert body["state"] == [{"value": "Goa", "count": 2}, {"value": "Kerala", "count": 1}]
    assert body["operatorType"] == [{"value": "aai", "count": 1}, {"value": "private", "count": 1}]
    assert body["answerStatus"] == [{"value": "never_asked", "count": 2}]
    assert body["mailingState"] == [{"value": "no_recipient", "count": 2}]


def test_facets_403_and_422(client: TestClient, admin: str) -> None:
    assert_error(client.get(f"{AIRPORTS}/facets"), 403, "forbidden")
    assert_error(client.get(f"{AIRPORTS}/facets", params={"deleted": "only"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(
        client.get(f"{AIRPORTS}/facets", params={"operatorType": "x"}, headers=bearer(admin)), 422, "validation_failed"
    )


# --- GET /airports/{id} (§7.3) ------------------------------------------------------------------------------------


def test_detail_success_and_shape(client: TestClient, admin: str, boss: str, data: Data) -> None:
    airport = data.airport(created_by=boss, updated_by=boss)
    cycle = data.cycle(airport)
    response = client.get(f"{AIRPORTS}/{airport.id}", headers=bearer(admin))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert set(body["mailing"]) == MAILING_KEYS
    assert body["createdBy"] == {"userId": boss, "name": "Mira Sen"}
    assert body["deletedBy"] is None
    assert body["openCycle"]["id"] == cycle.id
    assert body["answerStatus"] == "awaiting_answer"
    assert body["createdAt"] == "2026-10-07T06:30:00.000Z"


def test_detail_404_400_and_deleted(client: TestClient, admin: str, boss: str, data: Data) -> None:
    assert_error(
        client.get(f"{AIRPORTS}/0192f0c4-2222-7000-8000-000000000001", headers=bearer(admin)), 404, "not_found"
    )
    assert_error(client.get(f"{AIRPORTS}/not-an-id", headers=bearer(admin)), 400, "bad_request")
    deleted = data.airport(deleted_at=NOW, deleted_by=boss)
    assert_error(client.get(f"{AIRPORTS}/{deleted.id}", headers=bearer(admin)), 404, "not_found")
    response = client.get(f"{AIRPORTS}/{deleted.id}", headers=bearer(boss))
    assert response.status_code == 200
    assert response.json()["mailing"]["state"] == "deleted"
    assert response.json()["deletedBy"]["userId"] == boss


# --- POST /airports (§7.4) ----------------------------------------------------------------------------------------


def test_create_success_location_and_history(
    client: TestClient, boss: str, db_session: Session, crypto: Crypto
) -> None:
    body = new_airport_body(
        recipients=[
            {"designation": "apd", "email": "APD@Example.org", "name": "Ravi Kumar", "phone": "+91 22 1234 5678"},
            {"designation": "terminal_manager", "email": "tm@example.org"},
        ]
    )
    response = client.post(AIRPORTS, json=body, headers=bearer(boss))
    assert response.status_code == 201, response.text
    assert_headers(response)
    airport = response.json()
    assert response.headers["Location"] == f"/api/v1/onboarding/airports/{airport['id']}"
    assert set(airport) == DETAIL_KEYS
    assert (airport["icaoCode"], airport["iataCode"], airport["name"]) == ("VAXX", "AXX", "Test Airport")
    assert airport["source"] == "manual" and airport["atcSatcoApplicable"] is False
    assert airport["recipients"] == {"to": 1, "cc": 1, "bounced": 0}
    # Step 2: enabled (a usable To exists), contactable and active: first email due now, kind request.
    mailing = airport["mailing"]
    assert mailing["autoMailingEnabled"] is True
    assert (mailing["nextSendDueAt"], mailing["nextSendKind"], mailing["state"]) == (
        "2026-10-07T06:30:00.000Z",
        "request",
        "scheduled",
    )
    # Step 3: one change set (admin_edit, timeline airport) with added rows for airport, mailing and recipients.
    [(change_set, changes)] = history(db_session, airport["id"])
    assert (change_set.source, change_set.actor_type, change_set.actor_user_id) == ("admin_edit", "admin", boss)
    assert {change.action for change in changes} == {"added"}
    entities = {change.entity_type for change in changes}
    assert entities == {"onboarding_airports", "onboarding_airport_mailing", "onboarding_recipients"}
    sensitive = {(c.entity_type, c.field) for c in changes if c.is_sensitive}
    assert sensitive == {
        ("onboarding_recipients", "name"),
        ("onboarding_recipients", "email"),
        ("onboarding_recipients", "phone"),
    }
    assert_sensitive_only_in_secrets(db_session, crypto, changes)
    assert all("example.org" not in (c.entity_label or "") for c in changes)


def test_create_defaults(client: TestClient, boss: str) -> None:
    # No recipients: auto mailing off, nothing due. Defence operator: ATC/SATCO applicable by default.
    body = new_airport_body(recipients=[], operatorType="defence", iataCode=None)
    airport = client.post(AIRPORTS, json=body, headers=bearer(boss)).json()
    assert airport["atcSatcoApplicable"] is True and airport["isActive"] is True
    assert (airport["mailing"]["autoMailingEnabled"], airport["mailing"]["nextSendDueAt"]) == (False, None)
    # Mailing sent explicitly: enabled, but not contactable -> nothing due.
    body = new_airport_body(
        icaoCode="VAYY",
        iataCode="AYY",
        emailContactable=False,
        notContactableReason="No email",
        mailing={"autoMailingEnabled": True},
    )
    airport = client.post(AIRPORTS, json=body, headers=bearer(boss)).json()
    assert (airport["mailing"]["autoMailingEnabled"], airport["mailing"]["nextSendDueAt"]) == (True, None)


def test_create_conflicts(client: TestClient, boss: str, data: Data) -> None:
    live = data.airport(icao_code="VAXX")
    assert_error(client.post(AIRPORTS, json=new_airport_body(), headers=bearer(boss)), 409, "icao_exists")
    live.deleted_at, live.deleted_by = NOW, boss
    data.commit()
    body = assert_error(client.post(AIRPORTS, json=new_airport_body(), headers=bearer(boss)), 409, "airport_deleted")
    assert body["details"] == [{"airportId": live.id}]
    data.airport(icao_code="VAZZ", iata_code="AYY", deleted_at=NOW, deleted_by=boss)  # deleted airports hold IATA too
    response = client.post(AIRPORTS, json=new_airport_body(icaoCode="VAYY", iataCode="ayy"), headers=bearer(boss))
    assert_error(response, 409, "iata_exists")


@pytest.mark.parametrize(
    "values, field",
    [
        ({"icaoCode": "VAX1"}, "icaoCode"),
        ({"name": ""}, "name"),
        ({"operatorType": "airline"}, "operatorType"),
        ({"emailContactable": False}, "notContactableReason"),
        (
            {
                "recipients": [
                    {"designation": "apd", "email": "a@x.in"},
                    {"designation": "other", "email": "A@x.in", "designationOther": "Ops"},
                ]
            },
            "recipients",
        ),
        ({"recipients": [{"designation": "other", "email": "a@x.in"}]}, "recipients.0.designationOther"),
        ({"recipients": [{"designation": "apd", "email": "not an address"}]}, "recipients.0.email"),
        ({"unknownField": 1}, "unknownField"),
    ],
)
def test_create_422(client: TestClient, boss: str, values: dict, field: str) -> None:
    body = assert_error(
        client.post(AIRPORTS, json=new_airport_body(**values), headers=bearer(boss)), 422, "validation_failed"
    )
    assert field in [detail["field"] for detail in body["details"]]
    assert "x.in" not in str(body) and "not an address" not in str(body)  # never echoes input (B16)


def test_create_permissions(client: TestClient, admin: str, grant: Callable[..., None]) -> None:
    assert_error(client.post(AIRPORTS, json=new_airport_body()), 403, "forbidden")
    assert_error(client.post(AIRPORTS, json=new_airport_body(), headers=bearer(admin)), 403, "forbidden")
    grant(admin, "onboarding.airports.edit")
    with_mailing = new_airport_body(mailing={"autoMailingEnabled": False})
    assert_error(client.post(AIRPORTS, json=with_mailing, headers=bearer(admin)), 403, "forbidden")
    with_role = new_airport_body(recipients=[{"designation": "apd", "email": "a@example.org", "mailRole": "cc"}])
    assert_error(client.post(AIRPORTS, json=with_role, headers=bearer(admin)), 403, "forbidden")
    assert client.post(AIRPORTS, json=new_airport_body(), headers=bearer(admin)).status_code == 201
    grant(admin, "onboarding.airport_mailing.edit")
    assert (
        client.post(
            AIRPORTS, json=with_role | {"icaoCode": "VAYY", "iataCode": None}, headers=bearer(admin)
        ).status_code
        == 201
    )


# --- PATCH /airports/{id} (§7.5) ----------------------------------------------------------------------------------


def test_update_success_and_history(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    response = client.patch(
        f"{AIRPORTS}/{airport.id}",
        json={"lockVersion": 1, "name": "New Name", "iataCode": "nnn", "isActive": False, "reason": "Renamed"},
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["name"], body["iataCode"], body["isActive"], body["lockVersion"]) == ("New Name", "NNN", False, 2)
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Renamed")
    assert [(c.field, c.action, c.old_value, c.new_value) for c in changes] == [
        ("iata_code", "changed", None, "NNN"),
        ("name", "changed", "Test Airport", "New Name"),
        ("is_active", "changed", True, False),
    ]


def test_update_contactable_rules(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(email_contactable=False, not_contactable_reason="No email")
    # The result is contactable: notContactableReason is set to NULL and recorded (B26).
    response = client.patch(
        f"{AIRPORTS}/{airport.id}", json={"lockVersion": 1, "emailContactable": True}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert response.json()["notContactableReason"] is None
    [(_, changes)] = history(db_session, airport.id)
    assert [(c.field, c.old_value, c.new_value) for c in changes] == [
        ("email_contactable", False, True),
        ("not_contactable_reason", "No email", None),
    ]
    # Not contactable without a reason -> 422.
    response = client.patch(
        f"{AIRPORTS}/{airport.id}", json={"lockVersion": 2, "emailContactable": False}, headers=bearer(boss)
    )
    body = assert_error(response, 422, "validation_failed")
    assert body["details"] == [{"field": "notContactableReason", "message": "required when emailContactable is false"}]


def test_update_errors(client: TestClient, boss: str, admin: str, data: Data) -> None:
    airport = data.airport(iata_code="AAA")
    data.airport(iata_code="BBB")
    url = f"{AIRPORTS}/{airport.id}"
    body = assert_error(
        client.patch(url, json={"lockVersion": 1, "icaoCode": "VAQQ"}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "icaoCode", "message": "ICAO cannot be changed"}]
    body = assert_error(
        client.patch(url, json={"lockVersion": 1, "iataCode": "CCC"}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "iataCode", "message": "IATA cannot be changed"}]
    assert_error(
        client.patch(url, json={"lockVersion": 1, "name": None}, headers=bearer(boss)), 422, "validation_failed"
    )
    assert_error(client.patch(url, json={"lockVersion": 7, "name": "X"}, headers=bearer(boss)), 409, "stale")
    other = data.airport()
    response = client.patch(f"{AIRPORTS}/{other.id}", json={"lockVersion": 1, "iataCode": "BBB"}, headers=bearer(boss))
    assert_error(response, 409, "iata_exists")
    assert_error(client.patch(url, json={"lockVersion": 1, "name": "X"}, headers=bearer(admin)), 403, "forbidden")
    missing = f"{AIRPORTS}/0192f0c4-2222-7000-8000-000000000001"
    assert_error(client.patch(missing, json={"lockVersion": 1, "name": "X"}, headers=bearer(boss)), 404, "not_found")


def test_writes_on_a_deleted_airport_are_404_for_everyone(client: TestClient, boss: str, data: Data) -> None:
    airport = data.airport(deleted_at=NOW, deleted_by=boss)
    response = client.patch(f"{AIRPORTS}/{airport.id}", json={"lockVersion": 1, "name": "X"}, headers=bearer(boss))
    assert_error(response, 404, "not_found")


# --- POST /airports/{id}/delete (§7.6) ----------------------------------------------------------------------------


def test_delete_steps_1_to_6(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    """B17: an answer_received cycle; the set is rejected through the helper (attachments kept 180 days), the cycle
    goes back to awaiting_answer and is then cancelled; notices discarded; queued emails withdrawn."""
    airport = data.airport(mailing={"next_send_due_at": NOW, "next_send_kind": "reminder"})
    recipient = data.recipient(airport)
    cycle = data.cycle(airport, status="answer_received")
    request_email = data.email(airport, cycle, status="sent", sent_at=NOW)
    reminder = data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    answer_set = data.answer_set(airport, cycle_id=cycle.id, email_id=request_email.id)
    file = data.attachment(answer_set)
    notice = data.email(
        airport, None, kind="bank_validation_notice", answer_set_id=answer_set.id, status="awaiting_approval"
    )
    response = client.post(
        f"{AIRPORTS}/{airport.id}/delete", json={"lockVersion": 1, "reason": "Closed down"}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert body["deletedAt"] == "2026-10-07T06:30:00.000Z" and body["deletedBy"]["userId"] == boss
    for row in (airport, cycle, reminder, answer_set, file, notice, recipient):
        db_session.refresh(row)
    assert (answer_set.status, answer_set.review_note, answer_set.reviewed_by_user_id) == (
        "rejected",
        "airport deleted",
        boss,
    )
    assert file.delete_after == NOW + timedelta(days=180)
    assert (cycle.status, cycle.cancel_reason, cycle.closed_at) == ("cancelled", "airport deleted", NOW)
    assert (notice.status, notice.discard_reason) == ("discarded", "airport deleted")
    assert (reminder.status, reminder.failed_at, reminder.last_error) == ("failed", NOW, "withdrawn: airport deleted")
    mailing = data.mailing(airport)
    db_session.refresh(mailing)
    assert (mailing.next_send_due_at, mailing.next_send_kind) == (None, None)
    assert recipient.deleted_at is None  # recipients untouched
    [(change_set, changes)] = history(db_session, airport.id)
    assert (change_set.source, change_set.reason) == ("admin_edit", "Closed down")
    recorded = [(c.entity_type, c.field, c.new_value) for c in changes]
    assert ("onboarding_airports", "deleted_by", boss) in recorded
    assert ("onboarding_answer_sets", "status", "rejected") in recorded
    assert ("onboarding_cycles", "status", "awaiting_answer") in recorded  # the helper, step 2
    assert ("onboarding_cycles", "status", "cancelled") in recorded  # step 3
    assert ("onboarding_emails", "status", "discarded") in recorded


def test_delete_with_an_email_sending_is_409_and_changes_nothing(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    """§3.6 lock order: the email_sending check runs after the lock; the whole transaction is rolled back."""
    airport = data.airport()
    cycle = data.cycle(airport)
    data.email(airport, cycle, status="sending", sending_started_at=NOW)
    queued = data.email(airport, cycle, kind="reminder", sequence_in_cycle=2, status="queued")
    response = client.post(
        f"{AIRPORTS}/{airport.id}/delete", json={"lockVersion": 1, "reason": "x"}, headers=bearer(boss)
    )
    assert_error(response, 409, "email_sending")
    for row in (airport, cycle, queued):
        db_session.refresh(row)
    assert (airport.deleted_at, airport.lock_version) == (None, 1)
    assert cycle.status == "awaiting_answer" and queued.status == "queued"
    assert history(db_session, airport.id) == []


def test_delete_errors(client: TestClient, boss: str, admin: str, data: Data) -> None:
    airport = data.airport()
    url = f"{AIRPORTS}/{airport.id}/delete"
    assert_error(client.post(url, json={"lockVersion": 1, "reason": "x"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json={"lockVersion": 1}, headers=bearer(boss)), 422, "validation_failed")
    assert_error(client.post(url, json={"lockVersion": 5, "reason": "x"}, headers=bearer(boss)), 409, "stale")
    missing = f"{AIRPORTS}/0192f0c4-2222-7000-8000-000000000001/delete"
    assert_error(client.post(missing, json={"lockVersion": 1, "reason": "x"}, headers=bearer(boss)), 404, "not_found")
    assert client.post(url, json={"lockVersion": 1, "reason": "x"}, headers=bearer(boss)).status_code == 200
    assert_error(client.post(url, json={"lockVersion": 2, "reason": "x"}, headers=bearer(boss)), 409, "wrong_state")


# --- POST /airports/{id}/restore (§7.7) ---------------------------------------------------------------------------


def test_restore_reason_255_and_256(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(deleted_at=NOW, deleted_by=boss)
    url = f"{AIRPORTS}/{airport.id}/restore"
    assert_error(
        client.post(url, json={"lockVersion": 1, "reason": "r" * 256}, headers=bearer(boss)), 422, "validation_failed"
    )
    response = client.post(url, json={"lockVersion": 1, "reason": "r" * 255}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    assert_headers(response)
    body = response.json()
    assert (body["deletedAt"], body["deletedBy"], body["lockVersion"]) == (None, None, 2)
    mailing = body["mailing"]
    assert (mailing["pauseCode"], mailing["pausedUntil"], mailing["pauseSource"]) == ("restored", None, "system")
    assert mailing["pauseReason"] == "r" * 255
    assert mailing["state"] == "paused"
    [(change_set, changes)] = history(db_session, airport.id)
    assert change_set.source == "admin_edit"
    assert [(c.entity_type, c.field) for c in changes] == [
        ("onboarding_airports", "deleted_at"),
        ("onboarding_airports", "deleted_by"),
        ("onboarding_airport_mailing", "pause_code"),
        ("onboarding_airport_mailing", "pause_source"),
        ("onboarding_airport_mailing", "pause_reason"),
    ]


def test_restore_errors(client: TestClient, boss: str, admin: str, data: Data) -> None:
    airport = data.airport()
    url = f"{AIRPORTS}/{airport.id}/restore"
    assert_error(client.post(url, json={"lockVersion": 1, "reason": "x"}, headers=bearer(admin)), 403, "forbidden")
    assert_error(client.post(url, json={"lockVersion": 1, "reason": "x"}, headers=bearer(boss)), 409, "wrong_state")
    airport.deleted_at, airport.deleted_by = NOW, boss
    data.commit()
    assert_error(client.post(url, json={"lockVersion": 3, "reason": "x"}, headers=bearer(boss)), 409, "stale")
    missing = f"{AIRPORTS}/0192f0c4-2222-7000-8000-000000000001/restore"
    assert_error(client.post(missing, json={"lockVersion": 1, "reason": "x"}, headers=bearer(boss)), 404, "not_found")
