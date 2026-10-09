"""Restore preview and restore (PRD API §15.5 with the B41 build notes, B2, B12, B26, B27, §25): business records
through their own edit services, the pause as a whole, answer-set restore to version N, settings and permission rows
by fieldChangeIds, and the errors."""

from collections.abc import Callable
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.models.core import (
    CoreAdminPermission,
    CoreChangeSet,
    CoreFieldChange,
    CorePermissionDefault,
    CoreSetting,
)
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswer,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingRecipient,
)

from .answer_data import HOLDER, IFSC, NUMBER, accounts_of, bank, give_status, make_set, submission
from .conftest import bearer
from .factory import Data, recorder
from .test_airports import assert_error, assert_headers

BASE = "/api/v1/onboarding"
NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # 12:00 in Asia/Kolkata
MISSING_ID = "0192f0c4-2222-7000-8000-000000000001"
REASON = "Undo a wrong edit"


@pytest.fixture(autouse=True)
def _frozen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


# --- Helpers ----------------------------------------------------------------------------------------------------------


def reload(db_session: Session, row):
    db_session.expire_all()
    return db_session.get(type(row), row.id)


def newest_change_set(db_session: Session, airport_id: str) -> CoreChangeSet:
    db_session.expire_all()
    return db_session.scalars(
        select(CoreChangeSet)
        .where(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id)
        .order_by(CoreChangeSet.id.desc())
        .limit(1)
    ).one()


def rows_of(db_session: Session, change_set_id: str) -> list[CoreFieldChange]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(CoreFieldChange).where(CoreFieldChange.change_set_id == change_set_id).order_by(CoreFieldChange.id)
        )
    )


def ids_of(db_session: Session, change_set_id: str, *fields: str) -> list[str]:
    rows = rows_of(db_session, change_set_id)
    return [row.id for name in fields for row in rows if row.field == name]


def restore(client: TestClient, user: str, *, preview: bool = False, reason: str = REASON, **body):
    path = "/restore/preview" if preview else "/restore"
    return client.post(f"{BASE}{path}", json={"reason": reason} | body, headers=bearer(user))


def restored_set(db_session: Session, response) -> CoreChangeSet:
    """The restore's change set (source ``restore``)."""
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert set(response.json()) == {"changeSetId"}
    db_session.expire_all()
    change_set = db_session.get(CoreChangeSet, response.json()["changeSetId"])
    assert (change_set.source, change_set.reason) == ("restore", REASON)
    return change_set


def patch_airport(client: TestClient, user: str, airport: OnboardingAirport, db_session: Session, **values):
    lock = reload(db_session, airport).lock_version
    response = client.patch(f"{BASE}/airports/{airport.id}", json={"lockVersion": lock} | values, headers=bearer(user))
    assert response.status_code == 200, response.text
    return newest_change_set(db_session, airport.id)


def lock_of(db_session: Session, row) -> int:
    return reload(db_session, row).lock_version


# --- Airports ---------------------------------------------------------------------------------------------------------


def test_every_airport_field_back(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VABB", name="Old Name")
    edit = patch_airport(
        client,
        boss,
        airport,
        db_session,
        name="New Name",
        operatorName="New Operator",
        operatorType="state_govt",
        state="New State",
        city="New City",
        atcSatcoApplicable=True,
        emailContactable=False,
        notContactableReason="Phone only",
        isActive=False,
    )
    selected = [row.id for row in rows_of(db_session, edit.id)]
    response = restore(client, boss, fieldChangeIds=selected, expectedLockVersion=lock_of(db_session, airport))
    change_set = restored_set(db_session, response)
    row = reload(db_session, airport)
    assert (row.name, row.operator_name, row.operator_type, row.state, row.city) == (
        "Old Name",
        "Test Operator Ltd",
        "private",
        "Test State",
        "Test City",
    )
    assert (row.atc_satco_applicable, row.email_contactable, row.not_contactable_reason, row.is_active) == (
        False,
        True,
        None,
        True,
    )
    assert (change_set.restore_of_change_set_id, change_set.timeline_id, change_set.actor_user_id) == (
        edit.id,
        airport.id,
        boss,
    )
    assert {(r.field, r.action) for r in rows_of(db_session, change_set.id)} == {
        (name, "changed")
        for name in (
            "name",
            "operator_name",
            "operator_type",
            "state",
            "city",
            "atc_satco_applicable",
            "email_contactable",
            "not_contactable_reason",
            "is_active",
        )
    }


def test_iata_only_back_to_non_null_while_null(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VABB")
    changes = recorder(db_session, SYSTEM, airport.id, source="system")
    changes.changed("onboarding_airports", airport.id, "VABB", "iata_code", None, "AAA")  # old NULL: never
    changes.changed("onboarding_airports", airport.id, "VABB", "iata_code", "BOM", None)
    changes.changed("onboarding_airports", airport.id, "VABB", "city", None, "Test City")
    data.commit()
    from_null, cleared = ids_of(db_session, changes.change_set_id, "iata_code")
    refused = restore(client, boss, fieldChangeIds=[from_null], expectedLockVersion=lock_of(db_session, airport))
    assert_error(refused, 409, "not_restorable")
    response = restore(client, boss, fieldChangeIds=[cleared], expectedLockVersion=lock_of(db_session, airport))
    restored_set(db_session, response)
    assert reload(db_session, airport).iata_code == "BOM"
    again = restore(client, boss, fieldChangeIds=[cleared], expectedLockVersion=lock_of(db_session, airport))
    assert_error(again, 409, "not_restorable")  # not NULL any more
    # Validation as the edit (§7.5): city back to NULL is refused with the edit's own 422.
    [city] = ids_of(db_session, changes.change_set_id, "city")
    response = restore(client, boss, fieldChangeIds=[city], expectedLockVersion=lock_of(db_session, airport))
    assert assert_error(response, 422, "validation_failed")["details"] == [
        {"field": "city", "message": "Input should be a valid string"}
    ]
    assert reload(db_session, airport).city == "Test City"


def test_as_of_a_change_set(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(name="First")
    first = patch_airport(client, boss, airport, db_session, name="Second")
    patch_airport(client, boss, airport, db_session, name="Third", city="Other City")
    response = restore(
        client,
        boss,
        entityType="onboarding_airports",
        entityId=airport.id,
        asOfChangeSetId=first.id,
        expectedLockVersion=lock_of(db_session, airport),
    )
    change_set = restored_set(db_session, response)
    row = reload(db_session, airport)
    assert (row.name, row.city) == ("Second", "Test City")
    assert change_set.restore_of_change_set_id == first.id
    nothing = restore(
        client,
        boss,
        entityType="onboarding_airports",
        entityId=airport.id,
        asOfChangeSetId=first.id,
        expectedLockVersion=lock_of(db_session, airport),
    )
    assert_error(nothing, 409, "not_restorable")


# --- Recipients -------------------------------------------------------------------------------------------------------


def test_recipient_fields_back_sensitive_from_the_secrets(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    recipient = data.recipient(airport, name="Ravi Kumar", phone="+91 98765 43210", designation="terminal_manager")
    response = client.patch(
        f"{BASE}/recipients/{recipient.id}",
        json={
            "lockVersion": recipient.lock_version,
            "name": "Asha Rao",
            "designation": "other",
            "designationOther": "Duty officer",
            "phone": "+91 11111 22222",
        },
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    edit = newest_change_set(db_session, airport.id)
    selected = ids_of(db_session, edit.id, "name", "designation", "designation_other", "phone")
    response = restore(client, boss, fieldChangeIds=selected, expectedLockVersion=lock_of(db_session, recipient))
    change_set = restored_set(db_session, response)
    row = reload(db_session, recipient)
    assert (row.name, row.designation, row.designation_other, row.phone) == (
        "Ravi Kumar",
        "terminal_manager",
        None,
        "+91 98765 43210",
    )
    sensitive = {r.field: (r.is_sensitive, r.old_value, r.new_value) for r in rows_of(db_session, change_set.id)}
    assert sensitive["name"] == (True, None, None) and sensitive["phone"] == (True, None, None)
    assert sensitive["designation"] == (False, "other", "terminal_manager")


def test_mail_role_restore_runs_the_recipient_rules(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)  # apd → to: the only usable To
    response = client.post(
        f"{BASE}/recipients/{recipient.id}/mail-role",
        json={"mailRole": "cc", "lockVersion": recipient.lock_version},
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    assert reload(db_session, data.mailing(airport)).pause_code == "no_to_recipient"  # §8.8 rule 2
    [role] = ids_of(db_session, newest_change_set(db_session, airport.id).id, "mail_role")
    change_set = restored_set(
        db_session, restore(client, boss, fieldChangeIds=[role], expectedLockVersion=lock_of(db_session, recipient))
    )
    assert reload(db_session, recipient).mail_role == "to"
    assert reload(db_session, data.mailing(airport)).pause_code is None  # §8.8 rule 3, in the restore change set
    assert {(r.entity_type, r.field) for r in rows_of(db_session, change_set.id)} >= {
        ("onboarding_recipients", "mail_role"),
        ("onboarding_airport_mailing", "pause_code"),
    }


def test_do_not_contact_restore_runs_the_rules_and_keeps_the_pair(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    url = f"{BASE}/recipients/{recipient.id}/do-not-contact"
    on = {"doNotContact": True, "reason": "Asked not to be emailed", "lockVersion": recipient.lock_version}
    assert client.post(url, json=on, headers=bearer(boss)).status_code == 200
    switched_on = newest_change_set(db_session, airport.id)
    assert reload(db_session, data.mailing(airport)).pause_code == "no_to_recipient"
    [flag] = ids_of(db_session, switched_on.id, "do_not_contact")
    restored_set(
        db_session, restore(client, boss, fieldChangeIds=[flag], expectedLockVersion=lock_of(db_session, recipient))
    )
    row = reload(db_session, recipient)
    assert (row.do_not_contact, row.do_not_contact_reason) == (False, None)
    assert reload(db_session, data.mailing(airport)).pause_code is None  # §8.8 lifted the no-To pause
    # Back on: the reason comes with it from the same change set (one value with the flag).
    switched_off = newest_change_set(db_session, airport.id)
    [flag] = ids_of(db_session, switched_off.id, "do_not_contact")
    restored_set(
        db_session, restore(client, boss, fieldChangeIds=[flag], expectedLockVersion=lock_of(db_session, recipient))
    )
    row = reload(db_session, recipient)
    assert (row.do_not_contact, row.do_not_contact_reason) == (True, "Asked not to be emailed")


# --- Mailing ----------------------------------------------------------------------------------------------------------


def test_auto_mailing_restore_recalculates_the_next_send(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    data.recipient(airport)
    mailing = data.mailing(airport)
    url = f"{BASE}/airports/{airport.id}/mailing"
    response = client.patch(
        url, json={"autoMailingEnabled": False, "intervalDaysOverride": 30, "lockVersion": 1}, headers=bearer(boss)
    )
    assert response.status_code == 200, response.text
    assert reload(db_session, mailing).next_send_due_at is None
    edit = newest_change_set(db_session, airport.id)
    selected = ids_of(db_session, edit.id, "auto_mailing_enabled", "interval_days_override")
    restored_set(
        db_session, restore(client, boss, fieldChangeIds=selected, expectedLockVersion=lock_of(db_session, mailing))
    )
    row = reload(db_session, mailing)
    assert (row.auto_mailing_enabled, row.interval_days_override) == (True, None)
    assert (row.next_send_due_at, row.next_send_kind) == (NOW, "request")  # recalculated


def test_pause_restored_as_a_whole(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    data.recipient(airport)
    mailing = data.mailing(airport)
    pause = {"until": "2026-10-20", "reason": "Monsoon closure", "lockVersion": 1}
    assert (
        client.post(f"{BASE}/airports/{airport.id}/mailing/pause", json=pause, headers=bearer(boss)).status_code == 200
    )
    paused = newest_change_set(db_session, airport.id)
    resume = {"lockVersion": 2}
    assert (
        client.post(f"{BASE}/airports/{airport.id}/mailing/resume", json=resume, headers=bearer(boss)).status_code
        == 200
    )
    resumed = newest_change_set(db_session, airport.id)
    assert reload(db_session, mailing).pause_code is None

    # Selecting only the reason of the resume restores all four columns as a pause.
    [reason_row] = ids_of(db_session, resumed.id, "pause_reason")
    preview = restore(client, boss, preview=True, fieldChangeIds=[reason_row], expectedLockVersion=3)
    assert preview.status_code == 200, preview.text
    assert [field["field"] for field in preview.json()["fields"]] == [
        "pause_code",
        "paused_until",
        "pause_source",
        "pause_reason",
    ]
    restored_set(db_session, restore(client, boss, fieldChangeIds=[reason_row], expectedLockVersion=3))
    row = reload(db_session, mailing)
    assert (row.pause_code, row.paused_until, row.pause_source, row.pause_reason) == (
        "admin",
        datetime(2026, 10, 19, 18, 30, tzinfo=UTC),  # local midnight of 2026-10-20 (Asia/Kolkata), as the pause set it
        "admin",
        "Monsoon closure",
    )
    # A selection from two change sets would mix two pauses: 422.
    mixed = ids_of(db_session, paused.id, "pause_code") + ids_of(db_session, resumed.id, "pause_reason")
    body = assert_error(restore(client, boss, fieldChangeIds=mixed, expectedLockVersion=4), 422, "validation_failed")
    assert body["details"] == [
        {"field": "fieldChangeIds", "message": "the columns of one value must come from one change set"}
    ]
    # The pause change set's code (NULL before it): a resume, all four NULL, and the next send recalculated.
    [code] = ids_of(db_session, paused.id, "pause_code")
    restored_set(db_session, restore(client, boss, fieldChangeIds=[code], expectedLockVersion=4))
    row = reload(db_session, mailing)
    assert (row.pause_code, row.paused_until, row.pause_source, row.pause_reason) == (None, None, None, None)


def test_pause_inconsistent_values_422(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VABB")
    mailing = data.mailing(airport)
    changes = recorder(db_session, SYSTEM, airport.id, source="system")
    changes.changed("onboarding_airport_mailing", mailing.id, "VABB: mailing", "pause_code", "admin", None)
    data.commit()  # a code without a source or a reason
    selected = ids_of(db_session, changes.change_set_id, "pause_code")
    body = assert_error(restore(client, boss, fieldChangeIds=selected, expectedLockVersion=1), 422, "validation_failed")
    assert body["details"] == [{"field": "fieldChangeIds", "message": "the pause columns would be inconsistent"}]


# --- Preview, errors --------------------------------------------------------------------------------------------------


def test_preview_saves_nothing_and_masks(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    recipient = data.recipient(airport, name="Ravi Kumar")
    response = client.patch(
        f"{BASE}/recipients/{recipient.id}",
        json={"lockVersion": 1, "name": "Asha Rao", "designation": "terminal_manager"},
        headers=bearer(boss),
    )
    assert response.status_code == 200, response.text
    edit = newest_change_set(db_session, airport.id)
    before = len(rows_of(db_session, edit.id))
    selected = ids_of(db_session, edit.id, "name", "designation")
    response = restore(client, boss, preview=True, fieldChangeIds=selected, expectedLockVersion=2)
    assert response.status_code == 200, response.text
    assert_headers(response)
    assert response.json() == {
        "entityType": "onboarding_recipients",
        "entityId": recipient.id,
        "fields": [
            {"field": "name", "current": "A•••• R••••", "restored": "R•••• K••••"},
            {"field": "designation", "current": "terminal_manager", "restored": "apd"},
        ],
    }
    assert "Ravi" not in response.text and "Asha" not in response.text
    row = reload(db_session, recipient)
    assert (row.name, row.designation, row.lock_version) == ("Asha Rao", "terminal_manager", 2)
    assert newest_change_set(db_session, airport.id).id == edit.id and len(rows_of(db_session, edit.id)) == before


def test_truncated_change_not_restorable(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    changes = recorder(db_session, SYSTEM, airport.id, source="system")
    changes.changed("onboarding_recipients", recipient.id, "label", "phone", "1" * 2000, "+91 1234 567")
    data.commit()
    selected = ids_of(db_session, changes.change_set_id, "phone")
    assert_error(restore(client, boss, fieldChangeIds=selected, expectedLockVersion=1), 409, "not_restorable")
    assert_error(
        restore(client, boss, preview=True, fieldChangeIds=selected, expectedLockVersion=1), 409, "not_restorable"
    )


def test_errors(client: TestClient, boss: str, admin: str, data: Data, db_session: Session) -> None:
    airport = data.airport(icao_code="VABB")
    recipient = data.recipient(airport)
    changes = recorder(db_session, SYSTEM, airport.id, source="system")
    changes.changed("onboarding_airports", airport.id, "VABB", "name", "Old", "Test Airport")
    changes.changed("onboarding_recipients", recipient.id, "VABB: recipient", "designation", "terminal_manager", "apd")
    changes.changed("onboarding_airports", airport.id, "VABB", "deleted_at", None, NOW)
    data.commit()
    name, deleted = ids_of(db_session, changes.change_set_id, "name", "deleted_at")
    [designation] = ids_of(db_session, changes.change_set_id, "designation")
    two_entities = restore(client, boss, fieldChangeIds=[name, designation], expectedLockVersion=1)
    assert_error(two_entities, 422, "validation_failed")
    body = assert_error(
        restore(client, boss, fieldChangeIds=[name], expectedLockVersion=None), 422, "validation_failed"
    )
    assert body["details"] == [{"field": "expectedLockVersion", "message": "required for this record"}]
    assert_error(restore(client, boss, fieldChangeIds=[name], expectedLockVersion=7), 409, "stale")
    assert_error(restore(client, boss, fieldChangeIds=[deleted], expectedLockVersion=1), 409, "not_restorable")  # B12
    assert_error(restore(client, boss, fieldChangeIds=[MISSING_ID], expectedLockVersion=1), 404, "not_found")
    assert_error(restore(client, boss, fieldChangeIds=[], expectedLockVersion=1), 422, "validation_failed")
    neither = restore(client, boss, entityType="onboarding_airports", expectedLockVersion=1)
    assert_error(neither, 422, "validation_failed")
    both = restore(
        client,
        boss,
        fieldChangeIds=[name],
        entityType="onboarding_airports",
        entityId=airport.id,
        asOfChangeSetId=changes.change_set_id,
        expectedLockVersion=1,
    )
    assert_error(both, 422, "validation_failed")
    assert_error(
        restore(client, boss, fieldChangeIds=[name], expectedLockVersion=1, reason=None), 422, "validation_failed"
    )
    assert_error(restore(client, admin, fieldChangeIds=[name], expectedLockVersion=1), 403, "forbidden")
    assert_error(client.post(f"{BASE}/restore", json={}), 403, "forbidden")
    expired = client.post(f"{BASE}/restore/preview", json={}, headers=bearer(boss, expires_in=-10))
    assert (expired.status_code, expired.json()) == (401, {"error": "expired token"})
    unknown_entity = restore(
        client,
        boss,
        entityType="onboarding_airports",
        entityId=MISSING_ID,
        asOfChangeSetId=changes.change_set_id,
        expectedLockVersion=1,
    )
    assert_error(unknown_entity, 404, "not_found")
    other_kind = restore(
        client,
        boss,
        entityType="onboarding_cycles",
        entityId=airport.id,
        asOfChangeSetId=changes.change_set_id,
        expectedLockVersion=1,
    )
    assert_error(other_kind, 409, "not_restorable")
    # A deleted airport: its fields come back only through §7.7 (404 here, B26).
    row = db_session.get(OnboardingAirport, airport.id)
    row.deleted_at, row.deleted_by = NOW, boss
    data.commit()
    assert_error(restore(client, boss, fieldChangeIds=[name], expectedLockVersion=1), 404, "not_found")
    assert reload(db_session, airport).name == "Test Airport"


# --- Answer sets (B41 note 3) -----------------------------------------------------------------------------------------


def admin_edit(client: TestClient, boss: str, airport_id: str, based_on: str | None, **body) -> str:
    payload = {"basedOnAnswerSetId": based_on, "reason": "Staff correction"} | body
    response = client.post(f"{BASE}/airports/{airport_id}/answer-sets", json=payload, headers=bearer(boss))
    assert response.status_code == 201, response.text
    return response.json()["id"]


def confirmed_by(db_session: Session, answer_set_id: str) -> str:
    """The change set that confirmed the set (its ``status`` → ``confirmed`` row)."""
    db_session.expire_all()
    rows = db_session.scalars(
        select(CoreFieldChange).where(
            CoreFieldChange.entity_type == "onboarding_answer_sets",
            CoreFieldChange.entity_id == answer_set_id,
            CoreFieldChange.field == "status",
        )
    ).all()
    [row] = [row for row in rows if row.new_value == "confirmed"]
    return row.change_set_id


def as_of(answer_set_id: str, change_set_id: str, lock_version: int, **body) -> dict:
    return {
        "entityType": "onboarding_answer_sets",
        "entityId": answer_set_id,
        "asOfChangeSetId": change_set_id,
        "expectedLockVersion": lock_version,
    } | body


def test_answer_set_back_to_version_1_while_version_3_is_current(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    airport = data.airport()
    first = make_set(
        db_session, airport, submission(accounts=[bank(), bank(position=2, account_number="555566667777")])
    )
    kept, removed = accounts_of(db_session, first.id)
    url = f"{BASE}/answer-sets/{first.id}"
    response = client.patch(url, json={"lockVersion": 1, "removeBankAccountIds": [removed.id]}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    response = client.post(f"{url}/confirm", json={"lockVersion": 2}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    version_2 = admin_edit(
        client,
        boss,
        airport.id,
        first.id,
        answers=[{"questionKey": "ppr_mandatory", "value": True}],
        bankAccounts=[{"purpose": "bank_aai_ans", "position": 1, "accountNumber": "999988887777"}],
    )
    version_3 = admin_edit(
        client,
        boss,
        airport.id,
        version_2,
        bankAccounts=[
            {
                "purpose": "other_agency_fees",
                "position": 1,
                "accountHolder": HOLDER,
                "accountNumber": "111122223333",
                "ifsc": IFSC,
            }
        ],
    )
    confirming = confirmed_by(db_session, first.id)
    lock = lock_of(db_session, first)
    sets_before = db_session.scalars(select(OnboardingAnswerSet.id)).all()

    preview = client.post(
        f"{BASE}/restore/preview", json=as_of(first.id, confirming, lock, reason=REASON), headers=bearer(boss)
    )
    assert preview.status_code == 200, preview.text
    shown = {field["field"]: field for field in preview.json()["fields"]}
    assert shown["answers.ppr_mandatory"] == {"field": "answers.ppr_mandatory", "current": True, "restored": False}
    assert shown["bank.bank_aai_ans.1.account_number"] == {
        "field": "bank.bank_aai_ans.1.account_number",
        "current": "••••7777",
        "restored": "••••7890",
    }
    assert shown["bank.other_agency_fees.1.account_number"]["restored"] is None
    assert "999988887777" not in preview.text and NUMBER not in preview.text
    db_session.expire_all()
    assert db_session.scalars(select(OnboardingAnswerSet.id)).all() == sets_before  # nothing saved

    response = client.post(
        f"{BASE}/restore", json=as_of(first.id, confirming, lock, reason=REASON), headers=bearer(boss)
    )
    change_set = restored_set(db_session, response)
    new_set = db_session.get(OnboardingAnswerSet, change_set.related_id)
    assert (new_set.status, new_set.version_number, new_set.channel, new_set.based_on_answer_set_id) == (
        "confirmed",
        4,
        "admin_edit",
        version_3,
    )
    assert db_session.get(OnboardingAirport, airport.id).current_answer_set_id == new_set.id
    assert (change_set.restore_of_change_set_id, change_set.related_type) == (confirming, "answer_set")
    assert db_session.get(OnboardingAnswer, new_set.id).ppr_mandatory is False
    assert new_set.field_meta == db_session.get(OnboardingAnswerSet, first.id).field_meta
    [copied] = accounts_of(db_session, new_set.id)  # the removed account and version 3's other account are not copied
    source = db_session.get(OnboardingAnswerBankAccount, kept.id)
    assert (copied.purpose, copied.position) == ("bank_aai_ans", 1)
    assert (copied.account_number_enc, copied.ifsc_enc, copied.account_holder_enc) == (
        source.account_number_enc,
        source.ifsc_enc,
        source.account_holder_enc,
    )
    assert (copied.account_hmac, copied.enc_key_id) == (source.account_hmac, source.enc_key_id)
    differences = [row for row in rows_of(db_session, change_set.id) if row.entity_label.endswith("answers v4")]
    bank_rows = [row for row in differences if row.field.startswith("bank.")]
    assert bank_rows and all(row.is_sensitive and row.old_value is None and row.new_value is None for row in bank_rows)
    assert ("answers.ppr_mandatory", True, False) in [(r.field, r.old_value, r.new_value) for r in differences]


def two_versions(client: TestClient, boss: str, data: Data, db_session: Session) -> tuple[str, str, str]:
    """Version 1 with one account; version 2 (current) copies it unchanged. Returns (v1, its account, v2)."""
    airport = data.airport()
    account = {
        "purpose": "bank_aai_ans",
        "position": 1,
        "accountHolder": HOLDER,
        "bankBranch": "Test Bank, Main Branch",
        "accountNumber": NUMBER,
        "ifsc": IFSC,
    }
    first = admin_edit(client, boss, airport.id, None, bankAccounts=[account])
    second = admin_edit(client, boss, airport.id, first, answers=[{"questionKey": "ppr_mandatory", "value": True}])
    [source] = accounts_of(db_session, first)
    return first, source.id, second


def test_answer_set_restore_keeps_the_ack_of_an_equal_account(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    first, source_id, second = two_versions(client, boss, data, db_session)
    [current] = accounts_of(db_session, second)
    give_status(db_session, current, "name_mismatch")
    current = db_session.get(OnboardingAnswerBankAccount, current.id)
    current.mismatch_ack_by_user_id, current.mismatch_ack_at, current.mismatch_ack_reason = boss, NOW, "Trading name"
    data.commit()
    body = as_of(
        first,
        confirmed_by(db_session, first),
        lock_of(db_session, db_session.get(OnboardingAnswerSet, first)),
        reason=REASON,
    )
    change_set = restored_set(db_session, client.post(f"{BASE}/restore", json=body, headers=bearer(boss)))
    [copied] = accounts_of(db_session, change_set.related_id)
    assert (copied.validation_status, copied.mismatch_ack_reason) == ("name_mismatch", "Trading name")


def test_answer_set_restore_needs_an_ack_otherwise(
    client: TestClient, boss: str, data: Data, db_session: Session
) -> None:
    first, source_id, second = two_versions(client, boss, data, db_session)
    [current] = accounts_of(db_session, second)
    give_status(db_session, current, "name_mismatch")  # a result after the confirmation: no ack yet
    lock = lock_of(db_session, db_session.get(OnboardingAnswerSet, first))
    confirming = confirmed_by(db_session, first)
    body = assert_error(
        client.post(f"{BASE}/restore", json=as_of(first, confirming, lock, reason=REASON), headers=bearer(boss)),
        409,
        "mismatch_ack_required",
    )
    assert body["details"] == [{"bankAccountId": source_id}]
    acks = [{"bankAccountId": source_id, "reason": "Trading name of the operator"}]
    wrong = as_of(
        first, confirming, lock, reason=REASON, bankMismatchAcks=[{"bankAccountId": MISSING_ID, "reason": "x"}]
    )
    assert_error(client.post(f"{BASE}/restore", json=wrong, headers=bearer(boss)), 422, "validation_failed")
    response = client.post(
        f"{BASE}/restore",
        json=as_of(first, confirming, lock, reason=REASON, bankMismatchAcks=acks),
        headers=bearer(boss),
    )
    change_set = restored_set(db_session, response)
    [copied] = accounts_of(db_session, change_set.related_id)
    assert (copied.mismatch_ack_by_user_id, copied.mismatch_ack_reason) == (boss, "Trading name of the operator")


def test_answer_set_restore_refusals(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    first, _, second = two_versions(client, boss, data, db_session)
    lock = lock_of(db_session, db_session.get(OnboardingAnswerSet, first))
    other_change_set = confirmed_by(db_session, second)  # did not confirm version 1
    refused = client.post(
        f"{BASE}/restore", json=as_of(first, other_change_set, lock, reason=REASON), headers=bearer(boss)
    )
    assert_error(refused, 409, "not_restorable")
    confirming = confirmed_by(db_session, first)
    stale = client.post(f"{BASE}/restore", json=as_of(first, confirming, lock + 5, reason=REASON), headers=bearer(boss))
    assert_error(stale, 409, "stale")
    missing = client.post(
        f"{BASE}/restore", json=as_of(MISSING_ID, confirming, lock, reason=REASON), headers=bearer(boss)
    )
    assert_error(missing, 404, "not_found")
    waiting = make_set(db_session, data.airport())  # needs_review: never a version
    body = as_of(waiting.id, confirming, 1, reason=REASON)
    assert_error(client.post(f"{BASE}/restore", json=body, headers=bearer(boss)), 409, "not_restorable")
    field_rows = [row.id for row in rows_of(db_session, confirming) if row.entity_type == "onboarding_answer_sets"][:1]
    by_rows = restore(client, boss, fieldChangeIds=field_rows, expectedLockVersion=lock)
    assert_error(by_rows, 409, "not_restorable")  # answer sets only by asOfChangeSetId


# --- Settings and permission rows (by fieldChangeIds only) ------------------------------------------------------------


def core_rows(db_session: Session, entity_type: str, field: str) -> list[CoreFieldChange]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(CoreFieldChange)
            .where(CoreFieldChange.entity_type == entity_type, CoreFieldChange.field == field)
            .order_by(CoreFieldChange.id)
        )
    )


def setting_row(db_session: Session, key: str) -> CoreSetting | None:
    db_session.expire_all()
    return db_session.scalar(
        select(CoreSetting).where(CoreSetting.module == "onboarding", CoreSetting.setting_key == key)
    )


def patch_setting(client: TestClient, boss: str, db_session: Session, key: str, **change) -> None:
    row = setting_row(db_session, key)
    item = {"key": key, "lockVersion": row.lock_version if row is not None else None} | change
    response = client.patch(f"{BASE}/settings", json={"changes": [item], "reason": "Tune"}, headers=bearer(boss))
    assert response.status_code == 200, response.text


def test_setting_value_back_and_reset(client: TestClient, boss: str, db_session: Session) -> None:
    key = "mailing.daily_limit"
    patch_setting(client, boss, db_session, key, value=120)  # added
    patch_setting(client, boss, db_session, key, value=150)  # changed 120 → 150 (the default, the row stays)
    patch_setting(client, boss, db_session, key, value=99)  # changed 150 → 99
    added, to_default, to_99 = core_rows(db_session, "core_settings", key)
    # The old value was the default: a reset (the row is deleted).
    preview = restore(client, boss, preview=True, fieldChangeIds=[to_99.id], expectedLockVersion=None)
    assert preview.json()["fields"] == [{"field": key, "current": 99, "restored": 150}]
    change_set = restored_set(db_session, restore(client, boss, fieldChangeIds=[to_99.id], expectedLockVersion=None))
    assert setting_row(db_session, key) is None
    assert (change_set.module, change_set.restore_of_change_set_id) == ("core", to_99.change_set_id)
    assert [(r.action, r.old_value) for r in rows_of(db_session, change_set.id)] == [("removed", 99)]
    # A row deleted by that reset: the value comes back (a new row).
    restored_set(db_session, restore(client, boss, fieldChangeIds=[to_default.id], expectedLockVersion=None))
    assert setting_row(db_session, key).value == 120
    # The first change added the row (absent before): a reset.
    restored_set(db_session, restore(client, boss, fieldChangeIds=[added.id], expectedLockVersion=None))
    assert setting_row(db_session, key) is None
    body = assert_error(
        restore(client, boss, fieldChangeIds=[added.id], expectedLockVersion=1), 422, "validation_failed"
    )
    assert body["details"] == [
        {"field": "expectedLockVersion", "message": "must be null for settings and permission rows"}
    ]
    assert_error(restore(client, boss, fieldChangeIds=[added.id], expectedLockVersion=None), 409, "not_restorable")


@pytest.mark.without_view_default  # counts every default row
def test_permission_default_and_override_back(client: TestClient, boss: str, admin: str, db_session: Session) -> None:
    defaults = f"{BASE}/permissions/defaults"
    change = {"key": "bank.reveal", "allowed": True, "lockVersion": None}
    assert client.patch(defaults, json={"changes": [change], "reason": "x"}, headers=bearer(boss)).status_code == 200
    change = {"key": "bank.reveal", "allowed": False, "lockVersion": 1}
    assert client.patch(defaults, json={"changes": [change], "reason": "x"}, headers=bearer(boss)).status_code == 200
    added, changed = core_rows(db_session, "core_permission_defaults", "onboarding.bank.reveal")
    restored_set(db_session, restore(client, boss, fieldChangeIds=[changed.id], expectedLockVersion=None))
    db_session.expire_all()
    [row] = db_session.scalars(select(CorePermissionDefault)).all()
    assert row.allowed is True
    restored_set(db_session, restore(client, boss, fieldChangeIds=[added.id], expectedLockVersion=None))
    db_session.expire_all()
    assert db_session.scalars(select(CorePermissionDefault)).all() == []  # absent before: reset

    url = f"{BASE}/admins/{admin}/permissions"
    change = {"key": "data.export", "allowed": True, "lockVersion": None}
    assert client.patch(url, json={"changes": [change], "reason": "x"}, headers=bearer(boss)).status_code == 200
    change = {"key": "data.export", "allowed": False, "lockVersion": 1}
    assert client.patch(url, json={"changes": [change], "reason": "x"}, headers=bearer(boss)).status_code == 200
    added, changed = core_rows(db_session, "core_admin_permissions", "onboarding.data.export")
    preview = restore(client, boss, preview=True, fieldChangeIds=[changed.id], expectedLockVersion=None)
    assert preview.json()["fields"] == [{"field": "data.export", "current": False, "restored": True}]
    restored_set(db_session, restore(client, boss, fieldChangeIds=[changed.id], expectedLockVersion=None))
    db_session.expire_all()
    [override] = db_session.scalars(select(CoreAdminPermission).where(CoreAdminPermission.admin_user_id == admin)).all()
    assert override.allowed is True
    restored_set(db_session, restore(client, boss, fieldChangeIds=[added.id], expectedLockVersion=None))
    db_session.expire_all()
    assert db_session.scalars(select(CoreAdminPermission).where(CoreAdminPermission.admin_user_id == admin)).all() == []
    # The deleted override: its admin is recorded nowhere else (409).
    [removed] = [
        r for r in core_rows(db_session, "core_admin_permissions", "onboarding.data.export") if r.action == "removed"
    ]
    assert_error(restore(client, boss, fieldChangeIds=[removed.id], expectedLockVersion=None), 409, "not_restorable")


# --- B2 ---------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("entity_type", ["core_settings", "core_admin_permissions", "core_permission_defaults"])
def test_b2_settings_and_permission_rows_need_a_superadmin(
    client: TestClient,
    boss: str,
    admin: str,
    grant: Callable[..., None],
    db_session: Session,
    data: Data,
    entity_type: str,
) -> None:
    grant(admin, "onboarding.history.restore")
    if entity_type == "core_settings":
        patch_setting(client, boss, db_session, "mailing.daily_limit", value=120)
        field = "mailing.daily_limit"
    elif entity_type == "core_permission_defaults":
        change = {"key": "data.export", "allowed": True, "lockVersion": None}
        client.patch(f"{BASE}/permissions/defaults", json={"changes": [change], "reason": "x"}, headers=bearer(boss))
        field = "onboarding.data.export"
    else:
        change = {"key": "data.export", "allowed": True, "lockVersion": None}
        client.patch(
            f"{BASE}/admins/{admin}/permissions", json={"changes": [change], "reason": "x"}, headers=bearer(boss)
        )
        field = "onboarding.data.export"
    [row] = core_rows(db_session, entity_type, field)
    for preview in (True, False):
        response = restore(client, admin, preview=preview, fieldChangeIds=[row.id], expectedLockVersion=None)
        body = assert_error(response, 403, "superadmin_required")
        assert body["message"] == "Only a confirmed superadmin can restore settings, permission or superadmin changes."
        # Checked first: even a body that would fail later (a number for a settings row) gets 403.
        response = restore(client, admin, preview=preview, fieldChangeIds=[row.id], expectedLockVersion=3)
        assert_error(response, 403, "superadmin_required")
    assert restore(client, boss, preview=True, fieldChangeIds=[row.id], expectedLockVersion=None).status_code == 200
    restored_set(db_session, restore(client, boss, fieldChangeIds=[row.id], expectedLockVersion=None))
    # An airport field restore by the same admin: history.restore is enough (A27).
    airport = data.airport(name="Old Name")
    edit = patch_airport(client, boss, airport, db_session, name="New Name")
    selected = ids_of(db_session, edit.id, "name")
    restored_set(
        db_session, restore(client, admin, fieldChangeIds=selected, expectedLockVersion=lock_of(db_session, airport))
    )
    assert reload(db_session, airport).name == "Old Name"


def test_b2_superadmin_changes_not_restorable(
    client: TestClient,
    boss: str,
    admin: str,
    grant: Callable[..., None],
    node_admins: Callable[..., str],
    db_session: Session,
) -> None:
    target = node_admins(role="superadmin")
    response = client.post(f"{BASE}/superadmins/{target}/confirm", json={"reason": "Holidays"}, headers=bearer(boss))
    assert response.status_code == 200, response.text
    [row] = core_rows(db_session, "core_superadmins", "active")
    assert_error(restore(client, boss, fieldChangeIds=[row.id], expectedLockVersion=None), 409, "not_restorable")
    grant(admin, "onboarding.history.restore")
    assert_error(restore(client, admin, fieldChangeIds=[row.id], expectedLockVersion=None), 403, "superadmin_required")
    as_of_body = {
        "entityType": "core_superadmins",
        "entityId": row.entity_id,
        "asOfChangeSetId": row.change_set_id,
        "expectedLockVersion": None,
    }
    assert_error(restore(client, admin, **as_of_body), 403, "superadmin_required")
    assert_error(restore(client, boss, **as_of_body), 409, "not_restorable")
    settings_as_of = as_of_body | {"entityType": "core_settings"}
    assert_error(restore(client, boss, **settings_as_of), 409, "not_restorable")  # by fieldChangeIds only


def test_access_rows_are_not_restorable(client: TestClient, boss: str, data: Data, db_session: Session) -> None:
    airport = data.airport()
    recipient = data.recipient(airport)
    actor = Actor(type="admin", user_id=boss, name="Mira Sen", role="superadmin")
    access = ChangeRecorder(
        db_session, module="onboarding", actor=actor, source="access", timeline=("airport", airport.id)
    )
    access.viewed("onboarding_recipients", recipient.id, "label", "email")
    data.commit()
    [row] = rows_of(db_session, access.change_set_id)
    assert_error(restore(client, boss, fieldChangeIds=[row.id], expectedLockVersion=1), 409, "not_restorable")
    assert db_session.get(OnboardingRecipient, recipient.id).lock_version == 1
    assert db_session.get(OnboardingAirportMailing, data.mailing(airport).id).lock_version == 1
