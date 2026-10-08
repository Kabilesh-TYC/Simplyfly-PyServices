"""Models of the platform group (PRD API §4.1, §5.3, §5.4)."""

from typing import Literal

from pyservices.core.http import CamelModel


class Option(CamelModel):
    value: str
    label: str


class MyPermissions(CamelModel):
    permissions: list[str]
    superadmin_capabilities: list[str]


class MetaSection(CamelModel):
    number: int
    title: str
    intro: str | None


class MetaQuestion(CamelModel):
    section: int  # F16: the section number
    number: str
    key: str
    label: str
    short_label: str
    answer_types: list[str]  # F16
    answer_keys: list[str]
    contact_categories: list[str]
    bank_purpose: str | None
    max_accounts: int | None
    attachments: bool


class MetaAnswerKey(CamelModel):
    key: str
    label: str
    type: Literal["yes_no", "text"]
    max_length: int | None
    question: str


class Meta(CamelModel):
    questionnaire_version: str
    sections: list[MetaSection]
    questions: list[MetaQuestion]
    answer_keys: list[MetaAnswerKey]
    contact_categories: list[Option]
    bank_purposes: list[Option]
    operator_types: list[Option]
    designations: list[Option]
    mail_roles: list[Option]
    answer_statuses: list[Option]
    mailing_states: list[Option]
    blocker_codes: list[Option]
    email_kinds: list[Option]
    email_statuses: list[Option]
    cycle_purposes: list[Option]
    cycle_statuses: list[Option]
    answer_set_statuses: list[Option]
    channels: list[Option]
    parse_methods: list[Option]
    validation_statuses: list[Option]
    match_statuses: list[Option]
    processing_statuses: list[Option]
    reply_kinds: list[Option]
    history_sources: list[Option]
    jobs: list[Option]
