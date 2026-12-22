"""Fixtures of the API tests (PRD API §25).

Settings are built with ``Settings(_env_file=None, ...)`` and a test ``ACCESS_TOKEN_SECRET``. Tests that need MySQL use
the shared fixtures of ``tests/conftest.py`` (marked ``db``, skipped without ``TEST_DATABASE_URL``): ``get_session`` is
overridden with the rolled-back test session (DB §14.1) and ``get_node_admins`` with a directory on the stand-in Node
``Admins`` table. No test uses ``DATABASE_URL`` or Node's real database.
"""

import json
import logging
import time
from collections.abc import Callable, Iterator
from datetime import timedelta
from typing import Any

import bcrypt
import jwt
import pytest
from cryptography.fernet import Fernet
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from pyservices.accounts.models import AccountsAdmin
from pyservices.core import clock
from pyservices.core import crypto as crypto_module
from pyservices.core.auth import get_node_admins
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.db import get_session
from pyservices.core.ids import new_id
from pyservices.core.logging import JsonFormatter
from pyservices.core.models.core import CoreAdminPermission, CoreFile, CorePermissionDefault, CoreSuperadmin
from pyservices.core.node_admins import NodeAdminDirectory
from pyservices.core.storage import FileService, LocalBlobStore, get_file_service
from pyservices.main import create_app
from pyservices.modules.onboarding.settings import OnboardingSettings, company_settings

from .factory import Data

SECRET = "pyservices-api-tests-only-secret-" + "0123456789abcdef" * 3  # for tests only; never a real key

# Company values of queued emails (API §24.2); invented, never the developer's ONBOARDING_* settings.
COMPANY = OnboardingSettings(
    _env_file=None,
    cin="TEST-CIN-0001",
    gstin="TEST-GSTIN-0001",
    sender_name="Test Sender",
    contact_email="onboarding@example.com",
    contact_phone="+91 00000 00000",
    website_url="https://example.com",
)


# PyServices' own login (AUTH_SOURCE=local, B104): invented test secrets, never real keys.
LOCAL_ACCESS = "local-access-secret-for-tests-only-" + "a1" * 16
LOCAL_REFRESH = "local-refresh-secret-for-tests-only-" + "b2" * 16
API_KEY = "api-secret-key-for-tests-only"
LOCAL = {
    "auth_source": "local",
    "local_access_token_secret": LOCAL_ACCESS,
    "local_refresh_token_secret": LOCAL_REFRESH,
    "api_secret_key": API_KEY,
}


def make_settings(**values: Any) -> Settings:
    defaults = {
        "access_token_secret": SECRET,
        "environment": "production",
        "public_base_url": "http://localhost:8000",
        "frontend_url": "http://localhost:5174",
        "mail_providers": "microsoft,gmail",  # B112: the tests use both
    }
    return Settings(_env_file=None, **(defaults | values))


def make_token(
    user_id: Any,
    *,
    secret: str = SECRET,
    algorithm: str = "HS256",
    expires_in: int | None = 300,
    **claims: Any,
) -> str:
    payload: dict[str, Any] = {"userId": user_id, "type": "access", "iat": int(time.time())}
    if expires_in is not None:
        payload["exp"] = int(time.time()) + expires_in
    payload.update(claims)
    return jwt.encode({k: v for k, v in payload.items() if v is not None}, secret, algorithm=algorithm)


def bearer(user_id: Any, **kwargs: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(user_id, **kwargs)}"}


@pytest.fixture(autouse=True)
def _keep_caplog(monkeypatch: pytest.MonkeyPatch) -> None:
    # create_app's setup_logging() replaces the root handlers, which would detach caplog (CLAUDE.md).
    monkeypatch.setattr("pyservices.main.setup_logging", lambda *args, **kwargs: None)


@pytest.fixture
def log_lines(caplog: pytest.LogCaptureFixture) -> Callable[[], list[str]]:
    """Every captured record as the production JSON formatter writes it, except the test client's own (``httpx``
    logs the URLs it requests, query strings included; it is not part of the app)."""
    caplog.set_level(logging.DEBUG)
    formatter = JsonFormatter()
    return lambda: [formatter.format(r) for r in caplog.records if not r.name.startswith("httpx")]


def access_lines(caplog: pytest.LogCaptureFixture) -> list[dict[str, Any]]:
    formatter = JsonFormatter()
    return [json.loads(formatter.format(r)) for r in caplog.records if r.name == "pyservices.access"]


# --- With the test database ------------------------------------------------------------------------------------


@pytest.fixture
def stand_in_directory(test_engine: Engine, node_db_name: str) -> NodeAdminDirectory:
    """A Node admin directory on the stand-in ``Admins`` table (never Node's real database)."""
    return NodeAdminDirectory(test_engine, node_db_name)


@pytest.fixture
def session_calls() -> list[int]:
    return []


@pytest.fixture
def make_db_app(
    db_session: Session, stand_in_directory: NodeAdminDirectory, session_calls: list[int]
) -> Callable[..., FastAPI]:
    """An app whose requests use the rolled-back test session and the stand-in directory."""

    def override_session() -> Iterator[Session]:
        # Like get_session: commit on success (a savepoint here), roll back on an exception.
        session_calls.append(1)
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    def override_node_admins(request: Request) -> NodeAdminDirectory:
        return stand_in_directory

    def build(**settings: Any) -> FastAPI:
        app = create_app(make_settings(**settings))
        app.dependency_overrides[get_session] = override_session
        app.dependency_overrides[get_node_admins] = override_node_admins
        app.dependency_overrides[company_settings] = lambda: COMPANY
        return app

    return build


@pytest.fixture
def db_app(make_db_app: Callable[..., FastAPI]) -> FastAPI:
    return make_db_app()


# --- PyServices' own login (AUTH_SOURCE=local, B104) ---------------------------------------------------------------


@pytest.fixture
def local_app(db_session: Session, test_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """A local-mode app with the real directory selection: no ``get_node_admins`` override and no ``NODE_DB_NAME``;
    the directory is built on the test engine and bound to the rolled-back test session. Its accounts routes are
    mounted (``/api/v1/accounts``)."""
    monkeypatch.setattr("pyservices.core.auth.get_engine", lambda: test_engine)

    def override_session() -> Iterator[Session]:
        try:
            yield db_session
            db_session.commit()
        except Exception:
            db_session.rollback()
            raise

    app = create_app(make_settings(**LOCAL))
    app.dependency_overrides[get_session] = override_session
    return app


@pytest.fixture
def local_admin(db_session: Session) -> Callable[..., str]:
    """Adds an ``accounts_admins`` row (rolled back with the test); returns its user id. ``password`` is hashed with
    bcrypt (cost 4 to keep tests fast; any cost verifies)."""

    def add(
        user_id: str | None = None,
        *,
        role: str = "admin",
        email: str | None = None,
        password: str | None = None,
        deleted: bool = False,
        first_name: str = "Lata",
        last_name: str = "Iyer",
    ) -> str:
        user_id = user_id or f"local-{new_id()}"
        password_hash = (
            bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=4)).decode("ascii")
            if password is not None
            else "$2b$10$not-a-real-hash"
        )
        db_session.add(
            AccountsAdmin(
                id=new_id(),
                user_id=user_id,
                first_name=first_name,
                last_name=last_name,
                email=email or f"{user_id}@example.org",
                password_hash=password_hash,
                role=role,
                deleted_at=clock.utcnow() if deleted else None,
            )
        )
        db_session.commit()  # a savepoint
        return user_id

    return add


@pytest.fixture
def client(db_app: FastAPI) -> TestClient:
    return TestClient(db_app)


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "without_view_default: the test sees the code default of `view` (no row)")


@pytest.fixture(autouse=True)
def view_default(request: pytest.FixtureRequest) -> None:
    """Every admin of a database test gets `view` (the access gate, API §3.2, B44) through one
    ``core_permission_defaults`` row ``onboarding.view = TRUE`` (rolled back with the test), so each test keeps
    testing its own permission. Tests of defaults, sources, /my-permissions, the catalogue or the gate itself are
    marked ``without_view_default``."""
    if "db_session" not in request.fixturenames or request.node.get_closest_marker("without_view_default"):
        return
    db_session: Session = request.getfixturevalue("db_session")
    db_session.add(
        CorePermissionDefault(id=new_id(), module="onboarding", permission_key="onboarding.view", allowed=True)
    )
    db_session.commit()  # a savepoint, like `grant`


@pytest.fixture
def admin(node_admins: Callable[..., str]) -> str:
    """A live Node admin (role ``admin``); returns the user id."""
    return node_admins(role="admin", first_name="Asha", last_name="Rao", email="asha.rao@example.org")


@pytest.fixture
def confirm_superadmin(db_session: Session) -> Callable[..., None]:
    """Adds a ``core_superadmins`` row (rolled back with the test)."""

    def add(user_id: str, *, active: bool = True) -> None:
        db_session.add(CoreSuperadmin(id=new_id(), admin_user_id=user_id, active=active, reason="test"))
        db_session.commit()  # a savepoint: it survives a request that fails and rolls its own work back

    return add


@pytest.fixture
def grant(db_session: Session) -> Callable[..., None]:
    """Adds a per-admin permission override (rolled back with the test)."""

    def add(user_id: str, key: str, allowed: bool = True) -> None:
        db_session.add(
            CoreAdminPermission(
                id=new_id(), module="onboarding", admin_user_id=user_id, permission_key=key, allowed=allowed
            )
        )
        db_session.commit()  # a savepoint: it survives a request that fails and rolls its own work back

    return add


# --- MS2: keys, test data, users -----------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def crypto(monkeypatch: pytest.MonkeyPatch) -> Crypto:
    """A generated key for the history secrets (never a real key, never written to a file)."""
    cipher = Crypto([("t1", Fernet.generate_key())])
    monkeypatch.setattr(crypto_module, "get_crypto", lambda: cipher)
    return cipher


@pytest.fixture
def data(db_session: Session) -> Data:
    return Data(db_session)


@pytest.fixture
def boss(node_admins: Callable[..., str], confirm_superadmin: Callable[..., None]) -> str:
    """A confirmed superadmin (every permission); returns the user id."""
    user_id = node_admins(role="superadmin", first_name="Mira", last_name="Sen", email="mira.sen@example.org")
    confirm_superadmin(user_id)
    return user_id


# --- MS3: stored files ---------------------------------------------------------------------------------------------


@pytest.fixture
def blob_store(db_app: FastAPI, db_session: Session, crypto: Crypto, tmp_path) -> LocalBlobStore:
    """Uploads go to a blob store under ``tmp_path`` (never ``out/`` or S3), through ``get_file_service``."""
    store = LocalBlobStore(tmp_path / "blobs")
    db_app.dependency_overrides[get_file_service] = lambda: FileService(db_session, store, crypto, "local", "")
    return store


PDF = b"%PDF-1.4\n% test file\n"


# --- MS5: attachments ----------------------------------------------------------------------------------------------


@pytest.fixture
def store(db_session: Session, blob_store: LocalBlobStore, crypto: Crypto) -> Callable[..., CoreFile]:
    """Saves an attachment file (encrypted, under the test blob store), deleted after 180 days unless linked."""

    def save(data: bytes = PDF, filename: str = "slots.pdf") -> CoreFile:
        files = FileService(db_session, blob_store, crypto, "local", "")
        delete_after = clock.utcnow() + timedelta(days=180)
        stored = files.save(
            module="onboarding", purpose="attachment", filename=filename, data=data, delete_after=delete_after
        )
        db_session.commit()
        return stored

    return save
