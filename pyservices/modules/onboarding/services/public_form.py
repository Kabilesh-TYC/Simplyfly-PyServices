"""The hosted form (PRD API §21): token lookup, the page's content, the data, uploads and the submission.

No login: the token in the path is the key. A token that does not match ``^[A-Za-z0-9_-]{43}$`` is refused before
hashing (B23); ``token_hash(token)`` must be the ``form_token_hash`` of an email in ``sent`` / ``unknown``; an
expired link is 410 ``link_expired``; a deleted airport 404. Bank values are never shown: an existing account is
"Account ending 4321" at most.
"""

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.crypto import token_hash
from pyservices.core.exceptions import FileTooLarge, NotFound
from pyservices.core.history import Actor, ChangeRecorder
from pyservices.core.http import HttpError
from pyservices.core.ids import new_id
from pyservices.core.locking import bump
from pyservices.core.models.core import CoreFile
from pyservices.core.storage import PDF_OR_IMAGE, FileService, attachment_type
from pyservices.modules.onboarding import options, questions
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswer,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingManualEntry,
)
from pyservices.modules.onboarding.routers.platform import build_meta
from pyservices.modules.onboarding.schemas.answers import AnswerItem, Contact
from pyservices.modules.onboarding.schemas.public_form import (
    FormReceived,
    FormSubmission,
    Prefill,
    PublicAirport,
    PublicBankAccount,
    PublicFormData,
)
from pyservices.modules.onboarding.services import answers as answer_service
from pyservices.modules.onboarding.services.airports import lock_airport
from pyservices.modules.onboarding.services.answers import (
    ANSWER_KEYS,
    BankValue,
    Submission,
    checked_bank,
    checked_contacts,
    contacts_of,
    create_answer_set,
    live_accounts_of,
    plain_values,
    reject_answer_set,
)
from pyservices.modules.onboarding.services.mailing import load_settings

MODULE = "onboarding"
ATTACHMENTS = "onboarding_attachments"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{43}$")
LIVE_STATUSES = ("sent", "unknown")
FORM_META = {"source": "form", "confidence": "high"}
REPLACED_NOTE = "replaced by a newer submission"
UPLOAD_RETENTION = timedelta(days=1)  # §21.3: form uploads are deleted after 1 day unless submitted
MAX_FILES = 20
UPLOAD_LIMIT = 5 * 1024 * 1024
MSG_INVALID = "The request is invalid."
MSG_BLANK = "Please answer at least one question."
MSG_EXPIRED = "This link has expired."
AIRPORT = Actor(type="airport")  # B3: no name, email or user id
STORAGE = questions.CURRENT.QUESTION_STORAGE
# B78: the inputs the page shows per contact category (§11.1: slot requests need an email, follow-ups a phone).
CONTACT_FIELDS = {
    "slot_request": ("email",),
    "slot_followup": ("phone",),
    "aocc": ("email", "phone"),
    "atc": ("email", "phone"),
    "satco": ("email", "phone"),
}
# B129: what the page lets an airport add; more that is already saved stays shown (the server's limit: MAX_CONTACTS).
PAGE_LIMITS = {"organizations": 10, "people": 4, "lines": 4, "contacts": 10}
PEOPLE_CATEGORIES = ("aocc",)  # people without an organisation's name; the other CONTACT_FIELDS: plain lines


@dataclass(frozen=True)
class FormContext:
    """The form's link: an email's (§21), or a person's entry from the airport page (``entry``, B89)."""

    email: OnboardingEmail | None
    airport: OnboardingAirport
    entry: OnboardingManualEntry | None = None

    @property
    def upload_id(self) -> str:
        """The id the link's uploads are stored under (``form-uploads/<id>``)."""
        return self.email.id if self.email is not None else self.entry.id  # type: ignore[union-attr]

    @property
    def expires_at(self) -> datetime:
        return self.email.link_expires_at if self.email is not None else self.entry.expires_at  # type: ignore[union-attr]


def _invalid(field: str, message: str) -> HttpError:
    return HttpError(422, "validation_failed", MSG_INVALID, [{"field": field, "message": message}])


def require_an_answer(submission: Submission, files: Sequence[Any]) -> None:
    """B128: 422 when nothing at all is answered: no answer, contact or account (one without a value does not count),
    and no file for a question."""
    answered = (
        any(value is not None for value in submission.answers.values())
        or any(submission.contacts.values())
        or any(account != BankValue(account.purpose, account.position) for account in submission.bank_accounts)
    )
    if not answered and not files:
        raise HttpError(422, "validation_failed", MSG_BLANK, [{"field": "answers", "message": MSG_BLANK}])


def link_expired() -> HttpError:
    return HttpError(410, "link_expired", MSG_EXPIRED)


def find_form(session: Session, token: str, now: datetime, *, for_update: bool = False) -> FormContext:
    """§21 token lookup: 404 for a malformed token (before hashing), an unknown one or a deleted airport; 410 for an
    expired link. ``for_update``: the airport is locked first (§3.6), then the email."""
    if not TOKEN_RE.fullmatch(token):
        raise NotFound("form not found")
    query = select(OnboardingEmail).where(
        OnboardingEmail.form_token_hash == token_hash(token), OnboardingEmail.status.in_(LIVE_STATUSES)
    )
    email = session.scalar(query)
    if email is None:
        raise NotFound("form not found")
    if email.link_expires_at is None or email.link_expires_at <= now:
        raise link_expired()
    if for_update:
        airport = session.get(OnboardingAirport, email.airport_id, with_for_update=True, populate_existing=True)
    else:
        airport = session.get(OnboardingAirport, email.airport_id)
    if airport is None or airport.deleted_at is not None:
        raise NotFound("form not found")
    return FormContext(email, airport)


# --- §21.1 / §21.2 ---------------------------------------------------------------------------------------------------


def account_ending(number: str | None) -> str | None:
    """The last 4 characters of the normalised account number (as ``mask_account_number``: none below 8)."""
    if number is None:
        return None
    normalized = re.sub(r"[\s-]", "", number).upper()
    return normalized[-4:] if len(normalized) >= 8 else None


def _shown_set(session: Session, form: FormContext) -> OnboardingAnswerSet | None:
    """The set the form is filled from: the airport's own form still waiting for review (B126, the newest), as a new
    one replaces it whole; else the current set. A person's entry (B89) always starts from the current set."""
    if form.email is not None:
        waiting = session.scalars(_waiting_forms(form.airport.id)).all()
        if waiting:
            return waiting[-1]
    current_id = form.airport.current_answer_set_id
    return session.get(OnboardingAnswerSet, current_id) if current_id is not None else None


def _prefill(session: Session, answer_set: OnboardingAnswerSet | None) -> tuple[Prefill, list[PublicBankAccount]]:
    """The set's answers and contacts, and its live accounts by ending only."""
    set_id = answer_set.id if answer_set is not None else None
    answers_row = session.get(OnboardingAnswer, set_id) if set_id is not None else None
    field_meta = (answer_set.field_meta or {}) if answer_set is not None else {}
    answers = []
    for key in ANSWER_KEYS:
        meta = field_meta.get(key) if isinstance(field_meta.get(key), dict) else {}
        answers.append(
            AnswerItem(
                question_key=key,
                value=getattr(answers_row, key) if answers_row is not None else None,
                source=meta.get("source"),
                confidence=meta.get("confidence"),
            )
        )
    contacts = (
        [
            Contact(
                category=row.category,
                position=row.position,
                organization_name=row.organization_name,
                contact_person=row.contact_person,
                email=row.email,
                phone=row.phone,
            )
            for row in contacts_of(session, set_id)
        ]
        if set_id is not None
        else []
    )
    accounts = (
        [
            PublicBankAccount(
                purpose=account.purpose,
                position=account.position,
                account_ending=account_ending(plain_values(account)["account_number"]),
            )
            for account in live_accounts_of(session, set_id)
        ]
        if set_id is not None
        else []
    )
    return Prefill(answers=answers, contacts=contacts), accounts


def _current_documents(
    session: Session, airport: OnboardingAirport, shown: OnboardingAnswerSet | None
) -> dict[str, list[str]]:
    """B121: per document question, the names of the files a submission without a new one keeps: those of the set shown
    (a form still waiting for review: a newer one takes them over), else the current set's, its own or kept."""
    current_id = airport.current_answer_set_id
    current = session.get(OnboardingAnswerSet, current_id) if current_id is not None else None
    kept = answer_service.kept_documents(session, current) if current is not None else []
    names = {}
    for key in answer_service.DOCUMENT_ANSWERS:
        files: list[OnboardingAttachment] = []
        for answer_set in (shown, current):
            if answer_set is not None and not files:
                files = answer_service.question_files(session, answer_set.id, key)
        if not files:
            files = [file for file in kept if file.question_key == key]
        names[key] = [session.get(CoreFile, file.file_id).original_filename for file in files]
    return names


def _waiting_forms(airport_id: str) -> Select[tuple[OnboardingAnswerSet]]:
    """The airport's form submissions still waiting for review, oldest first (a newer one replaces them)."""
    return (
        select(OnboardingAnswerSet)
        .where(
            OnboardingAnswerSet.airport_id == airport_id,
            OnboardingAnswerSet.status == "needs_review",
            OnboardingAnswerSet.channel == "hosted_form",
        )
        .order_by(OnboardingAnswerSet.created_at, OnboardingAnswerSet.id)
    )


def form_data(session: Session, form: FormContext) -> PublicFormData:
    """§21.2."""
    shown = _shown_set(session, form)
    prefill, accounts = _prefill(session, shown)
    meta = build_meta()
    return PublicFormData(
        airport=PublicAirport(name=form.airport.name, icao_code=form.airport.icao_code),
        questionnaire_version=meta.questionnaire_version,
        questions=meta.questions,
        prefill=prefill,
        bank_accounts=accounts,
        prefilled_from=shown.id if shown is not None else None,
        expires_at=form.expires_at,
    )


def _answer_role(answer_key: str, question: Any) -> str:
    """B78: how the page shows a yes/no answer of a question with contacts or files. ``reveal``: the question's own
    yes/no (its key is the question key, e.g. ``security_team_required``) shows the contacts or files only on Yes;
    ``none``: a flag of its own (``gha_none_available``, ``atc_satco_not_applicable``) is a checkbox that hides them;
    ``plain`` otherwise."""
    if not (question.contact_categories or question.attachments):
        return "plain"
    return "reveal" if answer_key == question.key else "none"


def _people(contacts: Sequence[Contact]) -> list[dict[str, Any]]:
    """B129: the contacts by person, those under exactly the same name together (and those without one)."""
    people: dict[str | None, list[Contact]] = {}
    for contact in contacts:
        people.setdefault(contact.contact_person, []).append(contact)
    return [{"name": name, "contacts": own} for name, own in people.items()]


def _category_context(category: str, contacts: Sequence[Contact]) -> dict[str, Any]:
    """A contact category's list on the page. B129: one with organisations shows each once with its people, those
    saved under exactly the same name together; a contact without an organisation's name stands alone."""
    own = [contact for contact in contacts if contact.category == category]
    context = {"key": category, "label": options.label("contact_categories", category), "contacts": own}
    if category in PEOPLE_CATEGORIES:
        return context | {"kind": "people", "max": PAGE_LIMITS["people"], "people": _people(own)}
    if category in CONTACT_FIELDS:
        return context | {"kind": "contacts", "max": PAGE_LIMITS["contacts"], "fields": CONTACT_FIELDS[category]}
    organizations: dict[str | int, list[Contact]] = {}
    for index, contact in enumerate(own):
        organizations.setdefault(contact.organization_name or index, []).append(contact)
    cards = [{"name": group[0].organization_name, "people": _people(group)} for group in organizations.values()]
    return context | {"kind": "organizations", "max": PAGE_LIMITS["organizations"], "organizations": cards}


def page_context(session: Session, form: FormContext) -> dict[str, Any]:
    """§21.1: what ``templates/public/form.html.j2`` renders — the airport, each section's intro, the questions of
    ``questions.CURRENT`` (labels verbatim) with their inputs (§4.6), the answers and contacts of the set it is filled
    from (``_shown_set``) and when that was sent if it waits for review, its accounts by ending only, and the file
    inputs. B78: each yes/no's role (``_answer_role``), the inputs of each contact category (``CONTACT_FIELDS``) and
    whether a question's files go per account."""
    shown = _shown_set(session, form)
    waiting_since = None
    if shown is not None and shown.status == "needs_review":
        local = clock.to_zone(shown.submitted_at, load_settings(session)["mailing.timezone"])
        waiting_since = f"{local.day} {local:%b %Y}, {local:%I:%M} {'am' if local.hour < 12 else 'pm'}"
    prefill, accounts = _prefill(session, shown)
    documents = _current_documents(session, form.airport, shown)
    meta = build_meta()
    answer_keys = {item.key: item for item in meta.answer_keys}
    values = {item.question_key: item.value for item in prefill.answers}
    sections = []
    for section in meta.sections:
        items = []
        for question in (q for q in meta.questions if q.section == section.number):
            items.append(
                {
                    "number": question.number,
                    "key": question.key,
                    "label": question.label,
                    "answers": [
                        {
                            "key": key,
                            "label": answer_keys[key].label,
                            "type": answer_keys[key].type,
                            "max_length": answer_keys[key].max_length,
                            "value": values.get(key),
                            "role": _answer_role(key, question) if answer_keys[key].type == "yes_no" else "plain",
                        }
                        for key in question.answer_keys
                    ],
                    "categories": [
                        _category_context(category, prefill.contacts) for category in question.contact_categories
                    ],
                    "bank_purpose": question.bank_purpose,
                    "max_accounts": question.max_accounts,
                    "accounts": [a for a in accounts if a.purpose == question.bank_purpose],
                    "fee_description": question.bank_purpose == answer_service.FEE_DESCRIPTION_PURPOSE,
                    "attachments": question.attachments,
                    "documents": documents.get(question.key, []),
                }
            )
        sections.append({"number": section.number, "title": section.title, "intro": section.intro, "questions": items})
    return {
        "airport": {"name": form.airport.name, "icao_code": form.airport.icao_code},
        "sections": sections,
        "limits": PAGE_LIMITS,
        "max_files": MAX_FILES,
        "expires_at": form.expires_at,
        "prefilled_from": shown.id if shown is not None else None,
        "waiting_since": waiting_since,
        "manual": None,  # B89: the person's entry (services/manual_entry.py)
    }


# --- §21.3 -----------------------------------------------------------------------------------------------------------


def upload_folder(email_id: str) -> str:
    return f"form-uploads/{email_id}"


def _upload_part(email_id: str) -> str:
    """The part of a storage key that marks this email's uploads (``[<prefix>/]onboarding/form-uploads/<email_id>/``,
    DB §10.11; the email id is a UUID, so it matches no other folder)."""
    return f"{MODULE}/{upload_folder(email_id)}/"


def is_upload_of(file: CoreFile, email_id: str) -> bool:
    """The file was stored by §21.3 for this email: its key ends with ``onboarding/form-uploads/<email_id>/<id>``."""
    return file.storage_key.split("/")[-4:] == [MODULE, *upload_folder(email_id).split("/"), file.id]


def save_upload(
    session: Session, form: FormContext, files: FileService, filename: str, data: bytes, now: datetime
) -> str:
    """§21.3: PDF, Word, Excel, PNG or JPEG by content, no macros (422, B129), at most 5 MiB (413), at most 20 files per
    email (422); stored under ``form-uploads/<email_id>`` (an entry's: ``<entry_id>``, B89) and deleted after 1 day
    unless a submission uses it."""
    link = OnboardingEmail if form.email is not None else OnboardingManualEntry
    session.get(link, form.upload_id, with_for_update=True, populate_existing=True)  # one upload at a time
    if len(data) > UPLOAD_LIMIT:
        raise FileTooLarge("the file is larger than 5 MiB")
    if attachment_type(data, filename) is None:
        raise _invalid("file", "only PDF, Word, Excel, PNG or JPEG files, without macros or a password")
    used = session.scalar(
        select(func.count())
        .select_from(CoreFile)
        .where(CoreFile.storage_key.contains(_upload_part(form.upload_id), autoescape=True))
    )
    if used >= MAX_FILES:
        raise _invalid("file", f"at most {MAX_FILES} files per form")
    stored = files.save(
        module=MODULE,
        purpose="attachment",
        filename=filename,
        data=data,
        key_folder=upload_folder(form.upload_id),
        delete_after=now + UPLOAD_RETENTION,
    )
    return stored.id


# --- §21.4 -----------------------------------------------------------------------------------------------------------


def _checked_files(
    session: Session, form: FormContext, references: Sequence[Any], accounts: set[tuple[str, int]]
) -> list[tuple[CoreFile, str, int | None]]:
    """Each ``fileId`` under this email's ``form-uploads/<email_id>/`` prefix, still there and unused; each
    ``questionKey`` a question that takes attachments; ``position`` (B78) only for a bank question and only of an
    account in this submission (``accounts``: its purposes and positions, kept ones included). 422 otherwise."""
    seen: set[str] = set()
    result = []
    for index, reference in enumerate(references):
        file_id = str(reference.file_id)
        file = session.get(CoreFile, file_id, with_for_update=True)
        used = session.scalar(select(OnboardingAttachment.id).where(OnboardingAttachment.file_id == file_id))
        if (
            file is None
            or not is_upload_of(file, form.upload_id)
            or file.content_deleted_at is not None
            or used is not None
            or file_id in seen
        ):
            raise _invalid(f"files.{index}.fileId", "not an unused upload of this form")
        storage = STORAGE.get(reference.question_key)
        if storage is None or not storage.attachments:
            raise _invalid(f"files.{index}.questionKey", "this question takes no attachments")
        if storage.bank_purpose is not None and file.content_type not in PDF_OR_IMAGE:
            raise _invalid(f"files.{index}.fileId", "a cancelled cheque must be a PDF, PNG or JPEG file")
        position = reference.position
        if position is not None:
            if storage.bank_purpose is None:
                raise _invalid(f"files.{index}.position", "only for a bank question")
            if (storage.bank_purpose, position) not in accounts:
                raise _invalid(f"files.{index}.position", "no account at this position in the submission")
        seen.add(file_id)
        result.append((file, reference.question_key, position))
    return result


def _kept_from(session: Session, airport: OnboardingAirport, prefilled_from: uuid.UUID | None) -> str | None:
    """B126: the set ``keepCurrent`` copies from: the form the page showed while it is not confirmed (waiting, or
    replaced or rejected since), so the account kept is the one shown; else the current set, with any correction made
    to it. 422 for a set of another airport."""
    if prefilled_from is not None:
        shown = session.get(OnboardingAnswerSet, str(prefilled_from))
        if shown is None or shown.airport_id != airport.id:
            raise _invalid("prefilledFrom", "not answers of this airport")
        if shown.channel == "hosted_form" and shown.status != "confirmed":
            return shown.id
    return airport.current_answer_set_id


def _kept_cheques(session: Session, set_ids: Sequence[str], value: BankValue) -> list[OnboardingAttachment]:
    """B126: the cheque of a kept account: of the first of these forms that has one for the same account there (another
    form may have taken it over with the account; the same HMAC, as ``earlier_attachments``)."""
    source = value.copy_of
    for set_id in set_ids:
        same = source.answer_set_id == set_id or any(
            account.account_hmac is not None and account.account_hmac == source.account_hmac
            for account in live_accounts_of(session, set_id)
            if (account.purpose, account.position) == (value.purpose, value.position)
        )
        files = answer_service.question_files(session, set_id, value.purpose) if same else []
        cheques = [file for file in files if file.bank_position == value.position]
        if cheques:
            return cheques
    return []


def _take_over(
    session: Session,
    recorder: ChangeRecorder,
    attachments: Sequence[OnboardingAttachment],
    answer_set_id: str,
    icao: str,
) -> None:
    """Files of a form that was replaced go to the set that replaces it, and are kept."""
    for attachment in attachments:
        recorder.changed(
            ATTACHMENTS,
            attachment.id,
            f"{icao}: attachment",
            "answer_set_id",
            attachment.answer_set_id,
            answer_set_id,
        )
        attachment.answer_set_id = answer_set_id
        bump(attachment)
        session.get(CoreFile, attachment.file_id).delete_after = None


def _submission(
    session: Session, body: FormSubmission, kept_from: str | None, meta: Mapping[str, str] = FORM_META
) -> Submission:
    """The body as a submission (§11.1 rules, 422 with the field's path); ``keepCurrent`` copies the
    account at that position of the set ``kept_from``. Every part sent gets ``meta``: ``form`` / ``high``, or
    ``admin`` / ``high`` for a person's entry (B89)."""
    contacts = checked_contacts(body.contacts)
    entries = checked_bank(body.bank_accounts)
    submission = Submission()
    for item in body.answers or []:
        submission.answers[item.question_key] = item.value
        if item.value is not None:
            submission.field_meta[item.question_key] = dict(meta)
    for category, values in contacts.items():
        if values:
            submission.contacts[category] = values
            submission.field_meta[f"contacts.{category}"] = dict(meta)
    for entry in entries:
        if entry.keep_current:
            source = answer_service._keep_current_source(session, entry, kept_from)
            submission.bank_accounts.append(BankValue(entry.purpose, entry.position, copy_of=source))
        else:
            submission.bank_accounts.append(BankValue(entry.purpose, entry.position, **entry.sent))
        submission.field_meta[f"bank.{entry.purpose}.{entry.position}"] = dict(meta)
    submission.bank_accounts.sort(key=lambda value: (answer_service.BANK_PURPOSES.index(value.purpose), value.position))
    return submission


def submit(
    session: Session,
    token: str,
    body: FormSubmission,
    raw_payload: str,
    settings: Mapping[str, Any],
    now: datetime,
) -> FormReceived:
    """§21.4, one transaction and one ``airport_submission`` change set (actor ``airport`` without name, email or
    user id, B3): (1) earlier ``needs_review`` ``hosted_form`` sets of the airport rejected through
    ``reject_answer_set`` (note ``replaced by a newer submission``, reviewer NULL); (2) the new set through
    ``create_answer_set`` (``hosted_form`` / ``form``, this email and its cycle, the request JSON as raw payload);
    (3) the files as ``form_upload`` attachments of the set, ``delete_after = NULL``; a replaced set's document goes to
    the new set when that says Yes and brings none (B121), and the cheques of the accounts kept from it (B126). Lock
    order (§3.6): the airport, the cycle, the email, then the answer sets. 422 ``affirmed`` without the sender's
    confirmation (B91) or with nothing answered (B128)."""
    form = find_form(session, token, now)
    if body.affirmed is not True:
        raise _invalid("affirmed", "confirm that these answers are correct and complete")
    airport = lock_airport(session, form.airport.id)
    cycle = (
        session.get(OnboardingCycle, form.email.cycle_id, with_for_update=True, populate_existing=True)
        if form.email.cycle_id is not None
        else None
    )
    email = session.get(OnboardingEmail, form.email.id, with_for_update=True, populate_existing=True)
    form = FormContext(email, airport)
    kept_from = _kept_from(session, airport, body.prefilled_from)
    submission = _submission(session, body, kept_from)
    accounts = {(value.purpose, value.position) for value in submission.bank_accounts}
    uploads = _checked_files(session, form, body.files or [], accounts)
    require_an_answer(submission, uploads)

    answer_set_id = new_id()  # before the recorder (related)
    recorder = ChangeRecorder(
        session,
        module=MODULE,
        actor=AIRPORT,
        source="airport_submission",
        timeline=("airport", airport.id),
        related=("answer_set", answer_set_id),
    )
    earlier = session.scalars(_waiting_forms(airport.id).with_for_update()).all()
    for answer_set in earlier:
        reject_answer_set(answer_set, REPLACED_NOTE, None, recorder)
    create_answer_set(
        session,
        answer_set_id=answer_set_id,
        airport=airport,
        submission=submission,
        channel="hosted_form",
        parse_method="form",
        cycle=cycle,
        email_id=email.id,
        inbound_email=None,
        submitted_at=now,
        submitted_by_email=body.submitted_by_email,
        raw_payload=raw_payload,
        attachment_ids=[],
        recorder=recorder,
        settings=settings,
        now=now,
    )
    for file, question_key, position in uploads:
        session.add(
            OnboardingAttachment(
                id=new_id(),
                file_id=file.id,
                answer_set_id=answer_set_id,
                source="form_upload",
                question_key=question_key,
                bank_position=position,
            )
        )
        file.delete_after = None
    # The forms this one continues: the one the page showed, then those it replaces.
    continued = [answer_set.id for answer_set in reversed(earlier)]
    if kept_from != airport.current_answer_set_id:
        continued = list(dict.fromkeys([kept_from, *continued]))
    sent = {question_key for _, question_key, _ in uploads}
    for question_key, answer_key in answer_service.DOCUMENT_ANSWERS.items():  # B121
        if question_key in sent or submission.answers.get(answer_key) is not True:
            continue
        found = (answer_service.question_files(session, set_id, question_key) for set_id in continued)
        _take_over(session, recorder, next(filter(None, found), []), answer_set_id, airport.icao_code)
    if kept_from != airport.current_answer_set_id:  # B126; the current set keeps its cheques (``earlier_attachments``)
        new_cheques = {(question_key, position) for _, question_key, position in uploads}
        for value in submission.bank_accounts:
            if value.copy_of is not None and (value.purpose, value.position) not in new_cheques:
                cheques = _kept_cheques(session, continued, value)
                _take_over(session, recorder, cheques, answer_set_id, airport.icao_code)
    session.flush()
    return FormReceived(reference=answer_set_id[:8].upper(), received_at=now)
