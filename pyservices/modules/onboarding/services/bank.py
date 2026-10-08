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

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import crypto as core_crypto
from pyservices.core import masking
from pyservices.core.crypto import Crypto
from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
)
from pyservices.modules.onboarding.schemas.bank import (
    AccountMeta,
    AccountValidation,
    AlsoUsedBy,
    BankAccountMasked,
    MismatchAck,
)
from pyservices.modules.onboarding.schemas.common import UserRef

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
