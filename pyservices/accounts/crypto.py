"""crypto-js compatible encryption (plan-pyservices-login §2.1): the ``data`` of SimplyFly's login answers.

SimplyFly's frontend decrypts with ``CryptoJS.AES.decrypt(text, passphrase)`` and Node encrypts with
``CryptoJS.AES.encrypt(JSON.stringify(value), passphrase)``. With a passphrase, crypto-js uses the OpenSSL format:
base64 of ``b"Salted__" + 8-byte salt + ciphertext``; key (32 bytes) and IV (16 bytes) come from EVP_BytesToKey with
MD5 and one iteration; AES-256-CBC with PKCS#7 padding.

This matches crypto-js so the copied frontend works unchanged. It is not where the security comes from: the passphrase
ships in the frontend bundle, and HTTPS protects the transport. Nothing here logs a value.
"""

import base64
import binascii
import hashlib
import json
import os
from typing import Any

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

_MAGIC = b"Salted__"
_SALT_BYTES = 8
_KEY_BYTES = 32
_IV_BYTES = 16
_BLOCK_BITS = 128


class NodeCryptoError(ValueError):
    """The text is not crypto-js output for this passphrase (bad format, wrong key, or not JSON)."""


def _evp_bytes_to_key(passphrase: bytes, salt: bytes) -> tuple[bytes, bytes]:
    """OpenSSL's EVP_BytesToKey with MD5 and one iteration, as crypto-js computes it: (key, iv)."""
    derived = b""
    block = b""
    while len(derived) < _KEY_BYTES + _IV_BYTES:
        block = hashlib.md5(block + passphrase + salt, usedforsecurity=False).digest()
        derived += block
    return derived[:_KEY_BYTES], derived[_KEY_BYTES : _KEY_BYTES + _IV_BYTES]


def encrypt_text(plaintext: str, passphrase: str, *, salt: bytes | None = None) -> str:
    """``CryptoJS.AES.encrypt(plaintext, passphrase).toString()``. ``salt`` is for tests; a random one by default."""
    salt = os.urandom(_SALT_BYTES) if salt is None else salt
    if len(salt) != _SALT_BYTES:
        raise ValueError("salt must be 8 bytes")
    key, iv = _evp_bytes_to_key(passphrase.encode("utf-8"), salt)
    padder = padding.PKCS7(_BLOCK_BITS).padder()
    padded = padder.update(plaintext.encode("utf-8")) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    ciphertext = encryptor.update(padded) + encryptor.finalize()
    return base64.b64encode(_MAGIC + salt + ciphertext).decode("ascii")


def decrypt_text(text: str, passphrase: str) -> str:
    """``CryptoJS.AES.decrypt(text, passphrase).toString(CryptoJS.enc.Utf8)``; ``NodeCryptoError`` when it can't."""
    try:
        raw = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise NodeCryptoError("not crypto-js output") from None
    body = raw[len(_MAGIC) + _SALT_BYTES :]
    if not raw.startswith(_MAGIC) or not body or len(body) % (_BLOCK_BITS // 8):
        raise NodeCryptoError("not crypto-js output")
    key, iv = _evp_bytes_to_key(passphrase.encode("utf-8"), raw[len(_MAGIC) : len(_MAGIC) + _SALT_BYTES])
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(body) + decryptor.finalize()
    unpadder = padding.PKCS7(_BLOCK_BITS).unpadder()
    try:
        plain = unpadder.update(padded) + unpadder.finalize()
        return plain.decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise NodeCryptoError("wrong passphrase or damaged text") from None


def encrypt_response(value: Any, passphrase: str) -> str:
    """Node's ``encryptResponse(value)``: the JSON of ``value``, encrypted (what the frontend's ``decryptResponse``
    reads). JSON as ``JSON.stringify`` writes it: no spaces, non-ASCII characters as they are."""
    return encrypt_text(json.dumps(value, separators=(",", ":"), ensure_ascii=False), passphrase)


def decrypt_request(text: str, passphrase: str) -> Any:
    """Node's ``decryptRequest(text)``: the value the frontend's ``encryptRequest`` sent; ``NodeCryptoError`` when it
    can't be read."""
    try:
        return json.loads(decrypt_text(text, passphrase))
    except json.JSONDecodeError:
        raise NodeCryptoError("not JSON") from None
