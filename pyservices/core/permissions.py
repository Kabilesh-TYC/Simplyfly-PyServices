"""Permission definitions and resolution (PRD database §10.9).

Resolution for one key: confirmed superadmin → allowed (``superadmin``); ``always_on`` key → allowed
(``always_on``); a ``core_admin_permissions`` row → its value (``admin``); a ``core_permission_defaults`` row → its
value (``default``); else the definition's ``admin_default`` (``code``).

``view`` is the module's access switch (API §3.2, B44): without it ``allowed_keys`` is empty; ``effective`` and ``has``
still report each key's own value.

Keys are given without the module prefix (``bank.reveal``) and stored with it (``onboarding.bank.reveal``). Results
are cached per service instance, i.e. per request; there is no cross-request cache.

History identity: entity_type ``core_permission_defaults`` / ``core_admin_permissions``, entity_id = the row id, label
and field = the stored permission key. A new row is recorded as ``added``, a changed value as ``changed`` and a
deleted row as ``removed``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.exceptions import PermissionInvalid, UnknownPermission
from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump, check_upsert_version
from pyservices.core.models.core import CoreAdminPermission, CorePermissionDefault

SUPERADMIN_CAPABILITIES = ("permissions.manage", "superadmins.manage", "bank.export_full", "jobs.run")
ACCESS_KEY = "view"  # the access gate of a module that defines it (API §3.2, §5.3)

PermissionSource = Literal["superadmin", "always_on", "admin", "default", "code"]


@dataclass(frozen=True)
class PermissionDef:
    key: str  # without module prefix, e.g. "bank.reveal"
    label: str
    description: str
    admin_default: bool
    always_on: bool = False
    group: str = "general"


@dataclass(frozen=True)
class AuthUser:
    user_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    node_role: Literal["admin", "superadmin"]
    superadmin_confirmed: bool

    @property
    def role(self) -> Literal["admin", "superadmin"]:
        """``superadmin`` only for a Node superadmin with an active ``core_superadmins`` row."""
        return "superadmin" if self.node_role == "superadmin" and self.superadmin_confirmed else "admin"

    @property
    def display_name(self) -> str:
        """First and last name; else the email; else the user id (B106)."""
        return f"{self.first_name or ''} {self.last_name or ''}".strip() or self.email or self.user_id


@dataclass(frozen=True)
class PermissionChange:
    key: str
    allowed: bool | None  # None deletes the default row (the code default applies)
    lock_version: int | None  # the default row's version; None = no row yet


@dataclass(frozen=True)
class OverrideChange:
    key: str
    allowed: bool | None  # None deletes the override row
    lock_version: int | None  # the override row's version; None = no row yet


class PermissionService:
    def __init__(self, session: Session, module: str, defs: Sequence[PermissionDef]) -> None:
        self._session = session
        self._module = module
        self._defs = {definition.key: definition for definition in defs}
        self._cache: dict[tuple[str, str], dict[str, tuple[bool, PermissionSource]]] = {}

    def _stored_key(self, key: str) -> str:
        return f"{self._module}.{key}"

    def _definition(self, key: str) -> PermissionDef:
        """The definition of ``key`` (with or without the module prefix); ``UnknownPermission`` otherwise."""
        prefix = f"{self._module}."
        definition = self._defs.get(key.removeprefix(prefix) if key.startswith(prefix) else key)
        if definition is None:
            raise UnknownPermission(f"unknown permission: {key}")
        return definition

    def effective(self, user: AuthUser) -> dict[str, tuple[bool, PermissionSource]]:
        """Key (without prefix) → (allowed, source), in catalogue order."""
        cached = self._cache.get((user.user_id, user.role))
        if cached is not None:
            return dict(cached)
        result: dict[str, tuple[bool, PermissionSource]] = {}
        if user.role == "superadmin":
            result = {key: (True, "superadmin") for key in self._defs}
        else:
            prefix_len = len(self._module) + 1
            defaults = {
                row.permission_key[prefix_len:]: row.allowed
                for row in self._session.scalars(
                    select(CorePermissionDefault).where(CorePermissionDefault.module == self._module)
                )
            }
            overrides = {
                row.permission_key[prefix_len:]: row.allowed
                for row in self._session.scalars(
                    select(CoreAdminPermission).where(
                        CoreAdminPermission.module == self._module,
                        CoreAdminPermission.admin_user_id == user.user_id,
                    )
                )
            }
            for key, definition in self._defs.items():
                if definition.always_on:
                    result[key] = (True, "always_on")
                elif key in overrides:
                    result[key] = (overrides[key], "admin")
                elif key in defaults:
                    result[key] = (defaults[key], "default")
                else:
                    result[key] = (definition.admin_default, "code")
        self._cache[(user.user_id, user.role)] = result
        return dict(result)

    def allowed_keys(self, user: AuthUser) -> set[str]:
        """The keys the user has; empty without ``view`` when the module defines it (API §5.3, B44)."""
        effective = self.effective(user)
        if ACCESS_KEY in effective and not effective[ACCESS_KEY][0]:
            return set()
        return {key for key, (allowed, _) in effective.items() if allowed}

    def has(self, user: AuthUser, key: str) -> bool:
        """``key`` with or without the module prefix; ``UnknownPermission`` for a key not in the catalogue."""
        return self.effective(user)[self._definition(key).key][0]

    def capabilities(self, user: AuthUser) -> list[str]:
        return list(SUPERADMIN_CAPABILITIES) if user.role == "superadmin" else []

    def _check(self, changes: Sequence[PermissionChange | OverrideChange]) -> None:
        """Every key known, none twice, no ``always_on`` key set to false; before anything is written."""
        seen: set[str] = set()
        for change in changes:
            definition = self._definition(change.key)
            if definition.key in seen:
                raise PermissionInvalid(f"{definition.key} is changed twice")
            seen.add(definition.key)
            if definition.always_on and change.allowed is False:
                raise PermissionInvalid(f"{definition.key} is always on")

    def set_defaults(self, changes: Sequence[PermissionChange], recorder: ChangeRecorder) -> None:
        """All-or-nothing. ``allowed`` None deletes the default row (history ``removed``); a ``lock_version`` that
        does not match the row (a row but None, no row but a number, or another number) → ``StaleRecord``."""
        self._check(changes)
        keys = [self._stored_key(self._definition(change.key).key) for change in changes]
        rows = {
            row.permission_key: row
            for row in self._session.scalars(
                select(CorePermissionDefault)
                .where(CorePermissionDefault.module == self._module, CorePermissionDefault.permission_key.in_(keys))
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        for change, key in zip(changes, keys, strict=True):
            check_upsert_version(rows.get(key), change.lock_version)
        user_id = recorder.actor.user_id
        for change, key in zip(changes, keys, strict=True):
            row = rows.get(key)
            if change.allowed is None:
                if row is not None:
                    recorder.removed(CorePermissionDefault.__tablename__, row.id, key, {key: row.allowed})
                    self._session.delete(row)
            elif row is None:
                row = CorePermissionDefault(
                    id=new_id(),
                    module=self._module,
                    permission_key=key,
                    allowed=change.allowed,
                    created_by=user_id,
                    updated_by=user_id,
                )
                self._session.add(row)
                recorder.added(CorePermissionDefault.__tablename__, row.id, key, {key: change.allowed})
            elif row.allowed != change.allowed:
                recorder.changed(CorePermissionDefault.__tablename__, row.id, key, key, row.allowed, change.allowed)
                check_and_bump(row, change.lock_version)
                row.allowed = change.allowed
                row.updated_by = user_id
        self._session.flush()
        self._cache.clear()

    def set_overrides(self, admin_user_id: str, changes: Sequence[OverrideChange], recorder: ChangeRecorder) -> None:
        """All-or-nothing. ``allowed`` None deletes the override row (history ``removed``); the same version rule as
        ``set_defaults`` (§10.7)."""
        self._check(changes)
        keys = [self._stored_key(self._definition(change.key).key) for change in changes]
        rows = {
            row.permission_key: row
            for row in self._session.scalars(
                select(CoreAdminPermission)
                .where(
                    CoreAdminPermission.module == self._module,
                    CoreAdminPermission.admin_user_id == admin_user_id,
                    CoreAdminPermission.permission_key.in_(keys),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        }
        for change, key in zip(changes, keys, strict=True):
            check_upsert_version(rows.get(key), change.lock_version)
        user_id = recorder.actor.user_id
        for change, key in zip(changes, keys, strict=True):
            row = rows.get(key)
            if change.allowed is None:
                if row is not None:
                    recorder.removed(CoreAdminPermission.__tablename__, row.id, key, {key: row.allowed})
                    self._session.delete(row)
            elif row is None:
                row = CoreAdminPermission(
                    id=new_id(),
                    module=self._module,
                    admin_user_id=admin_user_id,
                    permission_key=key,
                    allowed=change.allowed,
                    created_by=user_id,
                    updated_by=user_id,
                )
                self._session.add(row)
                recorder.added(CoreAdminPermission.__tablename__, row.id, key, {key: change.allowed})
            elif row.allowed != change.allowed:
                recorder.changed(CoreAdminPermission.__tablename__, row.id, key, key, row.allowed, change.allowed)
                check_and_bump(row, change.lock_version)
                row.allowed = change.allowed
                row.updated_by = user_id
        self._session.flush()
        self._cache.clear()
