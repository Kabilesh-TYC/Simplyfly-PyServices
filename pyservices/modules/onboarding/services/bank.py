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
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.crypto import Crypto
from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
)

ANSWER_SETS = "onboarding_answer_sets"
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
