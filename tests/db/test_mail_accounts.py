"""Which mail account is in use (PRD mail settings §5, B111): every kind and reason of ``current_choice``."""

import pytest
from cryptography.fernet import Fernet
from fakes import add_mail_account
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pyservices.core.config import Settings
from pyservices.core.crypto import Crypto
from pyservices.core.mail_accounts import current_choice

CIPHER = Crypto([("t1", Fernet.generate_key())])
DEVELOPMENT = Settings(_env_file=None, environment="development", mail_providers="microsoft,gmail")
PRODUCTION = Settings(_env_file=None, environment="production", mail_providers="microsoft,gmail")


def choice(session: Session, settings: Settings = PRODUCTION, *, decrypt: bool = True):
    return current_choice(session, settings, decrypt=decrypt, cipher=CIPHER)


def test_no_account_in_use(db_session: Session) -> None:
    assert choice(db_session, DEVELOPMENT).kind == "file"
    found = choice(db_session)
    assert (found.kind, found.reason, found.mailbox, found.folders) == ("not_set_up", "no provider in use", None, ())


def test_an_account_not_in_use_is_never_used(db_session: Session) -> None:
    add_mail_account(db_session, CIPHER, active=False)
    assert choice(db_session, DEVELOPMENT).kind == "file"  # File never comes from a row, and no row means File
    assert choice(db_session).reason == "no provider in use"


def test_a_complete_account_is_decrypted_only_when_asked(db_session: Session) -> None:
    add_mail_account(db_session, CIPHER, "microsoft", address="avex@simplyfly.test", tenant_id="t", client_id="c")
    found = choice(db_session)
    assert (found.kind, found.provider, found.mailbox, found.folders) == (
        "account",
        "microsoft",
        "avex@simplyfly.test",
        ("inbox", "junkemail"),
    )
    assert found.account.secret.get_secret_value() == "abcdabcdabcdabcd"
    assert "abcdabcdabcdabcd" not in repr(found)
    light = choice(db_session, decrypt=False)
    assert (light.kind, light.mailbox, light.account) == ("account", "avex@simplyfly.test", None)


@pytest.mark.parametrize(
    "values", [{"address": None}, {"secret": None}, {"tenant_id": None}], ids=["address", "secret", "tenant"]
)
def test_details_incomplete(db_session: Session, values: dict) -> None:
    add_mail_account(db_session, CIPHER, "microsoft", **({"tenant_id": "t", "client_id": "c"} | values))
    found = choice(db_session)
    assert (found.kind, found.reason, found.mailbox) == ("not_set_up", "details incomplete", None)


def test_a_secret_of_another_server_is_not_set_up(db_session: Session) -> None:
    """A database copied to a machine with other ENCRYPTION_KEYS cannot send as the original (§4)."""
    add_mail_account(db_session, Crypto([("x1", Fernet.generate_key())]))
    found = choice(db_session)
    assert (found.kind, found.reason, found.address, found.mailbox) == (
        "not_set_up",
        "secret unreadable",
        "desk@example.com",
        None,
    )
    assert choice(db_session, decrypt=False).kind == "account"  # the API does not decrypt for the dashboard


def test_one_account_in_use_at_most(db_session: Session) -> None:
    add_mail_account(db_session, CIPHER)
    with pytest.raises(IntegrityError, match="uq_core_mail_accounts_one_active"):
        add_mail_account(db_session, CIPHER, "microsoft", tenant_id="t", client_id="c")


def test_a_provider_no_longer_offered_sends_nothing(db_session: Session) -> None:
    """B112: MAIL_PROVIDERS without the provider in use: mail waits until an offered one is put in use."""
    add_mail_account(db_session, CIPHER)
    microsoft_only = Settings(_env_file=None, environment="production")  # the default offers Microsoft 365 only
    found = current_choice(db_session, microsoft_only, decrypt=True, cipher=CIPHER)
    assert (found.kind, found.reason, found.provider, found.mailbox) == (
        "not_set_up",
        "provider not offered",
        "gmail",
        None,
    )
