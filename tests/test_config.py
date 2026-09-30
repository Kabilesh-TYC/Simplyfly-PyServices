import os
import subprocess
import sys
from pathlib import Path

import pyservices
from pyservices.core.config import ENV_FILE_VAR, PROJECT_ROOT, Settings, resolve_env_file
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
