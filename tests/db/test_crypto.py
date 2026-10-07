"""Crypto, HMAC and token hashes (PRD database §10.4, §14.2). Keys come from the conftest fixtures."""

import base64
import re

import pytest
from cryptography.fernet import Fernet

from pyservices.core.config import Settings
from pyservices.core.crypto import (
    LIMIT_EMAIL,
    LIMIT_HISTORY,
    LIMIT_NAME,
    LIMIT_SHORT,
    Crypto,
    Hmac,
    normalize_account_number,
    normalize_ifsc,
    sha256,
    token_hash,
)
from pyservices.core.exceptions import ConfigMissing, DecryptionFailed, InvalidBankValue, PlaintextTooLong

ACCOUNT_NUMBER = "00123456"
IFSC = "SBIN0001234"
EMAIL_ID = "0192f0c4-1111-7000-8000-000000000001"


def test_round_trip_text_and_bytes(crypto: Crypto):
    token = crypto.encrypt_text("Airports Authority of India", LIMIT_NAME)
    assert b"Airports" not in token
    assert crypto.decrypt_text(token) == "Airports Authority of India"
    assert crypto.decrypt_bytes(crypto.encrypt_bytes(b"\x00\x01raw")) == b"\x00\x01raw"
    assert crypto.current_key_id == "k2"


def test_limit_short_accepts_31_bytes_and_rejects_32(crypto: Crypto):
    crypto.encrypt_text("1" * 31, LIMIT_SHORT)
    crypto.encrypt_bytes(b"1" * 31, LIMIT_SHORT)
    with pytest.raises(PlaintextTooLong) as excinfo:
        crypto.encrypt_text("7" * 32, LIMIT_SHORT)
    assert "7777" not in str(excinfo.value)
    with pytest.raises(PlaintextTooLong):
        crypto.encrypt_bytes(b"1" * 32, LIMIT_SHORT)


def test_limit_name_counts_utf8_bytes(crypto: Crypto):
    devanagari = "क" * 200  # 600 bytes
    assert crypto.decrypt_text(crypto.encrypt_text(devanagari, LIMIT_NAME)) == devanagari
    with pytest.raises(PlaintextTooLong):
        crypto.encrypt_text("\U0001f600" * 201, LIMIT_NAME)  # 804 bytes


@pytest.mark.parametrize(
    ("limit", "column_size"), [(LIMIT_SHORT, 128), (LIMIT_EMAIL, 512), (LIMIT_NAME, 1200), (LIMIT_HISTORY, 1536)]
)
def test_token_sizes_fit_their_columns(crypto: Crypto, limit: int, column_size: int):
    token = crypto.encrypt_bytes(b"x" * limit, limit)
    assert len(token) == 4 * -(-(57 + 16 * (limit // 16 + 1)) // 3)  # the §10.4 formula
    assert len(token) <= column_size


def test_old_key_decrypts_after_rotation(crypto_keys: list[tuple[str, bytes]]):
    new_key, old_key = crypto_keys
    token = Crypto([old_key]).encrypt_text("billing@example.org", LIMIT_EMAIL)
    assert Crypto([new_key, old_key]).decrypt_text(token) == "billing@example.org"
    with pytest.raises(DecryptionFailed):
        Crypto([new_key]).decrypt_bytes(token)


def test_reencrypt_uses_the_new_key(crypto_keys: list[tuple[str, bytes]]):
    new_key, old_key = crypto_keys
    token = Crypto([old_key]).encrypt_text("billing@example.org", LIMIT_EMAIL)
    rotated = Crypto([new_key, old_key]).reencrypt(token)
    assert Crypto([new_key]).decrypt_text(rotated) == "billing@example.org"
    with pytest.raises(DecryptionFailed):
        Crypto([old_key]).decrypt_bytes(rotated)


def test_decryption_failure_carries_no_token(crypto: Crypto):
    token = Crypto([("x1", Fernet.generate_key())]).encrypt_bytes(b"secret")
    with pytest.raises(DecryptionFailed) as excinfo:
        crypto.decrypt_bytes(token)
    assert token.decode() not in str(excinfo.value)
    assert excinfo.value.__cause__ is None and excinfo.value.__context__ is None
    with pytest.raises(DecryptionFailed):
        crypto.reencrypt(b"not a token")


def test_hmac_normalises_ifsc_and_account_number(hmac: Hmac):
    fingerprint = hmac.account(IFSC, ACCOUNT_NUMBER)
    assert len(fingerprint) == 32
    assert hmac.account("sbin0001234", "0012 3456") == fingerprint
    assert hmac.account(" SBIN0001234 ", "0012-3456") == fingerprint
    assert hmac.account("HDFC0001234", ACCOUNT_NUMBER) != fingerprint


def test_hmac_differs_with_another_key(hmac: Hmac, hmac_keys: list[tuple[str, bytes]]):
    assert hmac.current_key_id == "h2"
    assert hmac.key_ids == ["h2", "h1"]
    old_key_id = hmac_keys[1][0]
    assert hmac.account(IFSC, ACCOUNT_NUMBER, key_id=old_key_id) != hmac.account(IFSC, ACCOUNT_NUMBER)
    assert Hmac([hmac_keys[1]]).account(IFSC, ACCOUNT_NUMBER) == hmac.account(IFSC, ACCOUNT_NUMBER, old_key_id)


def test_normalize_ifsc():
    assert normalize_ifsc(" sbin0001234 ") == IFSC
    with pytest.raises(InvalidBankValue) as excinfo:
        normalize_ifsc("SBIN000123")
    assert "SBIN000123" not in str(excinfo.value)
    with pytest.raises(InvalidBankValue):
        normalize_ifsc("SBIN1001234")  # fifth character must be 0


def test_normalize_account_number():
    assert normalize_account_number(" 0012 3456-ab ") == "00123456AB"
    for bad in ["", " - ", "1" * 21, "12.34"]:
        with pytest.raises(InvalidBankValue):
            normalize_account_number(bad)


def test_email_token_is_deterministic_per_email_purpose_and_key(hmac: Hmac, hmac_keys: list[tuple[str, bytes]]):
    form = hmac.email_token(EMAIL_ID, "form")
    reply = hmac.email_token(EMAIL_ID, "reply")
    assert hmac.email_token(EMAIL_ID, "form") == form
    assert Hmac(hmac_keys).email_token(EMAIL_ID, "reply") == reply
    assert form != reply
    other_email = "0192f0c4-1111-7000-8000-000000000002"
    assert hmac.email_token(other_email, "form") != form
    assert hmac.email_token(other_email, "reply") != reply
    assert hmac.email_token(EMAIL_ID, "form", key_id="h1") != form
    assert hmac.email_token(EMAIL_ID, "reply", key_id="h1") != reply


def test_email_token_formats(hmac: Hmac):
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", hmac.email_token(EMAIL_ID, "form"))
    assert re.fullmatch(r"[0-9a-f]{20}", hmac.email_token(EMAIL_ID, "reply"))


def test_token_hash_is_sha256_of_the_ascii_token(hmac: Hmac):
    token = hmac.email_token(EMAIL_ID, "reply")
    assert token_hash(token) == sha256(token.encode("ascii"))
    assert len(token_hash(token)) == 32


def test_from_settings(crypto_keys: list[tuple[str, bytes]], hmac_keys: list[tuple[str, bytes]]):
    encryption = ",".join(f"{key_id}:{key.decode()}" for key_id, key in crypto_keys)
    hmac_setting = ",".join(f"{key_id}:{base64.b64encode(key).decode()}" for key_id, key in hmac_keys)
    settings = Settings(_env_file=None, encryption_keys=encryption, hmac_keys=hmac_setting)

    from_settings = Crypto.from_settings(settings)
    assert from_settings.current_key_id == "k2"
    assert Crypto(crypto_keys).decrypt_text(from_settings.encrypt_text("x", LIMIT_SHORT)) == "x"
    assert Hmac.from_settings(settings).account(IFSC, ACCOUNT_NUMBER) == Hmac(hmac_keys).account(IFSC, ACCOUNT_NUMBER)


def test_from_settings_missing_or_malformed_names_the_key_only(crypto_keys: list[tuple[str, bytes]]):
    with pytest.raises(ConfigMissing, match="ENCRYPTION_KEYS"):
        Crypto.from_settings(Settings(_env_file=None))
    with pytest.raises(ConfigMissing, match="HMAC_KEYS"):
        Hmac.from_settings(Settings(_env_file=None))

    key = crypto_keys[0][1].decode()
    duplicate = Settings(_env_file=None, encryption_keys=f"k1:{key},k1:{key}")
    with pytest.raises(ValueError, match="^ENCRYPTION_KEYS is malformed$") as excinfo:
        Crypto.from_settings(duplicate)
    assert key not in repr(excinfo.value)
    assert excinfo.value.__cause__ is None and excinfo.value.__context__ is None
    with pytest.raises(ValueError, match="^HMAC_KEYS is malformed$"):
        Hmac.from_settings(Settings(_env_file=None, hmac_keys="h1:c2hvcnQ="))  # 5 bytes


def test_non_ascii_bank_values_refused_before_uppercasing():
    # B21: "ſ".upper() == "S" and "ı".upper() == "I" would otherwise turn into a valid ASCII value
    for bad in ["ſbin0001234", "SBIN000123４"]:
        with pytest.raises(InvalidBankValue):
            normalize_ifsc(bad)
    for bad in ["12ı4", "１２３４"]:
        with pytest.raises(InvalidBankValue):
            normalize_account_number(bad)


def test_text_that_is_not_utf8_raises_decryption_failed_without_cause(crypto: Crypto):
    token = crypto.encrypt_bytes(b"\xffINVALIDUTF8SENTINEL")
    with pytest.raises(DecryptionFailed) as excinfo:
        crypto.decrypt_text(token)
    assert excinfo.value.__cause__ is None and excinfo.value.__context__ is None
    assert "SENTINEL" not in repr(excinfo.value)
