"""Display masks for sensitive values (PRD database §10.5). Bank/branch names and fee descriptions are not masked."""

import re

_BULLET = "•"
_ACCOUNT_SEPARATORS_RE = re.compile(r"[\s-]")  # as normalize_account_number, which raises; a mask never does


def mask_account_number(v: str) -> str:
    """Of the normalised value: ``"••••"`` + the last 4 characters; fewer than 8 characters → ``"••••"``."""
    normalized = _ACCOUNT_SEPARATORS_RE.sub("", v).upper()
    return _BULLET * 4 + (normalized[-4:] if len(normalized) >= 8 else "")


def mask_ifsc(v: str) -> str:
    """The first 4 characters + ``"0"`` + ``"••••••"``, e.g. ``"SBIN0••••••"``."""
    return v[:4] + "0" + _BULLET * 6


def mask_name(v: str) -> str:
    """Each word: its first letter + ``"••••"``, joined by a space, e.g. ``"R•••• K••••"``."""
    return " ".join(word[0] + _BULLET * 4 for word in v.split())


def mask_email(v: str) -> str:
    """The first character of the local part + ``"•••@"`` + the domain, e.g. ``"a•••@example.org"``; no ``"@"`` →
    ``"••••"``."""
    if "@" not in v:
        return _BULLET * 4
    local, _, domain = v.rpartition("@")
    return local[:1] + _BULLET * 3 + "@" + domain


def mask_token(v: str) -> str:
    return _BULLET * 4


def mask_phone(v: str) -> str:
    """``"••••"`` + the last 2 digits."""
    digits = "".join(ch for ch in v if ch.isdigit())
    return _BULLET * 4 + digits[-2:]
