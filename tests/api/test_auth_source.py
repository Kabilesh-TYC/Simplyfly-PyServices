"""``AUTH_SOURCE`` (plan-pyservices-login §3.1, B104): which login PyServices trusts.

``node`` is today's behaviour (the rest of the suite). These tests cover ``local``: PyServices' own ``accounts_admins``
and ``LOCAL_ACCESS_TOKEN_SECRET``, with Node's database and Node's tokens never used, and the checks that keep the two
apart. Needs the local MySQL test database (rolled-back ``core_*`` rows); the secrets are invented test values.
"""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

from pyservices.accounts.directory import LocalAdminDirectory
from pyservices.core.admin_directory import build_admin_directory
from pyservices.core.config import Settings, check_auth_settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.node_admins import NodeAdminDirectory
from pyservices.main import create_app
from pyservices.worker import missing_config

from .conftest import LOCAL, LOCAL_ACCESS, SECRET, bearer, make_settings

ME = "/api/v1/me"


# --- The start-up check of the local keys (no database) ------------------------------------------------------------


def local_settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **(LOCAL | {"access_token_secret": SECRET} | values))


def test_node_mode_needs_no_local_keys() -> None:
    check_auth_settings(Settings(_env_file=None, auth_source="node"))


def test_local_mode_with_its_keys_passes() -> None:
    check_auth_settings(local_settings())
    check_auth_settings(local_settings(access_token_secret=None))  # Node's secret may be absent in local mode


@pytest.mark.parametrize(
    ("missing", "key"),
    [
        ("local_access_token_secret", "LOCAL_ACCESS_TOKEN_SECRET"),
        ("local_refresh_token_secret", "LOCAL_REFRESH_TOKEN_SECRET"),
        ("api_secret_key", "API_SECRET_KEY"),
    ],
)
def test_local_mode_refuses_a_missing_key(missing: str, key: str) -> None:
    with pytest.raises(ValueError, match=f"^{key} is required when AUTH_SOURCE=local$"):
        check_auth_settings(local_settings(**{missing: None}))


def test_blank_key_counts_as_missing() -> None:
    with pytest.raises(ValueError, match="LOCAL_ACCESS_TOKEN_SECRET is required"):
        check_auth_settings(local_settings(local_access_token_secret="   "))


def test_local_mode_refuses_a_short_secret() -> None:
    with pytest.raises(ValueError, match="^LOCAL_REFRESH_TOKEN_SECRET must be at least 32 characters$"):
        check_auth_settings(local_settings(local_refresh_token_secret="short"))


def test_local_mode_refuses_nodes_secret() -> None:
    """A shared secret would let a Node token through in local mode."""
    with pytest.raises(ValueError, match="^LOCAL_ACCESS_TOKEN_SECRET must differ from ACCESS_TOKEN_SECRET$"):
        check_auth_settings(local_settings(local_access_token_secret=SECRET))


def test_local_mode_refuses_the_same_secret_twice() -> None:
    with pytest.raises(ValueError, match="must differ"):
        check_auth_settings(local_settings(local_refresh_token_secret=LOCAL_ACCESS))


def test_the_error_never_carries_a_value() -> None:
    with pytest.raises(ValueError) as caught:
        check_auth_settings(local_settings(local_access_token_secret=SECRET))
    assert SECRET not in str(caught.value)


def test_app_start_refuses_unsafe_local_keys() -> None:
    app = create_app(make_settings(**LOCAL | {"local_access_token_secret": "short"}))
    refused = pytest.raises(ValueError, match="LOCAL_ACCESS_TOKEN_SECRET must be at least 32 characters")
    with refused, TestClient(app):
        pass


# --- The worker no longer needs NODE_DB_NAME in local mode ---------------------------------------------------------


def test_worker_needs_node_db_name_only_in_node_mode() -> None:
    assert "NODE_DB_NAME" in missing_config(Settings(_env_file=None, auth_source="node"))
    assert "NODE_DB_NAME" not in missing_config(Settings(_env_file=None, auth_source="local"))


# --- Which directory is built ----------------------------------------------------------------------------------


def test_directory_follows_auth_source(test_engine: Engine) -> None:
    assert isinstance(build_admin_directory(local_settings(), test_engine), LocalAdminDirectory)
    node = Settings(_env_file=None, auth_source="node", node_db_name="some_node_db")
    assert isinstance(build_admin_directory(node, test_engine), NodeAdminDirectory)
    with pytest.raises(ConfigMissing):
        build_admin_directory(Settings(_env_file=None, auth_source="node"), test_engine)


# --- /me in local mode (fixtures local_app / local_admin in conftest.py) --------------------------------------------


def test_local_admin_gets_me_with_a_local_token(local_app: FastAPI, local_admin: Callable[..., str]) -> None:
    user_id = local_admin()
    response = TestClient(local_app).get(ME, headers=bearer(user_id, secret=LOCAL_ACCESS))
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["userId"], body["firstName"], body["lastName"], body["role"]) == (user_id, "Lata", "Iyer", "admin")


def test_local_mode_refuses_a_node_token(local_app: FastAPI, local_admin: Callable[..., str]) -> None:
    """The same user id, signed with Node's secret: refused, so a Node session can't enter a local-mode PyServices."""
    user_id = local_admin()
    assert TestClient(local_app).get(ME, headers=bearer(user_id, secret=SECRET)).status_code == 403


def test_node_mode_refuses_a_local_token(client: TestClient, admin: str) -> None:
    """The other way round: a token signed with the local secret is refused by a node-mode PyServices."""
    assert client.get(ME, headers=bearer(admin, secret=LOCAL_ACCESS)).status_code == 403


def test_local_mode_refuses_a_deleted_or_unknown_admin(local_app: FastAPI, local_admin: Callable[..., str]) -> None:
    client = TestClient(local_app)
    deleted = local_admin(deleted=True)
    assert client.get(ME, headers=bearer(deleted, secret=LOCAL_ACCESS)).status_code == 403
    assert client.get(ME, headers=bearer("nobody", secret=LOCAL_ACCESS)).status_code == 403


def test_local_superadmin_needs_confirmation(
    local_app: FastAPI, local_admin: Callable[..., str], confirm_superadmin: Callable[..., None]
) -> None:
    """The superadmin rule is the same in both modes: only a confirmed core_superadmins row makes one."""
    client = TestClient(local_app)
    user_id = local_admin(role="superadmin")
    assert client.get(ME, headers=bearer(user_id, secret=LOCAL_ACCESS)).json()["role"] == "admin"
    confirm_superadmin(user_id)
    body = client.get(ME, headers=bearer(user_id, secret=LOCAL_ACCESS)).json()
    assert (body["role"], body["nodeRole"], body["superadminConfirmed"]) == ("superadmin", "superadmin", True)


def test_local_directory_lists_and_finds(db_session: Session, test_engine: Engine, local_admin) -> None:
    live = local_admin(first_name="Anu", email="anu@example.org")
    gone = local_admin(first_name="Bala", deleted=True)
    directory = LocalAdminDirectory(test_engine).bound(db_session)
    assert [a.user_id for a in directory.list_live() if a.user_id in (live, gone)] == [live]
    assert directory.lookup_live(gone) is None
    found = directory.lookup_any(gone)
    assert found is not None and found.deleted and found.first_name == "Bala"
    assert directory.lookup_live(live).email == "anu@example.org"
    assert LocalAdminDirectory(test_engine).check_schema() is True
