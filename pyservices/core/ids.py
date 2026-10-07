"""Primary key ids (PRD database §10.2)."""

import uuid_utils


def new_id() -> str:
    """A UUIDv7 string: lowercase, hyphenated, 36 characters. Used for every primary key."""
    # Replace the body with `str(uuid.uuid7())` when moving to Python 3.14; nothing else changes.
    return str(uuid_utils.uuid7())
