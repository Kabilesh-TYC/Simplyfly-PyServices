"""Field encryption (Fernet with key ids), HMAC fingerprints and token hashes (PRD database §10.4).

Nothing here logs, and no exception carries a key, a token or a plaintext value.
"""

import base64
import hashlib
import hmac
import re
from functools import lru_cache
from typing import Literal

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from pyservices.core.config import Settings, get_settings, read_key_list
from pyservices.core.exceptions import DecryptionFailed, InvalidBankValue, PlaintextTooLong

LIMIT_SHORT = 31  # account number, IFSC → VARBINARY(128)
LIMIT_EMAIL = 319  # billing email, provider reference → VARBINARY(512)
LIMIT_NAME = 800  # holder, bank & branch, fee description, name at bank → VARBINARY(1200)
LIMIT_HISTORY = 1024  # sensitive history values → VARBINARY(1536)
LIMIT_BODY = 5 * 1024 * 1024  # reply bodies, raw payloads → MEDIUMBLOB

_IFSC_RE = re.compile(r"[A-Z]{4}0[A-Z0-9]{6}")
_ACCOUNT_NUMBER_RE = re.compile(r"[A-Z0-9]{1,20}")
_ACCOUNT_SEPARATORS_RE = re.compile(r"[\s-]")
_HMAC_MIN_BYTES = 32


def _check_key_ids(keys: list[tuple[str, bytes]]) -> None:
    if not keys:
        raise ValueError("at least one key is required")
    if len({key_id for key_id, _ in keys}) != len(keys):
        raise ValueError("key ids must be unique")


class Crypto:
    """Fernet encryption: the first key encrypts (``current_key_id``), every key decrypts."""

    def __init__(self, keys: list[tuple[str, bytes]]) -> None:
        _check_key_ids(keys)
        self._key_ids = [key_id for key_id, _ in keys]
        self._fernet = MultiFernet([Fernet(key) for _, key in keys])

    @classmethod
    def from_settings(cls, settings: Settings) -> "Crypto":
        """From ``ENCRYPTION_KEYS``; ``ConfigMissing`` when not set, ``ValueError`` (key name only) when malformed."""
        keys = read_key_list(settings, "ENCRYPTION_KEYS")
        return cls([(key_id, base64.urlsafe_b64encode(key)) for key_id, key in keys])

    @property
    def current_key_id(self) -> str:
        return self._key_ids[0]

    def encrypt_bytes(self, data: bytes, limit: int | None = None) -> bytes:
        if limit is not None and len(data) > limit:
            raise PlaintextTooLong(f"value is longer than {limit} bytes")
        return self._fernet.encrypt(data)

    def encrypt_text(self, value: str, limit: int) -> bytes:
        return self.encrypt_bytes(value.encode("utf-8"), limit)

    def decrypt_bytes(self, token: bytes) -> bytes:
        try:
            return self._fernet.decrypt(token)
        except InvalidToken:
            pass
        raise DecryptionFailed("value could not be decrypted")  # outside the except: no context carrying the token

    def decrypt_text(self, token: bytes) -> str:
        data = self.decrypt_bytes(token)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass  # the error holds the plaintext bytes; raise outside the except so nothing chains it
        raise DecryptionFailed("value could not be decrypted")

    def reencrypt(self, token: bytes) -> bytes:
        """The same plaintext encrypted with the current key (``MultiFernet.rotate``)."""
        try:
            return self._fernet.rotate(token)
        except InvalidToken:
            pass
        raise DecryptionFailed("value could not be decrypted")


class Hmac:
    """HMAC-SHA256 with key ids: account fingerprints and email tokens. The first key is current."""

    def __init__(self, keys: list[tuple[str, bytes]]) -> None:
        _check_key_ids(keys)
        if any(len(key) < _HMAC_MIN_BYTES for _, key in keys):
            raise ValueError(f"HMAC keys must be at least {_HMAC_MIN_BYTES} bytes")
        self._keys = dict(keys)
        self._key_ids = [key_id for key_id, _ in keys]

    @classmethod
    def from_settings(cls, settings: Settings) -> "Hmac":
        """From ``HMAC_KEYS``; ``ConfigMissing`` when not set, ``ValueError`` (key name only) when malformed."""
        return cls(read_key_list(settings, "HMAC_KEYS"))

    @property
    def current_key_id(self) -> str:
        return self._key_ids[0]

    @property
    def key_ids(self) -> list[str]:
        return list(self._key_ids)

    def _digest(self, message: str, key_id: str | None) -> bytes:
        key_id = self.current_key_id if key_id is None else key_id
        if key_id not in self._keys:
            raise ValueError("unknown HMAC key id")
        return hmac.new(self._keys[key_id], message.encode("utf-8"), hashlib.sha256).digest()

    def account(self, ifsc: str, account_number: str, key_id: str | None = None) -> bytes:
        """32-byte fingerprint of the normalised ``IFSC|account_number``."""
        return self._digest(normalize_ifsc(ifsc) + "|" + normalize_account_number(account_number), key_id)

    def email_token(self, email_id: str, purpose: Literal["form", "reply"], key_id: str | None = None) -> str:
        """F3 / B9: the form token (43 URL-safe characters) or reply token (20 lowercase hex characters) of an email."""
        if purpose not in ("form", "reply"):
            raise ValueError("purpose must be 'form' or 'reply'")
        digest = self._digest(f"onb-email-token|{purpose}|{email_id}", key_id)
        if purpose == "form":
            return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        return digest.hex()[:20]


@lru_cache
def get_crypto() -> Crypto:
    """The process-wide ``Crypto``, built once from the settings."""
    return Crypto.from_settings(get_settings())


@lru_cache
def get_hmac() -> Hmac:
    """The process-wide ``Hmac``, built once from the settings."""
    return Hmac.from_settings(get_settings())


def normalize_account_number(value: str) -> str:
    """Spaces and '-' removed, uppercase; letters, digits and leading zeros kept; 1–20 characters. Non-ASCII input is
    refused before uppercasing (B21: ``"ı".upper() == "I"``)."""
    if not value.isascii():
        raise InvalidBankValue("account number must be 1-20 letters or digits")
    normalized = _ACCOUNT_SEPARATORS_RE.sub("", value).upper()
    if not _ACCOUNT_NUMBER_RE.fullmatch(normalized):
        raise InvalidBankValue("account number must be 1-20 letters or digits")
    return normalized


def normalize_ifsc(value: str) -> str:
    """Stripped and uppercase; must match ``^[A-Z]{4}0[A-Z0-9]{6}$``. Non-ASCII input is refused before uppercasing
    (B21: ``"ſ".upper() == "S"``)."""
    if not value.isascii():
        raise InvalidBankValue("IFSC must be 4 letters, 0 and 6 letters or digits")
    normalized = value.strip().upper()
    if not _IFSC_RE.fullmatch(normalized):
        raise InvalidBankValue("IFSC must be 4 letters, 0 and 6 letters or digits")
    return normalized


def sha256(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def token_hash(token: str) -> bytes:
    return sha256(token.encode("ascii"))
