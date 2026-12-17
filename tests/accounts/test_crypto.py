"""crypto-js compatibility of ``accounts/crypto`` (plan-pyservices-login §2.1).

The ciphertexts below were produced by the real crypto-js 4.2.0 (the version SimplyFly's frontend uses), with an
invented passphrase. Decrypting them proves we read what the frontend and Node write; encrypting with the same salt and
getting the same text proves the frontend can read what we write.
"""

import contextlib
import json

import pytest

from pyservices.accounts.crypto import (
    NodeCryptoError,
    decrypt_request,
    decrypt_text,
    encrypt_response,
    encrypt_text,
)

PASSPHRASE = "test-passphrase-not-a-real-key"
PLAINTEXT = '{"accessToken":"abc.def.ghi","role":"superadmin","id":"user-1","note":"ü → ✓"}'
SALT = bytes.fromhex("0102030405060708")
# CryptoJS.AES.encrypt with the salt above (key and IV from EvpKDF), in crypto-js' OpenSSL format.
CRYPTOJS_FIXED_SALT = (
    "U2FsdGVkX18BAgMEBQYHCLIUz5HhkuWqRm0fXWRoI/Px47Owx0nVhFEFmN/jK97Rs6RzqUtbDZYklxxnOKHI6t0CbOiWenFKZW8+UUAsNXWz3G2x"
    "pOfGayaJy5TYDwa65KPuWvImho+Xhx2woc1bjA=="
)
# CryptoJS.AES.encrypt(PLAINTEXT, PASSPHRASE).toString(): what the frontend's encryptRequest produces (random salt).
CRYPTOJS_RANDOM_SALT = (
    "U2FsdGVkX1+lUVGSmAG+L8Okh7jZ8RW6RC3fcZN5+Y9YV4Psdzz297Or+jaDiuxo6iLYY1d/kgSHCDYRo0/WocxNxqb0vq8byxRmTTQu9qwzDBUQ"
    "IA8rInWiEOvZB8PFpxgh8huzgiovrt5R0S6/uQ=="
)


def test_decrypts_crypto_js_output():
    assert decrypt_text(CRYPTOJS_FIXED_SALT, PASSPHRASE) == PLAINTEXT
    assert decrypt_text(CRYPTOJS_RANDOM_SALT, PASSPHRASE) == PLAINTEXT


def test_encrypts_exactly_like_crypto_js():
    assert encrypt_text(PLAINTEXT, PASSPHRASE, salt=SALT) == CRYPTOJS_FIXED_SALT


def test_random_salt_round_trip():
    first, second = encrypt_text(PLAINTEXT, PASSPHRASE), encrypt_text(PLAINTEXT, PASSPHRASE)
    assert first != second  # a new salt each time, as crypto-js does
    assert first.startswith("U2FsdGVkX1")  # base64 of "Salted__"
    assert decrypt_text(first, PASSPHRASE) == decrypt_text(second, PASSPHRASE) == PLAINTEXT


def test_response_json_is_written_like_json_stringify():
    value = {"accessToken": "abc.def.ghi", "role": "superadmin", "id": "user-1", "note": "ü → ✓"}
    encrypted = encrypt_response(value, PASSPHRASE)
    assert decrypt_text(encrypted, PASSPHRASE) == PLAINTEXT  # no spaces, non-ASCII kept as-is
    assert decrypt_request(encrypted, PASSPHRASE) == value


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not base64 at all!",
        "AAAAAAAAAAAAAAAAAAAAAAAA",  # base64, but no "Salted__"
        "U2FsdGVkX18BAgMEBQYHCA==",  # header and salt, no ciphertext
        CRYPTOJS_FIXED_SALT[:-8] + "AAAAAA==",  # damaged last block
    ],
)
def test_unreadable_text_is_refused(text):
    with pytest.raises(NodeCryptoError):
        decrypt_text(text, PASSPHRASE)


def test_wrong_passphrase_is_refused():
    # PKCS#7 padding almost always fails with a wrong key; if it happens to pass, the bytes are not the plaintext.
    with contextlib.suppress(NodeCryptoError):
        assert decrypt_text(CRYPTOJS_FIXED_SALT, "another-passphrase") != PLAINTEXT


def test_decrypt_request_refuses_non_json():
    with pytest.raises(NodeCryptoError):
        decrypt_request(encrypt_text("not json", PASSPHRASE), PASSPHRASE)


def test_error_never_carries_the_text_or_key():
    with pytest.raises(NodeCryptoError) as caught:
        decrypt_text(CRYPTOJS_FIXED_SALT, "another-passphrase-xyz")
    assert "another-passphrase-xyz" not in str(caught.value)
    assert json.dumps(str(caught.value)).find(CRYPTOJS_FIXED_SALT) == -1
