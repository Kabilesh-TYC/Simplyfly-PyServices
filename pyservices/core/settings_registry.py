"""Setting definitions and the settings service (PRD database §10.8).

A module's settings are defined in code (``SettingDef``, e.g. ``modules/onboarding/settings_defs.py``) with their
defaults and validation. ``core_settings`` holds one row per changed setting; a missing row means the default applies.
Writes go through ``SettingsService.apply`` only, all-or-nothing, and every change is recorded in the history.

History identity: entity_type ``core_settings``, entity_id = the row id, label and field = the setting key. A new row
is recorded as ``added``, a changed value as ``changed`` (old → new) and a reset (the row is deleted) as ``removed``.
Error messages name the key, never the value.
"""

import copy
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from typing import Any, Literal
from zoneinfo import available_timezones as _available_timezones

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.exceptions import SettingInvalid, SettingsInvalid
from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump, check_upsert_version
from pyservices.core.models.core import CoreSetting

SettingType = Literal[
    "bool",
    "int",
    "number",
    "string",
    "enum",
    "time",
    "weekdays",
    "dates",
    "timezone",
    "string_list",
    "enum_list",
    "int_list",
    "prices",
]
SettingGroup = Literal["mailing_toggle", "mailing", "ai", "superadmin"]

ENTITY_TYPE = "core_settings"
STRING_MAX_LENGTH = 200  # string settings without max_length
STRING_LIST_ITEM_MAX_LENGTH = 100
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
PRICE_FIELDS = ("input", "output", "cachedInput")
WINDOW_START = "mailing.window_start"
WINDOW_END = "mailing.window_end"

_TIME_RE = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")


@cache
def available_timezones() -> frozenset[str]:
    """The IANA names of ``tzdata`` (read once; the standard function reads the files on every call)."""
    return frozenset(_available_timezones())


@dataclass(frozen=True)
class SettingDef:
    key: str
    type: SettingType
    default: Any
    group: SettingGroup
    description: str
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] | None = None
    nullable: bool = False
    max_length: int | None = None  # string settings only: maximum length in characters (None → 200)
    max_items: int | None = None  # int_list settings only: most entries; min / max limit each entry


@dataclass(frozen=True)
class SettingChange:
    key: str
    value: Any = None
    reset: bool = False
    lock_version: int | None = None  # the stored row's version; None = no row (the default applies)


def _same(a: Any, b: Any) -> bool:
    """Equal value and the same type (as the history compares, §10.6 rule 3)."""
    return type(a) is type(b) and a == b


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _fits_float(value: int | float) -> bool:
    """Finite and representable as a float (``10**400`` is not: ``float()`` would overflow)."""
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def _is_number(value: Any) -> bool:
    return (_is_int(value) or isinstance(value, float)) and _fits_float(value)


def _range_message(definition: SettingDef) -> str:
    """Names only the limits that are set (B22)."""
    if definition.min is not None and definition.max is not None:
        return f"must be between {definition.min:g} and {definition.max:g}"
    if definition.min is not None:
        return f"must be at least {definition.min:g}"
    return f"must be at most {definition.max:g}"


def _in_range(definition: SettingDef, value: float) -> bool:
    return (definition.min is None or value >= definition.min) and (definition.max is None or value <= definition.max)


def _check_distinct(values: list[Any]) -> None:
    if len(set(values)) != len(values):
        raise ValueError("must not repeat a value")


def _normalise(definition: SettingDef, value: Any) -> Any:
    """The normalised value; ``ValueError`` with a message that never contains the value."""
    if value is None:
        if definition.nullable:
            return None
        raise ValueError("must not be null")
    kind = definition.type
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("must be true or false")
        return value
    if kind in ("int", "number"):
        if not (_is_int(value) and _fits_float(value) if kind == "int" else _is_number(value)):
            raise ValueError("must be an integer" if kind == "int" else "must be a number")
        if not _in_range(definition, value):
            raise ValueError(_range_message(definition))
        return value
    if kind == "string":
        max_length = definition.max_length or STRING_MAX_LENGTH
        if not isinstance(value, str) or not value.strip():
            raise ValueError("must be a non-empty text")
        if len(value) > max_length:
            raise ValueError(f"must be at most {max_length} characters")
        return value
    if kind == "enum":
        if not isinstance(value, str) or value not in (definition.choices or ()):
            raise ValueError("must be one of the allowed choices")
        return value
    if kind == "time":
        if not isinstance(value, str) or not _TIME_RE.fullmatch(value):
            raise ValueError("must be a time HH:MM between 00:00 and 23:59")
        return value
    if kind == "weekdays":
        if not isinstance(value, list) or not value or any(day not in WEEKDAYS for day in value):
            raise ValueError("must be a non-empty list of mon … sun")
        _check_distinct(value)
        return value
    if kind == "dates":
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError("must be a list of YYYY-MM-DD dates")
        try:
            dates = [clock.parse_local_date(item) for item in value]
        except ValueError:
            raise ValueError("must be a list of YYYY-MM-DD dates") from None
        _check_distinct(dates)
        return [day.isoformat() for day in sorted(dates)]
    if kind == "timezone":
        # B23: the list, never ZoneInfo(value) - a folder such as "America" raises OSError, and Windows ignores a
        # trailing space that Linux would not.
        if not isinstance(value, str) or value not in available_timezones():
            raise ValueError("must be an IANA time zone name")
        return value
    if kind == "string_list":
        if (
            not isinstance(value, list)
            or not value
            or any(not isinstance(item, str) or not item.strip() for item in value)
        ):
            raise ValueError("must be a non-empty list of non-empty texts")
        if any(len(item) > STRING_LIST_ITEM_MAX_LENGTH for item in value):
            raise ValueError(f"each text must be at most {STRING_LIST_ITEM_MAX_LENGTH} characters")
        return value
    if kind == "enum_list":
        if not isinstance(value, list) or any(item not in (definition.choices or ()) for item in value):
            raise ValueError("must be a list of the allowed choices")
        _check_distinct(value)
        return value
    if kind == "int_list":  # B113: may be empty, may repeat a value
        if not isinstance(value, list) or any(not _is_int(item) or not _fits_float(item) for item in value):
            raise ValueError("must be a list of integers")
        if definition.max_items is not None and len(value) > definition.max_items:
            raise ValueError(f"must have at most {definition.max_items} entries")
        if any(not _in_range(definition, item) for item in value):
            raise ValueError(f"each number {_range_message(definition)}")
        return value
    if kind == "prices":
        return _normalise_prices(value)
    raise ValueError("has an unknown setting type")


def _normalise_prices(value: Any) -> dict[str, dict[str, float]]:
    """``{"<model>": {"input": n, "output": n, "cachedInput": n}}``, every n a number ≥ 0 (USD per 1M tokens)."""
    message = 'must map model names to {"input", "output", "cachedInput"} prices of at least 0'
    if not isinstance(value, dict):
        raise ValueError(message)
    for model, prices in value.items():
        if not isinstance(model, str) or not model.strip() or len(model) > STRING_LIST_ITEM_MAX_LENGTH:
            raise ValueError(message)
        if not isinstance(prices, dict) or set(prices) != set(PRICE_FIELDS):
            raise ValueError(message)
        if any(not _is_number(price) or price < 0 for price in prices.values()):
            raise ValueError(message)
    return value


class SettingsService:
    def __init__(self, session: Session, module: str, defs: Sequence[SettingDef]) -> None:
        self._session = session
        self._module = module
        self._defs = {definition.key: definition for definition in defs}

    def _definition(self, key: str) -> SettingDef:
        definition = self._defs.get(key)
        if definition is None:
            raise KeyError(key)
        return definition

    def get(self, key: str) -> Any:
        """The stored value, or the default; ``KeyError`` for unknown keys."""
        definition = self._definition(key)
        row = self._session.scalar(
            select(CoreSetting).where(CoreSetting.module == self._module, CoreSetting.setting_key == key)
        )
        return row.value if row is not None else copy.deepcopy(definition.default)

    def get_all(self) -> dict[str, Any]:
        rows = self.rows()
        return {
            key: rows[key].value if key in rows else copy.deepcopy(definition.default)
            for key, definition in self._defs.items()
        }

    def rows(self) -> dict[str, CoreSetting]:
        """The stored rows of the module's defined settings, by key."""
        query = select(CoreSetting).where(CoreSetting.module == self._module)
        return {row.setting_key: row for row in self._session.scalars(query) if row.setting_key in self._defs}

    def validate(self, key: str, value: Any) -> Any:
        """The normalised value, or ``SettingInvalid(key, message)``."""
        definition = self._defs.get(key)
        if definition is None:
            raise SettingInvalid(key, "unknown setting")
        try:
            return _normalise(definition, value)
        except ValueError as exc:
            raise SettingInvalid(key, str(exc)) from None

    def apply(self, changes: Sequence[SettingChange], recorder: ChangeRecorder) -> None:
        """All-or-nothing: validates every change (all errors → ``SettingsInvalid``), checks every lock version
        (``StaleRecord``), then writes. ``reset`` deletes the row (history ``removed``)."""
        errors: list[SettingInvalid] = []
        values: dict[str, Any] = {}
        for change in changes:
            if change.key in values:
                errors.append(SettingInvalid(change.key, "is changed twice"))
                continue
            try:
                if change.reset and change.key not in self._defs:
                    raise SettingInvalid(change.key, "unknown setting")
                values[change.key] = None if change.reset else self.validate(change.key, change.value)
            except SettingInvalid as error:
                errors.append(error)
                values[change.key] = None
        if errors:
            raise SettingsInvalid(errors)

        window = (
            WINDOW_START in self._defs and WINDOW_END in self._defs and bool({WINDOW_START, WINDOW_END} & set(values))
        )
        keys = [*values, WINDOW_START, WINDOW_END] if window else list(values)
        query = (
            select(CoreSetting)
            .where(CoreSetting.module == self._module, CoreSetting.setting_key.in_(keys))
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        rows = {row.setting_key: row for row in self._session.scalars(query)}
        if window:
            self._check_window(changes, values, rows)
        for change in changes:
            check_upsert_version(rows.get(change.key), change.lock_version)

        # B63: setting (not resetting) a window key stores both keys, window_start inserted first, so two concurrent
        # window edits collide on uq_core_settings_module_key instead of both passing the check against the defaults.
        both = window and any(change.key in (WINDOW_START, WINDOW_END) and not change.reset for change in changes)
        by_key = {change.key: change for change in changes}
        order = [WINDOW_START, WINDOW_END] if both else []
        order += [change.key for change in changes if change.key not in order]
        user_id = recorder.actor.user_id
        for key in order:
            change, row = by_key.get(key), rows.get(key)
            if change is None:  # B63: the window key not sent, stored with its effective value when it has no row
                if row is None:
                    self._insert(key, copy.deepcopy(self._defs[key].default), recorder)
                continue
            value = values[key]
            if change.reset:
                if row is not None:
                    recorder.removed(ENTITY_TYPE, row.id, key, {key: row.value})
                    self._session.delete(row)
            elif row is None:
                if (both and key in (WINDOW_START, WINDOW_END)) or not _same(value, self._defs[key].default):
                    self._insert(key, value, recorder)
            elif not _same(row.value, value):
                recorder.changed(ENTITY_TYPE, row.id, key, key, row.value, value)
                check_and_bump(row, change.lock_version)
                row.value = value
                row.updated_by = user_id
        self._session.flush()

    def _insert(self, key: str, value: Any, recorder: ChangeRecorder) -> None:
        user_id = recorder.actor.user_id
        row = CoreSetting(
            id=new_id(), module=self._module, setting_key=key, value=value, created_by=user_id, updated_by=user_id
        )
        self._session.add(row)
        self._session.flush()  # B63: in this order (window_start before window_end)
        recorder.added(ENTITY_TYPE, row.id, key, {key: value})

    def _check_window(
        self, changes: Sequence[SettingChange], values: dict[str, Any], rows: dict[str, CoreSetting]
    ) -> None:
        """``mailing.window_start`` < ``mailing.window_end``, over the change set and the stored values."""
        changed = {change.key: change for change in changes}

        def effective(key: str) -> str:
            change = changed.get(key)
            if change is not None:
                return self._defs[key].default if change.reset else values[key]
            return rows[key].value if key in rows else self._defs[key].default

        if not effective(WINDOW_START) < effective(WINDOW_END):
            raise SettingsInvalid([SettingInvalid(WINDOW_START, f"must be before {WINDOW_END}")])
