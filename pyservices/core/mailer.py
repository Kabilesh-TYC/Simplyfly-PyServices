"""Outgoing mail: an SMTP sender (Gmail), a file writer for previews and tests (PRD API §24.3), and Microsoft Graph
(``core/graph.py``, B108).

Pick one with ``get_mailer(choice, settings)`` from the mail provider in use (``core.mail_accounts``, B111): Gmail →
``SmtpMailer``, Microsoft 365 → ``GraphMailer``, File (development only) → ``FileMailer``; when mail is not set up,
a mailer whose every send raises ``MailerNotConfiguredError`` (the email waits, B31).

Every message carries the caller's ``Message-ID`` exactly (B9: an email keeps one identity for its whole life).
``SmtpMailer`` makes **one** attempt with the step-by-step ``smtplib`` calls, so it knows the stage of a failure, and
raises ``MailSendError``; retries are the sender job's work (§23.3).

Logging rule: log recipients as a count and domains only, and never the password, the HTML body or an SMTP server's
text (it can hold addresses): a failure is logged with its stage, SMTP code and exception class only.
"""

import contextlib
import logging
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.message import EmailMessage
from email.policy import SMTP as SMTP_POLICY
from email.utils import formataddr, formatdate
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol

from pydantic import SecretStr

from pyservices.core.config import Settings

if TYPE_CHECKING:
    from pyservices.core.mail_accounts import MailChoice

logger = logging.getLogger(__name__)

FILE_BACKEND_FROM = "no-reply@localhost"
SMTP_HOST = "smtp.gmail.com"  # B111: Gmail only, so the server is fixed
SMTP_PORT = 587
SMTP_TIMEOUT_SECONDS = 20

SendStage = Literal["connect", "tls", "login", "mail_from", "rcpt", "data"]
_ACCEPTED_RCPT = (250, 251)


class MailerError(Exception):
    """Sending failed. The message is safe to show to a user (it contains no secrets)."""


class MailerNotConfiguredError(MailerError):
    """The selected backend is missing required settings (e.g. SMTP credentials)."""


class MailSendError(MailerError):
    """One send attempt failed (§24.3, B108). ``stage`` = where; ``code`` = the provider's answer (an SMTP reply code,
    or an HTTP status for Microsoft Graph), ``None`` when there was none (timeout, lost connection) or it cannot prove
    the email was not sent; ``temporary`` = worth trying again later, set by the mailer. The text holds these values
    and the exception class only, never the server's message, an address or a secret."""

    def __init__(self, stage: SendStage, code: int | None, temporary: bool, error_class: str) -> None:
        self.stage = stage
        self.code = code
        self.temporary = temporary
        self.error_class = error_class
        answer = "no reply code" if code is None else f"code {code}"
        kind = "temporary" if temporary else "permanent"
        super().__init__(f"send {stage} failed ({kind}, {answer}, {error_class})")


@dataclass(frozen=True)
class OutgoingEmail:
    to: list[str]
    subject: str
    html: str
    message_id: str  # used exactly as given (B9)
    reply_to: str | None = None
    cc: list[str] = field(default_factory=list)
    text: str | None = None  # the plain-text part; None = HTML only

    def __post_init__(self) -> None:
        if not self.to:
            raise ValueError("OutgoingEmail needs at least one recipient")
        if not self.message_id:
            raise ValueError("OutgoingEmail needs a Message-ID")


class Mailer(Protocol):
    def send(self, email: OutgoingEmail) -> str:
        """Send ``email`` and return its Message-ID (the given one)."""
        ...


def build_message(email: OutgoingEmail, from_name: str, from_address: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = formataddr((from_name, from_address))
    msg["To"] = ", ".join(email.to)
    if email.cc:
        msg["Cc"] = ", ".join(email.cc)
    msg["Subject"] = email.subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = email.message_id
    if email.reply_to:
        msg["Reply-To"] = email.reply_to
    # Quoted-printable keeps the long lines of inlined HTML under SMTP's line limit.
    if email.text is None:
        msg.set_content(email.html, subtype="html", charset="utf-8", cte="quoted-printable")
    else:
        msg.set_content(email.text, charset="utf-8", cte="quoted-printable")
        msg.add_alternative(email.html, subtype="html", charset="utf-8", cte="quoted-printable")
    return msg


def _recipient_summary(addresses: list[str]) -> dict[str, object]:
    return {
        "recipient_count": len(addresses),
        "recipient_domains": sorted({addr.rpartition("@")[2].lower() for addr in addresses}),
    }


def finish_send(email: OutgoingEmail, failure: MailSendError | None, failed_event: str) -> str:
    """The end of one send attempt, for every mailer: log the outcome (stage, code and class; recipients as a count and
    domains) and raise ``failure``, or return the email's Message-ID. Called outside any ``except`` block, so the
    exception carries no server text, request or response in its context."""
    summary = _recipient_summary([*email.to, *email.cc])
    if failure is not None:
        logger.warning(
            failed_event,
            extra={
                "message_id": email.message_id,
                "stage": failure.stage,
                "code": failure.code,
                "temporary": failure.temporary,
                "error": failure.error_class,
                **summary,
            },
        )
        raise failure
    logger.info(
        "sent email %s to %d recipient(s)",
        email.message_id,
        summary["recipient_count"],
        extra={"subject": email.subject, "message_id": email.message_id, **summary},
    )
    return email.message_id


def _reply_code(exc: BaseException) -> int | None:
    code = getattr(exc, "smtp_code", None) if isinstance(exc, smtplib.SMTPResponseException) else None
    return code if isinstance(code, int) and 100 <= code < 600 else None


def _is_temporary(code: int | None, exc: BaseException | None) -> bool:
    """4xx, or no reply code and a timeout / connection error."""
    if code is not None:
        return 400 <= code < 500
    if isinstance(exc, smtplib.SMTPServerDisconnected):
        return True
    # smtplib.SMTPException is an OSError too; only the socket's own errors (timeout, refused, reset, TLS) count.
    return isinstance(exc, OSError) and not isinstance(exc, smtplib.SMTPException)


def _failure(stage: SendStage, exc: BaseException) -> MailSendError:
    code = _reply_code(exc)
    return MailSendError(stage, code, _is_temporary(code, exc), type(exc).__name__)


def _refused(stage: SendStage, code: int, error_class: str) -> MailSendError:
    return MailSendError(stage, code, 400 <= code < 500, error_class)


@dataclass
class SmtpMailer:
    username: str
    password: SecretStr = field(repr=False)
    from_name: str
    host: str = SMTP_HOST
    port: int = SMTP_PORT
    timeout: float = SMTP_TIMEOUT_SECONDS

    def send(self, email: OutgoingEmail) -> str:
        from_address = self.username
        msg = build_message(email, self.from_name, from_address)
        addresses = [*email.to, *email.cc]
        failure = self._deliver(from_address, addresses, msg.as_bytes(policy=SMTP_POLICY))
        return finish_send(email, failure, "smtp_send_failed")

    def _deliver(self, from_address: str, addresses: list[str], data: bytes) -> MailSendError | None:
        """One attempt, stage by stage. Returns the failure (never raises for an SMTP or connection error)."""
        smtp: smtplib.SMTP | None = None
        stage: SendStage = "connect"
        failure: MailSendError | None = None
        try:
            smtp = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            smtp.ehlo()
            stage = "tls"
            smtp.starttls(context=ssl.create_default_context())
            smtp.ehlo()
            stage = "login"
            smtp.login(self.username, self.password.get_secret_value())
            stage = "mail_from"
            code, _ = smtp.mail(from_address)
            if code != 250:
                return _refused(stage, code, "SMTPSenderRefused")
            stage = "rcpt"
            codes = [smtp.rcpt(address)[0] for address in addresses]
            if not any(code in _ACCEPTED_RCPT for code in codes):  # all refused: nothing is sent
                temporary = all(400 <= code < 500 for code in codes)
                return MailSendError(stage, codes[0], temporary, "SMTPRecipientsRefused")
            stage = "data"
            code, _ = smtp.data(data)
            if code != 250:
                return _refused(stage, code, "SMTPDataError")
            # The message is accepted: a failing QUIT is still a success (§24.3).
            with contextlib.suppress(smtplib.SMTPException, OSError):
                smtp.quit()
        except (smtplib.SMTPException, OSError) as exc:
            failure = _failure(stage, exc)
        finally:
            if smtp is not None:
                with contextlib.suppress(Exception):
                    smtp.close()
        return failure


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
        path = self.path_for(email.message_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(msg.as_bytes(policy=SMTP_POLICY))
        logger.info(
            "wrote email %s to %s",
            email.message_id,
            path,
            extra={
                "subject": email.subject,
                "message_id": email.message_id,
                "path": str(path),
                **_recipient_summary([*email.to, *email.cc]),
            },
        )
        return email.message_id


@dataclass(frozen=True)
class NotSetUpMailer:
    """Mail is not set up (no provider in use, details missing, the secret unreadable): nothing is sent."""

    reason: str

    def send(self, email: OutgoingEmail) -> str:
        raise MailerNotConfiguredError(f"mail is not set up ({self.reason})")


def get_mailer(choice: "MailChoice", settings: Settings) -> Mailer:
    """The mailer for the provider in use (B111). ``choice`` must come from ``current_choice(..., decrypt=True)``."""
    account = choice.account
    if choice.kind == "file":
        return FileMailer(directory=settings.mail_file_dir, from_name=settings.mail_from_name)
    if account is None:
        return NotSetUpMailer(choice.reason or "not decrypted")
    if account.provider == "microsoft":
        from pyservices.core.graph import GraphMailer  # here: core.graph imports this module

        return GraphMailer(account, settings.mail_from_name)
    return SmtpMailer(username=account.address, password=account.secret, from_name=settings.mail_from_name)
