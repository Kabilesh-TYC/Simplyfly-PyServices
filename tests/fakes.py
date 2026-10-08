"""Fakes for external services in tests (PRD API §25). Nothing here opens a network connection."""

from pyservices.core.mailer import MailSendError, OutgoingEmail


class FakeMailer:
    """The ``Mailer`` interface (§24.3): records every email it accepts; ``fail_next(error)`` makes the next send
    raise that ``MailSendError`` (several calls queue several failures, one per send)."""

    def __init__(self) -> None:
        self.sent: list[OutgoingEmail] = []
        self.attempts: list[OutgoingEmail] = []  # every send call, failed ones included
        self._failures: list[MailSendError] = []

    def fail_next(self, error: MailSendError) -> None:
        self._failures.append(error)

    def send(self, email: OutgoingEmail) -> str:
        self.attempts.append(email)
        if self._failures:
            raise self._failures.pop(0)
        self.sent.append(email)
        return email.message_id
