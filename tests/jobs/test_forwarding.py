"""B66: "Forward to a Colleague". A message to ``<sender>+onb-<token>-fwd@…`` is a forward request: the inbox reader
adds each typed address as a CC recipient (source ``forwarded``) and queues a ``forward`` email to that recipient
only; the sender sends it to that address alone; a reply to it is matched by its own token. Example.org addresses
only."""

from collections.abc import Callable

import pytest
from api.factory import Data
from fakes import FakeImap, FakeMailer
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.exceptions import WrongState
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.models.core import CoreChangeSet
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingInboundEmail,
    OnboardingRecipient,
)
from pyservices.modules.onboarding.schemas.replies import ReplyAssign
from pyservices.modules.onboarding.services.emails import requeue
from pyservices.modules.onboarding.services.forwarding import forwarded_by, typed_addresses
from pyservices.modules.onboarding.services.replies import assign_reply

from .conftest import ALL_MAIL, NOW
from .messages import SENDER_DOMAIN, SENDER_LOCAL, message, reply_address, reply_token, sent_email

COLLEAGUE = "ops.manager@example.org"
SECOND = "Accounts@Example.org"
DRAFT = (
    "Please send this request to:\n"
    "\n"
    "{addresses}\n"
    "\n"
    "Type the email address of each person who should answer, one per line, then send this email. "
    "We will email each of them this request.\n"
)


def forward_address(token: str) -> str:
    return f"{SENDER_LOCAL}+onb-{token}-fwd@{SENDER_DOMAIN}"


@pytest.fixture
def airport(data: Data) -> OnboardingAirport:
    """A live airport with a To recipient, its cycle awaiting an answer and the request sent; mailing on."""
    data.setting("mailing.enabled", True)
    airport = data.airport()
    data.recipient(airport, name="Ms Director")
    return airport


@pytest.fixture
def request_email(data: Data, airport: OnboardingAirport) -> OnboardingEmail:
    return sent_email(data, airport, data.cycle(airport))


@pytest.fixture
def ask(imap: FakeImap, request_email: OnboardingEmail) -> Callable[..., None]:
    """Puts a forward request for ``request_email`` in the mailbox; ``body`` defaults to the draft with the
    ``addresses``."""

    def put(*addresses: str, body: str | None = None, sender: str = "Ms Director <director@example.org>") -> None:
        text = body if body is not None else DRAFT.format(addresses="\n".join(addresses))
        to = forward_address(reply_token(request_email))
        imap.add(ALL_MAIL, message(body=text, to=to, sender=sender, subject="Please forward: Partnering"))

    return put


def inbound(db_session: Session) -> OnboardingInboundEmail:
    return db_session.scalars(select(OnboardingInboundEmail)).one()


def forwarded(db_session: Session, airport: OnboardingAirport) -> list[OnboardingRecipient]:
    return list(
        db_session.scalars(
            select(OnboardingRecipient)
            .where(OnboardingRecipient.airport_id == airport.id, OnboardingRecipient.source == "forwarded")
            .order_by(OnboardingRecipient.created_at, OnboardingRecipient.id)
        )
    )


def forwards(db_session: Session, airport: OnboardingAirport) -> list[OnboardingEmail]:
    return list(
        db_session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.airport_id == airport.id, OnboardingEmail.kind == "forward")
            .order_by(OnboardingEmail.created_at, OnboardingEmail.id)
        )
    )


def outcomes(db_session: Session) -> tuple[str | None, list[tuple[str, str]]]:
    result = inbound(db_session).forward_result
    return result["refused"], [(item["address"], item["outcome"]) for item in result["addresses"]]


# --- The request -----------------------------------------------------------------------------------------------------


def test_a_forward_request_adds_cc_recipients_and_queues_a_forward_to_each(
    ask: Callable, run_inbox: Callable, db_session: Session, airport: OnboardingAirport, request_email: OnboardingEmail
) -> None:
    ask(COLLEAGUE, SECOND)
    run = run_inbox()
    row = inbound(db_session)
    assert (row.kind, row.match_status, row.matched_by, row.matched_email_id) == (
        "forward_request",
        "matched",
        "token",
        request_email.id,
    )
    assert row.processing_status == "parsed"
    assert outcomes(db_session) == (None, [(COLLEAGUE, "forwarded"), (SECOND, "forwarded")])
    people = forwarded(db_session, airport)
    assert [(p.email, p.mail_role, p.designation, p.designation_other) for p in people] == [
        (COLLEAGUE, "cc", "other", "Forwarded contact"),
        (SECOND, "cc", "other", "Forwarded contact"),
    ]
    assert {p.source_inbound_email_id for p in people} == {row.id}
    emails = forwards(db_session, airport)
    assert [(e.forward_recipient_id, e.forward_inbound_email_id) for e in emails] == [(p.id, row.id) for p in people]
    assert {(e.status, e.cycle_id, e.sequence_in_cycle, e.triggered_by) for e in emails} == {
        ("queued", request_email.cycle_id, None, "system")
    }
    assert emails[0].render_context["recipientName"] == "Sir/Madam"
    assert (emails[0].template_key, emails[0].template_version) == ("forward", "2")  # B73 (1: B67)
    assert emails[0].render_context["forwardedBy"] == "Ms Director (director@example.org)"
    assert emails[0].settings_snapshot["ignoreWindow"] is False
    assert (run.summary["forwardRequests"], run.summary["forwardRequestsForwarded"]) == (1, 1)
    [change_set] = db_session.scalars(
        select(CoreChangeSet).where(CoreChangeSet.related_type == "inbound_email", CoreChangeSet.related_id == row.id)
    ).all()
    assert (change_set.source, change_set.actor_type, change_set.timeline_id) == ("system", "system", airport.id)


def test_the_sender_sends_a_forward_to_its_recipient_only(
    ask: Callable,
    run_inbox: Callable,
    run_sender: Callable,
    mailer: FakeMailer,
    db_session: Session,
    airport: OnboardingAirport,
) -> None:
    ask(COLLEAGUE)
    run_inbox()
    run_sender()
    [email] = forwards(db_session, airport)
    db_session.refresh(email)
    [sent] = mailer.sent
    assert (email.status, sent.to, sent.cc, sent.message_id) == ("sent", [COLLEAGUE], [], email.message_id)
    assert sent.reply_to == reply_address(reply_token(email))  # its own token: a plain Reply matches
    assert f"{reply_address(reply_token(email)).split('@')[0]}-fwd@" in sent.html  # the button again
    note = "<strong>Ms Director (director@example.org)</strong> asked us to send our request to you"
    assert note in sent.html  # B67: right after the greeting
    assert sent.html.index("Dear Sir/Madam,") < sent.html.index(note) < sent.html.index("Greetings from")


def test_a_reply_to_a_forward_is_matched_by_its_token_and_read(
    ask: Callable, run_inbox: Callable, imap: FakeImap, db_session: Session, airport: OnboardingAirport
) -> None:
    ask(COLLEAGUE)
    run_inbox()
    [email] = forwards(db_session, airport)
    email.status, email.sent_at = "sent", NOW
    db_session.commit()
    imap.add(ALL_MAIL, message(to=reply_address(reply_token(email)), sender=f"Ops <{COLLEAGUE}>"))
    run_inbox(manual=True)  # the folders were just checked
    reply = db_session.scalars(select(OnboardingInboundEmail).where(OnboardingInboundEmail.kind == "reply")).one()
    assert (reply.matched_by, reply.matched_email_id, reply.processing_status) == (
        "token",
        email.id,
        "answer_set_created",
    )


# --- What is forwarded -----------------------------------------------------------------------------------------------


def test_addresses_typed_once_without_ours_the_sender_or_the_quoted_part() -> None:
    text = (
        f"Please send to {COLLEAGUE}, {COLLEAGUE.upper()} and desk@example.com\n"
        "director@example.org\n"
        "desk+onb-0123456789abcdef0123@example.com\n"
        "On Tue, 6 Oct 2026 at 10:00, Desk <desk@example.com> wrote:\n"
        "> quoted@example.org\n"
    )
    assert typed_addresses(text, {"desk@example.com", "director@example.org"}) == [COLLEAGUE]


@pytest.mark.parametrize(
    ("name", "address", "expected"),
    [
        ("Ms  Director", "director@example.org", "Ms Director (director@example.org)"),
        (None, "director@example.org", "director@example.org"),
        ("director@example.org", "director@example.org", "director@example.org"),
        (None, "(missing)", None),
    ],
)
def test_forwarded_by(name: str | None, address: str, expected: str | None) -> None:
    assert forwarded_by(OnboardingInboundEmail(from_name=name, from_address=address)) == expected


def test_existing_recipient_invalid_and_limit(
    ask: Callable, run_inbox: Callable, db_session: Session, data: Data, airport: OnboardingAirport
) -> None:
    data.setting("mailing.max_forwards_per_cycle", 1)
    known = data.recipient(airport, designation="terminal_manager", email="known@example.org")
    long_address = "a" * 250 + "@example.org"
    ask("known@example.org", long_address, COLLEAGUE, SECOND)
    run_inbox()
    assert outcomes(db_session) == (
        None,
        [
            ("known@example.org", "already_recipient"),
            (long_address, "invalid"),
            (COLLEAGUE, "forwarded"),
            (SECOND, "limit_reached"),
        ],
    )
    assert inbound(db_session).forward_result["addresses"][0]["recipientId"] == known.id
    assert [p.email for p in forwarded(db_session, airport)] == [COLLEAGUE]


def test_the_limit_counts_the_cycles_earlier_forwards(
    ask: Callable, run_inbox: Callable, imap: FakeImap, db_session: Session, data: Data, airport: OnboardingAirport
) -> None:
    data.setting("mailing.max_forwards_per_cycle", 1)
    ask(COLLEAGUE)
    run_inbox()
    ask(SECOND)
    run_inbox(manual=True)  # the folders were just checked
    rows = db_session.scalars(select(OnboardingInboundEmail).order_by(OnboardingInboundEmail.received_at)).all()
    assert [row.forward_result["addresses"][0]["outcome"] for row in rows] == ["forwarded", "limit_reached"]


@pytest.mark.parametrize(
    ("setup", "refused"),
    [
        (lambda data, airport, cycle: data.setting("mailing.max_forwards_per_cycle", 0), "forwarding_off"),
        (lambda data, airport, cycle: setattr(cycle, "status", "answer_received"), "no_open_cycle"),
        (lambda data, airport, cycle: setattr(airport, "is_active", False), "airport_not_mailable"),
    ],
)
def test_refused_requests_change_nothing(
    setup: Callable,
    refused: str,
    ask: Callable,
    run_inbox: Callable,
    db_session: Session,
    data: Data,
    airport: OnboardingAirport,
    request_email: OnboardingEmail,
) -> None:
    setup(data, airport, db_session.get(OnboardingCycle, request_email.cycle_id))
    data.commit()
    ask(COLLEAGUE)
    run_inbox()
    assert outcomes(db_session) == (refused, [])
    assert (forwarded(db_session, airport), forwards(db_session, airport)) == ([], [])
    assert inbound(db_session).processing_status == "parsed"


def test_no_address_typed(ask: Callable, run_inbox: Callable, db_session: Session) -> None:
    ask()
    run_inbox()
    assert outcomes(db_session) == ("no_address", [])


def test_an_unknown_token_is_not_processed(imap: FakeImap, run_inbox: Callable, db_session: Session) -> None:
    to = forward_address("0" * 20)
    imap.add(ALL_MAIL, message(body=DRAFT.format(addresses=COLLEAGUE), to=to, sender="Someone <x@example.net>"))
    run_inbox()
    row = inbound(db_session)
    assert (row.kind, row.match_status, row.processing_status, row.forward_result) == (
        "forward_request",
        "unmatched",
        "received",
        None,
    )


# --- Sending, requeue, assign ----------------------------------------------------------------------------------------


def test_a_forward_whose_recipient_is_no_longer_usable_is_withdrawn(
    ask: Callable,
    run_inbox: Callable,
    run_sender: Callable,
    mailer: FakeMailer,
    db_session: Session,
    airport: OnboardingAirport,
) -> None:
    ask(COLLEAGUE)
    run_inbox()
    [person] = forwarded(db_session, airport)
    person.do_not_contact, person.do_not_contact_reason = True, "Asked not to be contacted"
    db_session.commit()
    run_sender()
    [email] = forwards(db_session, airport)
    db_session.refresh(email)
    assert (email.status, email.last_error, mailer.sent) == ("failed", "withdrawn: recipient not usable", [])


def _recorder(session: Session) -> Callable[[str], ChangeRecorder]:
    actor = Actor(type="admin", user_id="node-admin-1", name="Asha Rao", role="admin")
    return lambda airport_id: ChangeRecorder(
        session, module="onboarding", actor=actor, source="admin_edit", timeline=("airport", airport_id)
    )


def test_requeue_a_forward_needs_the_cycle_awaiting_an_answer_only(
    ask: Callable,
    run_inbox: Callable,
    db_session: Session,
    data: Data,
    airport: OnboardingAirport,
    request_email: OnboardingEmail,
) -> None:
    ask(COLLEAGUE)
    run_inbox()
    [email] = forwards(db_session, airport)
    email.status = "failed"
    data.email(airport, db_session.get(OnboardingCycle, request_email.cycle_id), kind="reminder", status="queued")
    db_session.commit()
    requeued = requeue(db_session, email.id, email.lock_version, _recorder(db_session), NOW)
    assert requeued.status == "queued"  # a queued reminder of the cycle does not block a forward
    requeued.status = "failed"
    db_session.get(OnboardingCycle, request_email.cycle_id).status = "answer_received"
    db_session.commit()
    with pytest.raises(HttpError) as refused:
        requeue(db_session, email.id, requeued.lock_version, _recorder(db_session), NOW)
    assert refused.value.code == "not_mailable"


def test_a_forward_request_cannot_be_assigned(
    ask: Callable, run_inbox: Callable, db_session: Session, data: Data
) -> None:
    ask(COLLEAGUE)
    run_inbox()
    row = inbound(db_session)
    other = data.airport()
    body = ReplyAssign.model_validate(
        {"airportId": other.id, "emailId": None, "reason": "Wrong airport", "lockVersion": row.lock_version}
    )
    with pytest.raises(WrongState):
        assign_reply(db_session, row.id, body, Actor(type="admin", user_id="node-admin-1", name="A", role="admin"))
