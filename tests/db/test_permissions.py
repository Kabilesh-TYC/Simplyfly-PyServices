"""Permissions and the onboarding catalogue (PRD database §10.9, §12, §14.2 ``test_permissions.py``)."""

from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.exceptions import PermissionInvalid, StaleRecord, UnknownPermission
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.models.core import CoreAdminPermission, CoreFieldChange, CorePermissionDefault
from pyservices.core.permissions import (
    SUPERADMIN_CAPABILITIES,
    AuthUser,
    OverrideChange,
    PermissionChange,
    PermissionDef,
    PermissionService,
)
from pyservices.modules.onboarding.permission_defs import ONBOARDING_PERMISSIONS

SUPERADMIN_ACTOR = Actor(type="admin", user_id="super-1", role="superadmin")
PRD = Path(__file__).resolve().parents[2] / "docs" / "prd-database.md"


def _user(user_id: str = "admin-7", node_role: str = "admin", confirmed: bool = False) -> AuthUser:
    return AuthUser(user_id, "Test", "Admin", "admin@example.org", node_role, confirmed)


def _service(session: Session) -> PermissionService:
    return PermissionService(session, "onboarding", ONBOARDING_PERMISSIONS)


def _recorder(session: Session) -> ChangeRecorder:
    return ChangeRecorder(session, module="core", actor=SUPERADMIN_ACTOR, source="permissions")


def _set_defaults(session: Session, *changes: PermissionChange) -> ChangeRecorder:
    recorder = _recorder(session)
    _service(session).set_defaults(changes, recorder)
    return recorder


def _set_overrides(session: Session, user_id: str, *changes: OverrideChange) -> ChangeRecorder:
    recorder = _recorder(session)
    _service(session).set_overrides(user_id, changes, recorder)
    return recorder


def test_catalogue_matches_the_prd_table():
    section = PRD.read_text(encoding="utf-8").split("## 12. Permission catalogue", 1)[1].split("\n## 13.", 1)[0]
    table = []
    for line in section.splitlines():
        if line.startswith("| `"):
            key, label, default, always_on, group = (cell.strip() for cell in line.strip().strip("|").split("|"))
            table.append((key.strip("`"), label, default == "✅", always_on == "✅", group))
    assert len(table) == 20
    assert table == [
        (definition.key, definition.label, definition.admin_default, definition.always_on, definition.group)
        for definition in ONBOARDING_PERMISSIONS
    ]


def test_code_default(db_session: Session):
    effective = _service(db_session).effective(_user())
    assert effective["history.view"] == (True, "code")
    assert effective["bank.reveal"] == (False, "code")
    assert effective["view"] == (False, "code")  # B44: the access switch, off by default
    assert list(effective) == [definition.key for definition in ONBOARDING_PERMISSIONS]


def test_default_row_beats_code(db_session: Session):
    _set_defaults(db_session, PermissionChange("bank.reveal", True, None))
    service = _service(db_session)
    assert service.effective(_user())["bank.reveal"] == (True, "default")
    assert service.has(_user(), "bank.reveal") and service.has(_user(), "onboarding.bank.reveal")


def test_admin_row_beats_default(db_session: Session):
    _set_defaults(db_session, PermissionChange("bank.reveal", True, None))
    _set_overrides(db_session, "admin-7", OverrideChange("bank.reveal", False, None))
    service = _service(db_session)
    assert service.effective(_user())["bank.reveal"] == (False, "admin")
    assert service.effective(_user("admin-8"))["bank.reveal"] == (True, "default")  # overrides are per admin
    assert "bank.reveal" not in service.allowed_keys(_user())


def test_view_can_be_false_and_true(db_session: Session):
    """B44: ``view`` is grantable; defaults and overrides accept false and true."""
    _set_defaults(db_session, PermissionChange("view", True, None))
    assert _service(db_session).effective(_user())["view"] == (True, "default")
    _set_overrides(db_session, "admin-7", OverrideChange("view", False, None))
    assert _service(db_session).effective(_user())["view"] == (False, "admin")
    _set_defaults(db_session, PermissionChange("view", False, 1))
    _set_overrides(db_session, "admin-7", OverrideChange("view", True, 1))
    assert _service(db_session).effective(_user())["view"] == (True, "admin")
    assert [row.allowed for row in db_session.scalars(select(CorePermissionDefault))] == [False]


def test_always_on_mechanism_kept(db_session: Session):
    """§10.9 unchanged: an ``always_on`` key (none in the catalogue now) is allowed and cannot be set to false."""
    assert not any(definition.always_on for definition in ONBOARDING_PERMISSIONS)
    defs = (PermissionDef("view", "View", "View", False, always_on=True), PermissionDef("x", "X", "X", False))
    service = PermissionService(db_session, "onboarding", defs)
    assert service.effective(_user()) == {"view": (True, "always_on"), "x": (False, "code")}
    with pytest.raises(PermissionInvalid):
        service.set_defaults([PermissionChange("view", False, None)], _recorder(db_session))
    with pytest.raises(PermissionInvalid):
        service.set_overrides("admin-7", [OverrideChange("view", False, None)], _recorder(db_session))
    assert db_session.scalars(select(CorePermissionDefault)).all() == []


def test_allowed_keys_empty_without_view(db_session: Session):
    """API §5.3 (B44): without ``view`` no key is listed; ``effective`` and ``has`` still give each stored value."""
    _set_overrides(db_session, "admin-7", OverrideChange("bank.reveal", True, None))
    service = _service(db_session)
    assert service.allowed_keys(_user()) == set()
    assert service.effective(_user())["bank.reveal"] == (True, "admin") and service.has(_user(), "bank.reveal")
    _set_overrides(db_session, "admin-7", OverrideChange("view", True, None))
    assert _service(db_session).allowed_keys(_user()) == {
        "view",
        "bank.reveal",
        *(definition.key for definition in ONBOARDING_PERMISSIONS if definition.admin_default),
    }


def test_unconfirmed_node_superadmin_has_admin_defaults(db_session: Session):
    user = _user(node_role="superadmin", confirmed=False)
    service = _service(db_session)
    assert user.role == "admin"
    assert service.effective(user)["bank.reveal"] == (False, "code")
    assert service.capabilities(user) == []


def test_confirmed_superadmin_has_everything(db_session: Session):
    _set_overrides(db_session, "super-1", OverrideChange("bank.reveal", False, None))
    user = _user("super-1", node_role="superadmin", confirmed=True)
    service = _service(db_session)
    assert user.role == "superadmin"
    assert set(service.effective(user).values()) == {(True, "superadmin")}
    assert service.allowed_keys(user) == {definition.key for definition in ONBOARDING_PERMISSIONS}
    assert service.capabilities(user) == list(SUPERADMIN_CAPABILITIES) and len(SUPERADMIN_CAPABILITIES) == 4


def test_override_none_deletes_the_row(db_session: Session):
    _set_overrides(db_session, "admin-7", OverrideChange("data.export", True, None))
    recorder = _set_overrides(db_session, "admin-7", OverrideChange("data.export", None, 1))
    assert db_session.scalars(select(CoreAdminPermission)).all() == []
    [removed] = db_session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.change_set_id == recorder.change_set_id)
    ).all()
    assert (removed.entity_type, removed.field, removed.action, removed.old_value) == (
        "core_admin_permissions",
        "onboarding.data.export",
        "removed",
        True,
    )
    assert _service(db_session).effective(_user())["data.export"] == (False, "code")


def test_defaults_history_and_lock_version(db_session: Session):
    recorder = _set_defaults(db_session, PermissionChange("bank.reveal", True, None))
    row = db_session.scalars(select(CorePermissionDefault)).one()
    assert (row.permission_key, row.allowed, row.lock_version, row.created_by) == (
        "onboarding.bank.reveal",
        True,
        1,
        "super-1",
    )
    [added] = db_session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.change_set_id == recorder.change_set_id)
    ).all()
    assert (added.entity_type, added.entity_id, added.action, added.new_value) == (
        "core_permission_defaults",
        row.id,
        "added",
        True,
    )
    for stale in (None, 2):
        with pytest.raises(StaleRecord):
            _set_defaults(db_session, PermissionChange("bank.reveal", False, stale))
    with pytest.raises(StaleRecord):  # no row, but a version sent
        _set_defaults(db_session, PermissionChange("data.export", True, 1))
    _set_defaults(db_session, PermissionChange("bank.reveal", False, 1))
    assert (row.allowed, row.lock_version) == (False, 2)
    _set_defaults(db_session, PermissionChange("bank.reveal", None, 2))
    assert db_session.scalars(select(CorePermissionDefault)).all() == []


def test_value_already_in_effect_writes_nothing(db_session: Session):
    """§10.8 (B23): a stored row that already holds the value writes nothing; a new row that pins the current code
    default is still written."""
    assert _set_defaults(db_session, PermissionChange("history.view", True, None)).change_set_id is not None
    default_row = db_session.scalars(select(CorePermissionDefault)).one()
    assert _set_defaults(db_session, PermissionChange("history.view", True, 1)).change_set_id is None
    assert default_row.lock_version == 1

    _set_overrides(db_session, "admin-7", OverrideChange("bank.reveal", True, None))
    override_row = db_session.scalars(select(CoreAdminPermission)).one()
    assert _set_overrides(db_session, "admin-7", OverrideChange("bank.reveal", True, 1)).change_set_id is None
    assert override_row.lock_version == 1


def test_unknown_permission(db_session: Session):
    service = _service(db_session)
    with pytest.raises(UnknownPermission):
        service.has(_user(), "bank.export_full")  # a capability, never a permission
    with pytest.raises(UnknownPermission):
        _set_overrides(db_session, "admin-7", OverrideChange("nope", True, None))


def test_results_are_cached_per_service(db_session: Session):
    service = _service(db_session)
    assert service.effective(_user())["data.export"] == (False, "code")
    db_session.add(
        CoreAdminPermission(
            id="0192f0c4-3333-7000-8000-000000000001",
            module="onboarding",
            admin_user_id="admin-7",
            permission_key="onboarding.data.export",
            allowed=True,
        )
    )
    db_session.flush()
    assert service.effective(_user())["data.export"] == (False, "code")  # the same request: cached
    assert _service(db_session).effective(_user())["data.export"] == (True, "admin")  # a new request


def test_override_versions_follow_the_stale_rule(db_session: Session):
    _set_overrides(db_session, "admin-7", OverrideChange("data.export", True, None))
    row = db_session.scalars(select(CoreAdminPermission)).one()
    assert row.lock_version == 1
    for change in (
        OverrideChange("data.export", False, None),  # a row exists, no version sent
        OverrideChange("data.export", False, 2),  # another number
    ):
        with pytest.raises(StaleRecord):
            _set_overrides(db_session, "admin-7", change)
    with pytest.raises(StaleRecord):  # no row, but a version sent; the valid change beside it is not written either
        _set_overrides(
            db_session,
            "admin-7",
            OverrideChange("bank.reveal", True, None),
            OverrideChange("history.restore", True, 1),
        )
    db_session.flush()
    assert db_session.scalars(select(CoreAdminPermission.permission_key)).all() == ["onboarding.data.export"]
    assert (row.allowed, row.lock_version) == (True, 1)

    _set_overrides(db_session, "admin-7", OverrideChange("data.export", False, 1))
    assert (row.allowed, row.lock_version) == (False, 2)
