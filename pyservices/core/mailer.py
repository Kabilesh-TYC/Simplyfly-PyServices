"""Outgoing mail: an SMTP sender (Gmail) and a file writer for previews and tests.

Pick one with ``get_mailer(settings)`` based on ``MAIL_BACKEND``. The default is ``file``, so nothing
is sent unless ``MAIL_BACKEND=smtp`` is set explicitly.

Logging rule: log recipients as a count and domains only, and never the password or the HTML body.
"""

import contextlib
import logging
import re
import smtplib
import ssl
import time
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path
from typing import Protocol

from pydantic import SecretStr

from pyservices.core.config import Settings

logger = logging.getLogger(__name__)

AUTH_HELP = (
    "SMTP authentication failed. Gmail needs an app password, not the normal account password: turn on "
    "2-Step Verification, then create one under Google Account → Security → 2-Step Verification → "
    "App passwords, and put it in SMTP_PASSWORD."
)
FILE_BACKEND_FROM = "no-reply@localhost"


class MailerError(Exception):
    """Sending failed. The message is safe to show to a user (it contains no secrets)."""


class MailerNotConfiguredError(MailerError):
    """The selected backend is missing required settings (e.g. SMTP credentials)."""


@dataclass(frozen=True)
class OutgoingEmail:
    to: list[str]
    subject: str
    html: str
    reply_to: str | None = None

    def __post_init__(self) -> None:
        if not self.to:
            raise ValueError("OutgoingEmail needs at least one recipient")


class Mailer(Protocol):
    def send(self, email: OutgoingEmail) -> str:
        """Send ``email`` and return its Message-ID."""
        ...


def build_message(email: OutgoingEmail, from_name: str, from_address: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((from_name, from_address))
    msg["To"] = ", ".join(email.to)
    msg["Subject"] = email.subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=from_address.rpartition("@")[2] or None)
    if email.reply_to:
        msg["Reply-To"] = email.reply_to
    # HTML only, as decided. Quoted-printable keeps the long lines of inlined HTML under SMTP's line limit.
    msg.set_content(email.html, subtype="html", charset="utf-8", cte="quoted-printable")
    return msg


def _recipient_summary(to: list[str]) -> dict[str, object]:
    return {
        "recipient_count": len(to),
        "recipient_domains": sorted({addr.rpartition("@")[2].lower() for addr in to}),
    }


def _is_transient(exc: BaseException) -> bool:
    if isinstance(exc, smtplib.SMTPAuthenticationError):
        return False
    if isinstance(exc, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError, TimeoutError)):
        return True
    if isinstance(exc, smtplib.SMTPResponseException):
        return 400 <= exc.smtp_code < 500
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return bool(exc.recipients) and all(400 <= code < 500 for code, _ in exc.recipients.values())
    return False


@dataclass
class SmtpMailer:
    host: str
    port: int
    username: str | None
    password: SecretStr | None = field(repr=False)
    from_name: str
    from_address: str | None
    timeout: float = 20
    retry_delay: float = 2.0

    def send(self, email: OutgoingEmail) -> str:
        if not self.username or not self.password or not self.password.get_secret_value():
            raise MailerNotConfiguredError(
                "MAIL_BACKEND=smtp needs SMTP_USERNAME and SMTP_PASSWORD (a Gmail app password)."
            )
        from_address = self.from_address or self.username
        msg = build_message(email, self.from_name, from_address)

        for attempt in (1, 2):
            try:
                self._deliver(msg)
                break
            except smtplib.SMTPAuthenticationError as exc:
                raise MailerError(AUTH_HELP) from exc
            except (smtplib.SMTPException, OSError) as exc:
                if attempt == 1 and _is_transient(exc):
                    logger.warning(
                        "SMTP send failed (%s), retrying once", type(exc).__name__, extra={"error": type(exc).__name__}
                    )
                    time.sleep(self.retry_delay)
                    continue
                raise MailerError(f"Sending via {self.host}:{self.port} failed: {type(exc).__name__}: {exc}") from exc

        logger.info(
            "sent email %s to %d recipient(s)",
            msg["Message-ID"],
            len(email.to),
            extra={"subject": email.subject, "message_id": msg["Message-ID"], **_recipient_summary(email.to)},
        )
        return msg["Message-ID"]

    def _deliver(self, msg: EmailMessage) -> None:
        smtp = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
        try:
            smtp.ehlo()
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            smtp.login(self.username, self.password.get_secret_value())
            smtp.send_message(msg)
            # The message is accepted at this point; a failing QUIT must not trigger a (duplicate) retry.
            with contextlib.suppress(smtplib.SMTPException, OSError):
                smtp.quit()
        finally:
            smtp.close()


@dataclass
class FileMailer:
    """Writes each message as ``<directory>/<message-id>.eml`` instead of sending it."""

    directory: Path = Path("out/mail")
    from_name: str = "SIMPLYFLY.AERO"
    from_address: str | None = None

    def path_for(self, message_id: str) -> Path:
        return self.directory / (re.sub(r"[^A-Za-z0-9._-]", "_", message_id.strip("<>")) + ".eml")

    def send(self, email: OutgoingEmail) -> str:
        msg = build_message(email, self.from_name, self.from_address or FILE_BACKEND_FROM)
        message_id = msg["Message-ID"]
        path = self.path_for(message_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(msg.as_bytes(policy=SMTP_POLICY))
        logger.info(
            "wrote email %s to %s",
            message_id,
            path,
            extra={
                "subject": email.subject,
                "message_id": message_id,
                "path": str(path),
                **_recipient_summary(email.to),
            },
        )
        return message_id


def get_mailer(settings: Settings) -> SmtpMailer | FileMailer:
    if settings.mail_backend == "smtp":
        return SmtpMailer(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password,
            from_name=settings.mail_from_name,
            from_address=settings.sender_address,
            timeout=settings.smtp_timeout_seconds,
        )
    return FileMailer(
        directory=settings.mail_file_dir, from_name=settings.mail_from_name, from_address=settings.sender_address
    )
