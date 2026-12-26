"""Bank accounts (PRD API §12, §23.7). MS5 builds §23.7 step 1, the validation chain on arrival (B32); the §12
endpoints and the bank validation job (steps 2-6) are MS7.

Step 1, per account with account number and IFSC (others stay ``not_validated``):

a. (always) the based-on set has a live account at the same purpose / position with the same ``account_hmac`` and the
   same holder name (``holder_key``, DB §8.13, B14) whose status is ``valid``, ``invalid``, ``name_mismatch`` or
   ``error`` → a ``carry_over`` validation copying that status, score and IFSC names;
b. (``bank_validation.enabled``) else another live account with the same HMAC, the same holder name and status
   ``valid`` → ``carry_over`` ``valid``;
c. (``bank_validation.enabled``) else ``ifsc_lookup`` (``bank_validation.ifsc_lookup``) or ``provider`` (a provider
   is set), ``queued``; neither and ``bank_validation.provider = 'none'`` → the ``ManualVerifier`` row (``manual``,
   ``pending``).

The account's ``validation_status`` / ``latest_validation_id`` follow the new row. A carry-over is recorded in the
caller's recorder as a ``changed`` row ``bank_status.<purpose>.<position>`` (not sensitive, B12); ``queued`` and
``pending`` rows are routine and not recorded (B7).

MS7 adds the §12 group, step 5 (``write_result`` / ``write_status``: the one result writer of the job, §12.10) and
step 6 (``draft_notice``: the one notice writer of the job and §12.6). The job itself is ``jobs/bank_validation.py``.
History (B7): only carry-overs, a person's own §12.5 / §12.6 actions and results that draft a notice are recorded.
"""

import hmac
import logging
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from pyservices.core import crypto as core_crypto
from pyservices.core import masking
from pyservices.core.crypto import Crypto
from pyservices.core.exceptions import NotFound, WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.http import HttpError, Page, forbidden
from pyservices.core.ids import new_id
from pyservices.core.locking import bump, check_and_bump
from pyservices.modules.onboarding.bank import name_match
from pyservices.modules.onboarding.bank.base import BankVerifier, InvalidSignature, VerificationResult
from pyservices.modules.onboarding.bank.ifsc import IfscInfo
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingEmail,
)
from pyservices.modules.onboarding.schemas.bank import (
    AccountMeta,
    AccountValidation,
    AlsoUsedBy,
    BankAccountMasked,
    BankNoticeItem,
    BankValidation,
    BankValidationItems,
    MismatchAck,
    Revealed,
    ValidationTrigger,
)
from pyservices.modules.onboarding.schemas.common import UserRef

logger = logging.getLogger(__name__)

ANSWER_SETS = "onboarding_answer_sets"
ACK_FIELDS = ("mismatch_ack_by_user_id", "mismatch_ack_at", "mismatch_ack_reason")
NOTICE_WINDOW = timedelta(days=7)  # §23.1 has_work: results completed within the last 7 days
CARRIED_STATUSES = ("valid", "invalid", "name_mismatch", "error")  # step a; never not_validated / queued / pending
NO_PROVIDER = "none"


def holder_key(holder: str | None) -> str:
    """DB §8.13 (B14): uppercased, punctuation removed, whitespace collapsed; a missing holder is ``""``."""
    kept = "".join(ch for ch in (holder or "").upper() if ch.isalnum() or ch.isspace())
    return " ".join(kept.split())


def _holder(crypto: Crypto, account: OnboardingAnswerBankAccount) -> str | None:
    return None if account.account_holder_enc is None else crypto.decrypt_text(account.account_holder_enc)


def _latest(session: Session, account: OnboardingAnswerBankAccount) -> OnboardingBankValidation | None:
    if account.latest_validation_id is None:
        return None
    return session.get(OnboardingBankValidation, account.latest_validation_id)


def _source_text(session: Session, source: OnboardingAnswerBankAccount, airport_id: str, status: str) -> str:
    """§23.7: ``carried over from version <N>: <status>`` / ``… from <ICAO> version <N>: …`` / ``… from an unconfirmed
    answer set: …``."""
    answer_set = session.get(OnboardingAnswerSet, source.answer_set_id)
    if answer_set.version_number is None:
        return f"carried over from an unconfirmed answer set: {status}"
    if answer_set.airport_id == airport_id:
        return f"carried over from version {answer_set.version_number}: {status}"
    icao = session.scalar(select(OnboardingAirport.icao_code).where(OnboardingAirport.id == answer_set.airport_id))
    return f"carried over from {icao} version {answer_set.version_number}: {status}"


def _based_on_source(
    session: Session, crypto: Crypto, account: OnboardingAnswerBankAccount, key: str, based_on_id: str | None
) -> OnboardingAnswerBankAccount | None:
    """Step a."""
    if based_on_id is None:
        return None
    source = session.scalar(
        select(OnboardingAnswerBankAccount).where(
            OnboardingAnswerBankAccount.answer_set_id == based_on_id,
            OnboardingAnswerBankAccount.purpose == account.purpose,
            OnboardingAnswerBankAccount.position == account.position,
            OnboardingAnswerBankAccount.removed_at.is_(None),
        )
    )
    if (
        source is None
        or source.account_hmac != account.account_hmac
        or source.validation_status not in CARRIED_STATUSES
        or holder_key(_holder(crypto, source)) != key
    ):
        return None
    return source


def _valid_source(
    session: Session, crypto: Crypto, account: OnboardingAnswerBankAccount, key: str
) -> OnboardingAnswerBankAccount | None:
    """Step b: the most recently validated other live ``valid`` account with the same HMAC and holder name."""
    candidates = session.scalars(
        select(OnboardingAnswerBankAccount)
        .where(
            OnboardingAnswerBankAccount.account_hmac == account.account_hmac,
            OnboardingAnswerBankAccount.id != account.id,
            OnboardingAnswerBankAccount.removed_at.is_(None),
            OnboardingAnswerBankAccount.validation_status == "valid",
        )
        .order_by(OnboardingAnswerBankAccount.validated_at.desc(), OnboardingAnswerBankAccount.id)
    )
    return next((source for source in candidates if holder_key(_holder(crypto, source)) == key), None)


def validate_on_arrival(
    session: Session,
    account: OnboardingAnswerBankAccount,
    *,
    holder: str | None,
    airport_id: str,
    based_on_id: str | None,
    settings: Mapping[str, Any],
    crypto: Crypto,
    recorder: ChangeRecorder,
    label: str,
    now: datetime,
) -> OnboardingBankValidation | None:
    """§23.7 step 1 for one flushed account (``holder`` = its decrypted holder name). Returns the new validation row,
    or None when the account stays ``not_validated``."""
    if account.account_number_enc is None or account.ifsc_enc is None or account.account_hmac is None:
        return None
    key = holder_key(holder)
    enabled = settings["bank_validation.enabled"]
    source = _based_on_source(session, crypto, account, key, based_on_id)
    status = None if source is None else source.validation_status
    if source is None and enabled:
        source = _valid_source(session, crypto, account, key)
        status = None if source is None else "valid"
    validation = OnboardingBankValidation(
        id=new_id(), bank_account_id=account.id, triggered_by="system", requested_at=now
    )
    if source is not None:
        copied = _latest(session, source)
        validation.method = "carry_over"
        validation.status = status
        validation.completed_at = now
        if copied is not None:
            validation.name_match_score = copied.name_match_score
            validation.ifsc_bank_name = copied.ifsc_bank_name
            validation.ifsc_branch_name = copied.ifsc_branch_name
    elif not enabled:
        return None
    elif settings["bank_validation.ifsc_lookup"]:
        validation.method, validation.status = "ifsc_lookup", "queued"
    elif settings["bank_validation.provider"] != NO_PROVIDER:
        validation.method, validation.status = "provider", "queued"
        validation.provider = settings["bank_validation.provider"]
    else:  # the ManualVerifier row (V1): a person records the result with §12.6
        validation.method, validation.status = "manual", "pending"
    session.add(validation)
    session.flush()
    old_status = account.validation_status
    account.validation_status = validation.status
    account.latest_validation_id = validation.id
    account.validated_at = validation.completed_at
    if source is not None:
        recorder.changed(
            ANSWER_SETS,
            account.answer_set_id,
            label,
            f"bank_status.{account.purpose}.{account.position}",
            old_status,
            _source_text(session, source, airport_id, status),
        )
    session.flush()
    return validation


# --- BankAccountMasked (§4.7; built in MS6 for the AnswerSet response, reused by MS7, B34) ----------------------------

ALSO_USED_BY_MAX = 10
ALSO_USED_STATUSES = ("needs_review", "confirmed")
_MASKS: dict[str, Callable[[str], str]] = {
    "account_holder": masking.mask_name,
    "account_number": masking.mask_account_number,
    "ifsc": masking.mask_ifsc,
    "billing_email": masking.mask_email,
}
_IN_FULL = ("bank_branch", "fee_description")  # bank / branch names and fee descriptions are not masked


def _masked(crypto: Crypto, token: bytes | None, mask: Callable[[str], str] | None) -> str | None:
    if token is None:
        return None
    value = crypto.decrypt_text(token)
    return mask(value) if mask is not None else value


def also_used_by(session: Session, account: OnboardingAnswerBankAccount, airport_id: str) -> list[AlsoUsedBy]:
    """§4.7: the same ``account_hmac`` on other live airports' ``needs_review`` or ``confirmed`` sets (live accounts,
    B39), at most 10, newest first."""
    if account.account_hmac is None:
        return []
    rows = session.execute(
        select(OnboardingAnswerSet.id, OnboardingAnswerSet.airport_id, OnboardingAirport.icao_code)
        .join(OnboardingAnswerBankAccount, OnboardingAnswerBankAccount.answer_set_id == OnboardingAnswerSet.id)
        .join(OnboardingAirport, OnboardingAirport.id == OnboardingAnswerSet.airport_id)
        .where(
            OnboardingAnswerBankAccount.account_hmac == account.account_hmac,
            OnboardingAnswerBankAccount.removed_at.is_(None),
            OnboardingAnswerSet.airport_id != airport_id,
            OnboardingAnswerSet.status.in_(ALSO_USED_STATUSES),  # B39: not rejected sets
            OnboardingAirport.deleted_at.is_(None),  # B39: live airports only
        )
        .group_by(OnboardingAnswerSet.id, OnboardingAnswerSet.airport_id, OnboardingAirport.icao_code)
        .order_by(func.max(OnboardingAnswerSet.created_at).desc(), OnboardingAnswerSet.id)
        .limit(ALSO_USED_BY_MAX)
    ).all()
    return [AlsoUsedBy(airport_id=row[1], icao_code=row[2], answer_set_id=row[0]) for row in rows]


def bank_account_view(
    session: Session,
    account: OnboardingAnswerBankAccount,
    users: Callable[[str | None], UserRef | None],
    *,
    meta: Mapping[str, Any] | None,
) -> BankAccountMasked:
    """§4.7 ``BankAccountMasked``: values decrypted and masked (DB §10.5), never returned in full except bank / branch
    and fee description; ``validation`` from the account and its latest validation (``carriedOver`` = method
    ``carry_over``); ``alsoUsedBy``. ``users`` builds the §3.8 ``UserRef`` of the acknowledging user; ``meta`` is the
    set's ``field_meta`` entry ``bank.<purpose>.<position>`` (None when there is none; the caller has the set, B38)."""
    session.flush()
    crypto = core_crypto.get_crypto()
    latest = _latest(session, account)
    airport_id = session.scalar(
        select(OnboardingAnswerSet.airport_id).where(OnboardingAnswerSet.id == account.answer_set_id)
    )
    ack = None
    if account.mismatch_ack_at is not None:
        ack = MismatchAck(
            by=users(account.mismatch_ack_by_user_id), at=account.mismatch_ack_at, reason=account.mismatch_ack_reason
        )
    values = {name: _masked(crypto, getattr(account, f"{name}_enc"), mask) for name, mask in _MASKS.items()}
    values |= {name: _masked(crypto, getattr(account, f"{name}_enc"), None) for name in _IN_FULL}
    return BankAccountMasked(
        id=account.id,
        purpose=account.purpose,
        position=account.position,
        **values,
        validation=AccountValidation(
            status=account.validation_status,
            method=latest.method if latest is not None else None,
            name_match_score=latest.name_match_score if latest is not None else None,
            ifsc_bank=latest.ifsc_bank_name if latest is not None else None,
            ifsc_branch=latest.ifsc_branch_name if latest is not None else None,
            validated_at=account.validated_at,
            carried_over=latest is not None and latest.method == "carry_over",
            mismatch_ack=ack,
        ),
        also_used_by=also_used_by(session, account, airport_id),
        meta=None if meta is None else AccountMeta(source=meta.get("source"), confidence=meta.get("confidence")),
    )


# --- MS7: the bank group (§12) and the results of §23.7 steps 5 and 6 ----------------------------------------------

MODULE = "onboarding"
ACCOUNTS = "onboarding_answer_bank_accounts"
VALIDATIONS = "onboarding_bank_validations"
EMAILS = "onboarding_emails"
NOTICE_KIND = "bank_validation_notice"
OPEN_STATUSES = ("queued", "pending")  # a check not finished yet (§12.5 validation_pending)
ACCOUNT_REVEAL_FIELDS = {
    "accountNumber": "account_number",
    "ifsc": "ifsc",
    "accountHolder": "account_holder",
    "billingEmail": "billing_email",
}
VALIDATION_REVEAL_FIELDS = {"nameAtBank": "name_at_bank", "providerReference": "provider_reference"}
NOTICE_STATUSES = ("awaiting_approval", "queued", "sending", "sent", "failed", "unknown", "discarded")
NOTICE_SORTS = ("-createdAt", "createdAt")
MSG_REMOVED = "the bank account was removed"  # §12.5 / §12.6 (B40)
MSG_SWITCHED_OFF = "bank validation is switched off"  # §12.5
MSG_PENDING = "A check of this bank account is still waiting or running."
MSG_NO_PROVIDER = "No bank validation provider is set."
MSG_BUDGET = "The monthly bank validation budget does not allow another paid check."
MSG_NOT_MAILABLE = "The airport cannot be emailed: it is deleted, inactive or not contactable, or has no To recipient."
MSG_NOTICE_STATE = "Only a notice awaiting approval can be approved or discarded."
_MASKED_REFERENCE = "••••"
_STATUS_BEFORE_RESULT = {"provider": "pending", "manual": "pending", "ifsc_lookup": "queued"}  # see draft_notice

RecorderFor = Callable[[str, str | None], ChangeRecorder]  # (airport id, related validation id) -> the change set


def _account_label(airport: OnboardingAirport) -> str:
    return f"{airport.icao_code}: bank account"


def _set_label(airport: OnboardingAirport) -> str:
    return f"{airport.icao_code}: answer set"


def _status_field(account: OnboardingAnswerBankAccount) -> str:
    return f"bank_status.{account.purpose}.{account.position}"


def _airport_of(session: Session, account: OnboardingAnswerBankAccount) -> OnboardingAirport:
    return session.scalar(
        select(OnboardingAirport)
        .join(OnboardingAnswerSet, OnboardingAnswerSet.airport_id == OnboardingAirport.id)
        .where(OnboardingAnswerSet.id == account.answer_set_id)
    )


# --- Reads (§12.1, §12.3) and reveals (§12.2, §12.4) ----------------------------------------------------------------


def visible_account(session: Session, account_id: str, *, can_see_deleted: bool) -> OnboardingAnswerBankAccount:
    """404 for an unknown account, and for one of a deleted airport unless the user has ``records.delete``."""
    account = session.get(OnboardingAnswerBankAccount, account_id)
    if account is None:
        raise NotFound("bank account not found")
    if _airport_of(session, account).deleted_at is not None and not can_see_deleted:
        raise NotFound("bank account not found")
    return account


def visible_validation(session: Session, validation_id: str, *, can_see_deleted: bool) -> OnboardingBankValidation:
    validation = session.get(OnboardingBankValidation, validation_id)
    if validation is None:
        raise NotFound("bank validation not found")
    try:
        visible_account(session, validation.bank_account_id, can_see_deleted=can_see_deleted)
    except NotFound:
        raise NotFound("bank validation not found") from None
    return validation


def account_view(
    session: Session, account: OnboardingAnswerBankAccount, users: Callable[[str | None], UserRef | None]
) -> BankAccountMasked:
    """§12.1: ``BankAccountMasked`` with ``meta`` = the set's ``field_meta`` entry ``bank.<purpose>.<position>``
    (B38)."""
    answer_set = session.get(OnboardingAnswerSet, account.answer_set_id)
    meta = (answer_set.field_meta or {}).get(f"bank.{account.purpose}.{account.position}")
    return bank_account_view(session, account, users, meta=meta if isinstance(meta, dict) and meta else None)


def validation_view(
    validation: OnboardingBankValidation, users: Callable[[str | None], UserRef | None]
) -> BankValidation:
    """§4.7 ``BankValidation``: the name at the bank masked like a holder name, the provider reference ``••••``."""
    cipher = core_crypto.get_crypto()
    name = None
    if validation.name_at_bank_enc is not None:
        name = masking.mask_name(cipher.decrypt_text(validation.name_at_bank_enc))
    return BankValidation(
        id=validation.id,
        method=validation.method,
        provider=validation.provider,
        status=validation.status,
        name_at_bank=name,
        name_match_score=validation.name_match_score,
        ifsc_bank=validation.ifsc_bank_name,
        ifsc_branch=validation.ifsc_branch_name,
        provider_reference=_MASKED_REFERENCE if validation.provider_reference_enc is not None else None,
        error_code=validation.error_code,
        cost_inr=None if validation.cost_inr is None else round(float(validation.cost_inr), 2),
        triggered_by=ValidationTrigger(type=validation.triggered_by, user=users(validation.triggered_by_user_id)),
        requested_at=validation.requested_at,
        completed_at=validation.completed_at,
    )


def validations_of(
    session: Session, account: OnboardingAnswerBankAccount, users: Callable[[str | None], UserRef | None]
) -> BankValidationItems:
    """§12.3: newest first (ids are UUIDv7, so the id breaks ties of the same time in creation order)."""
    rows = session.scalars(
        select(OnboardingBankValidation)
        .where(OnboardingBankValidation.bank_account_id == account.id)
        .order_by(OnboardingBankValidation.requested_at.desc(), OnboardingBankValidation.id.desc())
    ).all()
    return BankValidationItems(items=[validation_view(row, users) for row in rows])


def _decrypted(token: bytes | None) -> str | None:
    return None if token is None else core_crypto.get_crypto().decrypt_text(token)


def reveal_account(session: Session, account: OnboardingAnswerBankAccount, field: str, actor: Any) -> Revealed:
    """§12.2: one field in full (null when empty); a change set (``access``, timeline airport) with ``viewed`` on the
    account, field = the snake_case name. Never logged."""
    column = ACCOUNT_REVEAL_FIELDS[field]
    airport = _airport_of(session, account)
    recorder = ChangeRecorder(session, module=MODULE, actor=actor, source="access", timeline=("airport", airport.id))
    recorder.viewed(ACCOUNTS, account.id, _account_label(airport), column)
    return Revealed(field=field, value=_decrypted(getattr(account, f"{column}_enc")))


def reveal_validation(session: Session, validation: OnboardingBankValidation, field: str, actor: Any) -> Revealed:
    """§12.4: as §12.2 on ``onboarding_bank_validations``."""
    column = VALIDATION_REVEAL_FIELDS[field]
    airport = _airport_of(session, session.get(OnboardingAnswerBankAccount, validation.bank_account_id))
    recorder = ChangeRecorder(session, module=MODULE, actor=actor, source="access", timeline=("airport", airport.id))
    recorder.viewed(VALIDATIONS, validation.id, f"{airport.icao_code}: bank validation", column)
    return Revealed(field=field, value=_decrypted(getattr(validation, f"{column}_enc")))


# --- Locks (§3.6) and the budget ------------------------------------------------------------------------------------


def lock_account(
    session: Session, account_id: str, *, deleted_ok: bool = False
) -> tuple[OnboardingAirport, OnboardingAnswerSet, OnboardingAnswerBankAccount]:
    """Lock order (§3.6): the airport row (404 for a deleted one unless ``deleted_ok``), the set's bank notices (emails
    come before answer sets), the answer set, then the account, each ``FOR UPDATE``."""
    from pyservices.modules.onboarding.services.airports import lock_airport

    row = session.execute(
        select(OnboardingAnswerBankAccount.answer_set_id, OnboardingAnswerSet.airport_id)
        .join(OnboardingAnswerSet, OnboardingAnswerSet.id == OnboardingAnswerBankAccount.answer_set_id)
        .where(OnboardingAnswerBankAccount.id == account_id)
    ).first()
    if row is None:
        raise NotFound("bank account not found")
    airport = lock_airport(session, row.airport_id, deleted_ok=deleted_ok)
    session.scalars(
        select(OnboardingEmail)
        .where(OnboardingEmail.answer_set_id == row.answer_set_id, OnboardingEmail.kind == NOTICE_KIND)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    answer_set = session.get(OnboardingAnswerSet, row.answer_set_id, with_for_update=True, populate_existing=True)
    account = session.get(OnboardingAnswerBankAccount, account_id, with_for_update=True, populate_existing=True)
    return airport, answer_set, account


def lock_validation(
    session: Session, validation_id: str
) -> tuple[OnboardingAirport, OnboardingAnswerSet, OnboardingAnswerBankAccount, OnboardingBankValidation]:
    """``lock_account`` (deleted airports included), then the validation ``FOR UPDATE``."""
    account_id = session.scalar(
        select(OnboardingBankValidation.bank_account_id).where(OnboardingBankValidation.id == validation_id)
    )
    if account_id is None:
        raise NotFound("bank validation not found")
    airport, answer_set, account = lock_account(session, account_id, deleted_ok=True)
    validation = session.get(OnboardingBankValidation, validation_id, with_for_update=True, populate_existing=True)
    return airport, answer_set, account, validation


def month_spend(session: Session, settings: Mapping[str, Any], now: datetime) -> Decimal:
    """B40: this month's bank spend = ``cost_inr`` of the validations requested in the local month of
    ``mailing.timezone`` (as §6 ``bankValidationSpend``)."""
    from pyservices.modules.onboarding.services.dashboard import _month

    _, start, end = _month(now, settings)
    spent = session.scalar(
        select(func.coalesce(func.sum(OnboardingBankValidation.cost_inr), 0)).where(
            OnboardingBankValidation.requested_at >= start, OnboardingBankValidation.requested_at < end
        )
    )
    return Decimal(spent)


def paid_check_allowed(session: Session, settings: Mapping[str, Any], now: datetime) -> bool:
    """§12.5 / §23.7 step 4: a price is set and this month's spend + the price stays within the monthly budget."""
    price = settings["bank_validation.price_per_check_inr"]
    if price is None:
        return False
    budget = Decimal(str(settings["bank_validation.monthly_budget_inr"]))
    return month_spend(session, settings, now) + Decimal(str(price)) <= budget


# --- §23.7 step 5 (result) and step 6 (notice) ---------------------------------------------------------------------


def write_status(
    validation: OnboardingBankValidation,
    account: OnboardingAnswerBankAccount,
    status: str,
    now: datetime,
    *,
    name_at_bank: str | None = None,
    score: int | None = None,
    reference: str | None = None,
    cost_inr: Decimal | None = None,
    error_code: str | None = None,
    ifsc: IfscInfo | None = None,
) -> str | None:
    """Step 5's writes: the result columns (``completed_at`` unless still ``pending``), then the account's
    ``validation_status`` / ``validated_at`` only while its ``latest_validation_id`` is this validation (B11) and it is
    live (DB §8.13: a removed account's late result stays on the validation); an account updated with a result gets
    its ``mismatch_ack_*`` cleared (B37 / B40). Returns the account's status before, or None when the account was not
    updated. No change set (B7)."""
    cipher = core_crypto.get_crypto()
    validation.status = status
    if name_at_bank is not None:
        validation.name_at_bank_enc = cipher.encrypt_text(name_at_bank, core_crypto.LIMIT_NAME)
        validation.enc_key_id = cipher.current_key_id
    validation.name_match_score = score
    if reference is not None:
        validation.provider_reference_enc = cipher.encrypt_text(reference, core_crypto.LIMIT_EMAIL)
        validation.enc_key_id = cipher.current_key_id
    if cost_inr is not None:
        validation.cost_inr = cost_inr
    validation.error_code = error_code
    if ifsc is not None:
        validation.ifsc_bank_name, validation.ifsc_branch_name = ifsc.bank, ifsc.branch
    if status != "pending":
        validation.completed_at = now
    if account.latest_validation_id != validation.id or account.removed_at is not None:
        return None
    before = account.validation_status
    account.validation_status = status
    account.validated_at = validation.completed_at
    if status != "pending":
        for name in ACK_FIELDS:
            setattr(account, name, None)
    return before


def write_result(
    validation: OnboardingBankValidation,
    account: OnboardingAnswerBankAccount,
    result: VerificationResult,
    *,
    holder: str | None,
    settings: Mapping[str, Any],
    now: datetime,
) -> str | None:
    """§23.7 step 5 for a verifier's result (the job and the webhook, §12.10): ``score = name_match(holder,
    name_at_bank)`` when both are present; ``valid`` with a score under ``name_match_threshold_pct`` →
    ``name_mismatch``; then ``write_status``."""
    score = None
    if result.name_at_bank and holder:
        score = name_match(holder, result.name_at_bank)
    status = result.status
    if status == "valid" and score is not None and score < settings["bank_validation.name_match_threshold_pct"]:
        status = "name_mismatch"
    return write_status(
        validation,
        account,
        status,
        now,
        name_at_bank=result.name_at_bank,
        score=score,
        reference=result.reference,
        cost_inr=result.cost_inr,
        error_code=result.error_code,
    )


def status_before_result(validation: OnboardingBankValidation) -> str:
    """For step 6 alone (webhook results): the account's status before the result -- ``pending`` for a provider or
    manual check (they finish later), ``queued`` for an IFSC lookup, ``not_validated`` for a carry-over (written on a
    new or reset account, §23.7 step 1)."""
    return _STATUS_BEFORE_RESULT.get(validation.method, "not_validated")


def draft_notice(
    session: Session,
    *,
    airport: OnboardingAirport,
    answer_set: OnboardingAnswerSet,
    account: OnboardingAnswerBankAccount,
    validation: OnboardingBankValidation,
    old_status: str | None,
    settings: Mapping[str, Any],
    company: Any,
    recorder: ChangeRecorder,
    now: datetime,
    triggered_by: str = "system",
    user_id: str | None = None,
    record: bool = True,
) -> bool:
    """§23.7 step 6, under the ``lock_account`` locks. When the result is in ``bank_validation.notice_on``, the
    validation is still the account's latest, the account is live, its airport not deleted and its set not
    ``rejected`` (B40): the account is added to the set's notice ``awaiting_approval`` (its ``lock_version`` bumped,
    B41), else a notice is queued (§24.1,
    ``awaiting_approval``). An account already named by any notice of the set is skipped. Recorded as ``changed``
    ``bank_status.<purpose>.<position>`` (old = ``old_status``, new = the result) in ``recorder`` unless ``record`` is
    false (§12.6 records that row itself). Returns True when the account was drafted or added."""
    from pyservices.modules.onboarding.services import emails as email_service

    if (
        validation.status not in settings["bank_validation.notice_on"]
        or account.latest_validation_id != validation.id
        or account.removed_at is not None
        or airport.deleted_at is not None
        or answer_set.status == "rejected"
    ):
        return False
    notices = session.scalars(
        select(OnboardingEmail)
        .where(OnboardingEmail.answer_set_id == answer_set.id, OnboardingEmail.kind == NOTICE_KIND)
        .order_by(OnboardingEmail.created_at, OnboardingEmail.id)
    ).all()
    named = {entry["bankAccountId"] for notice in notices for entry in notice.render_context.get("accounts", [])}
    if account.id in named:
        return False
    entry = email_service.notice_account(
        account.id,
        account.purpose,
        account.position,
        validation.status,
        _decrypted(account.account_number_enc) or "",
        _decrypted(account.ifsc_enc) or "",
    )
    awaiting = next((notice for notice in notices if notice.status == "awaiting_approval"), None)
    if awaiting is not None:
        context = dict(awaiting.render_context)
        awaiting.render_context = {**context, "accounts": [*context.get("accounts", []), entry]}
        bump(awaiting)  # B41: an approver who loaded the notice before gets 409 stale and sees the added account
    else:
        email_service.queue_email(
            session,
            kind=NOTICE_KIND,
            airport=airport,
            answer_set=answer_set,
            accounts=[entry],
            triggered_by=triggered_by,
            user_id=user_id,
            ignore_window=False,
            settings=settings,
            company=company,
            now=now,
        )
    if record:
        recorder.changed(
            ANSWER_SETS, answer_set.id, _set_label(airport), _status_field(account), old_status, validation.status
        )
    session.flush()
    return True


def notice_candidates(session: Session, settings: Mapping[str, Any], now: datetime, limit: int) -> list[str]:
    """§23.1 ``has_work`` / §23.7 step 6 alone: accounts whose latest validation is in ``bank_validation.notice_on``,
    completed within the last 7 days, live, in a set that is not ``rejected`` of an airport that is not deleted (B40),
    and named by no notice of that set (``JSON_CONTAINS`` on ``render_context``)."""
    notice_on = list(settings["bank_validation.notice_on"])
    if not notice_on:
        return []
    named = exists().where(
        OnboardingEmail.answer_set_id == OnboardingAnswerSet.id,
        OnboardingEmail.kind == NOTICE_KIND,
        func.json_contains(
            func.json_extract(OnboardingEmail.render_context, "$.accounts[*].bankAccountId"),
            func.json_quote(OnboardingAnswerBankAccount.id),
        )
        == 1,
    )
    return list(
        session.scalars(
            select(OnboardingAnswerBankAccount.id)
            .join(
                OnboardingBankValidation,
                OnboardingBankValidation.id == OnboardingAnswerBankAccount.latest_validation_id,
            )
            .join(OnboardingAnswerSet, OnboardingAnswerSet.id == OnboardingAnswerBankAccount.answer_set_id)
            .join(OnboardingAirport, OnboardingAirport.id == OnboardingAnswerSet.airport_id)
            .where(
                OnboardingBankValidation.status.in_(notice_on),
                OnboardingBankValidation.completed_at >= now - NOTICE_WINDOW,
                OnboardingAnswerBankAccount.removed_at.is_(None),
                OnboardingAnswerSet.status != "rejected",
                OnboardingAirport.deleted_at.is_(None),
                ~named,
            )
            .order_by(OnboardingBankValidation.completed_at, OnboardingAnswerBankAccount.id)
            .limit(limit)
        )
    )


# --- §12.5 validate, §12.6 manual validation --------------------------------------------------------------------------


def _removed(account: OnboardingAnswerBankAccount) -> None:
    if account.removed_at is not None:
        raise WrongState(MSG_REMOVED)


def request_validation(
    session: Session,
    account_id: str,
    method: str,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingBankValidation:
    """§12.5: a ``queued`` validation by the user (``triggered_by='admin'``), the account ``queued`` and pointing at
    it; recorded as ``bank_status.<purpose>.<position>`` → ``queued``. Allowed on confirmed sets."""
    from pyservices.modules.onboarding.services.airports import invalid

    airport, answer_set, account = lock_account(session, account_id)
    _removed(account)  # B40: checked first
    if not settings["bank_validation.enabled"] or (
        method == "ifsc_lookup" and not settings["bank_validation.ifsc_lookup"]
    ):
        raise WrongState(MSG_SWITCHED_OFF)
    open_check = session.scalar(
        select(OnboardingBankValidation.id)
        .where(
            OnboardingBankValidation.bank_account_id == account.id,
            OnboardingBankValidation.status.in_(OPEN_STATUSES),
        )
        .limit(1)
    )
    if open_check is not None:
        raise HttpError(409, "validation_pending", MSG_PENDING)
    if method == "provider" and settings["bank_validation.provider"] == NO_PROVIDER:
        raise HttpError(409, "no_provider", MSG_NO_PROVIDER)
    if method == "provider" and not paid_check_allowed(session, settings, now):
        raise HttpError(409, "budget_reached", MSG_BUDGET)
    if account.account_number_enc is None:
        raise invalid("accountNumber", "the bank account has no account number")
    if account.ifsc_enc is None:
        raise invalid("ifsc", "the bank account has no IFSC")
    validation = OnboardingBankValidation(
        id=new_id(),
        bank_account_id=account.id,
        method=method,
        provider=settings["bank_validation.provider"] if method == "provider" else None,
        status="queued",
        triggered_by="admin",
        requested_at=now,
    )
    recorder = recorder_for(airport.id, validation.id)
    validation.triggered_by_user_id = recorder.actor.user_id
    session.add(validation)
    session.flush()
    label = _set_label(airport)
    recorder.changed(ANSWER_SETS, answer_set.id, label, _status_field(account), account.validation_status, "queued")
    account.validation_status, account.latest_validation_id = "queued", validation.id
    session.flush()
    return validation


def record_manual_result(
    session: Session,
    account_id: str,
    status: str,
    recorder_for: RecorderFor,
    settings: Mapping[str, Any],
    company: Any,
    now: datetime,
) -> OnboardingBankValidation:
    """§12.6: the account's other ``queued`` validations end ``error`` ``superseded`` (B40; a ``provider`` call in
    flight is left); the latest ``manual`` ``pending`` row gets the result, else a new ``manual`` row by the user
    becomes the latest; the account's status, ``validated_at``, and its ``mismatch_ack_*`` cleared (B37); a result in
    ``bank_validation.notice_on`` drafts a notice (step 6). One change set: ``bank_status.<purpose>.<position>``, the
    cleared acknowledgement, and step 6's row is this one."""
    airport, answer_set, account = lock_account(session, account_id)
    _removed(account)
    latest = _latest(session, account)
    reuse = latest if latest is not None and latest.method == "manual" and latest.status == "pending" else None
    for other in session.scalars(
        select(OnboardingBankValidation).where(
            OnboardingBankValidation.bank_account_id == account.id, OnboardingBankValidation.status == "queued"
        )
    ):
        other.status, other.error_code, other.completed_at = "error", "superseded", now
    validation = reuse or OnboardingBankValidation(
        id=new_id(), bank_account_id=account.id, method="manual", triggered_by="admin", requested_at=now
    )
    recorder = recorder_for(airport.id, validation.id)
    if reuse is None:
        validation.triggered_by_user_id = recorder.actor.user_id
        session.add(validation)
    validation.status, validation.completed_at = status, now
    session.flush()
    label = _set_label(airport)
    recorder.changed(ANSWER_SETS, answer_set.id, label, _status_field(account), account.validation_status, status)
    account.validation_status, account.latest_validation_id, account.validated_at = status, validation.id, now
    prefix = f"bank.{account.purpose}.{account.position}"
    for name in ACK_FIELDS:
        recorder.changed(ANSWER_SETS, answer_set.id, label, f"{prefix}.{name}", getattr(account, name), None)
        setattr(account, name, None)
    session.flush()
    draft_notice(
        session,
        airport=airport,
        answer_set=answer_set,
        account=account,
        validation=validation,
        old_status=None,
        settings=settings,
        company=company,
        recorder=recorder,
        now=now,
        triggered_by="admin",
        user_id=recorder.actor.user_id,
        record=False,
    )
    return validation


# --- §12.7-§12.9 bank notices ----------------------------------------------------------------------------------------


def list_notices(
    session: Session,
    *,
    statuses: Sequence[str],
    airport_id: str | None,
    sort: str,
    page: int,
    limit: int,
    can_see_deleted: bool,
    users: Callable[[str | None], UserRef | None],
) -> Page[BankNoticeItem]:
    """§12.7; as §10.1, notices of deleted airports only for users with ``records.delete``; tie-breaker ``id``."""
    from pyservices.modules.onboarding.services import mailing as mailing_service

    conditions: list[Any] = [OnboardingEmail.kind == NOTICE_KIND, OnboardingEmail.status.in_(statuses)]
    if airport_id is not None:
        conditions.append(OnboardingEmail.airport_id == airport_id)
    if not can_see_deleted:
        conditions.append(OnboardingAirport.deleted_at.is_(None))

    def joined(query: Any) -> Any:
        return query.join(OnboardingAirport, OnboardingAirport.id == OnboardingEmail.airport_id).where(*conditions)

    total = session.scalar(joined(select(func.count()).select_from(OnboardingEmail)))
    order = OnboardingEmail.created_at.desc() if sort.startswith("-") else OnboardingEmail.created_at.asc()
    emails = list(
        session.scalars(
            joined(select(OnboardingEmail)).order_by(order, OnboardingEmail.id).offset((page - 1) * limit).limit(limit)
        )
    )
    items = [
        BankNoticeItem(
            **item.model_dump(),
            purposes=list(dict.fromkeys(entry["purpose"] for entry in email.render_context.get("accounts", []))),
        )
        for item, email in zip(mailing_service.email_list_items(session, emails, users), emails, strict=True)
    ]
    return Page[BankNoticeItem].of(items, total=total, page=page, limit=limit)


def _lock_notice(session: Session, email_id: str, *, deleted_ok: bool) -> tuple[OnboardingAirport, OnboardingEmail]:
    """Lock order (§3.6): the airport, then the email ``FOR UPDATE`` (a notice has no cycle); 404 unless it is a
    notice."""
    from pyservices.modules.onboarding.services.airports import lock_airport

    row = session.execute(
        select(OnboardingEmail.airport_id, OnboardingEmail.kind).where(OnboardingEmail.id == email_id)
    ).first()
    if row is None or row.kind != NOTICE_KIND:
        raise NotFound("bank notice not found")
    airport = lock_airport(session, row.airport_id, deleted_ok=deleted_ok)
    return airport, session.get(OnboardingEmail, email_id, with_for_update=True, populate_existing=True)


def _record_email(
    recorder: ChangeRecorder, airport: OnboardingAirport, email: OnboardingEmail, field: str, value: Any
) -> None:
    recorder.changed(EMAILS, email.id, f"{airport.icao_code}: {email.kind} email", field, getattr(email, field), value)
    setattr(email, field, value)


def approve_notice(
    session: Session,
    email_id: str,
    lock_version: int,
    recorder_for: Callable[[str], ChangeRecorder],
    settings: Mapping[str, Any],
    now: datetime,
) -> OnboardingEmail:
    """§12.8: only ``awaiting_approval``; 409 ``not_mailable`` when the airport is deleted, inactive or not
    contactable, or has no usable To recipient (with ``bounce.no_to_action = 'use_cc'`` a usable CC is enough, as the
    sender then uses CC as To, §23.3 step 4c). ``queued``, ``queued_at``, approver; ``ignoreWindow`` true (B122)."""
    from pyservices.modules.onboarding.services.emails import usable_recipients

    airport, email = _lock_notice(session, email_id, deleted_ok=True)
    check_and_bump(email, lock_version)
    if email.status != "awaiting_approval":
        raise WrongState(MSG_NOTICE_STATE)
    if airport.deleted_at is not None or not airport.is_active or not airport.email_contactable:
        raise HttpError(409, "not_mailable", MSG_NOT_MAILABLE)
    has_to = bool(usable_recipients(session, airport.id, "to"))
    use_cc = settings["bounce.no_to_action"] == "use_cc" and bool(usable_recipients(session, airport.id, "cc"))
    if not has_to and not use_cc:
        raise HttpError(409, "not_mailable", MSG_NOT_MAILABLE)
    recorder = recorder_for(airport.id)
    user_id = recorder.actor.user_id
    _record_email(recorder, airport, email, "status", "queued")
    _record_email(recorder, airport, email, "queued_at", now)
    _record_email(recorder, airport, email, "approved_by_user_id", user_id)
    _record_email(recorder, airport, email, "approved_at", now)
    email.settings_snapshot = {**email.settings_snapshot, "ignoreWindow": True}
    email.updated_by = user_id
    session.flush()
    return email


def discard_notice(
    session: Session,
    email_id: str,
    lock_version: int,
    reason: str,
    recorder_for: Callable[[str], ChangeRecorder],
    now: datetime,
) -> OnboardingEmail:
    """§12.9: only ``awaiting_approval``; ``discarded`` with who, when and why."""
    airport, email = _lock_notice(session, email_id, deleted_ok=False)
    check_and_bump(email, lock_version)
    if email.status != "awaiting_approval":
        raise WrongState(MSG_NOTICE_STATE)
    recorder = recorder_for(airport.id)
    user_id = recorder.actor.user_id
    _record_email(recorder, airport, email, "status", "discarded")
    _record_email(recorder, airport, email, "discarded_by_user_id", user_id)
    _record_email(recorder, airport, email, "discarded_at", now)
    _record_email(recorder, airport, email, "discard_reason", reason)
    email.updated_by = user_id
    session.flush()
    return email


# --- §12.10 webhook --------------------------------------------------------------------------------------------------


def handle_webhook(
    session: Session,
    provider: str,
    headers: Mapping[str, str],
    body: bytes,
    verifiers: Mapping[str, BankVerifier],
    settings: Mapping[str, Any],
    now: datetime,
) -> str:
    """§12.10: ``provider`` must be a registered adapter with ``handle_callback`` (404); a bad signature → 403 with
    nothing written. The ``pending`` validations of the provider are decrypted to find the reference; none →
    ``ignored`` and a WARNING without the reference. A match gets the result as §23.7 step 5 (the account only while
    this validation is its latest, B11); notice drafting is left to the worker (step 6 alone). Returns ``ok`` or
    ``ignored``."""
    adapter = verifiers.get(provider)
    if adapter is None or not adapter.has_callback():
        raise NotFound("provider not found")
    try:
        reference, result = adapter.handle_callback(headers, body)
    except InvalidSignature:
        raise forbidden() from None
    cipher = core_crypto.get_crypto()
    candidates = session.scalars(
        select(OnboardingBankValidation).where(
            OnboardingBankValidation.status == "pending",
            OnboardingBankValidation.provider == provider,
            OnboardingBankValidation.provider_reference_enc.is_not(None),
        )
    ).all()
    match = next(
        (
            row
            for row in candidates
            if hmac.compare_digest(cipher.decrypt_text(row.provider_reference_enc).encode(), reference.encode())
        ),
        None,
    )
    if match is None:
        logger.warning("bank_webhook_unknown_reference", extra={"provider": provider})
        return "ignored"
    _, _, account, validation = lock_validation(session, match.id)
    if validation.status != "pending":  # finished meanwhile (a repeated call)
        return "ok"
    write_result(validation, account, result, holder=_decrypted(account.account_holder_enc), settings=settings, now=now)
    session.flush()
    return "ok"
