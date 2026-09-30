import smtplib

import pytest


class _NoNetworkSMTP:
    def __init__(self, *args, **kwargs):
        raise AssertionError("tests must not open real SMTP connections; monkeypatch smtplib.SMTP with a fake")


@pytest.fixture(autouse=True)
def _block_smtp(monkeypatch):
    """Safety net: any test that reaches smtplib.SMTP without its own fake fails instead of sending."""
    monkeypatch.setattr(smtplib, "SMTP", _NoNetworkSMTP)


class FakeSMTP:
    """Stands in for smtplib.SMTP. `script` holds exceptions to raise from send_message, one per connection."""

    instances: list["FakeSMTP"] = []
    script: list[BaseException | None] = []
    login_error: BaseException | None = None

    def __init__(self, host, port, timeout=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[str] = []
        self.sent = []
        self.login_args = None
        FakeSMTP.instances.append(self)

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        assert context is not None
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append("login")
        self.login_args = (user, password)
        if FakeSMTP.login_error:
            raise FakeSMTP.login_error

    def send_message(self, msg):
        self.calls.append("send_message")
        error = FakeSMTP.script.pop(0) if FakeSMTP.script else None
        if error:
            raise error
        self.sent.append(msg)

    def quit(self):
        self.calls.append("quit")

    def close(self):
        self.calls.append("close")


@pytest.fixture
def fake_smtp(monkeypatch):
    FakeSMTP.instances, FakeSMTP.script, FakeSMTP.login_error = [], [], None
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return FakeSMTP
