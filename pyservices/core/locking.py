"""Optimistic locking with ``lock_version`` (PRD database §10.7).

Only people's edits move ``lock_version``; the worker never changes it.
"""

from typing import Any

from pyservices.core.exceptions import StaleRecord


def check_and_bump(row: Any, expected: int) -> None:
    """``row`` must have been loaded ``FOR UPDATE`` with
    ``session.get(Model, id, with_for_update=True, populate_existing=True)``. B21: without ``populate_existing`` a copy
    read earlier in the session is returned unchanged, and an out-of-date ``lock_version`` would pass.

    Raises ``StaleRecord`` when its ``lock_version`` is not ``expected``; otherwise increments it.
    """
    if row.lock_version != expected:
        raise StaleRecord("the record was changed by someone else; reload it and try again")
    row.lock_version += 1


def check_upsert_version(row: Any | None, expected: int | None) -> None:
    """The stale rule for "upsert" changes (settings, permission defaults and overrides; B22): ``StaleRecord`` when a
    row exists and ``expected`` is None, no row exists and ``expected`` is not None, or the numbers differ."""
    if (row.lock_version if row is not None else None) != expected:
        raise StaleRecord("the record was changed by someone else; reload it and try again")


def bump(row: Any) -> None:
    """For people's edits that carry no expected version (e.g. reason-only actions)."""
    row.lock_version += 1
