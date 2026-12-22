import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

import pyservices
from pyservices.core import db
from pyservices.core.config import ENV_FILE_VAR, PROJECT_ROOT, Settings, check_settings, resolve_env_file
from pyservices.core.exceptions import ConfigMissing
from pyservices.modules.onboarding.settings import OnboardingSettings


def test_project_root_is_pyservices_folder():
    assert (PROJECT_ROOT / "pyproject.toml").is_file()
    assert Path(pyservices.__file__).resolve().parents[1] == PROJECT_ROOT


def test_env_file_defaults_to_project_root(monkeypatch):
    monkeypatch.delenv(ENV_FILE_VAR, raising=False)
    assert resolve_env_file() == PROJECT_ROOT / ".env"


def test_env_file_override(monkeypatch, tmp_path):
    env_file = tmp_path / "custom.env"
    monkeypatch.setenv(ENV_FILE_VAR, str(env_file))
    assert resolve_env_file() == env_file


def test_settings_load_from_file_and_env_overrides(monkeypatch, tmp_path):
    env_file = tmp_path / "custom.env"
    env_file.write_text(
        "PUBLIC_BASE_URL=http://from-file:1\nFRONTEND_URL=http://from-file:2\nONBOARDING_CIN=FILE-CIN\n"
    )
    monkeypatch.setenv(ENV_FILE_VAR, str(env_file))
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    monkeypatch.setenv("FRONTEND_URL", "http://from-env")

    settings = Settings(_env_file=resolve_env_file())
    assert settings.public_base_url == "http://from-file:1"
    assert settings.frontend_url == "http://from-env"  # a real env var beats the file
    assert OnboardingSettings(_env_file=resolve_env_file()).cin == "FILE-CIN"


def test_env_file_used_at_import_regardless_of_cwd(tmp_path):
    """End to end: a fresh interpreter started outside PyServices/ reads the file from PYSERVICES_ENV_FILE."""
    env_file = tmp_path / "custom.env"
    env_file.write_text("PUBLIC_BASE_URL=http://from-file\nENVIRONMENT=from-file\n")
    env = {k: v for k, v in os.environ.items() if k not in {"PUBLIC_BASE_URL", "ENVIRONMENT"}}
    env[ENV_FILE_VAR] = str(env_file)
    env["ENVIRONMENT"] = "from-env"

    out = subprocess.run(
        [
            sys.executable,
            "-c",
            "from pyservices.core.config import get_settings as g; s = g(); print(s.public_base_url, s.environment)",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert out == ["http://from-file", "from-env"]


def test_blank_onboarding_values_count_as_unset(tmp_path):
    env_file = tmp_path / "custom.env"
    env_file.write_text("ONBOARDING_CIN=\nONBOARDING_GSTIN=GST-1\n")
    settings = OnboardingSettings(_env_file=env_file)
    assert settings.cin is None
    assert settings.gstin == "GST-1"


# --- PRD database §3: optional keys, check_settings, no values in errors, ConfigMissing ---

DB_PRD_KEYS = [
    "DATABASE_URL",
    "MIGRATION_DATABASE_URL",
    "TEST_DATABASE_URL",
    "NODE_DB_NAME",
    "TEST_NODE_DB_NAME",
    "ACCESS_TOKEN_SECRET",
    "ENCRYPTION_KEYS",
    "HMAC_KEYS",
    "STORAGE_BACKEND",
    "STORAGE_LOCAL_DIR",
    "S3_BUCKET",
    "S3_PREFIX",
    "AWS_REGION",
]
# Fixed, obviously fake test values (never real keys).
FERNET_KEY = "A" * 43 + "="  # 32 zero-ish bytes, url-safe base64
HMAC_KEY = "QkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkJCQkI="  # 32 bytes of "B"


def _without_db_keys(monkeypatch):
    for key in DB_PRD_KEYS:
        monkeypatch.delenv(key, raising=False)


def test_settings_without_db_keys(monkeypatch):
    _without_db_keys(monkeypatch)
    settings = Settings(_env_file=None)
    assert settings.database_url is None
    assert settings.encryption_keys is None
    assert settings.node_db_name is None
    assert settings.test_node_db_name == "pyservices_test_node"
    assert settings.storage_backend == "local"
    assert settings.s3_prefix == "pyservices"
    check_settings(settings)  # nothing set, nothing to check


def test_blank_db_keys_count_as_unset(monkeypatch, tmp_path):
    _without_db_keys(monkeypatch)
    env_file = tmp_path / "custom.env"
    env_file.write_text("DATABASE_URL=\nENCRYPTION_KEYS=\nNODE_DB_NAME=\n")
    settings = Settings(_env_file=env_file)
    assert settings.database_url is None
    assert settings.encryption_keys is None
    assert settings.node_db_name is None


def test_check_settings_accepts_valid_keys(monkeypatch):
    _without_db_keys(monkeypatch)
    settings = Settings(
        _env_file=None,
        encryption_keys=f"k2:{FERNET_KEY},k1:{FERNET_KEY}",
        hmac_keys=f"h1:{HMAC_KEY}",
        node_db_name="simplyfly",
    )
    check_settings(settings)


@pytest.mark.parametrize("value", ["microsoft", "gmail", " Microsoft , gmail "])
def test_mail_providers_accepted(monkeypatch, value):
    """B112: the providers this server offers; the default is Microsoft 365 alone."""
    _without_db_keys(monkeypatch)
    check_settings(Settings(_env_file=None, mail_providers=value))
    assert Settings(_env_file=None).offered_mail_providers == ("microsoft",)
    assert Settings(_env_file=None, mail_providers="microsoft,gmail").offered_mail_providers == ("microsoft", "gmail")


@pytest.mark.parametrize("value", ["", " , ", "outlook", "microsoft,smtp"])
def test_mail_providers_malformed(monkeypatch, value):
    _without_db_keys(monkeypatch)
    with pytest.raises(ValueError, match="^MAIL_PROVIDERS is malformed$"):
        check_settings(Settings(_env_file=None, mail_providers=value))


def test_check_settings_accepts_hmac_id_of_20_characters(monkeypatch):
    _without_db_keys(monkeypatch)
    check_settings(Settings(_env_file=None, hmac_keys=f"{'h' * 19}2:{HMAC_KEY},h1:{HMAC_KEY}"))


@pytest.mark.parametrize(
    ("key", "field", "value"),
    [
        ("ENCRYPTION_KEYS", "encryption_keys", "k1:not-a-fernet-key-SECRETVALUE"),
        ("ENCRYPTION_KEYS", "encryption_keys", f"K1:{FERNET_KEY}"),  # id must be lowercase
        ("ENCRYPTION_KEYS", "encryption_keys", FERNET_KEY),  # no id
        ("ENCRYPTION_KEYS", "encryption_keys", f"k1:{FERNET_KEY},k1:{FERNET_KEY}"),  # duplicate id
        ("ENCRYPTION_KEYS", "encryption_keys", f"k1:{FERNET_KEY},"),  # empty entry
        ("HMAC_KEYS", "hmac_keys", "h1:U0VDUkVUVkFMVUU="),  # decodes to fewer than 32 bytes
        ("HMAC_KEYS", "hmac_keys", "h1:SECRETVALUE*not*base64"),
        ("HMAC_KEYS", "hmac_keys", f"h1:{HMAC_KEY},h1:{HMAC_KEY}"),  # duplicate id
        ("HMAC_KEYS", "hmac_keys", f"H1:{HMAC_KEY}"),  # id must be lowercase
        ("HMAC_KEYS", "hmac_keys", f"{'h' * 21}:{HMAC_KEY}"),  # id longer than 20 characters
        ("HMAC_KEYS", "hmac_keys", f"h-1:{HMAC_KEY}"),  # id outside [a-z0-9]
        ("HMAC_KEYS", "hmac_keys", f"h:1:{HMAC_KEY}"),  # an id containing ':' is refused
        ("NODE_DB_NAME", "node_db_name", "simplyfly; DROP TABLE SECRETVALUE"),
        ("NODE_DB_NAME", "node_db_name", "x" * 65),
    ],
)
def test_check_settings_malformed_names_key_only(monkeypatch, key, field, value):
    _without_db_keys(monkeypatch)
    settings = Settings(_env_file=None, **{field: value})
    with pytest.raises(ValueError) as excinfo:
        check_settings(settings)
    error = excinfo.value
    assert str(error) == f"{key} is malformed"
    assert error.__cause__ is None
    assert error.__context__ is None
    for part in filter(None, value.split(",")):
        secret = part.partition(":")[2] or part
        assert secret not in str(error)
        assert secret not in repr(error)


def test_settings_repr_and_validation_error_hide_secrets(monkeypatch):
    _without_db_keys(monkeypatch)
    secret = "SECRETVALUE-hunter2"
    settings = Settings(
        _env_file=None,
        database_url=f"mysql+pymysql://pyservices_app:{secret}@127.0.0.1:3306/pyservices?charset=utf8mb4",
        migration_database_url=secret,
        test_database_url=secret,
        access_token_secret=secret,
        encryption_keys=f"k1:{secret}",
        hmac_keys=f"h1:{secret}",
    )
    assert secret not in repr(settings)
    assert secret not in str(settings)

    with pytest.raises(ValidationError) as excinfo:
        Settings(_env_file=None, encryption_keys=[secret])  # wrong type on a secret field
    assert secret not in str(excinfo.value)
    assert secret not in repr(excinfo.value)


def test_get_engine_without_database_url_raises_config_missing(monkeypatch, mocker):
    _without_db_keys(monkeypatch)
    mocker.patch.object(db, "get_settings", return_value=Settings(_env_file=None))
    db.get_engine.cache_clear()
    try:
        with pytest.raises(ConfigMissing) as excinfo:
            db.get_engine()
    finally:
        db.get_engine.cache_clear()
    assert excinfo.value.args == ("DATABASE_URL",)
    assert excinfo.value.code == "config_missing"


def test_job_connection_uses_the_given_engine(mocker):
    engine = mocker.MagicMock()
    get_engine = mocker.patch.object(db, "get_engine")
    with db.job_connection(engine) as connection:
        assert connection is engine.connect.return_value.__enter__.return_value
        connection.detach.assert_called_once_with()  # out of the pool before the job uses it
    get_engine.assert_not_called()


def test_job_connection_defaults_to_get_engine(mocker):
    get_engine = mocker.patch.object(db, "get_engine")
    with db.job_connection() as connection:
        assert connection is get_engine.return_value.connect.return_value.__enter__.return_value
    get_engine.assert_called_once_with()


# --- PRD database §10.1 (B19): the pool and DbSession ---


def test_make_engine_pool_arguments(mocker):
    create_engine = mocker.patch.object(db, "create_engine", wraps=db.create_engine)
    engine = db.make_engine("mysql+pymysql://user:pw@127.0.0.1:3306/none?charset=utf8mb4")  # never connects
    engine.dispose()
    options = create_engine.call_args.kwargs
    assert {k: options[k] for k in ("pool_size", "max_overflow", "pool_timeout")} == {
        "pool_size": 10,
        "max_overflow": 10,
        "pool_timeout": 10,
    }
    assert (options["pool_pre_ping"], options["pool_recycle"]) == (True, 1800)
    assert "reset_on_return" not in options  # rollback only, never a connection reset (keeps UTC)


def test_db_session_commit_failure_is_not_answered_with_200(mocker):
    session = mocker.MagicMock()
    session.commit.side_effect = RuntimeError("commit failed")
    mocker.patch.object(db, "SessionLocal", return_value=session)
    app = FastAPI()

    @app.post("/things")
    def create_thing(session: db.DbSession) -> dict:
        return {"ok": True}

    # With the default dependency scope the commit would run after the response is sent, and this would be a 200.
    with TestClient(app, raise_server_exceptions=False) as client:
        assert client.post("/things").status_code == 500
    session.rollback.assert_called_once_with()
    session.close.assert_called_once_with()
