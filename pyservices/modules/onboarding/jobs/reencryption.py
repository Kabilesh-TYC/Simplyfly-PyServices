"""Re-encryption job (PRD API §23.9), manual only.

For bank accounts, bank validations, answer sets (raw payload), inbound emails (bodies), Zoho Forms deliveries
(payload, B73), vendors' bank details (B118), ``core_field_change_secrets``, ``core_mail_accounts`` (the mail secrets,
B111) and ``core_files``: rows whose ``enc_key_id`` is not the current key get every encrypted column re-encrypted with
the current key (``Crypto.reencrypt``; files through ``FileService.reencrypt``) and ``enc_key_id`` set. Bank accounts
whose ``hmac_key_id`` is not the current HMAC key get the HMAC recomputed from the decrypted IFSC and account number.

Batches of 200: each batch is read ``FOR UPDATE`` and written in one transaction (one commit per batch), so a value
changed meanwhile is never overwritten with its old value. Counts go to the run summary; no ``lock_version`` change and
no history entry. A file whose content was deleted has nothing to re-encrypt and is left as it is.
"""

from collections.abc import Callable, Sequence
from typing import Any

from sqlalchemy import ColumnElement, or_, select
from sqlalchemy.orm import Session

from pyservices.core import crypto
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto, Hmac
from pyservices.core.jobs import JobContext
from pyservices.core.models.core import CoreFieldChangeSecret, CoreFile, CoreMailAccount
from pyservices.core.storage import FileService
from pyservices.modules.onboarding.jobs.retention import file_service
from pyservices.modules.onboarding.models import (
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingInboundEmail,
    OnboardingVendor,
    OnboardingZohoSubmission,
)

BATCH = 200
BANK_COLUMNS = (
    "account_holder_enc",
    "bank_branch_enc",
    "account_number_enc",
    "ifsc_enc",
    "billing_email_enc",
    "fee_description_enc",
)
SUMMARY_KEYS = (
    "bankAccounts",
    "bankAccountHmacs",
    "bankValidations",
    "answerSets",
    "inboundEmails",
    "zohoSubmissions",
    "vendorBankDetails",
    "historySecrets",
    "mailAccounts",
    "files",
)


class Reencryption:
    def __init__(self, ctx: JobContext, cipher: Crypto, hmac: Hmac, files: FileService) -> None:
        self.ctx = ctx
        self.session: Session = ctx.session
        self.cipher = cipher
        self.hmac = hmac
        self.files = files
        self.key = cipher.current_key_id
        self.summary = dict.fromkeys(SUMMARY_KEYS, 0)

    def run(self) -> None:
        key = self.key
        hmac_key = self.hmac.current_key_id
        bank = OnboardingAnswerBankAccount
        self._each(
            bank,
            or_(bank.enc_key_id != key, bank.hmac_key_id.is_not(None) & (bank.hmac_key_id != hmac_key)),
            self._bank_account,
        )
        validation = OnboardingBankValidation
        self._each(
            validation,
            validation.enc_key_id.is_not(None) & (validation.enc_key_id != key),
            lambda row: self._columns(row, ("name_at_bank_enc", "provider_reference_enc"), "bankValidations"),
        )
        answer_set = OnboardingAnswerSet
        self._each(
            answer_set,
            answer_set.enc_key_id.is_not(None) & (answer_set.enc_key_id != key),
            lambda row: self._columns(row, ("raw_payload_enc",), "answerSets"),
        )
        inbound = OnboardingInboundEmail
        self._each(
            inbound,
            inbound.enc_key_id.is_not(None) & (inbound.enc_key_id != key),
            lambda row: self._columns(row, ("text_body_enc", "html_body_enc"), "inboundEmails"),
        )
        zoho = OnboardingZohoSubmission
        self._each(
            zoho,
            zoho.enc_key_id.is_not(None) & (zoho.enc_key_id != key),
            lambda row: self._columns(row, ("payload_enc",), "zohoSubmissions"),
        )
        vendor = OnboardingVendor
        self._each(
            vendor,
            vendor.enc_key_id.is_not(None) & (vendor.enc_key_id != key),
            lambda row: self._columns(
                row, ("account_holder_enc", "bank_branch_enc", "account_number_enc", "ifsc_enc"), "vendorBankDetails"
            ),
        )
        secret = CoreFieldChangeSecret
        self._each(
            secret,
            secret.enc_key_id != key,
            lambda row: self._columns(row, ("old_value_enc", "new_value_enc"), "historySecrets"),
            order_by=secret.field_change_id,
        )
        account = CoreMailAccount
        self._each(
            account,
            account.enc_key_id.is_not(None) & (account.enc_key_id != key),
            lambda row: self._columns(row, ("secret_enc",), "mailAccounts"),
        )
        self._each(
            CoreFile,
            (CoreFile.enc_key_id != key) & CoreFile.content_deleted_at.is_(None),
            self._file,
        )
        self.ctx.summary.update(self.summary)

    def _each(
        self, model: Any, condition: ColumnElement[bool], handle: Callable[[Any], None], order_by: Any = None
    ) -> None:
        """Batches of 200 rows ``FOR UPDATE``, each handled and committed, until a batch is not full."""
        while True:
            rows: Sequence[Any] = self.session.scalars(
                select(model)
                .where(condition)
                .order_by(order_by if order_by is not None else model.id)
                .limit(BATCH)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).all()
            for row in rows:
                handle(row)
            self.session.flush()
            self.session.commit()
            if len(rows) < BATCH:
                return

    def _columns(self, row: Any, columns: Sequence[str], counter: str) -> None:
        for column in columns:
            token = getattr(row, column)
            if token is not None:
                setattr(row, column, self.cipher.reencrypt(token))
        row.enc_key_id = self.key
        self.summary[counter] += 1

    def _bank_account(self, row: OnboardingAnswerBankAccount) -> None:
        if row.enc_key_id != self.key:
            self._columns(row, BANK_COLUMNS, "bankAccounts")
        if row.hmac_key_id is not None and row.hmac_key_id != self.hmac.current_key_id:
            ifsc = self.cipher.decrypt_text(row.ifsc_enc)
            number = self.cipher.decrypt_text(row.account_number_enc)
            row.account_hmac = self.hmac.account(ifsc, number)
            row.hmac_key_id = self.hmac.current_key_id
            self.summary["bankAccountHmacs"] += 1

    def _file(self, row: CoreFile) -> None:
        self.files.reencrypt(row)
        self.summary["files"] += 1


def run(ctx: JobContext, *, settings: Settings) -> None:
    """The re-encryption job (§23.9); ``settings`` = the app settings (storage keys)."""
    cipher = crypto.get_crypto()
    Reencryption(ctx, cipher, crypto.get_hmac(), file_service(ctx.session, settings)).run()
