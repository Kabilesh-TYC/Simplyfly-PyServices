"""Re-encryption (PRD API §23.9) with two keys: every encrypted table and the stored files move to the current key,
the HMAC is recomputed under a new HMAC key, the values stay readable once the old keys are dropped, batches of 200,
no ``lock_version`` or history change; the job is manual only (§23.1). Generated keys and fake values only."""

import os
from datetime import timedelta
from functools import partial

import pytest
from api.factory import Data
from cryptography.fernet import Fernet
from fakes import add_mail_account
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pyservices.core import crypto as crypto_module
from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto, Hmac
from pyservices.core.ids import new_id
from pyservices.core.jobs import queue_manual_run, run_job
from pyservices.core.models.core import (
    CoreChangeSet,
    CoreFieldChange,
    CoreFieldChangeSecret,
    CoreFile,
    CoreJobRun,
    CoreMailAccount,
)
from pyservices.core.storage import FileService, LocalBlobStore
from pyservices.modules.onboarding.jobs import reencryption
from pyservices.modules.onboarding.models import (
    OnboardingAnswerBankAccount,
    OnboardingAnswerSet,
    OnboardingBankValidation,
    OnboardingInboundEmail,
    OnboardingVendor,
    OnboardingZohoSubmission,
)
from pyservices.modules.onboarding.services.answers import Submission
from pyservices.worker import RegisteredJob, Worker, manual_only

from .conftest import NOW
from .test_answer_sets import bank, create
from .test_retention import inbound_row

OLD_KEY, NEW_KEY = Fernet.generate_key(), Fernet.generate_key()
OLD_HMAC, NEW_HMAC = os.urandom(32), os.urandom(32)


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Everything is written under key ``old`` / HMAC key ``h1``; ``rotate()`` makes ``new`` / ``h2`` current."""
    state = {"crypto": Crypto([("old", OLD_KEY)]), "hmac": Hmac([("h1", OLD_HMAC)])}
    monkeypatch.setattr(crypto_module, "get_crypto", lambda: state["crypto"])
    monkeypatch.setattr(crypto_module, "get_hmac", lambda: state["hmac"])

    def rotate() -> None:
        state["crypto"] = Crypto([("new", NEW_KEY), ("old", OLD_KEY)])
        state["hmac"] = Hmac([("h2", NEW_HMAC), ("h1", OLD_HMAC)])

    state["rotate"] = rotate
    return state


def run(db_session: Session, app_settings: Settings) -> CoreJobRun:
    queued, _ = queue_manual_run(db_session, "onboarding", "reencryption", "test-user")
    db_session.commit()
    result = run_job(
        "onboarding",
        "reencryption",
        partial(reencryption.run, settings=app_settings),
        trigger="manual",
        run_id=queued.id,
        connection=db_session.connection(),
    )
    db_session.expire_all()
    return result


def test_every_table_moves_to_the_new_keys(
    keys: dict, db_session: Session, data: Data, app_settings: Settings, tmp_path
) -> None:
    airport = data.airport()
    answer_set, _ = create(db_session, airport, _submission())
    [account] = db_session.scalars(
        select(OnboardingAnswerBankAccount).where(OnboardingAnswerBankAccount.answer_set_id == answer_set.id)
    ).all()
    old = keys["crypto"]
    validation = OnboardingBankValidation(
        id=new_id(),
        bank_account_id=account.id,
        method="provider",
        provider="fake",
        status="valid",
        name_at_bank_enc=old.encrypt_text("Test Airport Authority", 800),
        provider_reference_enc=old.encrypt_text("REF-0001", 319),
        triggered_by="system",
        requested_at=NOW,
        enc_key_id="old",
    )
    reply = inbound_row(old, html_body_enc=old.encrypt_text("<p>the reply</p>", 100), enc_key_id="old")
    store = LocalBlobStore(tmp_path / "storage")  # app_settings.storage_local_dir
    file = FileService(db_session, store, old, "local", "").save(
        module="onboarding", purpose="attachment", filename="slots.pdf", data=b"%PDF-1.4 test"
    )
    zoho = OnboardingZohoSubmission(  # B73
        id=new_id(),
        received_at=NOW,
        entry_hash=b"z" * 32,
        status="unmatched",
        payload_enc=old.encrypt_text('{"fields": {}, "files": []}', 1000),
        enc_key_id="old",
    )
    mail = add_mail_account(db_session, old, address="desk@example.com", secret="abcdabcdabcdabcd")  # B111
    vendor = OnboardingVendor(  # B118
        id=new_id(),
        airport_id=airport.id,
        category="mro",
        organization_name="Example MRO",
        email="ops@example.com",
        account_holder_enc=old.encrypt_text("Example MRO Ltd", 800),
        account_number_enc=old.encrypt_text("000111222333", 31),
        ifsc_enc=old.encrypt_text("ABCD0123456", 31),
        enc_key_id="old",
    )
    db_session.add_all([validation, reply, zoho, vendor])
    db_session.commit()
    secrets = db_session.scalars(select(CoreFieldChangeSecret)).all()
    assert secrets and {secret.enc_key_id for secret in secrets} == {"old"}
    locks = (db_session.get(OnboardingAnswerSet, answer_set.id).lock_version, file.lock_version)
    history = (
        db_session.scalar(select(func.count()).select_from(CoreChangeSet)),
        db_session.scalar(select(func.count()).select_from(CoreFieldChange)),
    )

    keys["rotate"]()
    result = run(db_session, app_settings)
    assert result.status == "succeeded", result.error
    assert result.summary == {
        "bankAccounts": 1,
        "bankAccountHmacs": 1,
        "bankValidations": 1,
        "answerSets": 1,
        "inboundEmails": 1,
        "zohoSubmissions": 1,
        "vendorBankDetails": 1,
        "historySecrets": len(secrets),
        "mailAccounts": 1,
        "files": 1,
    }

    # Readable with the new keys alone (the old ones dropped).
    only_new = Crypto([("new", NEW_KEY)])
    account = db_session.get(OnboardingAnswerBankAccount, account.id)
    assert (account.enc_key_id, account.hmac_key_id) == ("new", "h2")
    assert only_new.decrypt_text(account.account_number_enc) == "1234567890"
    assert only_new.decrypt_text(account.account_holder_enc) == "Test Airport Authority"
    assert account.account_hmac == Hmac([("h2", NEW_HMAC)]).account("ABCD0123456", "1234567890")
    validation = db_session.get(OnboardingBankValidation, validation.id)
    assert validation.enc_key_id == "new" and only_new.decrypt_text(validation.provider_reference_enc) == "REF-0001"
    answer_set = db_session.get(OnboardingAnswerSet, answer_set.id)
    assert answer_set.enc_key_id == "new" and only_new.decrypt_text(answer_set.raw_payload_enc) == "the reply text"
    reply = db_session.get(OnboardingInboundEmail, reply.id)
    assert reply.enc_key_id == "new" and only_new.decrypt_text(reply.html_body_enc) == "<p>the reply</p>"
    zoho = db_session.get(OnboardingZohoSubmission, zoho.id)
    assert zoho.enc_key_id == "new" and only_new.decrypt_text(zoho.payload_enc) == '{"fields": {}, "files": []}'
    vendor = db_session.get(OnboardingVendor, vendor.id)
    assert vendor.enc_key_id == "new" and only_new.decrypt_text(vendor.account_number_enc) == "000111222333"
    for secret in db_session.scalars(select(CoreFieldChangeSecret)):
        assert secret.enc_key_id == "new"
        for token in (secret.old_value_enc, secret.new_value_enc):
            if token is not None:
                only_new.decrypt_bytes(token)
    mail = db_session.get(CoreMailAccount, mail.id)
    assert mail.enc_key_id == "new" and only_new.decrypt_text(mail.secret_enc) == "abcdabcdabcdabcd"
    file = db_session.get(CoreFile, file.id)
    assert file.enc_key_id == "new"
    assert only_new.decrypt_bytes(store.get(file.storage_key)) == b"%PDF-1.4 test"

    # No lock_version and no history change.
    assert (answer_set.lock_version, file.lock_version) == locks
    assert (
        db_session.scalar(select(func.count()).select_from(CoreChangeSet)),
        db_session.scalar(select(func.count()).select_from(CoreFieldChange)),
    ) == history

    assert run(db_session, app_settings).summary == dict.fromkeys(reencryption.SUMMARY_KEYS, 0)  # nothing left


def _submission() -> Submission:
    content = Submission()
    content.answers["ppr_mandatory"] = True
    content.bank_accounts = [bank()]
    return content


def test_batches_of_200(keys: dict, db_session: Session, app_settings: Settings) -> None:
    old = keys["crypto"]
    db_session.add_all(inbound_row(old, enc_key_id="old") for _ in range(reencryption.BATCH + 1))
    db_session.commit()
    keys["rotate"]()
    assert run(db_session, app_settings).summary["inboundEmails"] == reencryption.BATCH + 1
    assert set(db_session.scalars(select(OnboardingInboundEmail.enc_key_id))) == {"new"}


def test_deleted_content_and_missing_values(keys: dict, db_session: Session, app_settings: Settings) -> None:
    """A file whose content was deleted is left alone; a row without values just gets the new key id."""
    db_session.add(
        CoreFile(
            id=new_id(),
            module="onboarding",
            purpose="attachment",
            storage_backend="local",
            storage_key=f"onboarding/attachments/{new_id()}",
            original_filename="gone.pdf",
            content_type="application/pdf",
            size_bytes=1,
            sha256=b"\x00" * 32,
            enc_key_id="old",
            content_deleted_at=NOW - timedelta(days=1),
        )
    )
    db_session.add(inbound_row(keys["crypto"], text_body_enc=None, enc_key_id="old", content_deleted_at=NOW))
    db_session.commit()
    keys["rotate"]()
    summary = run(db_session, app_settings).summary
    assert (summary["files"], summary["inboundEmails"]) == (0, 1)


def test_manual_only(db_session: Session) -> None:
    ran: list[str] = []
    assert manual_only(db_session) is False
    db_session.flush()
    worker = Worker(
        {"reencryption": RegisteredJob(manual_only, lambda ctx: ran.append(ctx.trigger))},
        connection=db_session.connection(),
    )
    worker.tick()
    assert ran == []  # never scheduled
    queue_manual_run(db_session, "onboarding", "reencryption", "test-user")
    db_session.commit()
    worker.tick()
    assert ran == ["manual"]
