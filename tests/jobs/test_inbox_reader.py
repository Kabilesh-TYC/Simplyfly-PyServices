"""Inbox reader, fetch phase (PRD API §23.4 steps 1-6, §25, B10): relevance filter, EXAMINE and BODY.PEEK only, the
30-day first read, UIDVALIDITY reset, duplicates across folders, too-large messages, attachment rules, auto-replies,
bounces, and every B10 case. IMAP is ``FakeImap``; nothing leaves the machine."""

import email.errors
import imaplib
import logging
from collections.abc import Callable
from datetime import timedelta
from email.parser import BytesParser

import httpx
import pytest
from api.factory import Data
from cryptography.fernet import Fernet
from fakes import FakeGraph, FakeImap
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.crypto import Crypto
from pyservices.core.inbox import Batch, InboxUnavailable, NewMessage
from pyservices.core.mail_accounts import encrypt_secret
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFile
from pyservices.modules.onboarding.jobs import inbox_reader, matching
from pyservices.modules.onboarding.models import (
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingEmailRecipient,
    OnboardingInboundEmail,
    OnboardingInboxState,
    OnboardingRecipient,
)
from pyservices.worker import inbox_reader_has_work

from .conftest import ALL_MAIL, IMAP_PASSWORD, NOW, SENDER_ADDRESS, SPAM, Clock
from .messages import PDF, PNG, bounce, message, reply_address, reply_token, sent_email

LATER = timedelta(minutes=61)  # past inbox.check_interval_minutes (60)
DELTA_LINK = "https://graph.microsoft.com/v1.0/users/x/mailFolders/inbox/messages/delta?$deltatoken=end"


def stored(db_session: Session) -> list[OnboardingInboundEmail]:
    db_session.expire_all()
    return list(
        db_session.scalars(
            select(OnboardingInboundEmail).order_by(OnboardingInboundEmail.imap_uid, OnboardingInboundEmail.id)
        )
    )


def state(db_session: Session, folder: str = ALL_MAIL) -> OnboardingInboxState:
    db_session.expire_all()
    return db_session.scalars(select(OnboardingInboxState).where(OnboardingInboxState.folder == folder)).one()


def tagged(**values) -> bytes:
    """A message to a ``+onb-`` address whose token matches no email (relevant, unmatched)."""
    return message(to=reply_address("0123456789abcdef0123"), **values)


@pytest.fixture
def airport_email(data: Data):
    """An airport with a To recipient and a sent request (real reply token)."""
    airport = data.airport(name="Inbox Test Airport")
    recipient = data.recipient(airport, email="director@example.org")
    cycle = data.cycle(airport)
    email = sent_email(data, airport, cycle)
    return airport, recipient, cycle, email


# --- has_work and the first read (B10) ---------------------------------------------------------------------------


def test_has_work_on_a_fresh_install(
    db_session: Session, run_inbox: Callable, frozen: Clock, data: Data, airport_email, app_settings
) -> None:
    assert inbox_reader_has_work(db_session, settings=app_settings) is True  # no state row yet
    run_inbox()
    assert inbox_reader_has_work(db_session, settings=app_settings) is False  # both folders just checked
    frozen.now = NOW + LATER
    assert inbox_reader_has_work(db_session, settings=app_settings) is True
    frozen.now = NOW
    _, _, _, email = airport_email
    data.session.add(
        OnboardingInboundEmail(
            id="0192f0c4-2222-7000-8000-00000000aaaa",
            received_via="imap",
            message_id="<waiting@mail.example.org>",
            kind="reply",
            from_address="director@example.org",
            to_addresses=[],
            received_at=NOW,
            fetched_at=NOW,
            match_status="matched",
            matched_by="sender",
            matched_airport_id=email.airport_id,
            processing_status="received",
        )
    )
    data.commit()
    assert inbox_reader_has_work(db_session, settings=app_settings) is True  # a reply waits for processing


def test_fresh_folder_reads_only_the_last_30_days(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    imap.add(ALL_MAIL, tagged(), on=NOW - timedelta(days=40))
    imap.add(ALL_MAIL, tagged(), on=NOW - timedelta(days=5))
    run = run_inbox()
    assert run.status == "succeeded", run.error
    assert "UID SEARCH SINCE 07-Sep-2026" in imap.commands
    assert not any(command.startswith("UID SEARCH UID") for command in imap.commands)  # never UID 1:*
    assert [row.imap_uid for row in stored(db_session)] == [2]
    row = state(db_session)
    assert (row.mailbox, row.read_cursor, row.consecutive_failures) == (SENDER_ADDRESS, "1:2", 0)
    assert row.last_checked_at == row.last_success_at == NOW


def test_examine_and_body_peek_only(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    imap.add(ALL_MAIL, tagged())
    imap.add(SPAM, message())  # not relevant: headers only
    run_inbox()
    assert imap.commands[0] == "LOGIN" and imap.commands[-1] == "LOGOUT"
    assert [c for c in imap.commands if c.startswith(("EXAMINE", "SELECT"))] == [
        f"EXAMINE {ALL_MAIL}",
        f"EXAMINE {SPAM}",
    ]
    fetches = [command for command in imap.commands if command.startswith("UID FETCH")]
    assert fetches and all("BODY.PEEK[" in command for command in fetches)  # the fake refuses anything else too
    assert sum(command.endswith("(BODY.PEEK[])") for command in fetches) == 1  # the body of the relevant one only
    assert imap.login_args == (SENDER_ADDRESS, IMAP_PASSWORD)
    assert imap.opened == ("imap.gmail.com", 993, 60)


def test_next_run_reads_after_the_last_seen_uid(
    db_session: Session, imap: FakeImap, run_inbox: Callable, frozen: Clock
) -> None:
    imap.add(ALL_MAIL, tagged())
    run_inbox()
    imap.add(ALL_MAIL, tagged())
    imap.commands.clear()
    run_inbox()  # not due yet: no fetch
    assert imap.commands == []
    frozen.now = NOW + LATER
    run_inbox()
    assert "UID SEARCH UID 2:*" in imap.commands
    assert [row.imap_uid for row in stored(db_session)] == [1, 2]
    assert state(db_session).read_cursor == "1:2"


def test_manual_run_always_fetches(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    run_inbox()
    imap.add(ALL_MAIL, tagged())
    assert run_inbox(manual=True).status == "succeeded"
    assert len(stored(db_session)) == 1


# --- Relevance and classification ----------------------------------------------------------------------------------


def test_relevance_filter(db_session: Session, imap: FakeImap, run_inbox: Callable, airport_email) -> None:
    _, recipient, _, email = airport_email
    imap.add(ALL_MAIL, tagged(subject="tagged"))  # uid 1: +onb- address
    imap.add(ALL_MAIL, message(in_reply_to=email.message_id, subject="threaded"))  # uid 2: our Message-ID
    imap.add(ALL_MAIL, message(references=f"<x@example.org> {email.message_id}", subject="referenced"))  # uid 3
    imap.add(ALL_MAIL, message(sender=recipient.email, subject="fresh"))  # uid 4: a fresh email: not stored (B10)
    imap.add(ALL_MAIL, bounce("<not-ours@example.org>", [("a@example.org", "5.1.1", None)]))  # uid 5: not ours (B110)
    imap.add(ALL_MAIL, message(subject="newsletter"))  # uid 6: unrelated
    imap.add(ALL_MAIL, bounce(email.message_id, [("a@example.org", "5.1.1", None)]))  # uid 7: a bounce of ours
    run_inbox()
    rows = stored(db_session)
    assert [(row.imap_uid, row.kind) for row in rows] == [(1, "reply"), (2, "reply"), (3, "reply"), (7, "bounce")]
    assert state(db_session).read_cursor == "1:7"  # skipped messages advance too


def test_row_values(db_session: Session, imap: FakeImap, run_inbox: Callable, airport_email, crypto) -> None:
    _, _, _, email = airport_email
    to = reply_address(reply_token(email))
    raw = message(
        to=to,
        cc="Copy <copy@example.org>",
        sender="Ms Director <director@example.org>",
        body="1.4 PPR mandatory: Yes\n",
        html="<p>1.4 PPR mandatory: Yes</p>",
        message_id="<reply-1@mail.example.org>",
        in_reply_to=email.message_id,
    )
    imap.add(ALL_MAIL, raw)
    run_inbox()
    [row] = stored(db_session)
    assert (row.received_via, row.mailbox, row.folder, row.imap_uidvalidity, row.imap_uid) == (
        "imap",
        SENDER_ADDRESS,
        ALL_MAIL,
        1,
        1,
    )
    assert (row.message_id, row.in_reply_to, row.from_address, row.from_name) == (
        "<reply-1@mail.example.org>",
        email.message_id,
        "director@example.org",
        "Ms Director",
    )
    assert (row.to_addresses, row.cc_addresses) == ([to], ["copy@example.org"])
    assert (row.received_at, row.fetched_at, row.content_delete_after) == (NOW, NOW, NOW + timedelta(days=180))
    assert (row.match_status, row.matched_by, row.matched_email_id) == ("matched", "token", email.id)
    assert crypto.decrypt_text(row.text_body_enc).strip() == "1.4 PPR mandatory: Yes"
    assert crypto.decrypt_text(row.html_body_enc).strip() == "<p>1.4 PPR mandatory: Yes</p>"
    assert row.enc_key_id == crypto.current_key_id
    raw_file = db_session.get(CoreFile, row.raw_file_id)
    assert (raw_file.purpose, raw_file.content_type, raw_file.delete_after) == (
        "raw_email",
        "message/rfc822",
        NOW + timedelta(days=180),
    )


def test_duplicate_message_id_across_the_two_folders(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    raw = tagged(message_id="<same@mail.example.org>")
    imap.add(ALL_MAIL, raw)
    imap.add(SPAM, raw)
    run_inbox()
    [row] = stored(db_session)
    assert row.folder == ALL_MAIL
    assert state(db_session, SPAM).read_cursor == "1:1"  # the copy was skipped, the folder advanced


def test_uidvalidity_change_rereads_30_days_without_duplicates(
    db_session: Session, imap: FakeImap, run_inbox: Callable, frozen: Clock
) -> None:
    first = tagged(message_id="<first@mail.example.org>")
    imap.add(ALL_MAIL, first, uid=7)
    run_inbox()
    assert state(db_session).read_cursor == "1:7"
    imap.folders[ALL_MAIL].uidvalidity = 2  # the server renumbered the folder
    imap.folders[ALL_MAIL].messages.clear()
    imap.add(ALL_MAIL, first, uid=1)
    imap.add(ALL_MAIL, tagged(message_id="<second@mail.example.org>"), uid=2)
    imap.commands.clear()
    frozen.now = NOW + LATER
    run_inbox()
    assert any(command.startswith("UID SEARCH SINCE") for command in imap.commands)
    assert [row.message_id for row in stored(db_session)] == ["<second@mail.example.org>", "<first@mail.example.org>"]
    row = state(db_session)
    assert row.read_cursor == "2:2"


def test_too_large_message_is_stored_without_body(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    uid = imap.add(ALL_MAIL, tagged())
    imap.folders[ALL_MAIL].sizes[uid] = 25 * 1024 * 1024 + 1
    run_inbox()
    [row] = stored(db_session)
    assert (row.processing_error, row.raw_file_id, row.text_body_enc, row.html_body_enc) == (
        "too large",
        None,
        None,
        None,
    )
    assert (row.kind, row.processing_status) == ("reply", "failed")
    assert not any(command.endswith("(BODY.PEEK[])") for command in imap.commands)


def test_attachment_rules(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    big = PDF + b"0" * (5 * 1024 * 1024)
    attachments = [
        ("slots.pdf", PDF, "application/pdf"),
        ("scan.png", PNG, "image/png"),
        ("tool.exe", b"MZ\x90\x00", "application/octet-stream"),
        ("fake.pdf", b"not really a pdf", "application/pdf"),  # by content, not by name or type
        ("big.pdf", big, "application/pdf"),
    ]
    imap.add(ALL_MAIL, tagged(attachments=attachments))
    run_inbox()
    [row] = stored(db_session)
    files = db_session.scalars(
        select(CoreFile)
        .join(OnboardingAttachment, OnboardingAttachment.file_id == CoreFile.id)
        .where(OnboardingAttachment.inbound_email_id == row.id)
        .order_by(CoreFile.original_filename)
    ).all()
    assert [(f.original_filename, f.content_type, f.purpose) for f in files] == [
        ("scan.png", "image/png", "attachment"),
        ("slots.pdf", "application/pdf", "attachment"),
    ]
    assert all(file.delete_after == NOW + timedelta(days=180) for file in files)
    attachment = db_session.scalars(
        select(OnboardingAttachment).where(OnboardingAttachment.inbound_email_id == row.id)
    ).first()
    assert (attachment.source, attachment.answer_set_id, attachment.question_key) == ("email_attachment", None, None)
    assert row.skipped_attachments == [
        {"filename": "tool.exe", "sizeBytes": 4, "reason": "type"},
        {"filename": "fake.pdf", "sizeBytes": 16, "reason": "type"},
        {"filename": "big.pdf", "sizeBytes": len(big), "reason": "size"},
    ]


def test_at_most_20_attachments(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    imap.add(ALL_MAIL, tagged(attachments=[(f"page{n:02d}.pdf", PDF, "application/pdf") for n in range(22)]))
    run_inbox()
    [row] = stored(db_session)
    count = db_session.scalars(select(OnboardingAttachment).where(OnboardingAttachment.inbound_email_id == row.id))
    assert len(count.all()) == 20 and row.skipped_attachments is None


def test_auto_reply_never_creates_an_answer_set(
    db_session: Session, imap: FakeImap, run_inbox: Callable, airport_email
) -> None:
    _, _, _, email = airport_email
    to = reply_address(reply_token(email))
    imap.add(ALL_MAIL, message(to=to, headers={"Auto-Submitted": "auto-replied"}, body="1.4 PPR mandatory: Yes\n"))
    imap.add(ALL_MAIL, message(to=to, subject="Out of Office: back Monday", body="1.4 PPR mandatory: Yes\n"))
    imap.add(ALL_MAIL, message(to=to, headers={"Precedence": "bulk"}))
    run = run_inbox()
    rows = stored(db_session)
    assert [(row.kind, row.match_status, row.processing_status) for row in rows] == [
        ("auto_reply", "matched", "ignored")
    ] * 3
    assert run.summary["answerSetsCreated"] == 0
    assert db_session.scalars(select(OnboardingAnswerSet)).all() == []


def test_classification_other(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    """A bounce-looking sender wins over everything; ``Auto-Submitted: no`` is not an auto-reply."""
    imap.add(ALL_MAIL, tagged(headers={"Auto-Submitted": "no"}))
    imap.add(ALL_MAIL, tagged(sender="postmaster@example.net"))
    run_inbox()
    assert [row.kind for row in stored(db_session)] == ["reply", "bounce"]


# --- Bounces (§23.4.3) -------------------------------------------------------------------------------------------


def test_bounce_marks_the_recipient_and_pauses_an_airport_without_to(
    db_session: Session, imap: FakeImap, run_inbox: Callable, data: Data, airport_email
) -> None:
    airport, recipient, _, email = airport_email
    copy = data.recipient(airport, designation="terminal_manager", email="manager@example.org")
    to_row = data.email_recipient(email, "to", email_address="Director@Example.org", recipient_id=recipient.id)
    data.email_recipient(email, "cc", email_address=copy.email, recipient_id=copy.id)
    diagnostic = "smtp; 550 5.1.1 The email account does not exist"
    failed = [("director@example.org", "5.1.1", diagnostic), (copy.email, "4.2.2", None)]
    imap.add(ALL_MAIL, bounce(email.message_id, failed))
    run = run_inbox()
    assert run.summary["bounces"] == 1
    [row] = stored(db_session)
    assert (row.kind, row.match_status, row.matched_by, row.processing_status) == (
        "bounce",
        "matched",
        "in_reply_to",
        "ignored",
    )
    assert (row.matched_airport_id, row.matched_email_id) == (airport.id, email.id)
    to_row = db_session.get(OnboardingEmailRecipient, to_row.id)
    assert (to_row.bounced_at, to_row.bounce_reason) == (NOW, diagnostic)
    recipient = db_session.get(OnboardingRecipient, recipient.id)
    assert (recipient.bounced_at, recipient.bounce_reason, recipient.bounce_count) == (NOW, diagnostic, 1)
    assert db_session.get(OnboardingRecipient, copy.id).bounced_at is None  # 4.* is not a failure
    mailing = data.mailing(airport)
    assert (mailing.pause_code, mailing.pause_source, mailing.paused_until) == ("no_to_recipient", "system", None)
    [change_set] = data.change_sets(airport.id)
    assert (change_set.source, change_set.actor_type, change_set.related_type, change_set.related_id) == (
        "system",
        "system",
        "inbound_email",
        row.id,
    )
    fields = {(c.entity_type, c.field) for c in data.field_changes(change_set.id)}
    assert {("onboarding_recipients", f) for f in ("bounced_at", "bounce_reason", "bounce_count")} <= fields
    assert ("onboarding_airport_mailing", "pause_code") in fields


def test_bounce_not_ours_is_not_stored(
    db_session: Session, imap: FakeImap, run_inbox: Callable, data: Data, airport_email
) -> None:
    """B110: a bounce of someone else's email (Node shares the Microsoft mailbox) is skipped, even when it names one
    of our recipients; no bounce of ours is lost (the original is ours in every other test)."""
    airport, recipient, _, email = airport_email
    data.email_recipient(email, "to", email_address=recipient.email, recipient_id=recipient.id)
    imap.add(ALL_MAIL, bounce("<other@example.org>", [(recipient.email, "5.1.1", None)]))
    imap.add(ALL_MAIL, bounce("not an id", [(recipient.email, "5.1.1", None)]))  # no usable original Message-ID
    run = run_inbox()
    assert stored(db_session) == []
    assert db_session.get(OnboardingRecipient, recipient.id).bounced_at is None
    assert data.change_sets(airport.id) == []
    assert run.summary["messagesSkipped"] == 2


def test_temporary_bounce_of_ours_is_unmatched(
    db_session: Session, imap: FakeImap, run_inbox: Callable, data: Data, airport_email
) -> None:
    airport, recipient, _, email = airport_email
    data.email_recipient(email, "to", email_address=recipient.email, recipient_id=recipient.id)
    imap.add(ALL_MAIL, bounce(email.message_id, [(recipient.email, "4.4.1", None)]))
    run_inbox()
    [row] = stored(db_session)
    assert (row.match_status, row.processing_status, row.matched_airport_id) == ("unmatched", "ignored", None)
    assert db_session.get(OnboardingRecipient, recipient.id).bounced_at is None
    assert data.change_sets(airport.id) == []


# --- B10 -----------------------------------------------------------------------------------------------------------


def test_message_without_from_and_with_a_300_character_from(
    db_session: Session, imap: FakeImap, run_inbox: Callable
) -> None:
    long_address = "a" * 288 + "@example.org"
    imap.add(ALL_MAIL, tagged(sender=None))
    imap.add(ALL_MAIL, tagged(sender=f"Long Name <{long_address}>"))
    imap.add(ALL_MAIL, tagged(sender="not an address"))
    run_inbox()
    rows = stored(db_session)
    assert [row.from_address for row in rows] == ["(missing)", long_address[:254], "(missing)"]
    assert rows[1].from_name == "Long Name"


def test_message_id_and_in_reply_to_limits(db_session: Session, imap: FakeImap, run_inbox: Callable) -> None:
    imap.add(ALL_MAIL, tagged(message_id="<" + "x" * 300 + "@example.org>", in_reply_to="<" + "y" * 300 + ">"))
    run_inbox()
    [row] = stored(db_session)
    assert row.message_id.startswith("<missing-") and row.message_id.endswith("@pyservices.local>")
    assert row.in_reply_to is None and row.references_header is None


def test_a_message_that_fails_to_parse_is_skipped(
    db_session: Session, imap: FakeImap, run_inbox: Callable, monkeypatch: pytest.MonkeyPatch, caplog
) -> None:
    class Parser(BytesParser):
        def parsebytes(self, text: bytes, headersonly: bool = False):
            if b"BROKEN" in text:
                raise email.errors.MessageParseError("broken")
            return super().parsebytes(text, headersonly)

    monkeypatch.setattr(inbox_reader, "BytesParser", Parser)
    imap.add(ALL_MAIL, tagged(body="BROKEN\n"))
    imap.add(ALL_MAIL, tagged(subject="fine"))
    caplog.set_level(logging.WARNING)
    run = run_inbox()
    assert run.summary["messagesFailed"] == 1 and run.summary["messagesStored"] == 1
    assert [row.imap_uid for row in stored(db_session)] == [2]
    assert state(db_session).read_cursor == "1:2"
    [record] = [r for r in caplog.records if r.getMessage() == "inbox_message_failed"]
    assert (record.folder, record.ref, record.error) == (ALL_MAIL, "1", "MessageParseError")
    [raw_file] = db_session.scalars(select(CoreFile)).all()  # the failed message's raw file went with the rollback
    assert raw_file.id == stored(db_session)[0].raw_file_id


@pytest.mark.parametrize(
    ("error", "name"),
    [(imaplib.IMAP4.abort("connection lost"), "abort"), (OSError("timed out"), "OSError")],
    ids=["abort", "oserror"],
)
def test_an_outage_stops_the_folder_without_advancing(
    db_session: Session, imap: FakeImap, run_inbox: Callable, frozen: Clock, error: Exception, name: str
) -> None:
    imap.add(ALL_MAIL, tagged())
    imap.add(ALL_MAIL, tagged())
    imap.add(SPAM, tagged())
    imap.fail_uid[2] = error
    run = run_inbox()
    assert run.status == "succeeded" and run.summary["foldersFailed"] == 1
    row = state(db_session)
    assert (row.read_cursor, row.consecutive_failures, row.last_error) == ("1:1", 1, name)
    assert (row.last_checked_at, row.last_success_at) == (NOW, None)
    assert state(db_session, SPAM).read_cursor == "1:1"  # the next folder still ran
    del imap.fail_uid[2]
    frozen.now = NOW + LATER
    run_inbox()
    row = state(db_session)
    assert (row.read_cursor, row.consecutive_failures, row.last_error) == ("1:2", 0, None)
    assert len(stored(db_session)) == 3  # nothing was skipped by the outage


@pytest.mark.parametrize(
    ("error", "expected"), [(OSError("refused"), "OSError"), (imaplib.IMAP4.error("login"), "error")]
)
def test_connection_failure_marks_every_folder(
    db_session: Session, run_inbox: Callable, error: Exception, expected: str
) -> None:
    def connect(account):
        raise error

    run = run_inbox(connect=connect)
    assert run.status == "succeeded" and run.summary["foldersFailed"] == 2
    for folder in (ALL_MAIL, SPAM):
        row = state(db_session, folder)
        assert (row.consecutive_failures, row.last_error, row.read_cursor) == (1, expected, None)


def test_an_unreadable_secret_reads_nothing(
    db_session: Session, imap: FakeImap, run_inbox: Callable, account, app_settings, caplog
) -> None:
    """B111: a secret encrypted with other keys (a database copied from another server) is not set up."""
    other = Crypto([("x1", Fernet.generate_key())])
    encrypt_secret(account, IMAP_PASSWORD, other)
    db_session.flush()
    caplog.set_level(logging.WARNING)
    run_inbox(manual=True)
    assert imap.commands == [] and db_session.scalars(select(OnboardingInboxState)).first() is None
    assert any(getattr(r, "reason", None) == "secret unreadable" for r in caplog.records)
    assert inbox_reader_has_work(db_session, settings=app_settings) is True  # decrypt=False: it looks set up


def test_no_provider_in_use_has_no_inbox_work(db_session: Session, account, app_settings) -> None:
    account.active = False
    db_session.flush()
    assert inbox_reader_has_work(db_session, settings=app_settings) is False


def test_logs_never_carry_addresses_or_bodies(
    db_session: Session, imap: FakeImap, run_inbox: Callable, airport_email, caplog
) -> None:
    _, _, _, email = airport_email
    caplog.set_level(logging.DEBUG)
    imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), body="1.2 Slots: secret-slots@example.org\n"))
    run_inbox()
    text = " ".join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    assert "secret-slots" not in text and "director@example.org" not in text and IMAP_PASSWORD not in text
    assert db_session.scalars(select(CoreChangeSet)).first() is not None  # the reply was processed
    assert db_session.scalars(select(CoreFieldChange)).first() is not None


# --- B33: every error of one message except an outage skips that message -----------------------------------------


def assert_skipped_and_next_stored(db_session: Session, run, caplog, error: str) -> None:
    assert run.status == "succeeded" and run.summary["foldersFailed"] == 0
    assert (run.summary["messagesFailed"], run.summary["messagesStored"]) == (1, 1)
    assert [row.subject for row in stored(db_session)] == ["after"]
    row = state(db_session)
    assert (row.read_cursor, row.consecutive_failures, row.last_error) == ("1:2", 0, None)
    [record] = [r for r in caplog.records if r.getMessage() == "inbox_message_failed"]
    assert (record.folder, record.ref, record.error) == (ALL_MAIL, "1", error)


def test_b33_a_from_header_that_breaks_the_parser_is_skipped(
    db_session: Session, imap: FakeImap, run_inbox: Callable, caplog, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address parser failing on one message. Raised here: ``From: a@[`` did it until Python 3.13.14."""
    parse = inbox_reader.sender

    def broken(message):
        if message["Subject"] == "probe":
            raise AttributeError("broken address")
        return parse(message)

    monkeypatch.setattr(inbox_reader, "sender", broken)
    imap.add(ALL_MAIL, tagged(subject="probe"))
    imap.add(ALL_MAIL, tagged(subject="after"))
    caplog.set_level(logging.WARNING)
    assert_skipped_and_next_stored(db_session, run_inbox(), caplog, "AttributeError")


@pytest.mark.parametrize("how", ["no", "imap-error"], ids=["fetch-no", "imap4-error"])
def test_b33_a_failed_fetch_of_one_message_is_skipped(
    db_session: Session, imap: FakeImap, run_inbox: Callable, caplog, how: str
) -> None:
    imap.add(ALL_MAIL, tagged(subject="lost"))
    imap.add(ALL_MAIL, tagged(subject="after"))
    if how == "no":
        imap.no_uid.add(1)
    else:
        imap.fail_uid[1] = imaplib.IMAP4.error("FETCH BAD")
    caplog.set_level(logging.WARNING)
    assert_skipped_and_next_stored(db_session, run_inbox(), caplog, "ImapError" if how == "no" else "error")


# --- B108: the reader works through any InboxSource ----------------------------------------------------------------


class ListSource:
    """A non-IMAP source serving ``messages`` (ref → raw) in ``ALL_MAIL``; bookmarks ``after-<ref>``; a fetch of
    ``outage_at`` raises ``InboxUnavailable`` as a provider's timeout would."""

    received_via = "graph"

    def __init__(self, messages: dict[str, bytes]) -> None:
        self.messages = messages
        self.outage_at: str | None = None
        self.closed = False

    def new_messages(self, folder: str, cursor: str | None, limit: int) -> Batch:
        if folder != ALL_MAIL:
            return Batch(messages=[], end_cursor=cursor)
        refs = list(self.messages)
        done = refs.index(cursor.removeprefix("after-")) + 1 if cursor else 0
        rest = refs[done : done + limit]
        found = [NewMessage(ref=ref, cursor_after=f"after-{ref}", imap_uidvalidity=None, imap_uid=None) for ref in rest]
        return Batch(messages=found, end_cursor=found[-1].cursor_after if found else cursor)

    def fetch_headers(self, folder: str, ref: str) -> bytes | None:
        if ref == self.outage_at:
            raise InboxUnavailable("ConnectTimeout")
        return self.messages[ref]

    def fetch_message(self, folder: str, ref: str, max_bytes: int) -> bytes | object | None:
        return self.messages[ref]

    def close(self) -> None:
        self.closed = True


def test_any_source_outage_keeps_the_bookmark_and_records_the_original_class(
    db_session: Session, run_inbox: Callable, frozen: Clock
) -> None:
    source = ListSource({"a": tagged(), "b": tagged(), "c": tagged()})
    source.outage_at = "b"
    run = run_inbox(connect=lambda account: source)
    assert run.status == "succeeded" and run.summary["foldersFailed"] == 1 and source.closed
    row = state(db_session)
    assert (row.read_cursor, row.consecutive_failures, row.last_error) == ("after-a", 1, "ConnectTimeout")
    [inbound] = stored(db_session)
    assert (inbound.received_via, inbound.mailbox, inbound.imap_uidvalidity, inbound.imap_uid) == (
        "graph",
        SENDER_ADDRESS,
        None,
        None,
    )
    source.outage_at = None
    frozen.now = NOW + LATER
    run_inbox(connect=lambda account: source)
    row = state(db_session)
    assert (row.read_cursor, row.consecutive_failures, row.last_error) == ("after-c", 0, None)
    assert len(stored(db_session)) == 3  # nothing was skipped by the outage


def test_an_outage_while_connecting_records_the_original_class(db_session: Session, run_inbox: Callable) -> None:
    def connect(account):
        raise InboxUnavailable("HTTP429")

    run_inbox(connect=connect)
    assert {state(db_session, folder).last_error for folder in (ALL_MAIL, SPAM)} == {"HTTP429"}


def graph_with(raw: bytes, *, without: str | None = None) -> FakeGraph:
    """A mock Graph with one message, in the first folder; ``without``: a header its header list leaves out."""
    headers = [
        {"name": name, "value": str(value)} for name, value in matching.parse_headers(raw).items() if name != without
    ]

    def delta(request: httpx.Request) -> httpx.Response:
        items = [] if "Spam" in str(request.url) else [{"id": "AAMk-1", "internetMessageHeaders": headers}]
        return httpx.Response(200, json={"value": items, "@odata.deltaLink": DELTA_LINK})

    return FakeGraph(delta, httpx.Response(200, content=raw), delta)  # All Mail, its message, Spam


def test_reading_through_graph_end_to_end(db_session: Session, run_inbox: Callable, airport_email) -> None:
    """The real ``GraphSource`` against a mock Graph (PRD Graph mail §6.4): a reply is stored with
    ``received_via='graph'``, its headers come from the delta call, and the folder keeps the delta link."""
    _, _, _, email = airport_email
    raw = message(in_reply_to=email.message_id, subject="graph reply")
    fake = graph_with(raw)
    run = run_inbox(connect=lambda account: fake.source())
    assert run.summary["messagesStored"] == 1 and run.summary["foldersFailed"] == 0
    [inbound] = stored(db_session)
    assert (inbound.received_via, inbound.kind, inbound.matched_email_id) == ("graph", "reply", email.id)
    assert (inbound.imap_uid, inbound.imap_uidvalidity) == (None, None)
    assert state(db_session, ALL_MAIL).read_cursor == DELTA_LINK
    assert all(r.method == "GET" for r in fake.requests)
    assert [r.url.path.endswith("/$value") for r in fake.requests].count(True) == 1  # headers needed no request


def test_microsoft_bounce_is_recognised_without_its_type_in_the_header_list(
    db_session: Session, run_inbox: Callable, data: Data, airport_email
) -> None:
    """Exchange's bounce whose ``Content-Type`` is missing from Graph's header list: the full message decides."""
    _, recipient, _, email = airport_email
    data.email_recipient(email, "to", email_address=recipient.email, recipient_id=recipient.id)
    diagnostic = "smtp;550 5.4.1 Recipient address rejected: Access denied."
    raw = bounce(email.message_id, [(recipient.email, "5.4.1", diagnostic)], microsoft=True)
    fake = graph_with(raw, without="Content-Type")
    run = run_inbox(connect=lambda account: fake.source())
    assert run.summary["bounces"] == 1
    [inbound] = stored(db_session)
    assert (inbound.kind, inbound.match_status, inbound.matched_email_id) == ("bounce", "matched", email.id)
    recipient = db_session.get(OnboardingRecipient, recipient.id)
    assert (recipient.bounced_at, recipient.bounce_reason) == (NOW, diagnostic)
