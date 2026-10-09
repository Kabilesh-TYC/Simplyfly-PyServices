"""Masking before every AI call (PRD API §23.6, B17; always on, not a setting).

Replaced in this order: emails → ``[[EMAIL_n]]``; IFSC codes → ``[[IFSC_n]]``; phones written with a leading ``+`` →
``[[PHONE_n]]``; letter-and-digit tokens of 6-20 characters with at least 4 digits → ``[[ACCT_n]]``; any remaining
number of 6 or more digits, also grouped by single spaces or hyphens → ``[[NUM_n]]``. The same value gets the same
placeholder. The map lives in this object only (memory), never in a log or a row.
"""

import re
from typing import Any

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("IFSC", re.compile(r"\b[A-Za-z]{4}0[A-Za-z0-9]{6}\b")),
    ("PHONE", re.compile(r"\+\d[\d\s()\-]{5,17}\d")),
    ("ACCT", re.compile(r"\b(?=[A-Za-z0-9]*\d[A-Za-z0-9]*\d[A-Za-z0-9]*\d[A-Za-z0-9]*\d)[A-Za-z0-9]{6,20}\b")),
    ("NUM", re.compile(r"\b\d(?:[ \-]?\d){5,}\b")),
)
_PLACEHOLDER = re.compile(r"\[\[([A-Z]+_\d+)\]\]")
_ANY_PLACEHOLDER = re.compile(r"\[\[.*?\]\]", re.DOTALL)


class Masker:
    """One text's placeholders: ``mask`` the text, ``unmask`` the AI's answer."""

    def __init__(self) -> None:
        self._by_value: dict[tuple[str, str], str] = {}
        self._values: dict[str, str] = {}
        self._counts: dict[str, int] = {}

    @property
    def count(self) -> int:
        """How many distinct values were masked (``core_ai_calls.masked_values_count``)."""
        return len(self._values)

    def _placeholder(self, kind: str, value: str) -> str:
        name = self._by_value.get((kind, value))
        if name is None:
            self._counts[kind] = self._counts.get(kind, 0) + 1
            name = f"{kind}_{self._counts[kind]}"
            self._by_value[(kind, value)] = name
            self._values[name] = value
        return f"[[{name}]]"

    def mask(self, text: str) -> str:
        for kind, pattern in PATTERNS:
            text = pattern.sub(lambda match, kind=kind: self._placeholder(kind, match.group()), text)
        return text

    def unmask(self, value: Any) -> Any:
        """Placeholders in every string of ``value`` (nested dicts and lists too) back to their values; an unknown
        placeholder stays as it is (``has_placeholder`` finds it)."""
        if isinstance(value, str):
            return _PLACEHOLDER.sub(lambda match: self._values.get(match.group(1), match.group()), value)
        if isinstance(value, list):
            return [self.unmask(item) for item in value]
        if isinstance(value, dict):
            return {key: self.unmask(item) for key, item in value.items()}
        return value


def has_placeholder(value: Any) -> bool:
    """B42: a value (or any string inside it) that still contains a ``[[…]]`` placeholder after unmasking."""
    if isinstance(value, str):
        return _ANY_PLACEHOLDER.search(value) is not None
    if isinstance(value, list):
        return any(has_placeholder(item) for item in value)
    if isinstance(value, dict):
        return any(has_placeholder(item) for item in value.values())
    return False
