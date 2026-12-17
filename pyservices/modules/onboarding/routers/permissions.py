"""Group 12 — Permissions and superadmins (PRD API §16): confirmed superadmins only (``permissions.manage`` /
``superadmins.manage``).

§2 has no service file for this group: the routes use ``PermissionService``, ``NodeAdminDirectory`` and the
``core_superadmins`` rows as they are. Changes are recorded in module ``core`` (DB §10.6 rule 4; source
``permissions`` / ``superadmins``), with the request's reason. Keys are without the ``onboarding.`` prefix in bodies
and responses.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core.auth import NodeAdmins, require_superadmin
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import NotFound, StaleRecord, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute, HttpError
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump, check_upsert_version
from pyservices.core.models.core import CoreAdminPermission, CoreChangeSet, CorePermissionDefault, CoreSuperadmin
from pyservices.core.node_admins import NodeAdmin, NodeAdminDirectory
from pyservices.core.permissions import AuthUser, OverrideChange, PermissionChange, PermissionService
from pyservices.modules.onboarding.permission_defs import ONBOARDING_PERMISSIONS
from pyservices.modules.onboarding.schemas.common import UserRef
from pyservices.modules.onboarding.schemas.permissions import (
    AdminItem,
    AdminPermissionItem,
    AdminPermissions,
    Admins,
    Catalog,
    CatalogItem,
    DefaultItem,
    Defaults,
    PermissionsPatch,
    SuperadminConfirm,
    SuperadminItem,
    SuperadminRevoke,
    Superadmins,
)

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

MODULE = "onboarding"
CORE_MODULE = "core"
PREFIX = f"{MODULE}."
SUPERADMINS = "core_superadmins"
SUPERADMIN_LABEL = "superadmin"  # never a name (the label is stored in plain text)
ADMIN_ROLES = ("admin", "superadmin")
MSG_INVALID = "The request is invalid."
MSG_NOT_NODE_SUPERADMIN = "The user is not a live Node superadmin."
MSG_LAST = "The last active superadmin cannot be revoked."
MSG_NOT_ACTIVE = "The user is not an active superadmin."

Superadmin = Annotated[AuthUser, Depends(require_superadmin())]
UserId = Annotated[str, Path(min_length=1, max_length=255)]


def _service(session: Session) -> PermissionService:
    """A service of its own: the request's cached one answers for the caller, not for the rows changed here."""
    return PermissionService(session, MODULE, ONBOARDING_PERMISSIONS)


def _recorder(request: Request, session: Session, source: str, reason: str) -> ChangeRecorder:
    return ChangeRecorder(session, module=CORE_MODULE, actor=request.state.actor, source=source, reason=reason)


def _check_keys(body: PermissionsPatch) -> None:
    """Unknown keys → 422 (keys are sent without the module prefix)."""
    known = {definition.key for definition in ONBOARDING_PERMISSIONS}
    unknown = [
        {"field": f"changes.{index}.key", "message": "unknown permission"}
        for index, change in enumerate(body.changes)
        if change.key not in known
    ]
    if unknown:
        raise HttpError(422, "validation_failed", MSG_INVALID, unknown)


# --- Catalogue and defaults -------------------------------------------------------------------------------------------


@router.get("/permissions/catalog", response_model=Catalog)
def permission_catalog(user: Superadmin) -> Catalog:
    """DB §12 order."""
    return Catalog(
        items=[
            CatalogItem(
                key=definition.key,
                label=definition.label,
                description=definition.description,
                admin_default=definition.admin_default,
                always_on=definition.always_on,
                group=definition.group,
            )
            for definition in ONBOARDING_PERMISSIONS
        ]
    )


def _defaults(session: Session) -> Defaults:
    rows = {
        row.permission_key.removeprefix(PREFIX): row
        for row in session.scalars(select(CorePermissionDefault).where(CorePermissionDefault.module == MODULE))
    }
    items = []
    for definition in ONBOARDING_PERMISSIONS:
        row = rows.get(definition.key)
        items.append(
            DefaultItem(
                key=definition.key,
                allowed=row.allowed if row is not None else definition.admin_default,
                source="database" if row is not None else "code",
                lock_version=row.lock_version if row is not None else None,
            )
        )
    return Defaults(items=items)


@router.get("/permissions/defaults", response_model=Defaults)
def permission_defaults(session: DbSession, user: Superadmin) -> Defaults:
    return _defaults(session)


@router.patch("/permissions/defaults", response_model=Defaults)
def change_permission_defaults(
    body: PermissionsPatch, request: Request, session: DbSession, user: Superadmin
) -> Defaults:
    """All-or-nothing; ``view`` false → 422; unknown key → 422; stale → 409; ``null`` deletes the row (code
    default). One change set ``permissions``."""
    _check_keys(body)
    changes = [PermissionChange(change.key, change.allowed, change.lock_version) for change in body.changes]
    _service(session).set_defaults(changes, _recorder(request, session, "permissions", body.reason))
    return _defaults(session)


# --- Admins and their overrides ---------------------------------------------------------------------------------------


@router.get("/admins", response_model=Admins)
def list_admins(
    request: Request,
    session: DbSession,
    user: Superadmin,
    node_admins: NodeAdmins,
    q: Annotated[str | None, Query(max_length=254)] = None,
) -> Admins:
    """``NodeAdminDirectory.list_live()``; ``q`` = name or email contains (case-insensitive); ``lastActivityAt`` =
    the newest change set by that user; ``canCreateAdmins`` = ``AUTH_SOURCE=local`` (B105)."""
    term = (q or "").strip().lower()
    admins = [
        admin
        for admin in node_admins.list_live()
        if not term or term in admin.display_name.lower() or term in (admin.email or "").lower()
    ]
    ids = [admin.user_id for admin in admins]
    confirmed, overrides, activity = set(), {}, {}
    if ids:
        confirmed = set(
            session.scalars(
                select(CoreSuperadmin.admin_user_id).where(
                    CoreSuperadmin.admin_user_id.in_(ids), CoreSuperadmin.active.is_(True)
                )
            )
        )
        overrides = dict(
            session.execute(
                select(CoreAdminPermission.admin_user_id, func.count())
                .where(CoreAdminPermission.module == MODULE, CoreAdminPermission.admin_user_id.in_(ids))
                .group_by(CoreAdminPermission.admin_user_id)
            ).all()
        )
        activity = dict(
            session.execute(
                select(CoreChangeSet.actor_user_id, func.max(CoreChangeSet.occurred_at))
                .where(CoreChangeSet.actor_user_id.in_(ids))
                .group_by(CoreChangeSet.actor_user_id)
            ).all()
        )
    items = []
    for admin in admins:
        auth = _auth_user(admin, admin.user_id in confirmed)
        items.append(
            AdminItem(
                user_id=admin.user_id,
                name=admin.display_name,
                email=admin.email,
                node_role=admin.role,
                role=auth.role,
                superadmin_confirmed=admin.user_id in confirmed,
                override_count=overrides.get(admin.user_id, 0),
                last_activity_at=activity.get(admin.user_id),
            )
        )
    # B105: with PyServices' own login, superadmins create admins from the Access page.
    return Admins(items=items, can_create_admins=request.app.state.settings.auth_source == "local")


def _auth_user(admin: NodeAdmin, confirmed: bool) -> AuthUser:
    return AuthUser(
        user_id=admin.user_id,
        first_name=admin.first_name,
        last_name=admin.last_name,
        email=admin.email,
        node_role=admin.role,  # type: ignore[arg-type]  # a live admin or superadmin
        superadmin_confirmed=confirmed,
    )


def _live_admin(node_admins: NodeAdminDirectory, user_id: str) -> NodeAdmin:
    """404 unless a live Node admin (role ``admin`` or ``superadmin``)."""
    admin = node_admins.lookup_live(user_id)
    if admin is None or admin.role not in ADMIN_ROLES:
        raise NotFound("admin not found")
    return admin


def _admin_permissions(session: Session, admin: NodeAdmin) -> AdminPermissions:
    confirmed = (
        session.scalar(
            select(CoreSuperadmin.id).where(
                CoreSuperadmin.admin_user_id == admin.user_id, CoreSuperadmin.active.is_(True)
            )
        )
        is not None
    )
    auth = _auth_user(admin, confirmed)
    versions = {
        row.permission_key.removeprefix(PREFIX): row.lock_version
        for row in session.scalars(
            select(CoreAdminPermission).where(
                CoreAdminPermission.module == MODULE, CoreAdminPermission.admin_user_id == admin.user_id
            )
        )
    }
    return AdminPermissions(
        user_id=admin.user_id,
        role=auth.role,
        items=[
            AdminPermissionItem(key=key, allowed=allowed, source=source, lock_version=versions.get(key))
            for key, (allowed, source) in _service(session).effective(auth).items()
        ],
    )


@router.get("/admins/{user_id}/permissions", response_model=AdminPermissions)
def admin_permissions(
    user_id: UserId, session: DbSession, user: Superadmin, node_admins: NodeAdmins
) -> AdminPermissions:
    return _admin_permissions(session, _live_admin(node_admins, user_id))


@router.patch("/admins/{user_id}/permissions", response_model=AdminPermissions)
def change_admin_permissions(
    user_id: UserId,
    body: PermissionsPatch,
    request: Request,
    session: DbSession,
    user: Superadmin,
    node_admins: NodeAdmins,
) -> AdminPermissions:
    """``allowed: null`` deletes the override; a ``lockVersion`` that does not match the row (a row but ``null``, no
    row but a number, another number) → 409 ``stale``; all-or-nothing. One change set ``permissions``."""
    _check_keys(body)
    admin = _live_admin(node_admins, user_id)
    changes = [OverrideChange(change.key, change.allowed, change.lock_version) for change in body.changes]
    _service(session).set_overrides(admin.user_id, changes, _recorder(request, session, "permissions", body.reason))
    return _admin_permissions(session, admin)


# --- Superadmins ------------------------------------------------------------------------------------------------------


def _superadmin_item(row: CoreSuperadmin, node_admins: NodeAdminDirectory) -> SuperadminItem:
    live = node_admins.lookup_live(row.admin_user_id)
    node_role = live.role if live is not None and live.role in ADMIN_ROLES else None
    known = node_admins.lookup_any(row.admin_user_id)
    updated_by = None
    if row.updated_by is not None:
        editor = node_admins.lookup_any(row.updated_by)
        updated_by = UserRef(user_id=row.updated_by, name=editor.display_name if editor is not None else None)
    return SuperadminItem(
        user_id=row.admin_user_id,
        name=known.display_name if known is not None else None,
        active=row.active,
        reason=row.reason,
        node_role=node_role,
        flagged=row.active and node_role != "superadmin",
        updated_at=row.updated_at,
        updated_by=updated_by,
        lock_version=row.lock_version,
    )


def _locked_row(session: Session, user_id: str) -> CoreSuperadmin | None:
    return session.scalar(
        select(CoreSuperadmin)
        .where(CoreSuperadmin.admin_user_id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _refreshed(session: Session, row: CoreSuperadmin) -> CoreSuperadmin:
    session.flush()
    session.refresh(row)  # updated_at is set by the database
    return row


@router.get("/superadmins", response_model=Superadmins)
def list_superadmins(session: DbSession, user: Superadmin, node_admins: NodeAdmins) -> Superadmins:
    rows = session.scalars(select(CoreSuperadmin).order_by(CoreSuperadmin.created_at, CoreSuperadmin.id))
    return Superadmins(items=[_superadmin_item(row, node_admins) for row in rows])


@router.post("/superadmins/{user_id}/confirm", response_model=SuperadminItem)
def confirm_superadmin(
    user_id: UserId,
    body: SuperadminConfirm,
    request: Request,
    session: DbSession,
    user: Superadmin,
    node_admins: NodeAdmins,
) -> SuperadminItem:
    """409 ``not_node_superadmin`` unless a live Node superadmin; upsert active (the row holds Node's spelling of the
    id, B22); ``lockVersion`` required when a row exists (409 ``stale``). Change set ``superadmins``."""
    admin = node_admins.lookup_live(user_id)
    if admin is None or admin.role != "superadmin":
        raise HttpError(409, "not_node_superadmin", MSG_NOT_NODE_SUPERADMIN)
    row = _locked_row(session, admin.user_id)
    recorder = _recorder(request, session, "superadmins", body.reason)
    editor = request.state.actor.user_id
    if row is None:
        check_upsert_version(None, body.lock_version)
        row = CoreSuperadmin(
            id=new_id(),
            admin_user_id=admin.user_id,
            active=True,
            reason=body.reason,
            created_by=editor,
            updated_by=editor,
        )
        session.add(row)
        recorder.changed(SUPERADMINS, row.id, SUPERADMIN_LABEL, "active", None, True)
        recorder.changed(SUPERADMINS, row.id, SUPERADMIN_LABEL, "reason", None, body.reason)
    else:
        if body.lock_version is None:
            raise StaleRecord("the superadmin row exists; send its lockVersion")
        check_and_bump(row, body.lock_version)
        recorder.changed(SUPERADMINS, row.id, SUPERADMIN_LABEL, "active", row.active, True)
        recorder.changed(SUPERADMINS, row.id, SUPERADMIN_LABEL, "reason", row.reason, body.reason)
        row.active, row.reason, row.updated_by = True, body.reason, editor
    return _superadmin_item(_refreshed(session, row), node_admins)


@router.post("/superadmins/{user_id}/revoke", response_model=SuperadminItem)
def revoke_superadmin(
    user_id: UserId,
    body: SuperadminRevoke,
    request: Request,
    session: DbSession,
    user: Superadmin,
    node_admins: NodeAdmins,
) -> SuperadminItem:
    """409 ``wrong_state`` if not active, ``stale``, ``last_superadmin`` if it is the only active row (the active rows
    are locked first, so two revokes at the same moment cannot leave none). Change set ``superadmins``."""
    active_ids = session.scalars(
        select(CoreSuperadmin.id).where(CoreSuperadmin.active.is_(True)).order_by(CoreSuperadmin.id).with_for_update()
    ).all()
    row = _locked_row(session, user_id)
    if row is None:
        raise NotFound("superadmin not found")
    if not row.active:
        raise WrongState(MSG_NOT_ACTIVE)
    check_and_bump(row, body.lock_version)
    if len(active_ids) <= 1:
        raise HttpError(409, "last_superadmin", MSG_LAST)
    recorder = _recorder(request, session, "superadmins", body.reason)
    recorder.changed(SUPERADMINS, row.id, SUPERADMIN_LABEL, "active", True, False)
    recorder.changed(SUPERADMINS, row.id, SUPERADMIN_LABEL, "reason", row.reason, body.reason)
    row.active, row.reason, row.updated_by = False, body.reason, request.state.actor.user_id
    return _superadmin_item(_refreshed(session, row), node_admins)
