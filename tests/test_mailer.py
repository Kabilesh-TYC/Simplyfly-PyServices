"""The mailers (PRD API §24.3, B9): one SMTP attempt with the step-by-step calls, the given Message-ID, To / Cc /
Reply-To / From / Date, a ``MailSendError`` with the stage and no server text, and QUIT after accepted data."""

import logging
import smtplib
from email import message_from_bytes
from email.policy import default as default_policy
from email.utils import parseaddr

import httpx
import pytest
from pydantic import SecretStr

from pyservices.core.config import PROJECT_ROOT, Settings
from pyservices.core.mailer import (
    FileMailer,
    MailerError,
    MailerNotConfiguredError,
    MailSendError,
    OutgoingEmail,
    SmtpMailer,
    get_mailer,
)

PASSWORD = "abcd efgh ijkl mnop"  # app-password shaped
SERVER_TEXT = b"5.1.1 <one@airport.test> secret server text"
MESSAGE_ID = "<0123456789abcdef0123456789abcdef@pyservices.simplyfly>"
EMAIL = OutgoingEmail(
    to=["one@airport.test", "two@Example.test"],
    subject="Partnering in India’s Aviation Boom",
    html="<!DOCTYPE html><html><body><p>Hello ’ world</p></body></html>",
    message_id=MESSAGE_ID,
    reply_to="reply@simplyfly.test",
)
WITH_CC_AND_TEXT = OutgoingEmail(
    to=["one@airport.test"],
    cc=["cc@airport.test"],
    subject="Subject",
    html="<p>Hello</p>",
    text="Hello",
    message_id=MESSAGE_ID,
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
    )
    return SmtpMailer(**{**values, **overrides})


def assert_headers(msg):
    assert parseaddr(msg["From"]) == ("SIMPLYFLY.AERO", "sender@simplyfly.test")
    assert msg["To"] == "one@airport.test, two@Example.test"
    assert msg["Cc"] is None
    assert msg["Subject"] == EMAIL.subject
    assert msg["Reply-To"] == "reply@simplyfly.test"
    assert msg["Date"]
    assert msg["Message-ID"] == MESSAGE_ID  # exactly the given value
    assert msg["Content-Type"] == 'text/html; charset="utf-8"'
    assert not msg.is_multipart()  # no text part given: HTML only
    assert msg.get_content().rstrip("\r\n") == EMAIL.html  # .eml files use CRLF line endings


def send_failure(email: OutgoingEmail = EMAIL) -> MailSendError:
    with pytest.raises(MailSendError) as info:
        smtp_mailer().send(email)
    return info.value


def test_smtp_send_happy_path(fake_smtp, caplog):
    with caplog.at_level(logging.DEBUG):
        message_id = smtp_mailer().send(EMAIL)

    [conn] = fake_smtp.instances
    assert (conn.host, conn.port, conn.timeout) == ("smtp.gmail.com", 587, 7)
    assert conn.calls == ["ehlo", "starttls", "ehlo", "login", "mail", "rcpt", "rcpt", "data", "quit", "close"]
    assert conn.login_args == ("sender@simplyfly.test", PASSWORD)
    assert conn.mail_from == "sender@simplyfly.test"
    assert conn.rcpt_to == ["one@airport.test", "two@Example.test"]
    [msg] = conn.sent
    assert_headers(msg)
    assert message_id == MESSAGE_ID

    [record] = [r for r in caplog.records if r.name == "pyservices.core.mailer"]
    assert record.levelno == logging.INFO
    assert record.message_id == MESSAGE_ID
    assert record.recipient_count == 2
    assert record.recipient_domains == ["airport.test", "example.test"]
    assert "one@airport.test" not in caplog.text
    assert PASSWORD not in caplog.text
    assert "Hello" not in caplog.text  # no HTML body in logs


def test_cc_and_text_part(fake_smtp):
    smtp_mailer().send(WITH_CC_AND_TEXT)
    [conn] = fake_smtp.instances
    assert conn.rcpt_to == ["one@airport.test", "cc@airport.test"]  # Cc addresses are recipients too
    [msg] = conn.sent
    assert msg["To"] == "one@airport.test" and msg["Cc"] == "cc@airport.test"
    assert msg.get_content_type() == "multipart/alternative"
    plain, html = msg.iter_parts()
    assert plain.get_content_type() == "text/plain" and plain.get_content().rstrip("\r\n") == "Hello"
    assert html.get_content_type() == "text/html" and html.get_content().rstrip("\r\n") == "<p>Hello</p>"


def test_from_address_overrides_username(fake_smtp):
    smtp_mailer(from_address="desk@simplyfly.test").send(EMAIL)
    [msg] = fake_smtp.instances[0].sent
    assert parseaddr(msg["From"]) == ("SIMPLYFLY.AERO", "desk@simplyfly.test")


def test_one_attempt_only(fake_smtp):
    fake_smtp.errors["data"] = smtplib.SMTPServerDisconnected("gone")
    send_failure()
    assert len(fake_smtp.instances) == 1  # no internal retry (the sender job retries, §23.3)


@pytest.mark.parametrize(
    ("call", "error", "stage", "code", "temporary"),
    [
        ("connect", ConnectionRefusedError("refused"), "connect", None, True),
        ("connect", smtplib.SMTPConnectError(421, SERVER_TEXT), "connect", 421, True),
        ("connect", TimeoutError("timed out"), "connect", None, True),
        ("starttls", smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server."), "tls", None, False),
        ("starttls", smtplib.SMTPResponseException(454, SERVER_TEXT), "tls", 454, True),
        ("login", smtplib.SMTPAuthenticationError(535, SERVER_TEXT), "login", 535, False),
        ("login", smtplib.SMTPServerDisconnected("lost"), "login", None, True),
        ("mail", smtplib.SMTPServerDisconnected("lost"), "mail_from", None, True),
        ("rcpt", TimeoutError("timed out"), "rcpt", None, True),
        ("data", smtplib.SMTPDataError(451, SERVER_TEXT), "data", 451, True),
        ("data", smtplib.SMTPDataError(554, SERVER_TEXT), "data", 554, False),
        ("data", smtplib.SMTPServerDisconnected("lost"), "data", None, True),
        ("data", TimeoutError("timed out"), "data", None, True),
    ],
)
def test_failure_stage_and_kind(fake_smtp, caplog, call, error, stage, code, temporary):
    fake_smtp.errors[call] = error
    with caplog.at_level(logging.DEBUG):
        failure = send_failure()
    assert (failure.stage, failure.code, failure.temporary) == (stage, code, temporary)
    assert failure.error_class == type(error).__name__
    assert failure.__context__ is None and failure.__cause__ is None  # nothing chains the server's exception
    for text in (str(failure), caplog.text):
        assert "secret server text" not in text and "one@airport.test" not in text and PASSWORD not in text
    if call != "connect":  # a connection that was made is closed
        assert fake_smtp.instances[0].calls[-1] == "close"


@pytest.mark.parametrize(
    ("reply", "stage", "code", "temporary"),
    [
        ({"mail": 451}, "mail_from", 451, True),
        ({"mail": 550}, "mail_from", 550, False),
        ({"rcpt": 450}, "rcpt", 450, True),
        ({"rcpt": 550}, "rcpt", 550, False),
        ({"rcpt": {"one@airport.test": 450, "two@Example.test": 550}}, "rcpt", 450, False),
        ({"data": 421}, "data", 421, True),
        ({"data": 554}, "data", 554, False),
    ],
)
def test_refusal_reply_codes(fake_smtp, reply, stage, code, temporary):
    fake_smtp.replies.update(reply)
    failure = send_failure()
    assert (failure.stage, failure.code, failure.temporary) == (stage, code, temporary)
    assert "data" not in fake_smtp.instances[0].calls or stage == "data"  # nothing sent after a refusal


def test_one_refused_recipient_still_sends(fake_smtp):
    fake_smtp.replies["rcpt"] = {"two@Example.test": 550}
    assert smtp_mailer().send(EMAIL) == MESSAGE_ID
    assert len(fake_smtp.instances[0].sent) == 1


def test_quit_failure_after_accepted_data_is_success(fake_smtp):
    fake_smtp.errors["quit"] = smtplib.SMTPServerDisconnected("lost")
    assert smtp_mailer().send(EMAIL) == MESSAGE_ID
    assert fake_smtp.instances[0].calls[-2:] == ["quit", "close"]


def test_mail_send_error_is_a_mailer_error():
    error = MailSendError("rcpt", 450, True, "SMTPRecipientsRefused")
    assert isinstance(error, MailerError)
    assert str(error) == "send rcpt failed (temporary, code 450, SMTPRecipientsRefused)"


@pytest.mark.parametrize(
    "overrides", [{"username": None}, {"password": None}, {"password": SecretStr("")}], ids=["user", "pw", "blank"]
)
def test_smtp_without_credentials_raises_before_connecting(fake_smtp, overrides):
    with pytest.raises(MailerNotConfiguredError, match="SMTP_USERNAME and SMTP_PASSWORD"):
        smtp_mailer(**overrides).send(EMAIL)
    assert fake_smtp.instances == []


def test_file_mailer_writes_parseable_eml(tmp_path):
    mailer = FileMailer(directory=tmp_path / "mail", from_address="sender@simplyfly.test")
    message_id = mailer.send(EMAIL)

    assert message_id == MESSAGE_ID
    path = mailer.path_for(message_id)
    assert path.parent == tmp_path / "mail" and path.suffix == ".eml"
    msg = message_from_bytes(path.read_bytes(), policy=default_policy)
    assert_headers(msg)


def test_file_mailer_cc_and_text(tmp_path):
    mailer = FileMailer(directory=tmp_path / "mail")
    mailer.send(WITH_CC_AND_TEXT)
    msg = message_from_bytes(mailer.path_for(MESSAGE_ID).read_bytes(), policy=default_policy)
    assert (msg["To"], msg["Cc"], msg["Message-ID"]) == ("one@airport.test", "cc@airport.test", MESSAGE_ID)
    assert msg.get_content_type() == "multipart/alternative"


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


def test_outgoing_email_needs_a_recipient_and_a_message_id():
    with pytest.raises(ValueError):
        OutgoingEmail(to=[], subject="s", html="<p>x</p>", message_id=MESSAGE_ID)
    with pytest.raises(ValueError):
        OutgoingEmail(to=["a@example.com"], subject="s", html="<p>x</p>", message_id="")


def test_the_safety_net_blocks_real_http_requests() -> None:
    """Microsoft Graph (B108) is reached with httpx: a real request fails the test; a mock transport still works."""
    with pytest.raises(AssertionError, match="must not make real HTTP requests"):
        httpx.get("https://graph.microsoft.com/v1.0/")
    mocked = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(204)))
    assert mocked.get("https://graph.microsoft.com/v1.0/").status_code == 204
