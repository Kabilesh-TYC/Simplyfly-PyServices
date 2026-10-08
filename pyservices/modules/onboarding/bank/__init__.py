"""Bank verification (PRD API §23.7): adapters, the IFSC lookup, the provider registry and ``name_match``."""

import difflib

from pyservices.core.config import Settings
from pyservices.modules.onboarding.bank.base import BankVerifier
from pyservices.modules.onboarding.bank.fake import FakeVerifier
from pyservices.modules.onboarding.bank.ifsc import CsvIfscLookup, IfscLookup, NullIfscLookup

# §23.7: tokens dropped before comparing names (punctuation is removed first, so "M/S" is "MS").
NAME_STOP_TOKENS = frozenset(
    ("MR", "MRS", "MS", "DR", "M/S", "SHRI", "SMT", "THE", "LTD", "LIMITED", "PVT", "PRIVATE")
    + ("CO", "COMPANY", "AND", "&")
)


def _name_tokens(value: str) -> list[str]:
    kept = "".join(ch for ch in value.upper() if ch.isalnum() or ch.isspace())
    return sorted(token for token in kept.split() if token not in NAME_STOP_TOKENS)


def name_match(a: str, b: str) -> int:
    """§23.7: uppercase; punctuation removed; the tokens ``MR MRS MS DR M/S SHRI SMT THE LTD LIMITED PVT PRIVATE CO
    COMPANY AND &`` dropped; tokens sorted; ``round(SequenceMatcher ratio × 100)``."""
    ratio = difflib.SequenceMatcher(None, " ".join(_name_tokens(a)), " ".join(_name_tokens(b))).ratio()
    return round(ratio * 100)


def provider_registry(settings: Settings) -> dict[str, BankVerifier]:
    """The provider adapters by ``name`` (the ``bank_validation.provider`` choices besides ``none``). Real providers
    come later (O8); ``FakeVerifier`` is registered in development only (DB §11)."""
    return {FakeVerifier.name: FakeVerifier()} if settings.is_development else {}


def ifsc_lookup(settings: Settings) -> IfscLookup:
    """``CsvIfscLookup`` on ``IFSC_DATA_FILE``, or ``NullIfscLookup`` when it is not set."""
    return CsvIfscLookup(settings.ifsc_data_file) if settings.ifsc_data_file else NullIfscLookup()
