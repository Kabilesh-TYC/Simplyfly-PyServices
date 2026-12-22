"""Sender job (PRD API §23.3, B9).

1. ``sending`` emails older than 10 minutes → ``unknown`` (no history).
1b. B65: emails ``sent`` in the last 24 hours whose ``sent_at`` is later than their mailing's ``last_sent_at`` (or it
   is NULL) get the after-send follow-up again (below), so it is never lost.
2. ``mailing.enabled`` false → stop.
3. ``queued`` emails in ``mailing.send_order``, in pages of 200, each page leaving out the emails already handled in
   this run, until a page is empty or the run stops; at most 2000 per run (B64).
4. Each in its own units of work: lock the airport row, the cycle, then the email ``FOR UPDATE`` (§3.6); checks (not
   mailable, cycle closed, paused, window, addresses, daily / hourly limits); **commit 1** (``sending``, tokens
   re-derived from the email id, recipients written); render; send through the ``Mailer``; **commit 2** with the
   outcome of the B9 table, locking only the email row (B65: a ``sending`` email is written by no admin action).
   For ``sent``, the follow-up (the mailing's ``last_sent_at`` when later, ``recalculate_airport``) runs next in its
   own transaction (airport, then mailing); a failure there is rolled back, logged ``sender_after_send_failed`` and
   the run goes on. ``unknown`` (the data may have been delivered) is never retried and stops the run.
   B31: a failure that is not the email's fault (connect / TLS / login / MAIL FROM, a mailer or reply address that
   is not configured) puts the email back to ``queued`` as it was before commit 1 and stops the run.
   B65: a lock wait timeout or deadlock (MySQL 1205 / 1213) while handling one email → rollback, WARNING
   ``sender_email_lock_failed``, count ``lockFailed``, next email.
5. Summary counts.

``last_error`` and the logs hold an SMTP code or an exception class only, never the server text, an address or the
password.
"""

import contextlib
import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from pyservices.core import clock, crypto
from pyservices.core.config import Settings
from pyservices.core.history import SYSTEM, ChangeRecorder
from pyservices.core.http import is_lock_conflict
from pyservices.core.ids import new_id
from pyservices.core.jobs import JobContext
from pyservices.core.mail_accounts import MailChoice, current_choice
from pyservices.core.mailer import Mailer, MailerNotConfiguredError, MailSendError, OutgoingEmail, get_mailer
from pyservices.core.templates import EMAIL_SIZE_BUDGET_BYTES, html_size_bytes
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingEmailRecipient,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.services import emails as email_service
from pyservices.modules.onboarding.services import followups, status
from pyservices.modules.onboarding.services import mailing as mailing_service
from pyservices.modules.onboarding.services.recipients import apply_recipient_rules, is_usable

logger = logging.getLogger(__name__)

MODULE = "onboarding"
STUCK_AFTER = timedelta(minutes=10)
BATCH = 200
MAX_PER_RUN = 2000  # B64
FOLLOW_UP_WITHIN = timedelta(hours=24)  # B65 step 1b
MAX_ATTEMPTS = 3
# B31: failures before the server took any recipient are not the email's fault: requeued without using an attempt.
NOT_THE_EMAILS_FAULT = ("connect", "tls", "login", "mail_from")
MAILER_NOT_CONFIGURED = "mailer not configured"
MailerFactory = Callable[[MailChoice, Settings], Mailer]
SUMMARY_KEYS = (
    "sent",
    "failed",
    "requeued",
    "unknown",
    "skippedWindow",
    "skippedPaused",
    "stuckToUnknown",
    "limitReached",
    "lockFailed",
)
_KIND_ORDER = {  # B75: an answers follow-up ranks with the notices
    "requests_first": {"request": 0, "forward": 1, "reminder": 2, "bank_validation_notice": 3, "answers_followup": 3},
    "reminders_first": {"reminder": 0, "request": 1, "forward": 2, "bank_validation_notice": 3, "answers_followup": 3},
}


class EmailTooLarge(Exception):
    """The rendered HTML is over the 90 000-byte budget (§23.3 step 4f)."""


class _StopRun(Exception):
    """Ends the loop of step 4 (a limit, a connection / login error, an unknown outcome)."""


# --- Steps 1-3 -------------------------------------------------------------------------------------------------------


def mark_stuck(session: Session, now: datetime) -> int:
    """Step 1: ``sending`` with ``sending_started_at < now − 10 min`` → ``unknown`` (no history, never resent)."""
    result = session.execute(
        update(OnboardingEmail)
        .where(OnboardingEmail.status == "sending", OnboardingEmail.sending_started_at < now - STUCK_AFTER)
        .values(status="unknown", updated_at=now)
        .execution_options(synchronize_session=False)
    )
    session.commit()
    return result.rowcount


def candidates(session: Session, send_order: str, handled: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Step 3: ids of the next page of up to 200 ``queued`` emails in ``mailing.send_order``, leaving out ``handled``
    (the emails already handled in this run, B64)."""
    query = select(OnboardingEmail.id).where(OnboardingEmail.status == "queued")
    if handled:
        query = query.where(OnboardingEmail.id.not_in(handled))
    if send_order in _KIND_ORDER:
        query = query.order_by(case(_KIND_ORDER[send_order], value=OnboardingEmail.kind))
    ids = session.scalars(query.order_by(OnboardingEmail.queued_at, OnboardingEmail.id).limit(BATCH)).all()
    session.commit()
    return list(ids)


def follow_ups_due(session: Session, now: datetime) -> list[tuple[str, str, datetime]]:
    """Step 1b (B65): ``(email id, airport id, sent_at)`` of the emails ``sent`` in the last 24 hours whose ``sent_at``
    is later than their mailing's ``last_sent_at`` (or it is NULL), the newest per airport."""
    rows = session.execute(
        select(OnboardingEmail.id, OnboardingEmail.airport_id, OnboardingEmail.sent_at)
        .join(OnboardingAirportMailing, OnboardingAirportMailing.airport_id == OnboardingEmail.airport_id)
        .where(
            OnboardingEmail.status == "sent",
            OnboardingEmail.sent_at >= now - FOLLOW_UP_WITHIN,
            or_(
                OnboardingAirportMailing.last_sent_at.is_(None),
                OnboardingEmail.sent_at > OnboardingAirportMailing.last_sent_at,
            ),
        )
        .order_by(OnboardingEmail.sent_at.desc(), OnboardingEmail.id)
    ).all()
    session.commit()
    newest: dict[str, tuple[str, str, datetime]] = {}
    for email_id, airport_id, sent_at in rows:
        newest.setdefault(airport_id, (email_id, airport_id, sent_at))
    return list(newest.values())


# --- Limits (step 4d) ------------------------------------------------------------------------------------------------


def counted_since(session: Session, since: datetime) -> int:
    """Addresses of emails in ``sending`` / ``sent`` / ``unknown`` with ``sending_started_at >= since``."""
    return session.scalar(
        select(func.count())
        .select_from(OnboardingEmailRecipient)
        .join(OnboardingEmail, OnboardingEmail.id == OnboardingEmailRecipient.email_id)
        .where(
            OnboardingEmail.status.in_(mailing_service.COUNTED_EMAIL_STATUSES),
            OnboardingEmail.sending_started_at >= since,
        )
    )


def limit_reached(session: Session, count: int, settings: Mapping[str, Any], now: datetime) -> bool:
    """Today's (local day) counted addresses + ``count`` > ``daily_limit``, or the rolling last 60 minutes + ``count``
    > ``hourly_limit`` when set."""
    if mailing_service.todays_counted_addresses(session, now, settings) + count > settings["mailing.daily_limit"]:
        return True
    hourly = settings["mailing.hourly_limit"]
    return hourly is not None and counted_since(session, now - timedelta(hours=1)) + count > hourly


# --- Addresses (step 4c) ---------------------------------------------------------------------------------------------


def resolve_addresses(
    session: Session, airport_id: str, settings: Mapping[str, Any]
) -> tuple[list[tuple[str | None, str, str]], list[tuple[str | None, str, str]]]:
    """``(to, cc)`` as ``(recipient id, address, role)``: usable ``to`` → To, usable ``cc`` → CC; no To and
    ``use_cc`` → the CC become To. Deduplicated by the normalised address (To first)."""
    seen: set[str] = set()

    def unique(role: str, recipients: list[Any]) -> list[tuple[str, str, str]]:
        found = []
        for recipient in recipients:
            key = recipient.email.strip().lower()
            if key not in seen:
                seen.add(key)
                found.append((recipient.id, recipient.email.strip(), role))
        return found

    to_rows = email_service.usable_recipients(session, airport_id, "to")
    cc_rows = email_service.usable_recipients(session, airport_id, "cc")
    if not to_rows and settings["bounce.no_to_action"] == "use_cc":
        to_rows, cc_rows = cc_rows, []
    to = unique("to", to_rows)
    return to, unique("cc", cc_rows)


def forward_addresses(session: Session, email: OnboardingEmail) -> list[tuple[str, str, str]]:
    """B66: a ``forward`` email goes to its recipient only, as To, while that recipient is usable (DB §8.4)."""
    recipient = session.get(OnboardingRecipient, email.forward_recipient_id)
    if recipient is None or not is_usable(recipient):
        return []
    return [(recipient.id, recipient.email.strip(), "to")]


def _write_recipients(session: Session, email: OnboardingEmail, addresses: list[tuple[str | None, str, str]]) -> None:
    """Insert-only; an address already written for the email is skipped (DB §8.7)."""
    existing = {
        address.strip().lower()
        for address in session.scalars(
            select(OnboardingEmailRecipient.email_address).where(OnboardingEmailRecipient.email_id == email.id)
        )
    }
    for recipient_id, address, role in addresses:
        if address.lower() not in existing:
            session.add(
                OnboardingEmailRecipient(
                    id=new_id(), email_id=email.id, recipient_id=recipient_id, role=role, email_address=address
                )
            )


# --- Step 4 --------------------------------------------------------------------------------------------------------


def _lock(session: Session, email_id: str) -> tuple[OnboardingAirport, OnboardingCycle | None, OnboardingEmail]:
    """Lock order (§3.6): the airport row, the email's cycle, then the email ``FOR UPDATE``."""
    row = session.execute(
        select(OnboardingEmail.airport_id, OnboardingEmail.cycle_id).where(OnboardingEmail.id == email_id)
    ).one()
    airport = session.get(OnboardingAirport, row.airport_id, with_for_update=True, populate_existing=True)
    cycle = None
    if row.cycle_id is not None:
        cycle = session.get(OnboardingCycle, row.cycle_id, with_for_update=True, populate_existing=True)
    email = session.get(OnboardingEmail, email_id, with_for_update=True, populate_existing=True)
    return airport, cycle, email


def _fail(email: OnboardingEmail, now: datetime, error: str) -> None:
    email.status = "failed"
    email.failed_at = now
    email.last_error = error


class Sender:
    """One run of the sender job."""

    def __init__(self, ctx: JobContext, settings: Settings, make_mailer: MailerFactory) -> None:
        self.ctx = ctx
        self.session = ctx.session
        self.app_settings = settings
        self.make_mailer = make_mailer
        self.summary = dict.fromkeys(SUMMARY_KEYS, 0)

    def run(self) -> None:
        # B111: the provider in use is read at the start of every run, so a switch needs no restart.
        self.choice = current_choice(self.session, self.app_settings, decrypt=True)
        self.mailer = self.make_mailer(self.choice, self.app_settings)
        try:
            self._run()
        finally:
            close = getattr(self.mailer, "close", None)  # GraphMailer keeps an HTTP connection for the run
            if close is not None:
                close()

    def _run(self) -> None:
        session = self.session
        self.summary["stuckToUnknown"] = mark_stuck(session, clock.utcnow())
        settings = mailing_service.load_settings(session)  # read fresh at the start of every run (§23.1)
        session.commit()
        for email_id, airport_id, sent_at in follow_ups_due(session, clock.utcnow()):  # step 1b (B65)
            self._after_send(email_id, airport_id, sent_at, settings)
        if settings["mailing.enabled"]:
            with contextlib.suppress(_StopRun):
                self._send_all(settings)
        self.ctx.summary.update(self.summary)

    def _send_all(self, settings: Mapping[str, Any]) -> None:
        """Steps 3 and 4 (B64): pages of candidates, each leaving out the emails already handled in this run, until a
        page is empty; at most ``MAX_PER_RUN`` emails."""
        handled: set[str] = set()
        while len(handled) < MAX_PER_RUN:
            page = candidates(self.session, settings["mailing.send_order"], handled)
            if not page:
                return
            for email_id in page[: MAX_PER_RUN - len(handled)]:
                handled.add(email_id)
                self.process(email_id, settings)

    def process(self, email_id: str, settings: Mapping[str, Any]) -> None:
        """Step 4 for one email; B65: a lock wait timeout or deadlock → rollback, ``lockFailed``, next email."""
        try:
            self._process(email_id, settings)
        except OperationalError as exc:
            if not is_lock_conflict(exc):
                raise
            self.session.rollback()
            self.summary["lockFailed"] += 1
            logger.warning(
                "sender_email_lock_failed",
                extra={"requestId": self.ctx.run_id, "email_id": email_id, "error": type(exc).__name__},
            )

    def _process(self, email_id: str, settings: Mapping[str, Any]) -> None:
        session = self.session
        now = clock.utcnow()
        airport, cycle, email = _lock(session, email_id)
        if email.status != "queued":
            session.commit()
            return
        # a. Withdrawn or paused.
        if airport.deleted_at is not None or not airport.is_active or not airport.email_contactable:
            _fail(email, now, "withdrawn: airport not mailable")
            session.commit()
            self.summary["failed"] += 1
            return
        if email.kind in email_service.CYCLE_BOUND_KINDS and cycle.status not in email_service.OPEN_CYCLE_STATUSES:
            _fail(email, now, "withdrawn: cycle closed")
            session.commit()
            self.summary["failed"] += 1
            return
        if email.kind == email_service.FOLLOWUP_KIND:  # B75: newer answers, or the greeting's person changed
            withdrawn = None
            if not followups.is_current(airport, email):
                withdrawn = followups.WITHDRAWN_REPLACED
            elif not followups.recipients_unchanged(session, email):
                withdrawn = followups.WITHDRAWN_RECIPIENTS
            if withdrawn is not None:
                _fail(email, now, withdrawn)
                session.commit()
                self.summary["failed"] += 1
                return
        mailing = mailing_service.lock_mailing(session, airport.id)
        if status.is_paused(mailing, now):
            session.commit()
            self.summary["skippedPaused"] += 1
            return
        # b. Window.
        if not email.settings_snapshot.get("ignoreWindow") and not mailing_service.window_open(now, settings):
            session.commit()
            self.summary["skippedWindow"] += 1
            return
        # c. Addresses (B66: a forward goes to its recipient only; withdrawn when that one is not usable. B75: a
        # follow-up goes to the person who answered, the airport's To recipients in CC).
        if email.kind == email_service.FOLLOWUP_KIND:
            to, cc = followups.addresses(session, email, settings)
        elif email.kind == email_service.FORWARD_KIND:
            to, cc = forward_addresses(session, email), []
            if not to:
                _fail(email, now, "withdrawn: recipient not usable")
                session.commit()
                self.summary["failed"] += 1
                return
        else:
            to, cc = resolve_addresses(session, airport.id, settings)
        if not to:
            recorder = ChangeRecorder(
                session, module=MODULE, actor=SYSTEM, source="system", timeline=("airport", airport.id)
            )
            apply_recipient_rules(session, airport, recorder, settings, now)  # §8.8 step 2
            session.commit()
            return
        # d. Limits.
        if limit_reached(session, len(to) + len(cc), settings, now):
            session.commit()
            self.summary["limitReached"] = 1
            raise _StopRun
        # e. Commit 1 (B31: what it changes is restored when the failure is not the email's fault).
        before = (email.attempt_count, email.sending_started_at)
        form_token, reply_token = email_service.email_tokens(email, crypto.get_hmac())
        email.link_expires_at = now + timedelta(days=settings["mailing.link_validity_days"])
        email.status = "sending"
        email.sending_started_at = now
        email.attempt_count += 1
        _write_recipients(session, email, [*to, *cc])
        session.commit()
        # f. Render. The reply address not configured is not the email's fault (B31).
        reply_to = None
        with contextlib.suppress(MailerNotConfiguredError):
            reply_to = email_service.reply_address(self.choice, reply_token)
        if reply_to is None:
            self._not_the_emails_fault(email_id, before, MAILER_NOT_CONFIGURED, error="MailerNotConfiguredError")
        render_error = None
        try:
            rendered = email_service.render_stored(
                email,
                form_url=email_service.form_url(self.app_settings, form_token),
                reply_to=reply_to,
                zoho_ref=reply_token,  # B73: the Zoho Forms link's ?ref=
            )
            if html_size_bytes(rendered.html) > EMAIL_SIZE_BUDGET_BYTES:
                raise EmailTooLarge
        except Exception as exc:  # the class only: a validation error's text can hold values
            render_error = type(exc).__name__
        if render_error is not None:
            self._finish(email_id, lambda e, at: _fail(e, at, f"render_failed: {render_error}"))
            self.summary["failed"] += 1
            logger.warning(
                "sender_render_failed",
                extra={"requestId": self.ctx.run_id, "email_id": email_id, "error": render_error},
            )
            return
        # g. Send and commit 2.
        outgoing = OutgoingEmail(
            to=[address for _, address, _ in to],
            cc=[address for _, address, _ in cc],
            subject=rendered.subject,
            html=rendered.html,
            text=rendered.text,
            message_id=email.message_id,
            reply_to=reply_to,
        )
        failure: MailSendError | None = None
        other: str | None = None  # the class of any other exception from the mailer
        try:
            self.mailer.send(outgoing)
        except MailSendError as error:
            failure = error
        except MailerNotConfiguredError:
            other = MAILER_NOT_CONFIGURED
        except Exception as exc:  # the class only: its text can hold the server's message
            other = type(exc).__name__
        if other == MAILER_NOT_CONFIGURED:
            self._not_the_emails_fault(email_id, before, MAILER_NOT_CONFIGURED, error="MailerNotConfiguredError")
        if other is not None:  # its outcome cannot be known: unknown, as the last row of the table (B31)
            self._finish(email_id, lambda e, at: self._unknown(e, other))
            self.summary["unknown"] += 1
            extra = {"requestId": self.ctx.run_id, "email_id": email_id, "error": other}
            logger.warning("sender_send_failed", extra=extra)
            raise _StopRun
        if failure is not None:
            self._outcome(email_id, failure, before)
            return
        size = html_size_bytes(rendered.html)
        sent: list[tuple[str, datetime]] = []
        self._finish(email_id, lambda e, at: self._sent(e, at, size, sent))
        self.summary["sent"] += 1
        [(airport_id, sent_at)] = sent
        self._after_send(email_id, airport_id, sent_at, settings)

    def _finish(self, email_id: str, change: Any) -> None:
        """Commit 2 (B65): lock only the email row ``FOR UPDATE`` (a ``sending`` email is written by no admin
        action), apply ``change(email, now)`` to its outcome columns, commit."""
        session = self.session
        email = session.get(OnboardingEmail, email_id, with_for_update=True, populate_existing=True)
        change(email, clock.utcnow())
        session.commit()

    @staticmethod
    def _sent(email: OnboardingEmail, now: datetime, size: int, sent: list[tuple[str, datetime]]) -> None:
        email.status = "sent"
        email.sent_at = now
        email.html_size_bytes = size
        sent.append((email.airport_id, now))

    def _after_send(self, email_id: str, airport_id: str, sent_at: datetime, settings: Mapping[str, Any]) -> None:
        """B65: the follow-up of a ``sent`` email in its own transaction: lock the airport row, then the mailing row
        (§3.6); ``last_sent_at = sent_at`` only when later; ``recalculate_airport``; commit. A failure is rolled back,
        logged ``sender_after_send_failed`` (email id and class) and skipped (step 1b redoes it on the next run)."""
        from pyservices.modules.onboarding.jobs.scheduler import recalculate_airport

        session = self.session
        try:
            session.get(OnboardingAirport, airport_id, with_for_update=True, populate_existing=True)
            mailing = mailing_service.lock_mailing(session, airport_id)
            if mailing.last_sent_at is None or sent_at > mailing.last_sent_at:
                mailing.last_sent_at = sent_at
            session.flush()
            recalculate_airport(session, airport_id, now=clock.utcnow(), settings=settings)
            session.commit()
        except Exception as exc:  # the class only
            session.rollback()
            logger.warning(
                "sender_after_send_failed",
                extra={"requestId": self.ctx.run_id, "email_id": email_id, "error": type(exc).__name__},
            )

    def _not_the_emails_fault(
        self, email_id: str, before: tuple[int, datetime | None], last_error: str, *, error: str
    ) -> None:
        """B31: back to ``queued`` with ``attempt_count`` and ``sending_started_at`` as before commit 1 (the recipient
        rows stay); count ``requeued``; stop the run."""
        attempts, started = before

        def change(email: OnboardingEmail, now: datetime) -> None:
            email.status = "queued"
            email.attempt_count = attempts
            email.sending_started_at = started
            email.last_error = last_error

        self._finish(email_id, change)
        self.summary["requeued"] += 1
        logger.warning("sender_not_sent", extra={"requestId": self.ctx.run_id, "email_id": email_id, "error": error})
        raise _StopRun

    def _outcome(self, email_id: str, error: MailSendError, before: tuple[int, datetime | None]) -> None:
        """The B9 table (§23.3 step 4g), after the B31 rule."""
        logger.warning(
            "sender_send_failed",
            extra={
                "requestId": self.ctx.run_id,
                "email_id": email_id,
                "stage": error.stage,
                "code": error.code,
                "temporary": error.temporary,
                "error": error.error_class,
            },
        )
        code = error.code if error.code is not None else error.error_class
        if error.stage in NOT_THE_EMAILS_FAULT:  # B31, before every row of the table
            self._not_the_emails_fault(email_id, before, f"send {error.stage}: {code}", error=error.error_class)
        if error.stage == "data" and error.code is None:  # it may have been delivered
            self._finish(email_id, lambda e, at: self._unknown(e, error.error_class))
            self.summary["unknown"] += 1
            raise _StopRun
        if error.temporary:
            requeued = self._temporary(email_id, f"send temporary: {code}")
            self.summary["requeued" if requeued else "failed"] += 1
        else:
            self._finish(email_id, lambda e, at: _fail(e, at, f"send {code}"))
            self.summary["failed"] += 1

    @staticmethod
    def _unknown(email: OnboardingEmail, error_class: str) -> None:
        email.status = "unknown"
        email.last_error = f"send outcome unknown: {error_class}"

    def _temporary(self, email_id: str, last_error: str) -> bool:
        """Back to ``queued``; after the 3rd attempt ``failed``. True when requeued."""
        requeued = False

        def change(email: OnboardingEmail, now: datetime) -> None:
            nonlocal requeued
            if email.attempt_count >= MAX_ATTEMPTS:
                _fail(email, now, last_error)
            else:
                email.status = "queued"
                email.last_error = last_error
                requeued = True

        self._finish(email_id, change)
        return requeued


def run(ctx: JobContext, *, settings: Settings, make_mailer: MailerFactory = get_mailer) -> None:
    """The sender job (§23.3); ``settings`` = the app settings (``PUBLIC_BASE_URL``, ``MAIL_FROM_NAME``). The mailer
    and the sender address come from the provider in use (``core.mail_accounts``, B111); ``make_mailer`` builds the
    mailer for it (tests pass their own)."""
    Sender(ctx, settings, make_mailer).run()
