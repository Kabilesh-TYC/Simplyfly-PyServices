"""The MS4 demo, end to end (PRD API §27): an airport with recipients; the scheduler starts a cycle; the sender
delivers through the file mailer (the ``.eml`` has the stored Message-ID, To / Cc and the ``+onb-`` Reply-To); the
daily limit and the window hold; a ``sending`` email older than 10 minutes becomes ``unknown`` and is never resent."""

from collections.abc import Callable
from datetime import timedelta
from email import message_from_bytes
from email.policy import default as default_policy
from email.utils import parseaddr
from pathlib import Path

from api.factory import Data
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.config import Settings
from pyservices.core.crypto import token_hash
from pyservices.core.mailer import FileMailer
from pyservices.modules.onboarding.models import OnboardingAirport, OnboardingEmail

from .conftest import NOW, SENDER_ADDRESS, Clock


def emails_of(db_session: Session, airport: OnboardingAirport) -> list[OnboardingEmail]:
    return list(
        db_session.scalars(
            select(OnboardingEmail)
            .where(OnboardingEmail.airport_id == airport.id)
            .order_by(OnboardingEmail.sequence_in_cycle, OnboardingEmail.id)
        )
    )


def eml_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.eml")) if directory.is_dir() else []


def test_ms4_demo(
    run_scheduler: Callable,
    run_sender: Callable,
    data: Data,
    db_session: Session,
    app_settings: Settings,
    frozen: Clock,
) -> None:
    mailer = FileMailer(directory=app_settings.mail_file_dir, from_address=SENDER_ADDRESS)  # .eml files under tmp_path
    assert isinstance(mailer, FileMailer)
    mail_dir = mailer.directory
    data.setting("mailing.enabled", True)
    data.setting("mailing.daily_limit", 3)
    data.setting("reminders.schedule_days", [7, 1])
    first = data.airport(name="First Test Airport")
    director = data.recipient(first, name="Ms Director", email="director@first.example.com")
    manager = data.recipient(first, designation="terminal_manager", email="manager@first.example.com")

    # The scheduler starts the first cycle; the sender delivers it to the file mailbox.
    assert run_scheduler().summary["cyclesStarted"] == 1
    [request] = emails_of(db_session, first)
    assert (request.kind, request.status, request.settings_snapshot["ignoreWindow"]) == ("request", "queued", True)
    assert run_sender(mailer).summary["sent"] == 1
    [path] = eml_files(mail_dir)
    assert path == mailer.path_for(request.message_id)
    message = message_from_bytes(path.read_bytes(), policy=default_policy)
    assert message["Message-ID"] == request.message_id  # the stored one, exactly
    assert (message["To"], message["Cc"]) == (director.email, manager.email)
    assert parseaddr(message["From"]) == ("SIMPLYFLY.AERO", SENDER_ADDRESS)
    reply_to = message["Reply-To"]
    local, domain = SENDER_ADDRESS.split("@")
    assert reply_to.startswith(f"{local}+onb-") and reply_to.endswith(f"@{domain}")
    reply_token = reply_to[len(local) + len("+onb-") : -len(domain) - 1]
    request = db_session.get(OnboardingEmail, request.id)
    assert token_hash(reply_token) == request.reply_token_hash  # the token belongs to this email
    assert message.get_content_type() == "multipart/alternative"
    assert "First Test Airport" in message.get_body(("plain",)).get_content()
    assert "Dear Ms Director," in message.get_body(("html",)).get_content()
    assert request.status == "sent"

    # The daily limit holds: 2 addresses sent today + 2 more > 3.
    second = data.airport(name="Second Test Airport")
    data.recipient(second)
    data.recipient(second, designation="terminal_manager")
    run_scheduler()
    [waiting] = emails_of(db_session, second)
    run = run_sender(mailer)
    assert (run.summary["limitReached"], run.summary["sent"]) == (1, 0)
    assert db_session.get(OnboardingEmail, waiting.id).status == "queued" and len(eml_files(mail_dir)) == 1

    # A week later at 19:00 local (outside the window): the first airport's reminder waits for the window, while the
    # second airport's first request (ignoreWindow) goes out on the new day.
    frozen.now = NOW + timedelta(days=7, hours=7)
    assert run_scheduler().summary["remindersQueued"] == 1
    _, reminder = emails_of(db_session, first)
    run = run_sender(mailer)
    assert (run.summary["sent"], run.summary["skippedWindow"]) == (1, 1)
    assert db_session.get(OnboardingEmail, waiting.id).status == "sent"
    assert db_session.get(OnboardingEmail, reminder.id).status == "queued" and len(eml_files(mail_dir)) == 2

    # The worker died after commit 1: the reminder stays `sending`; after 10 minutes it is `unknown`, never resent.
    reminder = db_session.get(OnboardingEmail, reminder.id)
    reminder.status, reminder.sending_started_at = "sending", frozen.now
    data.commit()
    frozen.now += timedelta(minutes=10, seconds=1)
    assert run_sender(mailer).summary["stuckToUnknown"] == 1
    frozen.now = NOW + timedelta(days=9)  # inside the window, over a day after the unknown one (B113)
    run_sender(mailer)
    run_scheduler()
    run_sender(mailer)
    assert db_session.get(OnboardingEmail, reminder.id).status == "unknown"
    assert not mailer.path_for(reminder.message_id).exists()  # the unknown email itself is never resent
    # The scheduler's next reminder is a new email with its own Message-ID (the unknown one was never `sent`).
    _, _, next_reminder = emails_of(db_session, first)
    assert (next_reminder.sequence_in_cycle, next_reminder.status) == (3, "sent")
    assert next_reminder.message_id != reminder.message_id
    assert len(eml_files(mail_dir)) == 3
