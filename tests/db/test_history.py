"""Change-history service (PRD database §10.6, §14.2). Runs inside the rolled-back test transaction."""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import crypto as crypto_module
from pyservices.core.crypto import Crypto
from pyservices.core.history import SYSTEM, Actor, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import (
    CoreChangeSet,
    CoreChangeSetIp,
    CoreFieldChange,
    CoreFieldChangeSecret,
    CoreSetting,
)

NOW = datetime(2026, 10, 7, 9, 30, 0, 123456, tzinfo=UTC)
ADMIN = Actor(type="admin", user_id="admin-7", name="Test Admin", email="admin@example.com", role="superadmin")
ENTITY_ID = "0192f0c4-2222-7000-8000-000000000001"


@pytest.fixture(autouse=True)
def _crypto_and_clock(monkeypatch: pytest.MonkeyPatch, crypto: Crypto) -> None:
    monkeypatch.setattr(crypto_module, "get_crypto", lambda: crypto)
    monkeypatch.setattr(clock, "utcnow", lambda: NOW)


def _recorder(session: Session, actor: Actor = SYSTEM, **values) -> ChangeRecorder:
    defaults = {"module": "onboarding", "actor": actor, "source": "admin_edit"}
    return ChangeRecorder(session, **(defaults | values))


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model))


def _changes(session: Session, recorder: ChangeRecorder) -> list[CoreFieldChange]:
    session.flush()
    query = select(CoreFieldChange).where(CoreFieldChange.change_set_id == recorder.change_set_id)
    return list(session.scalars(query.order_by(CoreFieldChange.id)))


def _by_field(session: Session, recorder: ChangeRecorder) -> dict[str | None, CoreFieldChange]:
    return {change.field: change for change in _changes(session, recorder)}


def _secret(session: Session, crypto: Crypto, change: CoreFieldChange) -> tuple[bytes | None, bytes | None]:
    """The decrypted old / new JSON bytes of a sensitive field change."""
    secret = session.get(CoreFieldChangeSecret, change.id)
    assert secret is not None and secret.enc_key_id == crypto.current_key_id
    return tuple(
        None if token is None else crypto.decrypt_bytes(token) for token in (secret.old_value_enc, secret.new_value_enc)
    )


def test_change_set_is_inserted_lazily(db_session: Session):
    before = _count(db_session, CoreChangeSet)
    recorder = _recorder(db_session)
    db_session.flush()
    assert recorder.change_set_id is None
    assert _count(db_session, CoreChangeSet) == before

    recorder.changed("onboarding_airports", ENTITY_ID, "VOMM: airport", "city", "Chennai", "Madras")
    recorder.changed("onboarding_airports", ENTITY_ID, "VOMM: airport", "name", "A", "B")
    db_session.flush()
    assert recorder.change_set_id is not None
    assert _count(db_session, CoreChangeSet) == before + 1
    assert len(_changes(db_session, recorder)) == 2


def test_added_changed_removed_rows(db_session: Session):
    recorder = _recorder(db_session)
    recorder.added("onboarding_airports", ENTITY_ID, "VOMM: airport", {"city": "Chennai", "iata_code": None, "n": 3})
    added = _by_field(db_session, recorder)
    assert set(added) == {"city", "n"}  # None values are not recorded
    assert (added["city"].action, added["city"].old_value, added["city"].new_value) == ("added", None, "Chennai")
    assert added["n"].new_value == 3

    recorder = _recorder(db_session)
    recorder.changed("onboarding_airports", ENTITY_ID, "VOMM: airport", "city", "Chennai", None)
    changed = _by_field(db_session, recorder)["city"]
    assert (changed.action, changed.old_value, changed.new_value, changed.is_sensitive) == (
        "changed",
        "Chennai",
        None,
        False,
    )
    assert changed.entity_label == "VOMM: airport"

    recorder = _recorder(db_session, module="core", source="settings")  # CORE_SENSITIVE_FIELDS
    recorder.removed("core_settings", ENTITY_ID, "mailing.enabled", {"mailing.enabled": True, "other": None})
    rows = _by_field(db_session, recorder)
    assert (rows["mailing.enabled"].action, rows["mailing.enabled"].old_value) == ("removed", True)
    assert rows["other"].action == "removed" and rows["other"].old_value is None


def test_no_row_when_old_equals_new(db_session: Session):
    recorder = _recorder(db_session)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "city", "Chennai", "Chennai")
    assert recorder.change_set_id is None
    assert recorder.diff("onboarding_airports", ENTITY_ID, None, {"city": "A"}, {"city": "A"}) == []
    assert recorder.change_set_id is None


def test_values_are_converted_to_json(db_session: Session):
    recorder = _recorder(db_session)
    when = datetime(2026, 10, 5, 6, 12, 0, 123456, tzinfo=UTC)
    recorder.added(
        "onboarding_airports", ENTITY_ID, None, {"at": when, "day": date(2026, 10, 5), "cost": Decimal("1.50")}
    )
    rows = _by_field(db_session, recorder)
    assert rows["at"].new_value == "2026-10-05T06:12:00.123Z"
    assert rows["day"].new_value == "2026-10-05"
    assert rows["cost"].new_value == "1.50"
    with pytest.raises(TypeError):
        recorder.added("onboarding_airports", ENTITY_ID, None, {"raw": b"\x00"})


def test_viewed_exported_and_added_record(db_session: Session):
    recorder = _recorder(db_session, ADMIN, source="access")
    recorder.viewed("onboarding_answer_bank_accounts", ENTITY_ID, "VOMM: bank (bank_aai_ans 1)", "account_number")
    export_id = new_id()
    recorder.exported("export", export_id, "airports export", {"rows": 12})
    recorder.added_record("onboarding_airports", ENTITY_ID, "VOMM: airport", {"source": "excel"})
    viewed, exported, added = _changes(db_session, recorder)
    assert (viewed.action, viewed.field, viewed.old_value, viewed.new_value) == (
        "viewed",
        "account_number",
        None,
        None,
    )
    assert db_session.get(CoreFieldChangeSecret, viewed.id) is None
    assert (exported.action, exported.field, exported.entity_id, exported.new_value) == (
        "exported",
        None,
        export_id,
        {"rows": 12},
    )
    assert (added.action, added.field, added.new_value) == ("added", None, {"source": "excel"})


def test_sensitive_recipient_email_goes_to_secrets(db_session: Session, crypto: Crypto):
    recorder = _recorder(db_session)
    recorder.changed(
        "onboarding_recipients", ENTITY_ID, "VOMM: recipient (APD)", "email", "old@example.com", "new@x.in"
    )
    recorder.changed("onboarding_recipients", ENTITY_ID, "VOMM: recipient (APD)", "designation", "apd", "other")
    rows = _by_field(db_session, recorder)
    email = rows["email"]
    assert email.is_sensitive and email.old_value is None and email.new_value is None
    nulls = select(CoreFieldChange.old_value.is_(None), CoreFieldChange.new_value.is_(None))
    assert tuple(db_session.execute(nulls.where(CoreFieldChange.id == email.id)).one()) == (1, 1)  # SQL NULL
    assert _secret(db_session, crypto, email) == (b'"old@example.com"', b'"new@x.in"')
    assert not rows["designation"].is_sensitive and rows["designation"].new_value == "other"


def test_sensitive_side_missing_leaves_that_side_null(db_session: Session, crypto: Crypto):
    recorder = _recorder(db_session)
    recorder.added("onboarding_recipients", ENTITY_ID, None, {"phone": "+91 98765 43210"})
    (phone,) = _changes(db_session, recorder)
    assert _secret(db_session, crypto, phone) == (None, b'"+91 98765 43210"')


def test_actor_snapshot_and_change_set_columns(db_session: Session):
    timeline, related = ("airport", new_id()), ("answer_set", new_id())
    recorder = _recorder(db_session, ADMIN, source="review_confirmed", timeline=timeline, related=related)
    recorder.changed("onboarding_answer_sets", ENTITY_ID, None, "status", "needs_review", "confirmed")
    db_session.flush()
    change_set = db_session.get(CoreChangeSet, recorder.change_set_id)
    assert (change_set.actor_type, change_set.actor_user_id, change_set.actor_name) == (
        "admin",
        "admin-7",
        "Test Admin",
    )
    assert (change_set.actor_email, change_set.actor_role) == ("admin@example.com", "superadmin")
    assert (change_set.module, change_set.source, change_set.occurred_at) == ("onboarding", "review_confirmed", NOW)
    assert (change_set.timeline_type, change_set.timeline_id) == timeline
    assert (change_set.related_type, change_set.related_id) == related
    assert change_set.reason is None and change_set.restore_of_change_set_id is None


def _set_setting(session: Session, key: str, value: object) -> CoreSetting:
    setting = CoreSetting(id=new_id(), module="onboarding", setting_key=key, value=value)
    session.add(setting)
    session.flush()
    return setting


def _ip_row(session: Session, recorder: ChangeRecorder) -> CoreChangeSetIp | None:
    session.flush()
    return session.get(CoreChangeSetIp, recorder.change_set_id)


def test_ip_row_only_when_record_ip_is_true(db_session: Session):
    actor = Actor(type="admin", user_id="admin-7", ip="203.0.113.9")

    recorder = _recorder(db_session, actor)  # no setting row: default false
    recorder.changed("onboarding_airports", ENTITY_ID, None, "city", "A", "B")
    assert _ip_row(db_session, recorder) is None

    record_ip = _set_setting(db_session, "privacy.record_ip", False)
    recorder = _recorder(db_session, actor)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "city", "A", "B")
    assert _ip_row(db_session, recorder) is None

    record_ip.value = True
    recorder = _recorder(db_session, actor)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "city", "A", "B")
    row = _ip_row(db_session, recorder)
    assert (row.ip_address, row.delete_after) == ("203.0.113.9", NOW + timedelta(days=365))

    _set_setting(db_session, "privacy.ip_retention_days", 30)
    recorder = _recorder(db_session, actor)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "city", "A", "B")
    assert _ip_row(db_session, recorder).delete_after == NOW + timedelta(days=30)

    recorder = _recorder(db_session, Actor(type="admin", user_id="admin-7"))  # no IP given
    recorder.changed("onboarding_airports", ENTITY_ID, None, "city", "A", "B")
    assert _ip_row(db_session, recorder) is None


def test_core_recorder_reads_the_onboarding_privacy_settings(db_session: Session):
    _set_setting(db_session, "privacy.record_ip", True)  # stored under module "onboarding" (§10.6 rule 6)
    recorder = _recorder(db_session, Actor(type="admin", user_id="admin-7", ip="203.0.113.9"), module="core")
    recorder.changed("core_settings", ENTITY_ID, "mailing.enabled", "mailing.enabled", False, True)
    row = _ip_row(db_session, recorder)
    assert (row.ip_address, row.delete_after) == ("203.0.113.9", NOW + timedelta(days=365))


def test_restore_recorder_requires_reason_and_restore_of(db_session: Session):
    original = _recorder(db_session, ADMIN)
    original.changed("onboarding_airports", ENTITY_ID, None, "city", "A", "B")
    db_session.flush()

    with pytest.raises(ValueError, match="restore"):
        _recorder(db_session, ADMIN, source="restore", restore_of=original.change_set_id)
    with pytest.raises(ValueError, match="restore"):
        _recorder(db_session, ADMIN, source="restore", reason="Wrong city")

    restore = _recorder(db_session, ADMIN, source="restore", reason="Wrong city", restore_of=original.change_set_id)
    restore.changed("onboarding_airports", ENTITY_ID, None, "city", "B", "A")
    db_session.flush()
    change_set = db_session.get(CoreChangeSet, restore.change_set_id)
    assert (change_set.reason, change_set.restore_of_change_set_id) == ("Wrong city", original.change_set_id)


@pytest.mark.parametrize("personal", [{"email": "staff@example.com"}, {"name": "Staff"}, {"user_id": "u-1"}])
def test_airport_actor_with_personal_data_refused(db_session: Session, personal: dict[str, str]):
    before = _count(db_session, CoreChangeSet)
    with pytest.raises(ValueError, match="airport actor"):
        recorder = _recorder(db_session, Actor(type="airport", **personal), source="airport_submission")
        recorder.added("onboarding_answer_sets", ENTITY_ID, None, {"status": "needs_review"})
    db_session.flush()
    assert _count(db_session, CoreChangeSet) == before


def test_airport_actor_has_no_user_name_or_email(db_session: Session):
    related = ("answer_set", ENTITY_ID)
    recorder = _recorder(db_session, Actor(type="airport"), source="airport_submission", related=related)
    recorder.added("onboarding_answer_sets", ENTITY_ID, None, {"status": "needs_review"})
    db_session.flush()
    change_set = db_session.get(CoreChangeSet, recorder.change_set_id)
    assert change_set.actor_type == "airport"
    assert (change_set.actor_user_id, change_set.actor_name, change_set.actor_email) == (None, None, None)


def test_excel_pseudo_fields_are_sensitive(db_session: Session, crypto: Crypto):
    recorder = _recorder(db_session, ADMIN, source="excel_import")
    recorder.added(
        "onboarding_airports",
        ENTITY_ID,
        "VOMM: airport",
        {"excel_description": "APD email old -> new", "excel_new_value": "apd@example.com", "city": "Chennai"},
    )
    rows = _by_field(db_session, recorder)
    for field in ("excel_description", "excel_new_value"):
        assert rows[field].is_sensitive and rows[field].new_value is None
        assert _secret(db_session, crypto, rows[field])[1] is not None
    assert not rows["city"].is_sensitive


def test_diff_of_answer_set_snapshots(db_session: Session, crypto: Crypto):
    before = {
        "answers.ppr_mandatory": True,
        "answers.landing_parking_restrictions": "None",
        "contacts.gha.1.email": "gha@example.com",
        "bank.bank_aai_ans.1.ifsc": "SBIN0001234",
        "bank_status.bank_aai_ans.1": "valid",
    }
    after = before | {
        "answers.ppr_mandatory": False,
        "contacts.gha.1.email": "ops@example.com",
        "contacts.gha.2.email": "duty@example.com",
        "bank.bank_aai_ans.1.ifsc": "HDFC0001234",
    }
    recorder = _recorder(db_session, ADMIN, source="review_confirmed")
    fields = recorder.diff("onboarding_answer_sets", ENTITY_ID, "VOMM: answer set", before, after)
    assert fields == [
        "answers.ppr_mandatory",
        "contacts.gha.1.email",
        "bank.bank_aai_ans.1.ifsc",
        "contacts.gha.2.email",
    ]
    rows = _by_field(db_session, recorder)
    assert set(rows) == set(fields)
    assert all(row.action == "changed" for row in rows.values())
    answer = rows["answers.ppr_mandatory"]
    assert (answer.is_sensitive, answer.old_value, answer.new_value) == (False, True, False)
    for field in ("contacts.gha.1.email", "contacts.gha.2.email", "bank.bank_aai_ans.1.ifsc"):
        assert rows[field].is_sensitive and rows[field].old_value is None and rows[field].new_value is None
    assert _secret(db_session, crypto, rows["contacts.gha.2.email"]) == (None, b'"duty@example.com"')
    assert _secret(db_session, crypto, rows["bank.bank_aai_ans.1.ifsc"]) == (b'"SBIN0001234"', b'"HDFC0001234"')


def test_bank_status_is_not_sensitive_but_bank_fields_are(db_session: Session):
    recorder = _recorder(db_session)
    recorder.changed("onboarding_answer_sets", ENTITY_ID, None, "bank_status.bank_aai_ans.1", None, "carried over")
    recorder.changed("onboarding_answer_sets", ENTITY_ID, None, "bank.bank_aai_ans.1.ifsc", None, "SBIN0001234")
    rows = _by_field(db_session, recorder)
    assert not rows["bank_status.bank_aai_ans.1"].is_sensitive
    assert rows["bank_status.bank_aai_ans.1"].new_value == "carried over"
    assert rows["bank.bank_aai_ans.1.ifsc"].is_sensitive


def test_contacts_recorded_per_field(db_session: Session, crypto: Crypto):
    recorder = _recorder(db_session, Actor(type="airport"), source="airport_submission")
    recorder.added(
        "onboarding_answer_sets",
        ENTITY_ID,
        None,
        {"contacts.gha.2.email": "ops@example.com", "contacts.gha.2.organization_name": "Ground Handling Ltd"},
    )
    rows = _by_field(db_session, recorder)
    assert set(rows) == {"contacts.gha.2.email", "contacts.gha.2.organization_name"}
    assert all(row.is_sensitive for row in rows.values())  # organization_name too
    assert _secret(db_session, crypto, rows["contacts.gha.2.email"])[1] == b'"ops@example.com"'


def test_devanagari_value_is_stored_as_utf8(db_session: Session, crypto: Crypto):
    name = "क" * 300  # 900 bytes in UTF-8, 1802 as \u escapes
    recorder = _recorder(db_session)
    recorder.added("onboarding_recipients", ENTITY_ID, None, {"name": name})
    (row,) = _changes(db_session, recorder)
    stored = _secret(db_session, crypto, row)[1]
    assert b"\\u" not in stored and len(stored) <= 1024
    assert json.loads(stored) == name


def test_longer_string_is_stored_truncated(db_session: Session, crypto: Crypto):
    name = "क" * 400  # 1202 bytes of JSON
    recorder = _recorder(db_session)
    recorder.added("onboarding_recipients", ENTITY_ID, None, {"name": name})
    (row,) = _changes(db_session, recorder)
    stored = _secret(db_session, crypto, row)[1]
    assert len(stored) <= 1024
    value = json.loads(stored)
    assert set(value) == {"__truncated__"}
    assert name.startswith(value["__truncated__"])
    assert (
        len(json.dumps({"__truncated__": name[: len(value["__truncated__"]) + 1]}, ensure_ascii=False).encode()) > 1024
    )


def test_large_non_string_sensitive_value_raises(db_session: Session):
    recorder = _recorder(db_session)
    with pytest.raises(ValueError):
        recorder.added("onboarding_recipients", ENTITY_ID, None, {"name": ["x" * 98] * 20})  # about 2000 bytes
    assert recorder.change_set_id is None  # nothing written


# --- B21 ---------------------------------------------------------------------------------------------


def test_unknown_module_fails_closed(db_session: Session):
    before = _count(db_session, CoreChangeSet)
    for module in ("onbaording", "Onboarding", "../core", "core.models"):
        with pytest.raises(ValueError, match="unknown history module"):
            _recorder(db_session, module=module)
    db_session.flush()
    assert _count(db_session, CoreChangeSet) == before


def test_unknown_entity_type_fails_closed(db_session: Session):
    recorder = _recorder(db_session)
    with pytest.raises(ValueError, match="registry"):
        recorder.changed("onboarding_answer_set", ENTITY_ID, None, "bank.bank_aai_ans.1.account_number", "1", "2")
    with pytest.raises(ValueError, match="registry"):  # an onboarding table under module core
        _recorder(db_session, module="core", source="settings").added(
            "onboarding_recipients", ENTITY_ID, None, {"x": 1}
        )
    assert recorder.change_set_id is None  # nothing written


def test_changed_compares_type_as_well_as_value(db_session: Session):
    recorder = _recorder(db_session)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "a", 1, True)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "b", 1, 1.0)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "c", 0, False)
    recorder.changed("onboarding_airports", ENTITY_ID, None, "d", Decimal("1.0"), Decimal("1.0"))
    assert recorder.diff("onboarding_airports", ENTITY_ID, None, {"e": 1, "f": "x"}, {"e": True, "f": "x"}) == ["e"]
    rows = _by_field(db_session, recorder)
    assert set(rows) == {"a", "b", "c", "e"}
    assert (rows["a"].old_value, rows["a"].new_value) == (1, True)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf"), {"x": [float("nan")]}])
def test_nan_and_infinity_refused(db_session: Session, bad: object):
    recorder = _recorder(db_session)
    with pytest.raises(ValueError, match="NaN"):
        recorder.added("onboarding_airports", ENTITY_ID, None, {"ok": 1, "bad": bad})
    with pytest.raises(ValueError, match="NaN"):  # the sensitive path too
        recorder.changed("onboarding_recipients", ENTITY_ID, None, "name", None, bad)
    assert recorder.change_set_id is None  # the call is checked in full: not even "ok" is written


def test_label_is_shortened_and_field_must_be_short_ascii(db_session: Session):
    recorder = _recorder(db_session)
    recorder.changed("onboarding_airports", ENTITY_ID, "क" * 300, "city", "A", "B")
    assert _by_field(db_session, recorder)["city"].entity_label == "क" * 255

    recorder = _recorder(db_session)
    for field in ("extra_answers.पता", "x" * 101):
        with pytest.raises(ValueError, match="ASCII"):
            recorder.added("onboarding_airports", ENTITY_ID, None, {"city": "A", field: "B"})
    assert recorder.change_set_id is None
    recorder.added("onboarding_airports", ENTITY_ID, None, {"x" * 100: "B"})
    assert set(_by_field(db_session, recorder)) == {"x" * 100}


def test_exported_under_export_writes_one_row(db_session: Session):
    recorder = _recorder(db_session, ADMIN, source="access")
    export_id = new_id()
    recorder.exported("export", export_id, "airports export", {"rows": 12})
    (row,) = _changes(db_session, recorder)
    assert (row.entity_type, row.entity_id, row.action, row.field) == ("export", export_id, "exported", None)
    assert (row.is_sensitive, row.new_value) == (False, {"rows": 12})
