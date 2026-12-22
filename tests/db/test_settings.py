"""Settings registry and the onboarding catalogue (PRD database §10.8, §11, §14.2 ``test_settings.py``)."""

import json
import re
from pathlib import Path

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core.exceptions import SettingInvalid, SettingsInvalid, StaleRecord
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreSetting
from pyservices.core.settings_registry import SettingChange, SettingDef, SettingsService
from pyservices.modules.onboarding.settings_defs import MODULE, ONBOARDING_SETTINGS

ADMIN = Actor(type="admin", user_id="admin-7", role="superadmin")
DEFAULTS = {definition.key: definition.default for definition in ONBOARDING_SETTINGS}
PRD = Path(__file__).resolve().parents[2] / "docs" / "prd-database.md"
# Rows a later PRD changes without editing the database PRD (B108: the Graph mail PRD §9 rewords inbox.folders;
# B111: the mail settings PRD §6 removes it from the catalogue).
GRAPH_PRD = PRD.with_name("prd-microsoft-graph-mail.md")
MAIL_SETTINGS_PRD = PRD.with_name("prd-mail-settings.md")
REMINDER_PRD = PRD.with_name("prd-reminder-schedule.md")  # B113: §2.1 removes, adds and rewords reminders.* keys
# No catalogue key is a string_list since B111; the type is still checked, on a key of its own.
LIST_DEF = SettingDef("test.list", "string_list", [], "mailing", "A list for the type check.")


def _superseded_descriptions() -> dict[str, str]:
    """Every change-table row of the Graph and reminder PRDs that rewords a setting:
    "| `.../settings_defs.py` | `<key>` description:
    "<text>" ..."."""
    pattern = re.compile(r'^\| `[^`]*settings_defs\.py` \| `([a-z_]+\.[a-z_]+)` description: "([^"]+)"', re.MULTILINE)
    return dict(pattern.findall("\n".join(prd.read_text(encoding="utf-8") for prd in (GRAPH_PRD, REMINDER_PRD))))


def _removed_keys() -> set[str]:
    """Every change-table row of the mail settings and reminder PRDs that removes a setting:
    "| `settings_defs.py` | `<key>` is
    removed from the catalogue ..."."""
    pattern = re.compile(r"^\| `[^`]*settings_defs\.py` \| `([a-z_]+\.[a-z_]+)` is removed", re.MULTILINE)
    return set(pattern.findall("\n".join(prd.read_text(encoding="utf-8") for prd in (MAIL_SETTINGS_PRD, REMINDER_PRD))))


def _service(session: Session) -> SettingsService:
    return SettingsService(session, MODULE, ONBOARDING_SETTINGS)


def _recorder(session: Session) -> ChangeRecorder:
    return ChangeRecorder(session, module="core", actor=ADMIN, source="settings")


def _rows(session: Session) -> dict[str, CoreSetting]:
    return {row.setting_key: row for row in session.scalars(select(CoreSetting).where(CoreSetting.module == MODULE))}


def _apply(session: Session, *changes: SettingChange) -> ChangeRecorder:
    recorder = _recorder(session)
    _service(session).apply(changes, recorder)
    return recorder


def _field_changes(session: Session, recorder: ChangeRecorder) -> list[CoreFieldChange]:
    query = select(CoreFieldChange).where(CoreFieldChange.change_set_id == recorder.change_set_id)
    return list(session.scalars(query))


def _constraints(cell: str) -> dict[str, object]:
    """``min`` / ``max`` from ``a–b``, ``choices`` from the back-ticked names (``bank_validation.provider``: the part
    before ``+``; the API registers the adapter names), ``max_length`` and ``max_items`` from
    ``max_length=N`` and ``max_items=N``; IANA and the window rule
    are checked by validation, not by these fields."""
    found: dict[str, object] = {"min": None, "max": None, "choices": None, "max_length": None, "max_items": None}
    if match := re.match(r"(\d+)–(\d+)", cell):
        found["min"], found["max"] = int(match[1]), int(match[2])
        if items := re.search(r"max_items=(\d+)", cell):
            found["max_items"] = int(items[1])
    elif match := re.search(r"max_length=(\d+)", cell):
        found["max_length"] = int(match[1])
    elif names := re.findall(r"`([a-z0-9_]+)`", cell.split(" + ", 1)[0]):  # B94: template versions are numbers
        found["choices"] = tuple(names)
    return found


def _table_rows(section: str) -> dict[str, dict[str, object]]:
    """The rows of a catalogue table by key: every other column as the ``SettingDef`` field it describes."""
    table = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if not line.startswith("| `") or len(cells) != 6:
            continue
        key, kind, default, constraints, group, meaning = cells
        table[key.strip("`")] = {
            "type": kind.split(",")[0],
            "nullable": kind.endswith(", nullable"),
            "default": json.loads(default.strip("`")),
            **_constraints(constraints),
            "group": group,
            "description": meaning,
        }
    return table


def test_catalogue_matches_the_prd_table():
    """Every column of every row of the §11 table: key, type, nullable, default, constraints, group and description
    (= the Meaning text)."""
    section = PRD.read_text(encoding="utf-8").split("## 11. Setting catalogue", 1)[1].split("\n## 12.", 1)[0]
    table = _table_rows(section)
    for key, description in _superseded_descriptions().items():
        table[key]["description"] = description
    for key in _removed_keys():
        del table[key]
    added = _table_rows(REMINDER_PRD.read_text(encoding="utf-8").split("### 2.1", 1)[1].split("\n### 2.2", 1)[0])
    assert list(added) == ["reminders.schedule_days"]
    ordered = {}
    for key, row in table.items():
        ordered[key] = row
        if key == "reminders.enabled":  # the new key comes right after it (B113)
            ordered |= added
    table = ordered
    assert list(table) == [definition.key for definition in ONBOARDING_SETTINGS]
    for definition in ONBOARDING_SETTINGS:
        assert {name: getattr(definition, name) for name in table[definition.key]} == table[definition.key]


@pytest.mark.parametrize("value", ["America", "Etc", "Asia/Kolkata ", " Asia/Kolkata", "asia/kolkata", ""])
def test_timezone_must_be_an_available_name(db_session: Session, value: str):
    """B23: a tzdata folder raised OSError (a 500), and Windows accepted a trailing space that Linux would not."""
    service = _service(db_session)
    assert service.validate("mailing.timezone", "Asia/Kolkata") == "Asia/Kolkata"
    with pytest.raises(SettingInvalid) as excinfo:
        service.validate("mailing.timezone", value)
    assert excinfo.value.key == "mailing.timezone"


def test_defaults_without_rows(db_session: Session):
    service = _service(db_session)
    assert service.get_all() == DEFAULTS
    assert service.get("mailing.daily_limit") == 150
    assert service.rows() == {}
    with pytest.raises(KeyError):
        service.get("mailing.unknown")


def test_defaults_are_copies(db_session: Session):
    service = _service(db_session)
    service.get("mailing.window_days").append("sat")
    assert service.get("mailing.window_days") == ["mon", "tue", "wed", "thu", "fri"]


VALID_AND_INVALID = [
    ("bool", "mailing.enabled", True, 1),
    ("int", "mailing.daily_limit", 500, 501),
    ("int", "mailing.daily_limit", 1, 2.0),
    ("number", "ai.monthly_budget_usd", 12.5, -0.5),
    ("number", "ai.usd_to_inr", 90, float("nan")),
    ("string", "ai.model", "gpt-4o-mini", "   "),
    ("enum", "mailing.cycle_anchor", "last_sent", "first_sent"),
    ("time", "mailing.window_start", "09:30", "24:00"),
    ("weekdays", "mailing.window_days", ["mon", "sat"], ["mon", "mon"]),
    ("weekdays", "mailing.window_days", ["sun"], []),
    ("dates", "mailing.blackout_dates", ["2026-10-02"], ["2026-02-30"]),
    ("timezone", "mailing.timezone", "Europe/London", "Mars/Olympus"),
    ("string_list", "test.list", ["INBOX"], ["INBOX", ""]),
    ("enum_list", "bank_validation.notice_on", ["error"], ["valid"]),
    ("enum_list", "bank_validation.notice_on", [], ["error", "error"]),
    ("int_list", "reminders.schedule_days", [2, 1, 7], [2, 0]),
    ("int_list", "reminders.schedule_days", [], [91]),
    ("int_list", "reminders.schedule_days", [3, 3], [True]),
    ("int_list", "reminders.schedule_days", [1] * 10, [1] * 11),
    ("int_list", "reminders.schedule_days", [90], [2.0]),
    ("int_list", "reminders.schedule_days", [1], ["2"]),
    ("int_list", "reminders.schedule_days", [1], 2),
    ("int_list", "reminders.schedule_days", [1], None),
    ("prices", "ai.prices", {"m": {"input": 0, "output": 1.5, "cachedInput": 0.1}}, {"m": {"input": 1, "output": 2}}),
    ("prices", "ai.prices", {}, {"m": {"input": -1, "output": 1, "cachedInput": 0}}),
    ("nullable", "mailing.hourly_limit", None, 0),
    ("not nullable", "mailing.daily_limit", 10, None),
]


@pytest.mark.parametrize(("kind", "key", "valid", "invalid"), VALID_AND_INVALID)
def test_validation_per_type(db_session: Session, kind: str, key: str, valid: object, invalid: object):
    service = SettingsService(db_session, MODULE, (*ONBOARDING_SETTINGS, LIST_DEF))
    assert service.validate(key, valid) == valid
    with pytest.raises(SettingInvalid) as excinfo:
        service.validate(key, invalid)
    assert excinfo.value.key == key


def test_validation_messages_never_contain_the_value(db_session: Session):
    with pytest.raises(SettingInvalid) as excinfo:
        _service(db_session).validate("mailing.timezone", "secret-sentinel")
    assert "secret-sentinel" not in str(excinfo.value)


@pytest.mark.parametrize(
    ("value", "message"),
    [
        ([1.5], "must be a list of integers"),
        ([2, 91], "each number must be between 1 and 90"),
        ([1] * 11, "must have at most 10 entries"),
    ],
)
def test_int_list_messages(db_session: Session, value: list, message: str):
    with pytest.raises(SettingInvalid, match=f"{message}$"):
        _service(db_session).validate("reminders.schedule_days", value)


def test_dates_are_sorted_on_save(db_session: Session):
    _apply(db_session, SettingChange("mailing.blackout_dates", ["2026-12-25", "2026-10-02"]))
    assert _service(db_session).get("mailing.blackout_dates") == ["2026-10-02", "2026-12-25"]


def test_unknown_key_refused(db_session: Session):
    with pytest.raises(SettingInvalid):
        _service(db_session).validate("mailing.unknown", 1)
    with pytest.raises(SettingsInvalid):
        _apply(db_session, SettingChange("mailing.unknown", reset=True))


def test_string_max_length(db_session: Session):
    service = _service(db_session)
    assert service.validate("ai.model", "m" * 100) == "m" * 100
    with pytest.raises(SettingInvalid):
        service.validate("ai.model", "m" * 101)


def test_empty_string_refused(db_session: Session):
    with pytest.raises(SettingInvalid):
        _service(db_session).validate("ai.model", "")


def test_window_start_must_be_before_end(db_session: Session):
    with pytest.raises(SettingsInvalid) as excinfo:
        _apply(db_session, SettingChange("mailing.window_start", "17:00"))  # equal to the default end
    assert [error.key for error in excinfo.value.errors] == ["mailing.window_start"]

    _apply(db_session, SettingChange("mailing.window_end", "12:00"))  # stored end 12:00 (and start 10:00, B63)
    with pytest.raises(SettingsInvalid):
        _apply(db_session, SettingChange("mailing.window_start", "13:00", lock_version=1))
    _apply(  # both in one change set: checked together
        db_session,
        SettingChange("mailing.window_start", "13:00", lock_version=1),
        SettingChange("mailing.window_end", "18:00", lock_version=1),
    )
    assert _service(db_session).get("mailing.window_start") == "13:00"


def test_all_or_nothing(db_session: Session):
    with pytest.raises(SettingsInvalid) as excinfo:
        _apply(
            db_session,
            SettingChange("mailing.daily_limit", 200),
            SettingChange("mailing.link_validity_days", 0),
            SettingChange("ai.model", ""),
        )
    assert {error.key for error in excinfo.value.errors} == {"mailing.link_validity_days", "ai.model"}
    db_session.flush()
    assert _rows(db_session) == {}
    assert db_session.scalar(select(func.count()).select_from(CoreChangeSet)) == 0


def test_change_writes_row_and_history(db_session: Session):
    recorder = _apply(db_session, SettingChange("mailing.daily_limit", 200))
    row = _rows(db_session)["mailing.daily_limit"]
    assert (row.value, row.lock_version, row.created_by, row.updated_by) == (200, 1, "admin-7", "admin-7")
    [added] = _field_changes(db_session, recorder)
    assert (added.entity_type, added.entity_id, added.entity_label, added.field, added.action, added.new_value) == (
        "core_settings",
        row.id,
        "mailing.daily_limit",
        "mailing.daily_limit",
        "added",
        200,
    )
    change_set = db_session.get(CoreChangeSet, recorder.change_set_id)
    assert (change_set.module, change_set.source) == ("core", "settings")

    recorder = _apply(db_session, SettingChange("mailing.daily_limit", 250, lock_version=1))
    assert (row.value, row.lock_version) == (250, 2)
    [changed] = _field_changes(db_session, recorder)
    assert (changed.action, changed.old_value, changed.new_value) == ("changed", 200, 250)


def test_unchanged_value_writes_nothing(db_session: Session):
    recorder = _apply(db_session, SettingChange("mailing.daily_limit", 150))  # the default, no row
    assert _rows(db_session) == {} and recorder.change_set_id is None


def test_reset_deletes_the_row(db_session: Session):
    _apply(db_session, SettingChange("mailing.hourly_limit", 40))
    recorder = _apply(db_session, SettingChange("mailing.hourly_limit", reset=True, lock_version=1))
    assert "mailing.hourly_limit" not in _rows(db_session)
    assert _service(db_session).get("mailing.hourly_limit") is None
    [removed] = _field_changes(db_session, recorder)
    assert (removed.action, removed.old_value, removed.new_value) == ("removed", 40, None)


def test_nullable_value_is_stored_as_json_null(db_session: Session):
    _apply(db_session, SettingChange("bank_validation.price_per_check_inr", 12.5))
    _apply(db_session, SettingChange("bank_validation.price_per_check_inr", None, lock_version=1))
    assert _rows(db_session)["bank_validation.price_per_check_inr"].lock_version == 2
    assert _service(db_session).get("bank_validation.price_per_check_inr") is None


@pytest.mark.parametrize("lock_version", [None, 2])
def test_stale_lock_version_refused(db_session: Session, lock_version: int | None):
    _apply(db_session, SettingChange("mailing.daily_limit", 200))
    with pytest.raises(StaleRecord):
        _apply(db_session, SettingChange("mailing.daily_limit", 210, lock_version=lock_version))
    with pytest.raises(StaleRecord):  # no row, but a version sent
        _apply(db_session, SettingChange("mailing.hourly_limit", 20, lock_version=1))
    assert _rows(db_session)["mailing.daily_limit"].value == 200


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("ai.usd_to_inr", 10**400),
        ("mailing.daily_limit", 10**400),
        ("ai.prices", {"m": {"input": 10**400, "output": 1, "cachedInput": 0}}),
    ],
)
def test_a_number_too_large_for_a_float_is_invalid(db_session: Session, key: str, value: object):
    with pytest.raises(SettingInvalid):
        _service(db_session).validate(key, value)


def test_one_sided_ranges(db_session: Session):
    defs = [
        SettingDef("x.min_only", "int", 5, "mailing", "d", min=1),
        SettingDef("x.max_only", "number", 5, "mailing", "d", max=10),
    ]
    service = SettingsService(db_session, "test", defs)
    assert service.validate("x.min_only", 10**12) == 10**12
    assert service.validate("x.max_only", -3.5) == -3.5
    with pytest.raises(SettingInvalid, match="must be at least 1$"):
        service.validate("x.min_only", 0)
    with pytest.raises(SettingInvalid, match="must be at most 10$"):
        service.validate("x.max_only", 10.5)
