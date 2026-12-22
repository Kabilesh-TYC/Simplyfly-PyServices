"""Group 13 — Settings (PRD API §17, DB §11).

A confirmed superadmin sees and changes every key. An admin holding ``mailing.toggle``, ``mailing_settings.edit`` or
``ai_settings.edit`` sees and changes only the keys of that group (``mailing_toggle``, ``mailing``, ``ai``); group
``superadmin`` is superadmins only; an admin with none of the three gets 403 on all three endpoints.

§2 has no service file for this group: the routes use ``SettingsService`` as it is, with the catalogue whose
``bank_validation.provider`` choices come from the provider registry (B41). Changes are recorded in module ``core``
(DB §10.6 rule 4), source ``settings``, one change set per request.
"""

from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from pyservices.core.auth import CurrentUser, permission_service
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import ApiRoute, HttpError, forbidden
from pyservices.core.settings_registry import SettingChange, SettingDef, SettingsService
from pyservices.modules.onboarding.routers.airports import Users
from pyservices.modules.onboarding.schemas.settings import (
    SettingItem,
    SettingItems,
    SettingOption,
    SettingOptions,
    SettingsPatch,
)
from pyservices.modules.onboarding.services.airports import UserRefs
from pyservices.modules.onboarding.settings_defs import MODULE, settings_catalogue

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

CORE_MODULE = "core"
ALL_GROUPS = frozenset({"mailing_toggle", "mailing", "ai", "superadmin"})
# DB §11 group → the permission that opens it to an admin (group "superadmin": nobody but superadmins).
GROUP_PERMISSIONS = {"mailing_toggle": "mailing.toggle", "mailing": "mailing_settings.edit", "ai": "ai_settings.edit"}
MSG_INVALID = "The request is invalid."


def visible_groups(request: Request, session: DbSession, user: CurrentUser) -> frozenset[str]:
    """The setting groups the user may see and change; 403 when none."""
    if user.role == "superadmin":
        return ALL_GROUPS
    service = permission_service(request, session)
    groups = frozenset(group for group, key in GROUP_PERMISSIONS.items() if service.has(user, key))
    if not groups:
        raise forbidden()
    return groups


Groups = Annotated[frozenset[str], Depends(visible_groups)]


def _catalogue(request: Request) -> tuple[SettingDef, ...]:
    return settings_catalogue(request.app.state.settings)


def _items(session: Session, defs: Sequence[SettingDef], groups: frozenset[str], users: UserRefs) -> SettingItems:
    service = SettingsService(session, MODULE, defs)
    rows = service.rows()
    values = service.get_all()
    items = []
    for definition in defs:
        if definition.group not in groups:
            continue
        row = rows.get(definition.key)
        items.append(
            SettingItem(
                key=definition.key,
                value=values[definition.key],
                is_default=row is None,
                updated_at=row.updated_at if row is not None else None,
                updated_by=users(row.updated_by) if row is not None else None,
                lock_version=row.lock_version if row is not None else None,
            )
        )
    return SettingItems(items=items)


@router.get("/settings", response_model=SettingItems)
def list_settings(request: Request, session: DbSession, groups: Groups, users: Users) -> SettingItems:
    """Visible keys only, catalogue order."""
    return _items(session, _catalogue(request), groups, users)


@router.get("/settings/options", response_model=SettingOptions)
def setting_options(request: Request, groups: Groups) -> SettingOptions:
    """Visible keys only; ``min`` / ``max`` / ``choices`` / ``maxItems`` omitted when not set."""
    return SettingOptions(
        items=[
            SettingOption(
                key=definition.key,
                type=definition.type,
                default=definition.default,
                min=definition.min,
                max=definition.max,
                choices=list(definition.choices) if definition.choices is not None else None,
                max_items=definition.max_items,
                nullable=definition.nullable,
                group=definition.group,
                description=definition.description,
            )
            for definition in _catalogue(request)
            if definition.group in groups
        ]
    )


@router.patch("/settings", response_model=SettingItems)
def change_settings(
    body: SettingsPatch, request: Request, session: DbSession, groups: Groups, users: Users
) -> SettingItems:
    """Unknown key → 422; any key outside the user's groups → 403 for the whole request (nothing written); invalid
    values → 422 ``invalid_settings`` with every error; stale → 409; one change set (``settings``)."""
    defs = _catalogue(request)
    by_key = {definition.key: definition for definition in defs}
    unknown = [
        {"field": f"changes.{index}.key", "message": "unknown setting"}
        for index, change in enumerate(body.changes)
        if change.key not in by_key
    ]
    if unknown:
        raise HttpError(422, "validation_failed", MSG_INVALID, unknown)
    if any(by_key[change.key].group not in groups for change in body.changes):
        raise forbidden()
    recorder = ChangeRecorder(
        session, module=CORE_MODULE, actor=request.state.actor, source="settings", reason=body.reason
    )
    changes = [
        SettingChange(change.key, value=change.value, reset=change.reset, lock_version=change.lock_version)
        for change in body.changes
    ]
    SettingsService(session, MODULE, defs).apply(changes, recorder)
    return _items(session, defs, groups, users)
