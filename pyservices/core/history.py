"""Change-history service (PRD database §10.6).

``ChangeRecorder`` writes one ``core_change_sets`` row (lazily, on the first record call) and its
``core_field_changes`` rows into the caller's transaction; it never commits. Sensitive values (the module's
``SENSITIVE_FIELDS`` registry) are stored encrypted in ``core_field_change_secrets``, never in the field change.

It fails closed (B21): an unknown module, or an entity type that is not a key of the module's registry, raises
``ValueError`` before anything is written, so a typo never stores a value in plain text. Each record call is checked
in full before any of its rows is added.
"""

import importlib
import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.ids import new_id
from pyservices.core.models.core import (
    CoreChangeSet,
    CoreChangeSetIp,
    CoreFieldChange,
    CoreFieldChangeSecret,
    CoreSetting,
)

_TRUNCATED = "__truncated__"
_RECORD_IP = "privacy.record_ip"
_IP_RETENTION_DAYS = "privacy.ip_retention_days"
_PRIVACY_MODULE = "onboarding"  # rule 6: the privacy settings are always read from this module (§11)
_IP_RETENTION_DEFAULT = 365  # §11
_LABEL_MAX = 255  # core_field_changes.entity_label VARCHAR(255)
_FIELD_MAX = 100  # core_field_changes.field VARCHAR(100) ascii
_MODULE_RE = re.compile(r"[a-z][a-z0-9_]{0,49}")

# Rule 4: the registry of module "core"; nothing in these tables is sensitive, but each must be a key.
CORE_SENSITIVE_FIELDS: dict[str, frozenset[str]] = {
    "core_settings": frozenset(),
    "core_admin_permissions": frozenset(),
    "core_permission_defaults": frozenset(),
    "core_superadmins": frozenset(),
    # B104, the accounts package (recorded under module "core"): names, email, role, deleted; never the password hash
    "accounts_admins": frozenset(),
    # B111: address, IDs, folders and in use; the secret is recorded only as "set" / "replaced", never its value
    "core_mail_accounts": frozenset(),
}


@dataclass(frozen=True)
class Actor:
    type: Literal["admin", "system", "airport"]
    user_id: str | None = None
    name: str | None = None
    email: str | None = None
    role: str | None = None  # effective role: "admin" | "superadmin"
    ip: str | None = None  # stored only if privacy.record_ip is on


SYSTEM = Actor(type="system", name="system")


@lru_cache
def _registry(module: str) -> dict[str, frozenset[str]]:
    """Rule 4: ``CORE_SENSITIVE_FIELDS`` for ``core``, else ``pyservices.modules.<module>.sensitive.SENSITIVE_FIELDS``;
    ``ValueError`` for a module without a registry (fails closed)."""
    if module == "core":
        return CORE_SENSITIVE_FIELDS
    registry = None
    if _MODULE_RE.fullmatch(module):
        name = f"pyservices.modules.{module}.sensitive"
        try:
            registry = importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name not in (name, f"pyservices.modules.{module}"):
                raise  # a module that exists but fails to import is a real error, not an unknown module
    if registry is None:
        raise ValueError("unknown history module")
    return registry.SENSITIVE_FIELDS


def _is_sensitive(module: str, entity_type: str, field: str | None) -> bool:
    """Rule 4: ``entity_type`` must be a key of the module's registry (``ValueError`` otherwise). Rule 9: exact names,
    or ``prefix.*`` entries matching on the text before the ``*`` (dot included)."""
    entries = _registry(module).get(entity_type)
    if entries is None:
        raise ValueError("entity type is not in the module's sensitive-field registry")
    if field is None:
        return False
    return any(field == entry or (entry.endswith("*") and field.startswith(entry[:-1])) for entry in entries)


def _unchanged(old: Any, new: Any) -> bool:
    """Rule 3: equal value **and** the same type (``1`` → ``True`` and ``1`` → ``1.0`` are changes)."""
    return type(old) is type(new) and old == new


def _to_json(value: Any) -> Any:
    """Rule 5: ``datetime`` → ``iso_z``, ``date`` → ``YYYY-MM-DD``, ``Decimal`` → string; ``bytes`` refused
    (``TypeError``), NaN / infinity refused (``ValueError``)."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("NaN and infinity are never recorded")  # what json.dumps(allow_nan=False) refuses
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, datetime):
        return clock.iso_z(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes | bytearray | memoryview):
        raise TypeError("bytes are never recorded; record the decrypted value through the sensitive path")
    if isinstance(value, Mapping):
        return {str(key): _to_json(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_to_json(item) for item in value]
    raise TypeError(f"cannot record a value of type {type(value).__name__}")


def _encode(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _secret_plaintext(value: Any) -> bytes:
    """Rule 4: the JSON of a sensitive value, at most ``LIMIT_HISTORY`` bytes; a longer string is shortened (by
    characters) and marked ``{"__truncated__": ...}``; any other value over the limit is a programming error."""
    data = _encode(value)
    if len(data) <= crypto.LIMIT_HISTORY:
        return data
    if not isinstance(value, str):
        raise ValueError(f"a recorded value is over {crypto.LIMIT_HISTORY} bytes")
    low, high = 0, len(value)  # the longest prefix whose marked JSON fits: low fits, high + 1 does not
    while low < high:
        middle = (low + high + 1) // 2
        if len(_encode({_TRUNCATED: value[:middle]})) <= crypto.LIMIT_HISTORY:
            low = middle
        else:
            high = middle - 1
    return _encode({_TRUNCATED: value[:low]})


class ChangeRecorder:
    def __init__(
        self,
        session: Session,
        *,
        module: str,
        actor: Actor,
        source: str,
        reason: str | None = None,
        timeline: tuple[str, str] | None = None,
        related: tuple[str, str] | None = None,
        restore_of: str | None = None,
    ) -> None:
        if actor.type == "airport" and (actor.user_id is not None or actor.name is not None or actor.email is not None):
            # rule 8: no airport staff personal data in the immutable change sets; the sender is found via `related`
            raise ValueError("an airport actor carries no user id, name or email")
        if source == "restore" and (reason is None or restore_of is None):
            raise ValueError("a restore needs a reason and the change set it restores")
        _registry(module)  # rule 4: an unknown module fails here, before anything is written
        self._session = session
        self._module = module
        self._actor = actor
        self._source = source
        self._reason = reason
        self._timeline = timeline
        self._related = related
        self._restore_of = restore_of
        self._change_set_id: str | None = None

    @property
    def change_set_id(self) -> str | None:
        """None until the first record call."""
        return self._change_set_id

    @property
    def actor(self) -> Actor:
        """Who the changes are recorded for (services take ``created_by`` / ``updated_by`` from it)."""
        return self._actor

    def added(self, entity_type: str, entity_id: str, label: str | None, values: Mapping[str, Any]) -> None:
        """One ``added`` row per key whose value is not None."""
        rows = [
            self._row(entity_type, entity_id, label, field, "added", new=value)
            for field, value in values.items()
            if value is not None
        ]
        self._add(rows)

    def changed(self, entity_type: str, entity_id: str, label: str | None, field: str, old: Any, new: Any) -> None:
        """One ``changed`` row; nothing when ``old == new`` with the same type (rule 3)."""
        if not _unchanged(old, new):
            self._add([self._row(entity_type, entity_id, label, field, "changed", old=old, new=new)])

    def removed(self, entity_type: str, entity_id: str, label: str | None, values: Mapping[str, Any]) -> None:
        """One ``removed`` row per key, with the old value."""
        self._add(
            [self._row(entity_type, entity_id, label, field, "removed", old=value) for field, value in values.items()]
        )

    def viewed(self, entity_type: str, entity_id: str, label: str | None, field: str | None = None) -> None:
        self._add([self._row(entity_type, entity_id, label, field, "viewed")])

    def exported(self, entity_type: str, entity_id: str, label: str | None, details: Mapping[str, Any]) -> None:
        """One row, field NULL, ``new_value = details``; exports: ``entity_type="export"``, ``entity_id=new_id()``."""
        self._add([self._row(entity_type, entity_id, label, None, "exported", new=details)])

    def added_record(self, entity_type: str, entity_id: str, label: str | None, summary: Any) -> None:
        """One ``added`` row with field NULL and ``new_value = summary`` (a whole-record entry, no personal data)."""
        self._add([self._row(entity_type, entity_id, label, None, "added", new=summary)])

    def diff(
        self,
        entity_type: str,
        entity_id: str,
        label: str | None,
        before: Mapping[str, Any],
        after: Mapping[str, Any],
    ) -> list[str]:
        """A ``changed`` row for each key whose value differs (rule 3; a missing key counts as None); returns those
        keys. All rows are checked before any is added."""
        fields = [f for f in dict.fromkeys([*before, *after]) if not _unchanged(before.get(f), after.get(f))]
        self._add(
            [
                self._row(entity_type, entity_id, label, field, "changed", old=before.get(field), new=after.get(field))
                for field in fields
            ]
        )
        return fields

    def _row(
        self,
        entity_type: str,
        entity_id: str,
        label: str | None,
        field: str | None,
        action: str,
        *,
        old: Any = None,
        new: Any = None,
    ) -> tuple[CoreFieldChange, CoreFieldChangeSecret | None]:
        """One field change (and its secret), built and checked but not yet added to the session."""
        if field is not None and (not field.isascii() or len(field) > _FIELD_MAX):
            raise ValueError(f"a history field must be ASCII and at most {_FIELD_MAX} characters")  # rule 10
        sensitive = _is_sensitive(self._module, entity_type, field)
        old, new = _to_json(old), _to_json(new)
        secret = None
        if sensitive and (old is not None or new is not None):
            cipher = crypto.get_crypto()

            def encrypt(value: Any) -> bytes | None:
                return None if value is None else cipher.encrypt_bytes(_secret_plaintext(value), crypto.LIMIT_HISTORY)

            secret = CoreFieldChangeSecret(
                old_value_enc=encrypt(old), new_value_enc=encrypt(new), enc_key_id=cipher.current_key_id
            )
        change = CoreFieldChange(
            id=new_id(),
            entity_type=entity_type,
            entity_id=entity_id,
            entity_label=None if label is None else label[:_LABEL_MAX],  # rule 10
            field=field,
            action=action,
            is_sensitive=sensitive,
        )
        if not sensitive:  # None is left unset, so the column is SQL NULL (not JSON null)
            if old is not None:
                change.old_value = old
            if new is not None:
                change.new_value = new
        if secret is not None:
            secret.field_change_id = change.id
        return change, secret

    def _add(self, rows: list[tuple[CoreFieldChange, CoreFieldChangeSecret | None]]) -> None:
        """Adds checked rows to the session, creating the change set on the first call (rule 1)."""
        if not rows:
            return
        change_set_id = self._ensure_change_set()
        for change, secret in rows:
            change.change_set_id = change_set_id
            self._session.add(change)
            if secret is not None:
                self._session.add(secret)

    def _ensure_change_set(self) -> str:
        if self._change_set_id is not None:
            return self._change_set_id
        actor = self._actor
        occurred_at = clock.utcnow()
        change_set = CoreChangeSet(
            id=new_id(),
            module=self._module,
            occurred_at=occurred_at,
            actor_type=actor.type,
            actor_user_id=actor.user_id,
            actor_name=actor.name,
            actor_email=actor.email,
            actor_role=actor.role,
            source=self._source,
            reason=self._reason,
            timeline_type=self._timeline[0] if self._timeline else None,
            timeline_id=self._timeline[1] if self._timeline else None,
            related_type=self._related[0] if self._related else None,
            related_id=self._related[1] if self._related else None,
            restore_of_change_set_id=self._restore_of,
        )
        self._session.add(change_set)
        if actor.ip is not None and self._setting(_RECORD_IP) is True:
            days = self._setting(_IP_RETENTION_DAYS)
            days = days if isinstance(days, int) and not isinstance(days, bool) else _IP_RETENTION_DEFAULT
            self._session.add(
                CoreChangeSetIp(
                    change_set_id=change_set.id, ip_address=actor.ip, delete_after=occurred_at + timedelta(days=days)
                )
            )
        self._change_set_id = change_set.id
        return change_set.id

    def _setting(self, key: str) -> Any:
        """The stored value of the privacy setting ``key`` of module "onboarding", whatever the recorder's module
        (rule 6); None when no row exists (the code default applies)."""
        return self._session.scalar(
            select(CoreSetting.value).where(CoreSetting.module == _PRIVACY_MODULE, CoreSetting.setting_key == key)
        )
