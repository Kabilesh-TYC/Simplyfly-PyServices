"""Models of the public form group (PRD API §21)."""

import uuid
from typing import Annotated

from pydantic import Field, StringConstraints, model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.schemas.answers import (
    ACK_REASON_MAX,
    AnswerInput,
    AnswerItem,
    BankInput,
    BankPurpose,
    Contact,
    ContactsInput,
)
from pyservices.modules.onboarding.schemas.common import Cycle, DateTimeZ
from pyservices.modules.onboarding.schemas.platform import MetaQuestion
from pyservices.modules.onboarding.schemas.replies import ReplyListItem

MAX_FILES = 20  # §21.3 / §21.4: at most 20 files per email


class PublicAirport(CamelModel):
    name: str
    icao_code: str


class Prefill(CamelModel):
    answers: list[AnswerItem]
    contacts: list[Contact]


class PublicBankAccount(CamelModel):
    purpose: str
    position: int
    account_ending: str | None  # the last 4 characters, never the number


class PublicFormData(CamelModel):
    """§21.2."""

    airport: PublicAirport
    questionnaire_version: str
    questions: list[MetaQuestion]
    prefill: Prefill
    bank_accounts: list[PublicBankAccount]
    prefilled_from: str | None  # B126: the answer set shown, sent back with the submission
    expires_at: DateTimeZ


class FileUploaded(CamelModel):
    file_id: str


class FileReference(RequestModel):
    file_id: uuid.UUID
    question_key: str
    position: Annotated[int, Field(ge=1, le=10)] | None = None  # B78: the bank account of a bank question's file


class FormSubmission(RequestModel):
    """§21.4 (the §11.1 rules apply); ``affirmed``: the sender confirmed the answers (B91, true, else 422)."""

    answers: list[AnswerInput] | None = None
    contacts: ContactsInput | None = None
    bank_accounts: list[BankInput] | None = None
    files: Annotated[list[FileReference], Field(max_length=MAX_FILES)] | None = None
    submitted_by_email: EmailAddress | None = None
    prefilled_from: uuid.UUID | None = None  # B126: the answer set the page was filled from (``keepCurrent``)
    affirmed: bool = False

    @model_validator(mode="after")
    def _no_repeats(self) -> "FormSubmission":
        keys = [item.question_key for item in self.answers or []]
        if len(keys) != len(set(keys)):
            raise ValueError("each questionKey at most once")
        positions = [(item.purpose, item.position) for item in self.bank_accounts or []]
        if len(positions) != len(set(positions)):
            raise ValueError("each purpose and position at most once")
        return self


class FormReceived(CamelModel):
    reference: str
    received_at: DateTimeZ


# --- B89: answers entered by a person on the hosted form (§21b) ------------------------------------------------------


class ManualEntryCreate(RequestModel):
    """§21b.1: the reply the answers are typed from (matched to this airport), or the cycle awaiting the airport's
    answer that they answer (B90); neither: not from an email."""

    inbound_email_id: uuid.UUID | None = None
    cycle_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_source(self) -> "ManualEntryCreate":
        if self.inbound_email_id is not None and self.cycle_id is not None:
            raise ValueError("inboundEmailId or cycleId, not both")
        return self


class ManualEntryLink(CamelModel):
    """§21b.1: the single-use link of the form (shown in a frame of the airport page)."""

    url: str
    expires_at: DateTimeZ


class ManualEntryReplies(CamelModel):
    """§21b.1: the airport's replies whose answers are still to be entered, newest first (at most 100), and its cycle
    awaiting an answer (B90; null when it has none)."""

    items: list[ReplyListItem]
    awaiting_cycle: Cycle | None


class ReplyFileInput(RequestModel):
    """A file of the reply and the question it answers (null: none); ``position`` only for a bank question."""

    attachment_id: uuid.UUID
    question_key: str | None = None
    position: Annotated[int, Field(ge=1, le=10)] | None = None


class AccountAckInput(RequestModel):
    """The reason a name mismatch of the account at ``purpose`` / ``position`` is accepted (§11.5 step 4)."""

    purpose: BankPurpose
    position: Annotated[int, Field(ge=1, le=10)]
    reason: Annotated[str, StringConstraints(min_length=1, max_length=ACK_REASON_MAX)]


class ManualSubmission(FormSubmission):
    """§21b.4: the form's body (§21.4) without the sender's email (the reply's address is used), the affirmation, the
    reply's files and acknowledgements of name mismatches."""

    submitted_by_email: None = None
    affirmed: bool  # required here (B89)
    reply_files: Annotated[list[ReplyFileInput], Field(max_length=100)] | None = None
    bank_mismatch_acks: list[AccountAckInput] | None = None

    @model_validator(mode="after")
    def _no_repeated_files(self) -> "ManualSubmission":
        ids = [item.attachment_id for item in self.reply_files or []]
        if len(ids) != len(set(ids)):
            raise ValueError("each attachmentId at most once")
        positions = [(item.purpose, item.position) for item in self.bank_mismatch_acks or []]
        if len(positions) != len(set(positions)):
            raise ValueError("each purpose and position at most once")
        return self


class ManualEntrySaved(CamelModel):
    """§21b.4: the confirmed answer set."""

    answer_set_id: str
    reference: str
    received_at: DateTimeZ
