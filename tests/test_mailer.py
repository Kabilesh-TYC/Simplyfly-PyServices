import logging
import smtplib
from email import message_from_bytes
from email.policy import default as default_policy
from email.utils import parseaddr

import pytest
from pydantic import SecretStr

from pyservices.core.config import PROJECT_ROOT, Settings
from pyservices.core.mailer import FileMailer, MailerError, OutgoingEmail, SmtpMailer, get_mailer

PASSWORD = "abcd efgh ijkl mnop"  # app-password shaped
EMAIL = OutgoingEmail(
    to=["one@airport.test", "two@Example.test"],
    subject="Partnering in India’s Aviation Boom",
    html="<!DOCTYPE html><html><body><p>Hello ’ world</p></body></html>",
    reply_to="reply@simplyfly.test",
)


def smtp_mailer(**overrides) -> SmtpMailer:
    values = dict(
        host="smtp.gmail.com",
        port=587,
        username="sender@simplyfly.test",
        password=SecretStr(PASSWORD),
        from_name="SIMPLYFLY.AERO",
        from_address=None,
        timeout=7,
        retry_delay=0,
    )
    return SmtpMailer(**{**values, **overrides})


def assert_headers(msg):
    assert parseaddr(msg["From"]) == ("SIMPLYFLY.AERO", "sender@simplyfly.test")
    assert msg["To"] == "one@airport.test, two@Example.test"
    assert msg["Subject"] == EMAIL.subject
    assert msg["Reply-To"] == "reply@simplyfly.test"
    assert msg["Date"]
    assert msg["Message-ID"].startswith("<") and msg["Message-ID"].endswith("@simplyfly.test>")
    assert msg["Content-Type"] == 'text/html; charset="utf-8"'
    assert not msg.is_multipart()  # HTML only
    assert msg.get_content().rstrip("\r\n") == EMAIL.html  # .eml files use CRLF line endings


def test_smtp_send_happy_path(fake_smtp, caplog):
    with caplog.at_level(logging.DEBUG):
        message_id = smtp_mailer().send(EMAIL)

    [conn] = fake_smtp.instances
    assert (conn.host, conn.port, conn.timeout) == ("smtp.gmail.com", 587, 7)
    assert conn.calls.index("starttls") < conn.calls.index("login") < conn.calls.index("send_message")
    assert conn.calls[-2:] == ["quit", "close"]
    assert conn.login_args == ("sender@simplyfly.test", PASSWORD)
    [msg] = conn.sent
    assert_headers(msg)
    assert msg["Message-ID"] == message_id

    [record] = [r for r in caplog.records if r.name == "pyservices.core.mailer"]
    assert record.levelno == logging.INFO
    assert record.message_id == message_id
    assert record.recipient_count == 2
    assert record.recipient_domains == ["airport.test", "example.test"]
    assert "one@airport.test" not in caplog.text
    assert PASSWORD not in caplog.text
    assert "Hello" not in caplog.text  # no HTML body in logs


def test_from_address_overrides_username(fake_smtp):
    smtp_mailer(from_address="desk@simplyfly.test").send(EMAIL)
    [msg] = fake_smtp.instances[0].sent
    assert parseaddr(msg["From"]) == ("SIMPLYFLY.AERO", "desk@simplyfly.test")


def test_retries_once_on_disconnect(fake_smtp, caplog):
    fake_smtp.script = [smtplib.SMTPServerDisconnected("gone")]
    with caplog.at_level(logging.DEBUG):
        message_id = smtp_mailer().send(EMAIL)

    first, second = fake_smtp.instances
    assert "close" in first.calls and not first.sent
    assert [m["Message-ID"] for m in second.sent] == [message_id]  # same message, same Message-ID
    assert PASSWORD not in caplog.text


def test_retries_once_on_4xx_then_gives_up(fake_smtp):
    fake_smtp.script = [smtplib.SMTPDataError(421, b"try later"), smtplib.SMTPDataError(421, b"try later")]
    with pytest.raises(MailerError, match="SMTPDataError"):
        smtp_mailer().send(EMAIL)
    assert len(fake_smtp.instances) == 2


def test_no_retry_on_5xx(fake_smtp):
    fake_smtp.script = [smtplib.SMTPDataError(550, b"rejected")]
    with pytest.raises(MailerError):
        smtp_mailer().send(EMAIL)
    assert len(fake_smtp.instances) == 1


def test_auth_error_not_retried_and_explained(fake_smtp, caplog):
    fake_smtp.login_error = smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
    with caplog.at_level(logging.DEBUG), pytest.raises(MailerError, match="app password") as info:
        smtp_mailer().send(EMAIL)

    assert "2-Step Verification" in str(info.value)
    assert len(fake_smtp.instances) == 1
    assert fake_smtp.instances[0].calls[-1] == "close"
    assert PASSWORD not in caplog.text
    assert PASSWORD not in str(info.value)


def test_connection_closed_when_send_fails(fake_smtp):
    fake_smtp.script = [smtplib.SMTPDataError(554, b"nope")]
    with pytest.raises(MailerError):
        smtp_mailer().send(EMAIL)
    assert fake_smtp.instances[0].calls[-1] == "close"


@pytest.mark.parametrize(
    "overrides", [{"username": None}, {"password": None}, {"password": SecretStr("")}], ids=["user", "pw", "blank"]
)
def test_smtp_without_credentials_raises_before_connecting(fake_smtp, overrides):
    with pytest.raises(MailerError, match="SMTP_USERNAME and SMTP_PASSWORD"):
        smtp_mailer(**overrides).send(EMAIL)
    assert fake_smtp.instances == []


def test_file_mailer_writes_parseable_eml(tmp_path):
    mailer = FileMailer(directory=tmp_path / "mail", from_address="sender@simplyfly.test")
    message_id = mailer.send(EMAIL)

    path = mailer.path_for(message_id)
    assert path.parent == tmp_path / "mail" and path.suffix == ".eml"
    msg = message_from_bytes(path.read_bytes(), policy=default_policy)
    assert_headers(msg)
    assert msg["Message-ID"] == message_id


def _settings(**values) -> Settings:
    return Settings(_env_file=None, **values)


def test_get_mailer_defaults_to_file():
    settings = _settings()
    mailer = get_mailer(settings)
    assert isinstance(mailer, FileMailer)
    assert mailer.directory == PROJECT_ROOT / "out" / "mail"
    assert mailer.from_name == "SIMPLYFLY.AERO"


def test_get_mailer_smtp(fake_smtp):
    settings = _settings(
        mail_backend="smtp", smtp_username="sender@simplyfly.test", smtp_password=PASSWORD, smtp_timeout_seconds=7
    )
    mailer = get_mailer(settings)
    assert isinstance(mailer, SmtpMailer)
    assert (mailer.host, mailer.port, mailer.timeout) == ("smtp.gmail.com", 587, 7)
    assert mailer.from_address == "sender@simplyfly.test"  # MAIL_FROM_ADDRESS defaults to SMTP_USERNAME
    assert PASSWORD not in repr(mailer) and PASSWORD not in repr(settings)


def test_smtp_backend_without_credentials_starts_but_fails_on_send(fake_smtp):
    # Blank values, as copied from .env.example, count as unset.
    mailer = get_mailer(_settings(mail_backend="smtp", smtp_username="", smtp_password=""))
    with pytest.raises(MailerError, match="SMTP_USERNAME and SMTP_PASSWORD"):
        mailer.send(EMAIL)
    assert fake_smtp.instances == []


def test_outgoing_email_needs_a_recipient():
    with pytest.raises(ValueError):
        OutgoingEmail(to=[], subject="s", html="<p>x</p>")
