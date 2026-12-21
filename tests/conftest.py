"""Fixtures for every test.

Safety nets (autouse): no real SMTP, IMAP or HTTP connection, no log files, and ``get_engine()`` never sees the
developer's ``DATABASE_URL``.

The MySQL test-database fixtures (PRD database §14.1) are shared by tests/db/ and tests/api/. ``TEST_DATABASE_URL`` and
``TEST_NODE_DB_NAME`` come from ``get_settings()`` (which loads ``.env``); their values are read, never printed. Without
``TEST_DATABASE_URL`` every test that needs the database is skipped. Nothing a test does is committed: each test runs
inside a transaction that is rolled back.
"""

import imaplib
import secrets
import smtplib
from argparse import Namespace
from collections.abc import Callable, Iterator
from datetime import datetime
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, bindparam, inspect, make_url, text
from sqlalchemy.orm import Session

from pyservices.core import crypto as crypto_module
from pyservices.core import db
from pyservices.core.config import _DB_NAME_RE, PROJECT_ROOT, Settings, get_settings
from pyservices.core.crypto import Hmac
from pyservices.core.db import VERSION_TABLE, make_engine
from pyservices.core.ids import new_id

DB_TESTS_DIR = Path(__file__).resolve().parent / "db"
_OURS = "^(core|onboarding|accounts)_"  # the tables (and their triggers) the migrations create


class _NoNetworkSMTP:
    def __init__(self, *args, **kwargs):
        raise AssertionError("tests must not open real SMTP connections; monkeypatch smtplib.SMTP with a fake")


@pytest.fixture(autouse=True)
def _block_smtp(monkeypatch):
    """Safety net: any test that reaches smtplib.SMTP without its own fake fails instead of sending."""
    monkeypatch.setattr(smtplib, "SMTP", _NoNetworkSMTP)


@pytest.fixture(autouse=True)
def _no_log_files(monkeypatch):
    """Safety net: a test that reaches ``setup_logging`` (``create_app``, the worker) never writes to the developer's
    ``logs/`` folder; ``LOG_DIR=`` (blank) means no log files. A test of the files passes its own ``log_dir``."""
    monkeypatch.setenv("LOG_DIR", "")


def _no_network_imap(*args, **kwargs):
    raise AssertionError("tests must not open real IMAP connections; use tests/fakes.py FakeImap")


@pytest.fixture(autouse=True)
def _block_imap(monkeypatch):
    """Safety net: any test that reaches an imaplib connection without a fake fails instead of connecting (the
    classes stay, so ``imaplib.IMAP4.abort`` and ``IMAP4.error`` can still be raised by fakes)."""
    monkeypatch.setattr(imaplib.IMAP4, "open", _no_network_imap)
    monkeypatch.setattr(imaplib.IMAP4_SSL, "open", _no_network_imap)


def _no_network_http(*args, **kwargs):
    raise AssertionError("tests must not make real HTTP requests; use httpx.MockTransport")


@pytest.fixture(autouse=True)
def _block_http(monkeypatch):
    """Safety net: any real ``httpx`` request (Microsoft Graph, B108) fails the test instead of leaving the machine.
    ``TestClient`` and ``httpx.MockTransport`` use their own transports and are not affected."""
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", _no_network_http)


class FakeSMTP:
    """Stands in for smtplib.SMTP with the step-by-step calls the mailer makes (``mail``, ``rcpt``, ``data``).

    ``script`` holds exceptions to raise from ``data``, one per connection; ``errors`` maps a call (``connect``,
    ``starttls``, ``login``, ``mail``, ``rcpt``, ``data``, ``quit``) to the exception it raises; ``replies`` maps
    ``mail`` / ``data`` to a reply code and ``rcpt`` to a code or ``{address: code}``. ``sent`` holds the parsed
    messages the server accepted."""

    instances: list["FakeSMTP"] = []
    script: list[BaseException | None] = []
    login_error: BaseException | None = None
    errors: dict[str, BaseException] = {}
    replies: dict[str, object] = {}

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[str] = []
        self.sent = []
        self.login_args = None
        self.mail_from = None
        self.rcpt_to: list[str] = []
        FakeSMTP.instances.append(self)
        self._raise("connect")

    def _raise(self, call):
        error = FakeSMTP.errors.get(call)
        if error is not None:
            raise error

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        assert context is not None
        self.calls.append("starttls")
        self._raise("starttls")

    def login(self, user, password):
        self.calls.append("login")
        self.login_args = (user, password)
        if FakeSMTP.login_error:
            raise FakeSMTP.login_error
        self._raise("login")

    def mail(self, sender):
        self.calls.append("mail")
        self._raise("mail")
        self.mail_from = sender
        return FakeSMTP.replies.get("mail", 250), b"ok"

    def rcpt(self, address):
        self.calls.append("rcpt")
        self._raise("rcpt")
        self.rcpt_to.append(address)
        reply = FakeSMTP.replies.get("rcpt", 250)
        return (reply.get(address, 250) if isinstance(reply, dict) else reply), b"ok"

    def data(self, msg):
        self.calls.append("data")
        error = FakeSMTP.script.pop(0) if FakeSMTP.script else None
        if error:
            raise error
        self._raise("data")
        code = FakeSMTP.replies.get("data", 250)
        if code == 250:
            self.sent.append(message_from_bytes(msg, policy=default_policy))
        return code, b"queued"

    def quit(self):
        self.calls.append("quit")
        self._raise("quit")

    def close(self):
        self.calls.append("close")


@pytest.fixture
def fake_smtp(monkeypatch):
    FakeSMTP.instances, FakeSMTP.script, FakeSMTP.login_error, FakeSMTP.errors, FakeSMTP.replies = [], [], None, {}, {}
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return FakeSMTP


@pytest.fixture(autouse=True)
def _no_app_database(monkeypatch):
    """Safety net: ``get_engine()`` (the app engine) never sees the developer's ``DATABASE_URL``, so it raises
    ConfigMissing. A test that needs the app engine patches ``get_engine`` with the test engine."""
    settings = Settings(_env_file=None).model_copy(update={"database_url": None})
    db.get_engine.cache_clear()
    monkeypatch.setattr(db, "get_settings", lambda: settings)
    yield
    db.get_engine.cache_clear()


@pytest.fixture(autouse=True)
def test_hmac(monkeypatch) -> Hmac:
    """Safety net: ``crypto.get_hmac()`` (email tokens, account fingerprints) uses a generated test key, never the
    developer's ``HMAC_KEYS``."""
    keys = Hmac([("t1", secrets.token_bytes(32))])
    monkeypatch.setattr(crypto_module, "get_hmac", lambda: keys)
    return keys


# --- The MySQL test database (PRD database §14.1) -------------------------------------------------------------------


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Mark every test in tests/db/, and every other test that uses ``test_engine`` (e.g. tests/api/), as ``db``;
    skip them all when TEST_DATABASE_URL is not set."""
    missing = get_settings().test_database_url is None
    for item in items:
        in_db_dir = DB_TESTS_DIR in item.path.resolve().parents
        if not in_db_dir and "test_engine" not in getattr(item, "fixturenames", ()):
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
    """Drops every ``core_*`` / ``onboarding_*`` / ``accounts_*`` trigger and table and empties the version table (test
    database only).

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
