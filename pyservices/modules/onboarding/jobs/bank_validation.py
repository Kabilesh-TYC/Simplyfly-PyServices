"""Bank validation job (PRD API §23.7 steps 2-6, B11, B17, B40).

1. ``provider`` validations still ``pending`` without ``provider_reference_enc``, requested more than 60 minutes ago
   → ``error`` ``interrupted`` (the call may have been paid; never retried automatically). Such a check alone is work
   for ``has_work`` (B41). B56: ``pending`` **with** a reference, requested more than ``CALLBACK_TIMEOUT`` (24 h) ago
   → ``error`` ``no_callback``, with the notice as for ``interrupted``; also work for ``has_work``.
2. Up to 50 ``queued`` validations, oldest first, each in its own transaction under the locks of §3.6 (airport, the
   set's notices, the answer set, the account): a removed account, a ``rejected`` set or a deleted airport ends it
   ``error`` without a call, cost or notice (``account_removed`` for a removed account, DB §8.13; ``withdrawn``
   otherwise).
3. ``ifsc_lookup``: found → ``valid`` with the bank and branch, then (while still the account's latest) a
   ``provider`` check is queued, or the ``ManualVerifier`` row is written when no provider is set; not found →
   ``invalid`` ``ifsc_not_found``; no data → ``error`` ``ifsc_lookup_unavailable``.
4. ``provider``: over budget → ``skipped_budget``; else ``pending`` with ``cost_inr`` committed **before** the call
   (B11), then ``verify``.
5. The result (``services.bank.write_result``).
6. The notice (``services.bank.draft_notice``) for every result written here; then step 6 alone for up to 50 accounts
   matching the notice condition of ``has_work`` (webhook results).

An exception in one validation (or one account of the notice pass) rolls back its own work, is logged as
``bank_validation_failed`` (ids and exception class only) and counted ``failed``; the run goes on. A failure in
``verify`` leaves the row ``pending`` with its cost counted (step 1 ends it after 60 minutes). No bank value, name at
bank or provider reference is ever logged.
"""

import logging
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import exists, select

from pyservices.core import clock
from pyservices.core import crypto as core_crypto
from pyservices.core.config import Settings
from pyservices.core.history import SYSTEM, ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.jobs import JobContext
from pyservices.modules.onboarding.bank import ifsc_lookup, provider_registry
from pyservices.modules.onboarding.bank.base import BankVerifier, IfscLookupUnavailable
from pyservices.modules.onboarding.bank.ifsc import IfscLookup
from pyservices.modules.onboarding.bank.manual import ManualVerifier
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
)
from pyservices.modules.onboarding.services import bank as bank_service
from pyservices.modules.onboarding.services.mailing import load_settings

logger = logging.getLogger(__name__)

MODULE = "onboarding"
BATCH = 50
INTERRUPTED_AFTER = timedelta(minutes=60)
CALLBACK_TIMEOUT = timedelta(hours=24)  # B56
SUMMARY_KEYS = (
    "interrupted",
    "noCallback",
    "withdrawn",
    "ifscLookups",
    "providerCalls",
    "skippedBudget",
    "noticesDrafted",
    "failed",
)


def _interrupted_condition(now: datetime) -> Any:
    """Step 2's 60-minute rule: a ``provider`` check still ``pending`` without a reference, requested more than 60
    minutes ago."""
    return (
        (OnboardingBankValidation.method == "provider")
        & (OnboardingBankValidation.status == "pending")
        & OnboardingBankValidation.provider_reference_enc.is_(None)
        & (OnboardingBankValidation.requested_at < now - INTERRUPTED_AFTER)
    )


def _no_callback_condition(now: datetime) -> Any:
    """Step 2, B56: a ``provider`` check still ``pending`` with a reference, requested more than ``CALLBACK_TIMEOUT``
    ago."""
    return (
        (OnboardingBankValidation.method == "provider")
        & (OnboardingBankValidation.status == "pending")
        & OnboardingBankValidation.provider_reference_enc.is_not(None)
        & (OnboardingBankValidation.requested_at < now - CALLBACK_TIMEOUT)
    )


def has_work(session: Any) -> bool:
    """§23.1: a ``queued`` validation exists, or an interrupted provider check (B41) or one without a callback (B56),
    or an account matches the notice condition (B40)."""
    now = clock.utcnow()
    if session.scalar(select(exists().where(OnboardingBankValidation.status == "queued"))):
        return True
    if session.scalar(select(exists().where(_interrupted_condition(now) | _no_callback_condition(now)))):
        return True
    return bool(bank_service.notice_candidates(session, load_settings(session), now, limit=1))


Locked = tuple[OnboardingAirport, OnboardingAnswerSet, OnboardingAnswerBankAccount, OnboardingBankValidation]


class BankValidationJob:
    """One run of the job."""

    def __init__(self, ctx: JobContext, company: Any, verifiers: Mapping[str, BankVerifier], ifsc: IfscLookup) -> None:
        self.ctx = ctx
        self.session = ctx.session
        self.company = company
        self.verifiers = verifiers
        self.ifsc = ifsc
        self.summary = dict.fromkeys(SUMMARY_KEYS, 0)
        self.settings: Mapping[str, Any] = {}

    def run(self) -> None:
        session = self.session
        self.settings = load_settings(session)  # read fresh at the start of every run (§23.1)
        session.commit()
        now = clock.utcnow()
        interrupted = session.scalars(
            select(OnboardingBankValidation.id)
            .where(_interrupted_condition(now) | _no_callback_condition(now))
            .order_by(OnboardingBankValidation.requested_at, OnboardingBankValidation.id)
        ).all()
        session.commit()
        for validation_id in interrupted:
            self._guarded(validation_id, self.interrupt)
        queued = session.scalars(
            select(OnboardingBankValidation.id)
            .where(OnboardingBankValidation.status == "queued")
            .order_by(OnboardingBankValidation.requested_at, OnboardingBankValidation.id)
            .limit(BATCH)
        ).all()
        session.commit()
        for validation_id in queued:
            self._guarded(validation_id, self.process)
        accounts = bank_service.notice_candidates(session, self.settings, clock.utcnow(), limit=BATCH)
        session.commit()
        for account_id in accounts:
            self._guarded(account_id, self.notice_only)
        self.ctx.summary.update(self.summary)

    def _guarded(self, key: str, step: Callable[[str], None]) -> None:
        try:
            step(key)
        except Exception as exc:  # the class only: a message could hold a value
            self.session.rollback()
            self.summary["failed"] += 1
            logger.warning(
                "bank_validation_failed",
                extra={"requestId": self.ctx.run_id, "id": key, "error": type(exc).__name__},
            )

    # --- Steps --------------------------------------------------------------------------------------------------

    def interrupt(self, validation_id: str) -> None:
        """Step 2: the 60-minute rule (no reference: the call may have been paid) → ``error`` ``interrupted``; B56, a
        reference without a callback for ``CALLBACK_TIMEOUT`` → ``error`` ``no_callback``. Never retried
        automatically; the notice as for any result."""
        airport, answer_set, account, validation = bank_service.lock_validation(self.session, validation_id)
        now = clock.utcnow()
        waited = now - validation.requested_at
        if validation.provider_reference_enc is None:
            code = "interrupted" if waited > INTERRUPTED_AFTER else None
        else:
            code = "no_callback" if waited > CALLBACK_TIMEOUT else None
        if validation.status == "pending" and code is not None:
            old = bank_service.write_status(validation, account, "error", now, error_code=code)
            self.summary["interrupted" if code == "interrupted" else "noCallback"] += 1
            self._notice((airport, answer_set, account, validation), old, now)
        self.session.commit()

    def process(self, validation_id: str) -> None:
        locked = bank_service.lock_validation(self.session, validation_id)
        airport, answer_set, account, validation = locked
        if validation.status != "queued":
            self.session.commit()
            return
        now = clock.utcnow()
        if account.removed_at is not None or answer_set.status == "rejected" or airport.deleted_at is not None:
            code = "account_removed" if account.removed_at is not None else "withdrawn"
            bank_service.write_status(validation, account, "error", now, error_code=code)  # no call, cost, notice
            self.summary["withdrawn"] += 1
            self.session.commit()
            return
        if validation.method == "ifsc_lookup":
            self._ifsc_lookup(locked, now)
        elif validation.method == "provider":
            self._provider(locked, now)
        else:  # only ifsc_lookup and provider checks are queued (§23.7 step 1, §12.5)
            self.session.commit()

    def _ifsc_lookup(self, locked: Locked, now: datetime) -> None:
        """Step 3."""
        _, _, account, validation = locked
        self.summary["ifscLookups"] += 1
        ifsc = core_crypto.get_crypto().decrypt_text(account.ifsc_enc)
        try:
            info = self.ifsc.lookup(ifsc)
        except IfscLookupUnavailable:
            old = bank_service.write_status(validation, account, "error", now, error_code="ifsc_lookup_unavailable")
        else:
            if info is None:
                old = bank_service.write_status(validation, account, "invalid", now, error_code="ifsc_not_found")
            else:
                old = bank_service.write_status(validation, account, "valid", now, ifsc=info)
                if account.latest_validation_id == validation.id and account.removed_at is None:  # B40
                    self._follow_up(account, now)
        self._notice(locked, old, now)
        self.session.commit()

    def _follow_up(self, account: OnboardingAnswerBankAccount, now: datetime) -> None:
        """Step 3, a valid IFSC: a ``provider`` check (``queued``, run next time), or the ``ManualVerifier`` row
        (``manual``, ``pending``, no call) for a person to complete with §12.6 when no provider is set. It becomes the
        account's latest."""
        provider = self.settings["bank_validation.provider"]
        follow_up = OnboardingBankValidation(
            id=new_id(), bank_account_id=account.id, triggered_by="system", requested_at=now
        )
        if provider != bank_service.NO_PROVIDER:
            follow_up.method, follow_up.provider, follow_up.status = "provider", provider, "queued"
        else:
            follow_up.method, follow_up.status = ManualVerifier.name, ManualVerifier().verify("", "", "").status
        self.session.add(follow_up)
        self.session.flush()
        account.validation_status, account.latest_validation_id = follow_up.status, follow_up.id
        account.validated_at = follow_up.completed_at

    def _provider(self, locked: Locked, now: datetime) -> None:
        """Step 4, then steps 5 and 6."""
        session = self.session
        _, _, account, validation = locked
        adapter = self.verifiers.get(validation.provider)
        if adapter is None:  # the setting names an adapter this process does not have (§23.7 gives no code)
            old = bank_service.write_status(validation, account, "error", now, error_code="provider_unavailable")
            self._notice(locked, old, now)
            session.commit()
            return
        if not bank_service.paid_check_allowed(session, self.settings, now):
            old = bank_service.write_status(validation, account, "skipped_budget", now)
            self.summary["skippedBudget"] += 1
            self._notice(locked, old, now)
            session.commit()
            return
        cipher = core_crypto.get_crypto()
        holder = None if account.account_holder_enc is None else cipher.decrypt_text(account.account_holder_enc)
        number = cipher.decrypt_text(account.account_number_enc)
        ifsc = cipher.decrypt_text(account.ifsc_enc)
        # B11: the spend counts and is committed before the call, so a crash cannot cause a second paid call.
        price = Decimal(str(self.settings["bank_validation.price_per_check_inr"]))
        bank_service.write_status(validation, account, "pending", now, cost_inr=price)
        session.commit()
        self.summary["providerCalls"] += 1
        result = adapter.verify(holder or "", number, ifsc)
        locked = bank_service.lock_validation(session, validation.id)
        _, _, account, validation = locked
        now = clock.utcnow()
        old = bank_service.write_result(validation, account, result, holder=holder, settings=self.settings, now=now)
        self._notice(locked, old, now)
        session.commit()

    def notice_only(self, account_id: str) -> None:
        """Step 6 alone, for a result written elsewhere (the webhook, §12.10)."""
        airport, answer_set, account = bank_service.lock_account(self.session, account_id, deleted_ok=True)
        validation = self.session.get(OnboardingBankValidation, account.latest_validation_id or "")
        if validation is None:  # changed since the candidates were read
            self.session.commit()
            return
        old = bank_service.status_before_result(validation)
        self._notice((airport, answer_set, account, validation), old, clock.utcnow())
        self.session.commit()

    def _notice(self, locked: Locked, old: str | None, now: datetime) -> None:
        """Step 6 in its own change set (``system``, timeline airport, related the validation)."""
        airport, answer_set, account, validation = locked
        if old is None:  # the account was not updated: no longer the latest, or removed
            return
        recorder = ChangeRecorder(
            self.session,
            module=MODULE,
            actor=SYSTEM,
            source="system",
            timeline=("airport", airport.id),
            related=("bank_validation", validation.id),
        )
        drafted = bank_service.draft_notice(
            self.session,
            airport=airport,
            answer_set=answer_set,
            account=account,
            validation=validation,
            old_status=old,
            settings=self.settings,
            company=self.company,
            recorder=recorder,
            now=now,
        )
        if drafted:
            self.summary["noticesDrafted"] += 1


def run(
    ctx: JobContext,
    *,
    settings: Settings,
    company: Any,
    verifiers: Mapping[str, BankVerifier] | None = None,
    ifsc: IfscLookup | None = None,
) -> None:
    """The bank validation job; ``settings`` = the app settings (``IFSC_DATA_FILE``, the environment for the provider
    registry); ``company`` = the company values of a notice (§24.2)."""
    registry = provider_registry(settings) if verifiers is None else verifiers
    BankValidationJob(ctx, company, registry, ifsc_lookup(settings) if ifsc is None else ifsc).run()
