"""Tokens and passwords of PyServices' own login (plan-pyservices-login §2.1, B104), in Node's formats.

- JWTs: HS256, claims ``{userId: string, type: "access" | "refresh", iat, exp}``; access 15 minutes, refresh 7 days.
  Signed with ``LOCAL_ACCESS_TOKEN_SECRET`` / ``LOCAL_REFRESH_TOKEN_SECRET``, never Node's secret, so neither login
  accepts the other's tokens.
- Refresh tokens are stored as their SHA-256 hash (never the token itself).
- Passwords: bcrypt, cost 10, as Node's ``bcrypt`` writes them (``$2b$10$...``), so hashes move between the two.

Nothing here logs a token, a password or a hash.
"""

import hashlib
import time
from dataclasses import dataclass
from datetime import timedelta
from functools import lru_cache

import bcrypt
import jwt

from pyservices.core.config import Settings
from pyservices.core.exceptions import ConfigMissing

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=7)
BCRYPT_COST = 10  # Node's default (BCRYPT_SALT_ROUNDS)
_BCRYPT_MAX_BYTES = 72  # bcrypt reads only the first 72 bytes; Node's bcrypt drops the rest silently


class InvalidToken(Exception):
    """Not a valid token of this login (wrong signature, wrong type, malformed)."""


class ExpiredToken(InvalidToken):
    """A token of this login, past its ``exp``."""


@dataclass(frozen=True)
class Secrets:
    access: str
    refresh: str


def secrets_of(settings: Settings) -> Secrets:
    """The two ``LOCAL_*`` secrets; ``ConfigMissing`` naming the key when one is not set."""
    for key_name, secret in (
        ("LOCAL_ACCESS_TOKEN_SECRET", settings.local_access_token_secret),
        ("LOCAL_REFRESH_TOKEN_SECRET", settings.local_refresh_token_secret),
    ):
        if secret is None:
            raise ConfigMissing(key_name)
    return Secrets(
        access=settings.local_access_token_secret.get_secret_value(),  # type: ignore[union-attr]  # checked above
        refresh=settings.local_refresh_token_secret.get_secret_value(),  # type: ignore[union-attr]
    )


def _issue(user_id: str, kind: str, secret: str, ttl: timedelta) -> str:
    now = int(time.time())
    payload = {"userId": user_id, "type": kind, "iat": now, "exp": now + int(ttl.total_seconds())}
    return jwt.encode(payload, secret, algorithm="HS256")


def issue_access(user_id: str, secrets: Secrets) -> str:
    return _issue(user_id, "access", secrets.access, ACCESS_TTL)


def issue_refresh(user_id: str, secrets: Secrets) -> str:
    return _issue(user_id, "refresh", secrets.refresh, REFRESH_TTL)


def verify_refresh(token: str, secrets: Secrets) -> str:
    """The ``userId`` of a valid refresh token, like Node's ``verifyToken(token, true)``: HS256 only, ``exp`` required,
    ``userId`` a non-empty string, ``type == "refresh"``. ``ExpiredToken`` / ``InvalidToken`` otherwise."""
    try:
        payload = jwt.decode(token, secrets.refresh, algorithms=["HS256"], options={"require": ["exp"]})
    except jwt.ExpiredSignatureError:
        raise ExpiredToken() from None
    except jwt.PyJWTError:
        raise InvalidToken() from None
    user_id = payload.get("userId")
    if not isinstance(user_id, str) or not user_id or payload.get("type") != "refresh":
        raise InvalidToken()
    return user_id


def token_hash(token: str) -> bytes:
    """How a refresh token is stored: its SHA-256 digest."""
    return hashlib.sha256(token.encode("utf-8")).digest()


def _password_bytes(password: str) -> bytes:
    return password.encode("utf-8")[:_BCRYPT_MAX_BYTES]


def hash_password(password: str) -> str:
    """A bcrypt hash in Node's format (``$2b$10$...``)."""
    return bcrypt.hashpw(_password_bytes(password), bcrypt.gensalt(rounds=BCRYPT_COST)).decode("ascii")


@lru_cache
def _dummy_hash() -> bytes:
    return hash_password("no account has this password").encode("ascii")


def check_password(password: str, stored_hash: str | None) -> bool:
    """Whether ``password`` matches ``stored_hash``. With no hash (no such account) a dummy hash is still checked, so
    the answer takes the same time and doesn't reveal whether the email has an account (as Node does)."""
    candidate = stored_hash.encode("ascii") if stored_hash else _dummy_hash()
    try:
        matched = bcrypt.checkpw(_password_bytes(password), candidate)
    except ValueError:  # a malformed stored hash: never a match
        return False
    return matched and stored_hash is not None
