"""Inbox reader job (PRD API §23.4, B10): fetch phase (steps 1-6) and processing phase (step 7, §23.5).

Fetch phase (manual runs, or a folder is due per ``has_work``), per folder of the account in use (B111:
``core.mail_accounts``; nothing is read when mail is written to files or not set up), through an ``InboxSource``
(``core.inbox``, B108; IMAP: ``core.imap.ImapSource``, which holds steps 2-3's UIDVALIDITY / UID rules):

1. its ``onboarding_inbox_state`` row (``mailbox`` = the account's address), created on first use;
2-3. the new messages after the folder's bookmark ``read_cursor`` (NULL → the last 30 days), at most 500 per folder
   per run;
4. headers; not relevant, or ``Message-ID`` already stored → only advance;
5. relevant: the whole message (over 25 MiB → stored without raw file and bodies, ``processing_error='too large'``),
   stored with its matching result, one transaction per message, then the bookmark moves past it. One bad message
   never blocks the folder (any error of that message is logged and skipped, B33); only an outage
   (``InboxUnavailable``, ``OSError``, ``OperationalError``, ``InterfaceError``) stops the folder **without**
   advancing;
6. folder done / folder error on ``onboarding_inbox_state`` (the error is the original exception's class name).

Processing phase (every run): up to 50 matched forward requests in ``received``, oldest first →
``services.forwarding`` (B66), one transaction each; then up to 50 matched replies in ``received``, oldest first →
§23.5, one transaction each (two around an AI call, B42).

Logs carry the folder, the source's message reference and exception class names only — never an address, a header,
a body or the password.
"""

import logging
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.message import Message
from email.parser import BytesParser
from email.policy import default as default_policy
from email.utils import getaddresses, parsedate_to_datetime
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.orm import Session

from pyservices.core import ai, clock, crypto
from pyservices.core.config import Settings
from pyservices.core.crypto import LIMIT_BODY
from pyservices.core.ids import new_id
from pyservices.core.inbox import OVER_SIZE, InboxSource, InboxUnavailable, NewMessage, get_inbox_source
from pyservices.core.jobs import JobContext
from pyservices.core.mail_accounts import MailAccount, MailChoice, current_choice
from pyservices.core.storage import SIZE_LIMITS, FileService, get_blob_store, sniff_content_type
from pyservices.modules.onboarding.jobs import matching, parsing
from pyservices.modules.onboarding.models import (
    OnboardingAttachment,
    OnboardingInboundEmail,
    OnboardingInboxState,
)
from pyservices.modules.onboarding.services import forwarding
from pyservices.modules.onboarding.services.mailing import load_settings
from pyservices.modules.onboarding.settings import OnboardingSettings, get_onboarding_settings

logger = logging.getLogger(__name__)

MODULE = "onboarding"
MAX_MESSAGES = 500  # per folder per run
MAX_MESSAGE_BYTES = SIZE_LIMITS["raw_email"]  # 25 MiB
MAX_ATTACHMENT_BYTES = SIZE_LIMITS["attachment"]  # 5 MiB
MAX_ATTACHMENTS = 20
ATTACHMENT_TYPES = ("application/pdf", "image/png", "image/jpeg")
RETENTION = timedelta(days=180)
PROCESS_BATCH = 50
TOO_LARGE = "too large"
BODY_CUT = "body cut to 5 MiB"
MISSING_FROM = "(missing)"
FROM_MAX, FROM_NAME_MAX, SUBJECT_MAX, ID_MAX = 254, 200, 1000, 255
FILENAME_MAX = 255
# B10 / B33: the outage errors stop the folder without advancing; every other error while handling one message
# (headers, relevance, body, attachments, storing, a NO / BAD or imaplib.IMAP4.error answer to its FETCH, library bugs)
# is that message's error: rolled back, logged, skipped. Each source maps its own outages to InboxUnavailable (B108).
OUTAGE_ERRORS = (InboxUnavailable, OSError, OperationalError, InterfaceError)
SUMMARY_KEYS = (
    "foldersChecked",
    "foldersFailed",
    "messagesStored",
    "messagesSkipped",
    "messagesFailed",
    "bounces",
    "repliesProcessed",
    "answerSetsCreated",
    "noAnswersFound",
    "repliesFailed",
    "forwardRequests",
    "forwardRequestsForwarded",
    "forwardRequestsFailed",
)

Connect = Callable[[MailAccount], InboxSource]


def error_name(exc: BaseException) -> str:
    """The class name recorded on the folder and logged: an outage's original class (``abort``, ``TimeoutError``)."""
    return exc.error_class if isinstance(exc, InboxUnavailable) else type(exc).__name__


# --- has_work (§23.1) and the fetch decision -------------------------------------------------------------------------


def fetch_due(session: Session, choice: MailChoice, settings: Mapping[str, Any], now: datetime) -> bool:
    """A folder of the account in use has no state row yet (B10), or its ``last_checked_at`` is NULL or older than
    ``inbox.check_interval_minutes``. Never when nothing is read (files, not set up)."""
    mailbox = choice.mailbox
    if mailbox is None:
        return False
    rows = {
        row.folder: row
        for row in session.scalars(select(OnboardingInboxState).where(OnboardingInboxState.mailbox == mailbox))
    }
    cutoff = now - timedelta(minutes=settings["inbox.check_interval_minutes"])
    for folder in choice.folders:
        row = rows.get(folder)
        if row is None or row.last_checked_at is None or row.last_checked_at < cutoff:
            return True
    return False


def replies_waiting(session: Session) -> bool:
    """A matched ``reply`` or (B66) ``forward_request`` with ``processing_status='received'`` exists."""
    return bool(
        session.scalar(
            select(
                exists().where(
                    OnboardingInboundEmail.kind.in_(("reply", forwarding.REQUEST_KIND)),
                    OnboardingInboundEmail.match_status == "matched",
                    OnboardingInboundEmail.processing_status == "received",
                )
            )
        )
    )


def has_work(session: Session, *, settings: Settings) -> bool:
    """§23.1 ``inbox_reader`` row; the mailbox and folders of the account in use (B111)."""
    choice = current_choice(session, settings, decrypt=False)
    return fetch_due(session, choice, load_settings(session), clock.utcnow()) or replies_waiting(session)


# --- Message values (§23.4 step 5, DB §8.8) --------------------------------------------------------------------------


def clean_message_id(message: Message) -> str:
    value = (matching.header_text(message, "Message-ID") or "").strip()
    if not value or not value.isascii() or len(value) > ID_MAX:
        return f"<missing-{uuid.uuid4().hex}@pyservices.local>"
    return value


def clean_in_reply_to(message: Message) -> str | None:
    value = (matching.header_text(message, "In-Reply-To") or "").strip()
    return value if value and value.isascii() and len(value) <= ID_MAX else None


def sender(message: Message) -> tuple[str, str | None]:
    """``(from_address, from_name)``: missing or unparseable → ``(missing)``; cut to 254 / 200 characters."""
    pairs = getaddresses(matching.header_values(message, "From"))
    name, address = pairs[0] if pairs else ("", "")
    address = address.strip()
    if "@" not in address:
        address = MISSING_FROM
    return address[:FROM_MAX], (name.strip()[:FROM_NAME_MAX] or None)


def addresses(message: Message, name: str) -> list[str]:
    return [address for _, address in getaddresses(matching.header_values(message, name)) if address]


def received_at(message: Message, now: datetime) -> datetime:
    """From ``Date`` (UTC); now when it is missing or unreadable."""
    value = matching.header_text(message, "Date")
    try:
        parsed = parsedate_to_datetime(value) if value else None
    except (TypeError, ValueError, IndexError):
        parsed = None
    if parsed is None:
        return now
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _text(part: Message) -> str:
    try:
        return part.get_content()
    except (LookupError, UnicodeError):  # an unknown charset: the bytes as UTF-8
        return (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")


def bodies(message: Message) -> tuple[str | None, str | None]:
    """The first ``text/plain`` and the first ``text/html`` part that are not attachments."""
    text = html = None
    for part in message.walk():
        if part.is_multipart() or part.is_attachment():
            continue
        content_type = part.get_content_type()
        if content_type == "text/plain" and text is None:
            text = _text(part)
        elif content_type == "text/html" and html is None:
            html = _text(part)
    return text, html


def _cut(value: str | None) -> tuple[str | None, bool]:
    """At most 5 MiB of UTF-8 (``LIMIT_BODY``); True when cut."""
    if value is None:
        return None, False
    data = value.encode("utf-8")
    if len(data) <= LIMIT_BODY:
        return value, False
    return data[:LIMIT_BODY].decode("utf-8", errors="ignore"), True


@dataclass(frozen=True)
class AttachmentPart:
    filename: str
    data: bytes


def attachment_parts(message: Message) -> list[AttachmentPart]:
    """Parts that are attachments (or carry a filename), in order."""
    found = []
    for part in message.walk():
        if part.is_multipart() or part.get_content_type() == "message/delivery-status":
            continue
        filename = part.get_filename()
        if not part.is_attachment() and filename is None:
            continue
        payload = part.get_payload(decode=True)
        found.append(AttachmentPart(filename=(filename or "attachment")[:FILENAME_MAX], data=payload or b""))
    return found


# --- The job ---------------------------------------------------------------------------------------------------------


class InboxReader:
    """One run of the inbox reader job."""

    def __init__(
        self,
        ctx: JobContext,
        settings: Settings,
        connect: Connect,
        ai_provider: ai.ProviderFactory,
        company: OnboardingSettings | None = None,
    ) -> None:
        self.ctx = ctx
        self.company = company  # B66: the company values of forward emails (None: read when first needed)
        self.ai_provider = ai_provider
        self.session = ctx.session
        self.app_settings = settings
        self.connect = connect
        self.choice = MailChoice("not_set_up")
        self.summary = dict.fromkeys(SUMMARY_KEYS, 0)
        self.settings: dict[str, Any] = {}
        self.files: FileService | None = None

    def run(self) -> None:
        session = self.session
        self.settings = load_settings(session)  # read fresh at the start of every run (§23.1)
        self.choice = current_choice(session, self.app_settings, decrypt=True)  # B111: no restart after a switch
        due = self.ctx.trigger == "manual" or fetch_due(session, self.choice, self.settings, clock.utcnow())
        session.commit()
        if due:
            self.fetch()
        self.process()
        self.ctx.summary.update(self.summary)

    # --- Fetch phase -----------------------------------------------------------------------------------------------

    def _file_service(self) -> FileService:
        if self.files is None:
            settings = self.app_settings
            prefix = settings.s3_prefix if settings.storage_backend == "s3" else ""
            self.files = FileService(
                self.session, get_blob_store(settings), crypto.get_crypto(), settings.storage_backend, prefix
            )
        return self.files

    def fetch(self) -> None:
        account = self.choice.account
        if account is None:  # mail written to files, or not set up (B111): nothing to read
            reason = self.choice.reason or "mail is written to files"
            logger.warning("inbox_not_configured", extra={"requestId": self.ctx.run_id, "reason": reason})
            return
        source: InboxSource | None = None
        connect_error = None
        try:
            source = self.connect(account)
        except Exception as exc:  # every folder records it (step 6)
            connect_error = error_name(exc)
            logger.warning("inbox_connect_failed", extra={"requestId": self.ctx.run_id, "error": connect_error})
        try:
            for folder in self.choice.folders:
                state_id = self._state(folder)
                self.summary["foldersChecked"] += 1
                if source is None:
                    self._folder_failed(state_id, connect_error)
                    continue
                try:
                    self._read_folder(source, state_id, folder)
                except Exception as exc:  # an outage: the folder stops without advancing (B10)
                    self.session.rollback()
                    error = error_name(exc)
                    logger.warning(
                        "inbox_folder_failed", extra={"requestId": self.ctx.run_id, "folder": folder, "error": error}
                    )
                    self._folder_failed(state_id, error)
                else:
                    self._folder_done(state_id)
        finally:
            if source is not None:
                source.close()

    def _state(self, folder: str) -> str:
        """Step 1: the folder's state row (created with ``read_cursor = NULL`` on first use, B10)."""
        state = self.session.scalar(
            select(OnboardingInboxState).where(
                OnboardingInboxState.mailbox == self.choice.mailbox, OnboardingInboxState.folder == folder
            )
        )
        if state is None:
            state = OnboardingInboxState(id=new_id(), mailbox=self.choice.mailbox, folder=folder)
            self.session.add(state)
        self.session.commit()
        return state.id

    def _load_state(self, state_id: str) -> OnboardingInboxState:
        return self.session.get(OnboardingInboxState, state_id, populate_existing=True)

    def _folder_done(self, state_id: str) -> None:
        now = clock.utcnow()
        state = self._load_state(state_id)
        state.last_checked_at = state.last_success_at = now
        state.consecutive_failures = 0
        state.last_error = None
        self.session.commit()

    def _folder_failed(self, state_id: str, error: str | None) -> None:
        state = self._load_state(state_id)
        state.consecutive_failures += 1
        state.last_error = error
        state.last_checked_at = clock.utcnow()
        self.session.commit()
        self.summary["foldersFailed"] += 1

    def _read_folder(self, source: InboxSource, state_id: str, folder: str) -> None:
        """Steps 2-5: each message moves the bookmark past it; the batch's end bookmark is stored last."""
        cursor = self._load_state(state_id).read_cursor
        self.session.commit()
        batch = source.new_messages(folder, cursor, MAX_MESSAGES)
        for item in batch.messages:
            self._read_message(source, state_id, folder, item)
        self._load_state(state_id).read_cursor = batch.end_cursor
        self.session.commit()

    def _read_message(self, source: InboxSource, state_id: str, folder: str, item: NewMessage) -> None:
        """Steps 4-5 for one message, in its own transaction; the bookmark advances unless the folder stops."""
        session = self.session
        try:
            outcome = self._store(source, folder, item)
        except OUTAGE_ERRORS:
            raise  # the folder stops (step 6)
        except Exception as exc:
            session.rollback()
            logger.warning(
                "inbox_message_failed",
                extra={"requestId": self.ctx.run_id, "folder": folder, "ref": item.ref, "error": type(exc).__name__},
            )
            self.summary["messagesFailed"] += 1
        else:
            self.summary["messagesStored" if outcome == "stored" else "messagesSkipped"] += 1
        self._load_state(state_id).read_cursor = item.cursor_after
        session.commit()

    def _store(self, source: InboxSource, folder: str, item: NewMessage) -> str:
        session = self.session
        header_bytes = source.fetch_headers(folder, item.ref)
        if header_bytes is None:
            return "gone"
        headers = matching.parse_headers(header_bytes)
        found = matching.relevance(session, headers)
        message_id = clean_message_id(headers)
        if not found.relevant:
            return "not relevant"
        if session.scalar(select(exists().where(OnboardingInboundEmail.message_id == message_id))):
            return "already stored"  # e.g. the same message in both folders
        now = clock.utcnow()
        fetched = source.fetch_message(folder, item.ref, MAX_MESSAGE_BYTES)
        if fetched is None:
            return "gone"
        raw: bytes | None = None
        message: Message = headers
        if fetched is not OVER_SIZE:
            raw = fetched
            message = BytesParser(policy=default_policy).parsebytes(raw)
            # Decided again on the full message: Graph's header list can lack what marks a bounce (its Content-Type).
            found = matching.relevance(session, message)
            if matching.is_foreign_bounce(session, found, message):
                return "not ours"  # B110: a bounce of someone else's email (a mailbox shared with Node)
        self._insert(
            message, raw, found, folder=folder, item=item, via=source.received_via, message_id=message_id, now=now
        )
        return "stored"

    def _insert(
        self,
        message: Message,
        raw: bytes | None,
        found: matching.Relevance,
        *,
        folder: str,
        item: NewMessage,
        via: str,
        message_id: str,
        now: datetime,
    ) -> None:
        """Step 5: the row with its matching result, the raw ``.eml``, the bodies and the attachments."""
        session = self.session
        cipher = crypto.get_crypto()
        kind = matching.classify(message, found)
        from_address, from_name = sender(message)
        arrived = received_at(message, now)
        inbound = OnboardingInboundEmail(
            id=new_id(),
            received_via=via,
            mailbox=self.choice.mailbox,
            folder=folder,
            imap_uidvalidity=item.imap_uidvalidity,
            imap_uid=item.imap_uid,
            message_id=message_id,
            in_reply_to=clean_in_reply_to(message),
            references_header=matching.header_text(message, "References"),
            kind=kind,
            from_address=from_address,
            from_name=from_name,
            to_addresses=addresses(message, "To"),
            cc_addresses=addresses(message, "Cc") or None,
            subject=(matching.header_text(message, "Subject") or "")[:SUBJECT_MAX] or None,
            received_at=arrived,
            fetched_at=now,
            content_delete_after=arrived + RETENTION,
        )
        skipped: list[dict[str, Any]] = []
        parts: list[AttachmentPart] = []
        if raw is None:  # over 25 MiB: no raw file, no bodies
            inbound.processing_error = TOO_LARGE
        else:
            raw_file = self._file_service().save(
                module=MODULE, purpose="raw_email", filename="message.eml", data=raw, delete_after=now + RETENTION
            )
            inbound.raw_file_id = raw_file.id
            text, html = bodies(message)
            text, text_cut = _cut(text)
            html, html_cut = _cut(html)
            if text is not None:
                inbound.text_body_enc = cipher.encrypt_text(text, LIMIT_BODY)
            if html is not None:
                inbound.html_body_enc = cipher.encrypt_text(html, LIMIT_BODY)
            if text is not None or html is not None:
                inbound.enc_key_id = cipher.current_key_id
            if text_cut or html_cut:
                inbound.processing_error = BODY_CUT
            parts = attachment_parts(message)[:MAX_ATTACHMENTS]

        # Matching (§23.4.2) or bounce handling (§23.4.3).
        if kind == "bounce":
            match = (
                matching.UNMATCHED
                if raw is None
                else matching.apply_bounce(
                    session, message, inbound_id=inbound.id, received_at=arrived, settings=self.settings, now=now
                )
            )
            self.summary["bounces"] += 1
        else:
            match = matching.match_reply(session, message, from_address.strip().lower())
        inbound.match_status = match.status
        inbound.matched_by = match.matched_by
        inbound.matched_airport_id = match.airport_id
        inbound.matched_email_id = match.email_id
        if kind in ("reply", forwarding.REQUEST_KIND):
            inbound.processing_status = "failed" if raw is None else "received"
        else:
            inbound.processing_status = "ignored"

        stored: list[tuple[AttachmentPart, str]] = []
        for part in parts:
            content_type = sniff_content_type(part.data, part.filename)
            if content_type not in ATTACHMENT_TYPES:
                skipped.append({"filename": part.filename, "sizeBytes": len(part.data), "reason": "type"})
            elif len(part.data) > MAX_ATTACHMENT_BYTES:
                skipped.append({"filename": part.filename, "sizeBytes": len(part.data), "reason": "size"})
            else:
                stored.append((part, content_type))
        inbound.skipped_attachments = skipped or None
        session.add(inbound)
        session.flush()
        for part, _ in stored:
            file = self._file_service().save(
                module=MODULE,
                purpose="attachment",
                filename=part.filename,
                data=part.data,
                delete_after=now + RETENTION,
            )
            session.add(
                OnboardingAttachment(
                    id=new_id(), file_id=file.id, inbound_email_id=inbound.id, source="email_attachment"
                )
            )
        session.flush()

    # --- Processing phase (step 7) ---------------------------------------------------------------------------------

    def process(self) -> None:
        self._process_forward_requests()
        session = self.session
        ids = session.scalars(
            select(OnboardingInboundEmail.id)
            .where(
                OnboardingInboundEmail.kind == "reply",
                OnboardingInboundEmail.match_status == "matched",
                OnboardingInboundEmail.processing_status == "received",
            )
            .order_by(OnboardingInboundEmail.received_at, OnboardingInboundEmail.id)
            .limit(PROCESS_BATCH)
        ).all()
        session.commit()
        for inbound_id in ids:
            try:
                outcome = self._process_one(inbound_id)
            except Exception as exc:  # §23.5: failed, processing_error = the class name
                session.rollback()
                error = type(exc).__name__
                logger.warning(
                    "reply_processing_failed",
                    extra={"requestId": self.ctx.run_id, "inbound_email_id": inbound_id, "error": error},
                )
                inbound = session.get(OnboardingInboundEmail, inbound_id, populate_existing=True)
                inbound.processing_status = "failed"
                inbound.processing_error = error
                session.commit()
                self.summary["repliesFailed"] += 1
                continue
            if outcome == "skipped":
                continue
            if outcome == "failed":  # an interrupted AI call (B42)
                self.summary["repliesFailed"] += 1
                continue
            self.summary["repliesProcessed"] += 1
            self.summary["answerSetsCreated" if outcome == "answer_set_created" else "noAnswersFound"] += 1

    def _process_forward_requests(self) -> None:
        """B66: each matched forward request in ``received``, oldest first, in its own transaction; an error →
        rollback, ``failed`` with the exception class."""
        session = self.session
        ids = session.scalars(
            select(OnboardingInboundEmail.id)
            .where(
                OnboardingInboundEmail.kind == forwarding.REQUEST_KIND,
                OnboardingInboundEmail.match_status == "matched",
                OnboardingInboundEmail.processing_status == "received",
            )
            .order_by(OnboardingInboundEmail.received_at, OnboardingInboundEmail.id)
            .limit(PROCESS_BATCH)
        ).all()
        session.commit()
        if not ids:
            return
        company = self.company or get_onboarding_settings()
        own_address = self.choice.mailbox
        for inbound_id in ids:
            try:
                outcome = forwarding.process_forward_request(
                    session, inbound_id, self.settings, company, own_address, clock.utcnow()
                )
                session.commit()
            except Exception as exc:  # the class only
                session.rollback()
                error = type(exc).__name__
                logger.warning(
                    "forward_request_failed",
                    extra={"requestId": self.ctx.run_id, "inbound_email_id": inbound_id, "error": error},
                )
                inbound = session.get(OnboardingInboundEmail, inbound_id, populate_existing=True)
                inbound.processing_status = "failed"
                inbound.processing_error = error
                session.commit()
                self.summary["forwardRequestsFailed"] += 1
                continue
            if outcome == "skipped":
                continue
            self.summary["forwardRequests"] += 1
            if outcome == "forwarded":
                self.summary["forwardRequestsForwarded"] += 1

    def _process_one(self, inbound_id: str) -> str:
        """§23.5 with B42: transaction (a); when the AI is due, (b) the call committed with the reply's
        ``ai_call_id``, then (c). Each unit is committed before the next starts."""
        session = self.session
        outcome = parsing.process_reply(session, inbound_id, self.settings, clock.utcnow())
        session.commit()
        if not isinstance(outcome, parsing.AiDue):
            return outcome
        step = parsing.request_ai(session, outcome, self.settings, self.app_settings, self.ai_provider, clock.utcnow())
        session.commit()  # the cost record survives anything that fails later in this reply (B11)
        outcome = parsing.process_reply(session, inbound_id, self.settings, clock.utcnow(), step)
        session.commit()
        return outcome


def run(
    ctx: JobContext,
    *,
    settings: Settings,
    connect: Connect = get_inbox_source,
    ai_provider: ai.ProviderFactory = ai.provider_for,
    company: OnboardingSettings | None = None,
) -> None:
    """The inbox reader job (§23.4); ``settings`` = the app settings (mailbox, storage and AI keys); ``connect``
    opens the mailbox (``core.inbox.get_inbox_source``; tests pass their own); ``ai_provider``
    builds the configured AI adapter (tests inject ``FakeAiProvider``); ``company`` = the company values of the
    forward emails (B66; default the ``ONBOARDING_*`` settings)."""
    InboxReader(ctx, settings, connect, ai_provider, company).run()
