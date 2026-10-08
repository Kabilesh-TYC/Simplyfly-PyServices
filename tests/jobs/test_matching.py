"""Matching of inbound replies (PRD API §23.4.2, §25, B9, B10): the ``+onb-`` token (also upper case), In-Reply-To,
References last to first, the sender (one airport, several, none), a match on a deleted airport skipped, and the B9
case deferred from MS4: a reply to the first copy of a requeued email matches by token and by In-Reply-To."""

from collections.abc import Callable
from datetime import timedelta

import pytest
from api.factory import Data
from fakes import FakeImap, FakeMailer
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.mailer import MailSendError
from pyservices.modules.onboarding.jobs import matching
from pyservices.modules.onboarding.models import OnboardingCycle, OnboardingEmail, OnboardingInboundEmail

from .conftest import ALL_MAIL, NOW
from .messages import message, reply_address, reply_token, sent_email
from .test_sender import queued


def match(db_session: Session, raw: bytes, sender: str = "nobody@example.net") -> matching.Match:
    return matching.match_reply(db_session, matching.parse_headers(raw), sender)


def older_cycle(data: Data, email: OnboardingEmail) -> OnboardingCycle:
    return data.session.get(OnboardingCycle, email.cycle_id)


@pytest.fixture
def first(data: Data):
    airport = data.airport()
    recipient = data.recipient(airport, email="director@example.org")
    cycle = data.cycle(airport)
    return airport, recipient, sent_email(data, airport, cycle)


def test_token(db_session: Session, first) -> None:
    airport, _, email = first
    raw = message(to=f"Desk <{reply_address(reply_token(email))}>")
    assert match(db_session, raw) == matching.Match("matched", "token", airport.id, email.id)


def test_upper_case_token(db_session: Session, first) -> None:
    """B10: some mail systems change the case of the address; the token is lowercased before hashing."""
    airport, _, email = first
    upper = reply_address(reply_token(email)).upper()
    assert "+ONB-" in upper
    assert match(db_session, message(to=upper)) == matching.Match("matched", "token", airport.id, email.id)


@pytest.mark.parametrize("header", ["Cc", "Delivered-To", "X-Original-To"])
def test_token_in_other_address_headers(db_session: Session, first, header: str) -> None:
    airport, _, email = first
    raw = message(headers={header: reply_address(reply_token(email))})
    assert match(db_session, raw).matched_by == "token"


def test_in_reply_to(db_session: Session, first) -> None:
    airport, _, email = first
    raw = message(in_reply_to=email.message_id)
    assert match(db_session, raw) == matching.Match("matched", "in_reply_to", airport.id, email.id)


def test_references_last_to_first(db_session: Session, data: Data, first) -> None:
    airport, _, older = first
    newer = sent_email(data, airport, older_cycle(data, older), kind="reminder", sequence_in_cycle=2)
    references = f"{older.message_id} <unknown@example.org> {newer.message_id} <other@example.org>"
    assert match(db_session, message(references=references)).email_id == newer.id


def test_in_reply_to_wins_over_references(db_session: Session, data: Data, first) -> None:
    airport, _, older = first
    newer = sent_email(data, airport, older_cycle(data, older), kind="reminder", sequence_in_cycle=2)
    raw = message(in_reply_to=older.message_id, references=newer.message_id)
    assert match(db_session, raw).email_id == older.id


def test_token_wins_over_in_reply_to(db_session: Session, data: Data, first) -> None:
    airport, _, email = first
    other_airport = data.airport()
    other = sent_email(data, other_airport, data.cycle(other_airport))
    raw = message(to=reply_address(reply_token(email)), in_reply_to=other.message_id)
    assert match(db_session, raw).email_id == email.id


def test_sender_of_one_airport(db_session: Session, data: Data, first) -> None:
    airport, _, email = first
    cycle = older_cycle(data, email)
    later = sent_email(data, airport, cycle, kind="reminder", sequence_in_cycle=2, sent_at=NOW + timedelta(days=7))
    sent_email(data, airport, cycle, kind="reminder", sequence_in_cycle=3, status="failed", sent_at=None)
    result = match(db_session, message(), sender="director@example.org")
    assert result == matching.Match("matched", "sender", airport.id, later.id)  # the newest sent request / reminder


def test_sender_without_a_sent_email(db_session: Session, data: Data) -> None:
    airport = data.airport()
    data.recipient(airport, email="solo@example.org")
    assert match(db_session, message(), sender="solo@example.org") == matching.Match("matched", "sender", airport.id)


def test_sender_of_several_airports_is_ambiguous(db_session: Session, data: Data, first) -> None:
    data.recipient(data.airport(), email="Director@Example.org")
    assert match(db_session, message(), sender="director@example.org") == matching.Match("ambiguous")


def test_unknown_sender_is_unmatched(db_session: Session, first) -> None:
    assert match(db_session, message(), sender="stranger@example.net") == matching.UNMATCHED


def test_deleted_recipient_does_not_match(db_session: Session, data: Data, first) -> None:
    _, recipient, _ = first
    recipient.deleted_at, recipient.deleted_by = NOW, "x"
    data.commit()
    assert match(db_session, message(), sender="director@example.org") == matching.UNMATCHED


def test_match_on_a_deleted_airport_is_skipped(db_session: Session, data: Data, first) -> None:
    airport, _, email = first
    live = data.airport()
    data.recipient(live, email="moved@example.org")
    airport.deleted_at, airport.deleted_by = NOW, "x"
    data.commit()
    raw = message(to=reply_address(reply_token(email)), in_reply_to=email.message_id)
    assert match(db_session, raw, sender="moved@example.org") == matching.Match("matched", "sender", live.id)
    assert match(db_session, raw, sender="director@example.org") == matching.UNMATCHED


def test_b9_reply_to_the_first_copy_of_a_requeued_email(
    db_session: Session,
    data: Data,
    mailer: FakeMailer,
    imap: FakeImap,
    run_sender: Callable,
    run_inbox: Callable,
) -> None:
    """The first attempt fails with a 4xx at RCPT TO and the email is sent on attempt 2; a reply to the copy of
    attempt 1 still matches by token and by In-Reply-To (the tokens and Message-ID never change)."""
    data.setting("mailing.enabled", True)
    email = queued(data, db_session, ignore_window=True)
    data.commit()
    mailer.fail_next(MailSendError("rcpt", 450, True, "SMTPRecipientsRefused"))
    run_sender()
    run_sender()
    first_copy, second_copy = mailer.attempts
    assert db_session.get(OnboardingEmail, email.id).status == "sent"
    assert (first_copy.reply_to, first_copy.message_id) == (second_copy.reply_to, second_copy.message_id)
    imap.add(ALL_MAIL, message(to=first_copy.reply_to, subject="by token"))
    imap.add(ALL_MAIL, message(to="desk@example.com", in_reply_to=first_copy.message_id, subject="by reference"))
    run_inbox()
    rows = db_session.scalars(select(OnboardingInboundEmail).order_by(OnboardingInboundEmail.imap_uid)).all()
    assert [(row.subject, row.matched_by, row.matched_email_id) for row in rows] == [
        ("by token", "token", email.id),
        ("by reference", "in_reply_to", email.id),
    ]
