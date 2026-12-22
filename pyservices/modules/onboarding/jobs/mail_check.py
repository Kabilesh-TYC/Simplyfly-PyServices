"""Mail check job (PRD mail settings §8, B111): tests a mail account on request from the Settings page.

``POST /mail-accounts/{provider}/check`` sets ``check_requested_at`` on the row; this job (every tick while a row
waits, and manual runs) checks each such row and writes ``last_check_at`` / ``last_check_ok`` / ``last_check_error``,
one commit per row, so one failing account does not hold up the other.

It signs in and opens every folder to read; it **never sends an email and never changes the mailbox**:

- Gmail: SMTP (connect, STARTTLS, log in, QUIT) and IMAP (log in, EXAMINE each folder, log out).
- Microsoft 365: the token, then ``GET /users/{mailbox}/mailFolders/{folder}?$select=id`` for each folder. Sending
  cannot be proved without sending (the page says so).

``last_check_error`` is one of the fixed texts below, a folder name taken from our own list, never a server's text.
No ``lock_version`` change and no history entry (the check changes no business data).
"""

import contextlib
import imaplib
import logging
import smtplib
import ssl
from collections.abc import Callable
from urllib.parse import quote

import httpx
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.config import Settings
from pyservices.core.graph import TIMEOUT_SECONDS, GraphAuth, GraphAuthError, GraphClient, error_code, get_graph_auth
from pyservices.core.imap import ImapError, open_imap
from pyservices.core.jobs import JobContext
from pyservices.core.mail_accounts import MailAccount, choice_for
from pyservices.core.mailer import SMTP_HOST, SMTP_PORT, SMTP_TIMEOUT_SECONDS
from pyservices.core.models.core import CoreMailAccount

logger = logging.getLogger(__name__)

SUMMARY_KEYS = ("checked", "ok", "failed")
TIMEOUT = "timeout"


class CheckFailed(Exception):
    """A check step failed; the text is one of the fixed texts of §8.2."""


def has_work(session: Session) -> bool:
    return bool(session.scalar(select(exists().where(CoreMailAccount.check_requested_at.is_not(None)))))


def check_gmail(account: MailAccount) -> None:
    """SMTP sign-in, then IMAP sign-in and each folder; ``CheckFailed`` at the first failing step."""
    stage = "smtp connect"
    smtp: smtplib.SMTP | None = None
    failed: str | None = None
    try:
        smtp = smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS)
        smtp.ehlo()
        stage = "smtp tls"
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        stage = "smtp login"
        smtp.login(account.address, account.secret.get_secret_value())
        with contextlib.suppress(smtplib.SMTPException, OSError):
            smtp.quit()
    except TimeoutError:
        failed = TIMEOUT
    except (smtplib.SMTPException, OSError):
        failed = stage
    finally:
        if smtp is not None:
            with contextlib.suppress(Exception):
                smtp.close()
    if failed is not None:
        raise CheckFailed(failed)  # outside the except: no server text in the context
    stage = "imap connect"
    try:
        client = open_imap(account)
    except TimeoutError:
        failed = TIMEOUT
    except imaplib.IMAP4.error:
        failed = "imap login"
    except OSError:
        failed = stage
    if failed is not None:
        raise CheckFailed(failed)
    try:
        for folder in account.folders:
            try:
                client.examine(folder)
            except (ImapError, imaplib.IMAP4.error):
                failed = f"folder not found: {folder}"
            except TimeoutError:
                failed = TIMEOUT
            if failed is not None:
                break
    finally:
        client.close()
    if failed is not None:
        raise CheckFailed(failed)


def _graph_failure(response: httpx.Response, folder: str) -> str:
    if response.status_code == 403:
        return "no access to mailbox"
    if response.status_code == 429 or response.status_code >= 500:
        return "graph unavailable"
    if error_code(response) in ("ErrorInvalidUser", "MailboxNotEnabledForRESTAPI", "MailboxNotHostedInExchangeOnline"):
        return "mailbox not found"
    return f"folder not found: {folder}"


def check_microsoft(
    account: MailAccount, auth: GraphAuth | None = None, transport: httpx.BaseTransport | None = None
) -> None:
    """The token, then each folder; ``CheckFailed`` at the first failing step. ``auth`` and ``transport`` are for
    tests."""
    client = GraphClient(auth or get_graph_auth(account), account.address, TIMEOUT_SECONDS, transport)
    failed: str | None = None
    try:
        for folder in account.folders:
            try:
                response = client.request("GET", f"/mailFolders/{quote(folder, safe='')}", params={"$select": "id"})
            except GraphAuthError as exc:
                failed = "sign-in refused" if exc.kind == "refused" else "graph unavailable"
            except httpx.TimeoutException:
                failed = TIMEOUT
            except httpx.TransportError:
                failed = "graph unavailable"
            else:
                if not response.is_success:
                    failed = _graph_failure(response, folder)
            if failed is not None:
                break
    finally:
        client.close()
    if failed is not None:
        raise CheckFailed(failed)


Checker = Callable[[MailAccount], None]
CHECKERS: dict[str, Checker] = {"gmail": check_gmail, "microsoft": check_microsoft}


class MailCheck:
    def __init__(self, ctx: JobContext, settings: Settings, checkers: dict[str, Checker]) -> None:
        self.ctx = ctx
        self.session: Session = ctx.session
        self.settings = settings
        self.checkers = checkers
        self.summary = dict.fromkeys(SUMMARY_KEYS, 0)

    def run(self) -> None:
        ids = self.session.scalars(
            select(CoreMailAccount.id).where(CoreMailAccount.check_requested_at.is_not(None))
        ).all()
        self.session.commit()
        for account_id in ids:
            self._check(account_id)
        self.ctx.summary.update(self.summary)

    def _check(self, account_id: str) -> None:
        session = self.session
        row = session.get(CoreMailAccount, account_id, populate_existing=True)
        if row is None or row.check_requested_at is None:
            return
        provider, secret_before = row.provider, row.secret_enc
        choice = choice_for(row, self.settings, decrypt=True)  # incomplete or unreadable: its reason is the result
        session.commit()  # nothing stays locked while the servers answer
        error = choice.reason if choice.account is None else self._result(provider, choice.account)
        # Locked for the result. A secret replaced while the servers answered is checked on the next tick.
        row = session.get(CoreMailAccount, account_id, with_for_update=True, populate_existing=True)
        if row is None or row.secret_enc != secret_before:
            session.commit()
            return
        row.last_check_at = clock.utcnow()
        row.last_check_ok = error is None
        row.last_check_error = error
        row.check_requested_at = row.check_requested_by = None
        session.commit()
        self.summary["checked"] += 1
        self.summary["ok" if error is None else "failed"] += 1
        logger.info(
            "mail_check_done",
            extra={"requestId": self.ctx.run_id, "provider": provider, "ok": error is None, "error": error},
        )

    def _result(self, provider: str, account: MailAccount) -> str | None:
        """The check's error text, or None when it passed."""
        try:
            self.checkers[provider](account)
        except CheckFailed as failure:
            return str(failure)
        return None


def run(ctx: JobContext, *, settings: Settings, checkers: dict[str, Checker] | None = None) -> None:
    """The mail check job; ``checkers`` replaces the provider checks (tests)."""
    MailCheck(ctx, settings, checkers or CHECKERS).run()
