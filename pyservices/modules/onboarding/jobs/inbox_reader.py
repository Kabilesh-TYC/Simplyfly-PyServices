"""Inbox reader job (PRD API §23.4, B10): fetch phase (steps 1-6) and processing phase (step 7, §23.5).

Fetch phase (manual runs, or a folder is due per ``has_work``), per folder of ``inbox.folders``:

1. its ``onboarding_inbox_state`` row (``mailbox`` = the IMAP username), created on first use;
2. UIDVALIDITY read with EXAMINE; a stored value that differs → stored, ``last_seen_uid = NULL`` (re-read 30 days;
   stored messages are skipped by ``message_id``); a stored NULL is filled in;
3. UIDs: ``last_seen_uid`` NULL → ``UID SEARCH SINCE <today − 30 days>`` (never ``1:*``), else ``UID <last+1>:*``;
   ascending, at most 500 per folder per run;
4. headers and ``RFC822.SIZE`` (``BODY.PEEK``); not relevant, or ``Message-ID`` already stored → only advance;
5. relevant: ``BODY.PEEK[]`` (over 25 MiB → stored without raw file and bodies, ``processing_error='too large'``),
   stored with its matching result, one transaction per message, then ``last_seen_uid = uid``. One bad message never
   blocks the folder (any error of that message is logged and skipped, B33); only an outage
   (``imaplib.IMAP4.abort``, ``OSError``, ``OperationalError``, ``InterfaceError``) stops the folder **without**
   advancing;
6. folder done / folder error on ``onboarding_inbox_state``.

Processing phase (every run): up to 50 matched forward requests in ``received``, oldest first →
``services.forwarding`` (B66), one transaction each; then up to 50 matched replies in ``received``, oldest first →
§23.5, one transaction each (two around an AI call, B42).

Logs carry the folder, the UID and exception class names only — never an address, a header, a body or the password.
"""

import imaplib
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
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.ids import new_id
from pyservices.core.imap import ImapClient, open_imap
from pyservices.core.jobs import JobContext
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
FIRST_READ_DAYS = 30  # B10
MAX_UIDS = 500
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
# is that message's error: rolled back, logged, skipped.
OUTAGE_ERRORS = (imaplib.IMAP4.abort, OSError, OperationalError, InterfaceError)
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

Connect = Callable[[Settings], ImapClient]


# --- has_work (§23.1) and the fetch decision -------------------------------------------------------------------------


def fetch_due(session: Session, mailbox: str | None, settings: Mapping[str, Any], now: datetime) -> bool:
    """A folder of ``inbox.folders`` has no state row yet (B10), or its ``last_checked_at`` is NULL or older than
    ``inbox.check_interval_minutes``."""
    rows = {
        row.folder: row
        for row in session.scalars(select(OnboardingInboxState).where(OnboardingInboxState.mailbox == mailbox))
    }
    cutoff = now - timedelta(minutes=settings["inbox.check_interval_minutes"])
    for folder in settings["inbox.folders"]:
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


def has_work(session: Session, *, mailbox: str | None) -> bool:
    """§23.1 ``inbox_reader`` row (``mailbox`` = the IMAP username)."""
    return fetch_due(session, mailbox, load_settings(session), clock.utcnow()) or replies_waiting(session)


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
        self.mailbox = settings.imap_username
        self.summary = dict.fromkeys(SUMMARY_KEYS, 0)
        self.settings: dict[str, Any] = {}
        self.files: FileService | None = None

    def run(self) -> None:
        session = self.session
        self.settings = load_settings(session)  # read fresh at the start of every run (§23.1)
        due = self.ctx.trigger == "manual" or fetch_due(session, self.mailbox, self.settings, clock.utcnow())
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
        if self.mailbox is None:  # no mailbox to read (IMAP_USERNAME / SMTP_USERNAME not set)
            logger.warning("inbox_not_configured", extra={"requestId": self.ctx.run_id, "key": "IMAP_USERNAME"})
            return
        client: ImapClient | None = None
        connect_error = None
        try:
            client = self.connect(self.app_settings)
        except Exception as exc:  # every folder records it (step 6)
            connect_error = type(exc).__name__
            extra = {"requestId": self.ctx.run_id, "error": connect_error}
            if isinstance(exc, ConfigMissing):
                extra["key"] = str(exc)
            logger.warning("inbox_connect_failed", extra=extra)
        try:
            for folder in self.settings["inbox.folders"]:
                state_id = self._state(folder)
                self.summary["foldersChecked"] += 1
                if client is None:
                    self._folder_failed(state_id, connect_error)
                    continue
                try:
                    self._read_folder(client, state_id, folder)
                except Exception as exc:  # an outage: the folder stops without advancing (B10)
                    self.session.rollback()
                    logger.warning(
                        "inbox_folder_failed",
                        extra={"requestId": self.ctx.run_id, "folder": folder, "error": type(exc).__name__},
                    )
                    self._folder_failed(state_id, type(exc).__name__)
                else:
                    self._folder_done(state_id)
        finally:
            if client is not None:
                client.close()

    def _state(self, folder: str) -> str:
        """Step 1: the folder's state row (created with ``last_seen_uid = NULL`` on first use, B10)."""
        state = self.session.scalar(
            select(OnboardingInboxState).where(
                OnboardingInboxState.mailbox == self.mailbox, OnboardingInboxState.folder == folder
            )
        )
        if state is None:
            state = OnboardingInboxState(id=new_id(), mailbox=self.mailbox, folder=folder)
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

    def _read_folder(self, client: ImapClient, state_id: str, folder: str) -> None:
        """Steps 2-5."""
        uidvalidity = client.examine(folder)
        state = self._load_state(state_id)
        if state.uidvalidity is None:
            state.uidvalidity = uidvalidity
        elif uidvalidity is not None and state.uidvalidity != uidvalidity:  # a real change: re-read 30 days
            state.uidvalidity = uidvalidity
            state.last_seen_uid = None
        last_seen = state.last_seen_uid
        self.session.commit()
        if last_seen is None:
            uids = client.uids_since((clock.utcnow() - timedelta(days=FIRST_READ_DAYS)).date())
        else:
            uids = client.uids_after(last_seen)
        for uid in uids[:MAX_UIDS]:
            self._read_message(client, state_id, folder, uidvalidity, uid)

    def _read_message(self, client: ImapClient, state_id: str, folder: str, uidvalidity: int | None, uid: int) -> None:
        """Step 4-5 for one UID, in its own transaction; ``last_seen_uid`` advances unless the folder stops."""
        session = self.session
        try:
            outcome = self._store(client, folder, uidvalidity, uid)
        except OUTAGE_ERRORS:
            raise  # the folder stops (step 6)
        except Exception as exc:
            session.rollback()
            logger.warning(
                "inbox_message_failed",
                extra={"requestId": self.ctx.run_id, "folder": folder, "uid": uid, "error": type(exc).__name__},
            )
            self.summary["messagesFailed"] += 1
        else:
            self.summary["messagesStored" if outcome == "stored" else "messagesSkipped"] += 1
        self._load_state(state_id).last_seen_uid = uid
        session.commit()

    def _store(self, client: ImapClient, folder: str, uidvalidity: int | None, uid: int) -> str:
        session = self.session
        fetched = client.fetch_headers(uid)
        if fetched is None:
            return "gone"
        headers = matching.parse_headers(fetched.headers)
        found = matching.relevance(session, headers)
        message_id = clean_message_id(headers)
        if not found.relevant:
            return "not relevant"
        if session.scalar(select(exists().where(OnboardingInboundEmail.message_id == message_id))):
            return "already stored"  # e.g. the same message in both folders
        now = clock.utcnow()
        raw = None
        message: Message = headers
        if fetched.size <= MAX_MESSAGE_BYTES:
            raw = client.fetch_message(uid)
            if raw is None:
                return "gone"
            message = BytesParser(policy=default_policy).parsebytes(raw)
        self._insert(message, raw, folder=folder, uidvalidity=uidvalidity, uid=uid, message_id=message_id, now=now)
        return "stored"

    def _insert(
        self,
        message: Message,
        raw: bytes | None,
        *,
        folder: str,
        uidvalidity: int | None,
        uid: int,
        message_id: str,
        now: datetime,
    ) -> None:
        """Step 5: the row with its matching result, the raw ``.eml``, the bodies and the attachments."""
        session = self.session
        cipher = crypto.get_crypto()
        found = matching.relevance(session, message)
        kind = matching.classify(message, found)
        from_address, from_name = sender(message)
        arrived = received_at(message, now)
        inbound = OnboardingInboundEmail(
            id=new_id(),
            received_via="imap",
            mailbox=self.mailbox,
            folder=folder,
            imap_uidvalidity=uidvalidity,
            imap_uid=uid,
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
        own_address = self.app_settings.sender_address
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
    connect: Connect = open_imap,
    ai_provider: ai.ProviderFactory = ai.provider_for,
    company: OnboardingSettings | None = None,
) -> None:
    """The inbox reader job (§23.4); ``settings`` = the app settings (IMAP, storage and AI keys); ``ai_provider``
    builds the configured AI adapter (tests inject ``FakeAiProvider``); ``company`` = the company values of the
    forward emails (B66; default the ``ONBOARDING_*`` settings)."""
    InboxReader(ctx, settings, connect, ai_provider, company).run()
