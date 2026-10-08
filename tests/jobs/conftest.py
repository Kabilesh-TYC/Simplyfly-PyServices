"""Fixtures of the job tests (PRD API §25): jobs run with ``run_job(..., connection=…)`` on the rolled-back test
connection (DB §14.1, B16), mail goes to ``FakeMailer`` (or the file mailer under ``tmp_path``), keys are generated,
and the clock is set by each test."""

from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from typing import Any

import pytest
from api.conftest import COMPANY
from api.factory import Data
from cryptography.fernet import Fernet
from fakes import FakeMailer
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core import crypto as crypto_module
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.jobs import run_job
from pyservices.core.models.core import CoreJobRun
from pyservices.modules.onboarding.jobs import scheduler, sender

NOW = datetime(2026, 10, 7, 6, 30, tzinfo=UTC)  # Wednesday 12:00 in Asia/Kolkata, inside the default window
SENDER_ADDRESS = "desk@example.com"


class Clock:
    """``clock.utcnow`` for the test; move it by setting ``now``."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def frozen(monkeypatch: pytest.MonkeyPatch) -> Clock:
    current = Clock()
    monkeypatch.setattr(clock, "utcnow", current)
    return current


@pytest.fixture(autouse=True)
def crypto(monkeypatch: pytest.MonkeyPatch) -> Crypto:
    """A generated key for the history secrets (never a real key)."""
    cipher = Crypto([("t1", Fernet.generate_key())])
    monkeypatch.setattr(crypto_module, "get_crypto", lambda: cipher)
    return cipher


@pytest.fixture
def data(db_session: Session) -> Data:
    return Data(db_session)


@pytest.fixture
def app_settings(tmp_path) -> Settings:
    return Settings(
        _env_file=None,
        public_base_url="https://pyservices.example.com",
        mail_from_address=SENDER_ADDRESS,
        mail_file_dir=tmp_path / "mail",
    )


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


def _run(db_session: Session, job: str, fn: Callable[..., None]) -> CoreJobRun:
    db_session.flush()
    run = run_job("onboarding", job, fn, trigger="schedule", connection=db_session.connection())
    db_session.expire_all()
    return run


@pytest.fixture
def run_scheduler(db_session: Session) -> Callable[[], CoreJobRun]:
    return lambda: _run(db_session, "scheduler", partial(scheduler.run, company=COMPANY))


@pytest.fixture
def run_sender(db_session: Session, mailer: FakeMailer, app_settings: Settings) -> Callable[..., CoreJobRun]:
    def run(with_mailer: Any = None) -> CoreJobRun:
        fn = partial(sender.run, mailer=with_mailer or mailer, settings=app_settings)
        return _run(db_session, "sender", fn)

    return run
