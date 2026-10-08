"""Fixtures of the tests/db/ tests (PRD database §14.1).

The shared test-database fixtures (``test_engine``, ``db_session``, ``node_admins``, ...) and the ``db`` marking are in
``tests/conftest.py``. Without ``TEST_DATABASE_URL`` every test here is skipped. Nothing a test does is committed.
"""

import os
from collections.abc import Callable, Iterator

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import Engine

from pyservices.core import clock
from pyservices.core.config import get_settings
from pyservices.core.crypto import Crypto, Hmac
from pyservices.core.db import make_engine
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange


@pytest.fixture
def own_engine(test_engine: Engine) -> Iterator[Engine]:
    """A separate engine with its own, empty pool (fresh connections; nothing shared with other tests)."""
    engine = make_engine(get_settings().test_database_url.get_secret_value())
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def new_change_set() -> Callable[..., CoreChangeSet]:
    """Builds a valid system change set; keyword arguments override the defaults."""

    def build(**values) -> CoreChangeSet:
        defaults = {
            "id": new_id(),
            "module": "onboarding",
            "occurred_at": clock.utcnow(),
            "actor_type": "system",
            "actor_name": "system",
            "source": "system",
        }
        return CoreChangeSet(**(defaults | values))

    return build


@pytest.fixture
def new_field_change() -> Callable[..., CoreFieldChange]:
    """Builds a sensitive ``changed`` field change (no values) in ``change_set_id``; keyword arguments override."""

    def build(change_set_id: str, **values) -> CoreFieldChange:
        defaults = {
            "id": new_id(),
            "change_set_id": change_set_id,
            "entity_type": "recipient",
            "entity_id": new_id(),
            "field": "email",
            "action": "changed",
            "is_sensitive": True,
        }
        return CoreFieldChange(**(defaults | values))

    return build


# --- crypto / hmac: generated test keys, two each (rotation), never written to files ----------------


@pytest.fixture
def crypto_keys() -> list[tuple[str, bytes]]:
    """Two generated Fernet keys, current first."""
    return [("k2", Fernet.generate_key()), ("k1", Fernet.generate_key())]


@pytest.fixture
def crypto(crypto_keys: list[tuple[str, bytes]]) -> Crypto:
    return Crypto(crypto_keys)


@pytest.fixture
def hmac_keys() -> list[tuple[str, bytes]]:
    """Two generated 32-byte HMAC keys, current first."""
    return [("h2", os.urandom(32)), ("h1", os.urandom(32))]


@pytest.fixture
def hmac(hmac_keys: list[tuple[str, bytes]]) -> Hmac:
    return Hmac(hmac_keys)
