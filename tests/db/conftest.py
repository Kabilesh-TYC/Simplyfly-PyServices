"""Fixtures for the tests that need the local MySQL test database (PRD database §14.1).

``TEST_DATABASE_URL`` and ``TEST_NODE_DB_NAME`` come from ``get_settings()`` (which loads ``.env``); their values are
read, never printed. Without ``TEST_DATABASE_URL`` every test here is skipped. Nothing a test does is committed: each
test runs inside a transaction that is rolled back.
"""

import os
from argparse import Namespace
from collections.abc import Callable, Iterator
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from sqlalchemy import Engine, bindparam, inspect, make_url, text
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.config import _DB_NAME_RE, PROJECT_ROOT, get_settings
from pyservices.core.crypto import Crypto, Hmac
from pyservices.core.db import VERSION_TABLE, make_engine
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange

DB_TESTS_DIR = Path(__file__).resolve().parent
_OURS = "^(core|onboarding)_"  # the tables (and their triggers) the migrations create


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark every test in tests/db/ as ``db``; skip them all when TEST_DATABASE_URL is not set."""
    missing = get_settings().test_database_url is None
    for item in items:
        if DB_TESTS_DIR not in item.path.resolve().parents:
            continue
        item.add_marker(pytest.mark.db)
        if missing:
            item.add_marker(pytest.mark.skip(reason="TEST_DATABASE_URL not set"))


def _alembic_config(url: str) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"), cmd_opts=Namespace(x=[f"url={url}"]))
    config.attributes["configure_logging"] = False  # keep pytest's log capture
    return config


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    """Alembic configuration pointed at ``TEST_DATABASE_URL`` (for tests that run migrations themselves)."""
    settings = get_settings()
    if settings.test_database_url is None:
        pytest.skip("TEST_DATABASE_URL not set")
    return _alembic_config(settings.test_database_url.get_secret_value())


def _drop_leftovers(url: str) -> None:
    """Drops every ``core_*`` / ``onboarding_*`` trigger and table and empties the version table (test database only).

    A migration that stopped part-way leaves what it created without a version row (MySQL commits each DDL statement),
    so neither ``downgrade`` nor ``upgrade`` can run. Nothing outside those prefixes is touched.
    """
    engine = make_engine(url)
    try:
        with engine.connect() as connection:
            if connection.execute(text("SELECT DATABASE()")).scalar_one() != make_url(url).database:
                raise RuntimeError("refusing to clean a database other than the test database")
            ours = {"ours": _OURS}
            triggers = connection.scalars(
                text(
                    "SELECT TRIGGER_NAME FROM information_schema.TRIGGERS "
                    "WHERE TRIGGER_SCHEMA = DATABASE() AND REGEXP_LIKE(EVENT_OBJECT_TABLE, :ours, 'c')"
                ),
                ours,
            ).all()
            tables = connection.scalars(
                text(
                    "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() "
                    "AND TABLE_TYPE = 'BASE TABLE' AND REGEXP_LIKE(TABLE_NAME, :ours, 'c')"
                ),
                ours,
            ).all()
            for name in triggers:
                connection.execute(text(f"DROP TRIGGER `{name}`"))
            connection.execute(text("SET FOREIGN_KEY_CHECKS = 0"))  # the §9 foreign keys are circular
            try:
                for name in tables:
                    connection.execute(text(f"DROP TABLE `{name}`"))
            finally:
                connection.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
            if inspect(connection).has_table(VERSION_TABLE):
                connection.execute(text(f"DELETE FROM {VERSION_TABLE}"))
            connection.commit()
    finally:
        engine.dispose()


def _rebuild_schema(config: Config, url: str) -> None:
    """``downgrade base`` then ``upgrade head``; after a failure, drop the leftovers and upgrade once more (B19)."""
    try:
        command.downgrade(config, "base")
        command.upgrade(config, "head")
    except Exception:  # any failure (§14.1): a failed statement, or e.g. a version row Alembic does not know
        _drop_leftovers(url)
        command.upgrade(config, "head")


@pytest.fixture(scope="session")
def rebuild_schema(alembic_config: Config) -> Callable[[], None]:
    """Rebuilds the test schema like ``test_engine`` does, including the leftover clean-up."""
    url = get_settings().test_database_url.get_secret_value()
    return lambda: _rebuild_schema(alembic_config, url)


@pytest.fixture(scope="session")
def test_engine(rebuild_schema: Callable[[], None]) -> Iterator[Engine]:
    """Rebuilds the test schema (``alembic downgrade base`` then ``upgrade head``) and the stand-in Node table."""
    settings = get_settings()
    url = settings.test_database_url.get_secret_value()
    node_db_name = settings.test_node_db_name
    if not _DB_NAME_RE.fullmatch(node_db_name):  # it is placed in SQL below
        raise ValueError("TEST_NODE_DB_NAME is malformed")

    rebuild_schema()

    engine = make_engine(url)
    with engine.begin() as connection:
        connection.execute(
            text(
                f"CREATE TABLE IF NOT EXISTS {node_db_name}.Admins (id INT AUTO_INCREMENT PRIMARY KEY, "
                "userId VARCHAR(255), firstName VARCHAR(255), lastName VARCHAR(255), email VARCHAR(255), "
                "role VARCHAR(50), deletedAt DATETIME NULL, password VARCHAR(255))"
            )
        )
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def db_session(test_engine: Engine) -> Iterator[Session]:
    """A session inside an outer transaction that is rolled back after the test; its commits are savepoints."""
    with test_engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()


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


# --- the stand-in Node Admins table (§14.1); never Node's real database ------------------------------


@pytest.fixture
def node_db_name(test_engine: Engine) -> str:
    return get_settings().test_node_db_name


@pytest.fixture
def node_admins(test_engine: Engine, node_db_name: str) -> Iterator[Callable[..., str]]:
    """Adds committed rows to the stand-in ``Admins`` table (the lookup reads them on its own connections) and
    removes them after the test. ``add(user_id=None, role="admin", ...)`` returns the user id."""
    added: set[str] = set()
    table = f"`{node_db_name}`.`Admins`"

    def add(
        user_id: str | None = None,
        *,
        role: str = "admin",
        first_name: str | None = "Test",
        last_name: str | None = "Admin",
        email: str | None = "admin@example.org",
        deleted_at: datetime | None = None,
    ) -> str:
        user_id = user_id or f"node-{new_id()}"
        with test_engine.begin() as connection:
            connection.execute(
                text(
                    f"INSERT INTO {table} (userId, firstName, lastName, email, role, deletedAt, password) "
                    "VALUES (:user_id, :first_name, :last_name, :email, :role, :deleted_at, 'not-a-real-hash')"
                ),
                {
                    "user_id": user_id,
                    "first_name": first_name,
                    "last_name": last_name,
                    "email": email,
                    "role": role,
                    "deleted_at": None if deleted_at is None else deleted_at.replace(tzinfo=None),
                },
            )
        added.add(user_id)
        return user_id

    try:
        yield add
    finally:
        if added:
            with test_engine.begin() as connection:
                connection.execute(
                    text(f"DELETE FROM {table} WHERE userId IN :ids").bindparams(bindparam("ids", expanding=True)),
                    {"ids": sorted(added)},
                )
