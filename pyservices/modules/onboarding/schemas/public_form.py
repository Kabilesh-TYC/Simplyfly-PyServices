"""Models of the public form group (PRD API §21)."""

import uuid
from typing import Annotated

from pydantic import Field, model_validator

from pyservices.core.http import CamelModel, RequestModel
from pyservices.core.validators import EmailAddress
from pyservices.modules.onboarding.schemas.answers import (
    AnswerInput,
    AnswerItem,
    BankInput,
    Contact,
    ContactsInput,
)
from pyservices.modules.onboarding.schemas.common import DateTimeZ
from pyservices.modules.onboarding.schemas.platform import MetaQuestion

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
    expires_at: DateTimeZ


class FileUploaded(CamelModel):
    file_id: str


class FileReference(RequestModel):
    file_id: uuid.UUID
    question_key: str
    position: Annotated[int, Field(ge=1, le=10)] | None = None  # B78: the bank account of a bank question's file


class FormSubmission(RequestModel):
    """§21.4 (the §11.1 rules apply)."""

    answers: list[AnswerInput] | None = None
    contacts: ContactsInput | None = None
    bank_accounts: list[BankInput] | None = None
    files: Annotated[list[FileReference], Field(max_length=MAX_FILES)] | None = None
    submitted_by_email: EmailAddress | None = None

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
