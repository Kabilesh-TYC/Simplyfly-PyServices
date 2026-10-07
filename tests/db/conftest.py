"""Fixtures for the tests that need the local MySQL test database (PRD database §14.1).

``TEST_DATABASE_URL`` and ``TEST_NODE_DB_NAME`` come from ``get_settings()`` (which loads ``.env``); their values are
read, never printed. Without ``TEST_DATABASE_URL`` every test here is skipped. Nothing a test does is committed: each
test runs inside a transaction that is rolled back.
"""

import re
from argparse import Namespace
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from pyservices.core.config import PROJECT_ROOT, get_settings
from pyservices.core.db import make_engine

DB_TESTS_DIR = Path(__file__).resolve().parent
_DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")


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
def test_engine() -> Iterator[Engine]:
    """Rebuilds the test schema (``alembic downgrade base`` then ``upgrade head``) and the stand-in Node table."""
    settings = get_settings()
    if settings.test_database_url is None:
        pytest.skip("TEST_DATABASE_URL not set")
    url = settings.test_database_url.get_secret_value()
    node_db_name = settings.test_node_db_name
    if not _DB_NAME_RE.fullmatch(node_db_name):  # it is placed in SQL below
        raise ValueError("TEST_NODE_DB_NAME is malformed")

    alembic_config = _alembic_config(url)
    command.downgrade(alembic_config, "base")
    command.upgrade(alembic_config, "head")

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
