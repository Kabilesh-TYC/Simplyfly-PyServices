"""Bank verification adapters (PRD API §23.7): the ``BankVerifier`` base class, its result, and the errors of the
adapters and of the IFSC lookup.

An adapter never logs or returns an account value in an error; ``VerificationResult`` values (name at bank,
provider reference) are stored encrypted by the caller and never logged."""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar, Literal

VerificationStatus = Literal["valid", "invalid", "pending", "error"]


@dataclass(frozen=True)
class VerificationResult:
    """The outcome of one check. ``reference`` = the provider's reference of a ``pending`` check (its result arrives
    later through ``handle_callback``); ``cost_inr`` = the provider's own price when it reports one."""

    status: VerificationStatus
    name_at_bank: str | None = None
    reference: str | None = None
    cost_inr: Decimal | None = None
    error_code: str | None = None


class InvalidSignature(Exception):  # noqa: N818 (the PRD's name)
    """A webhook call whose signature does not verify (§12.10: 403, nothing written)."""


class IfscLookupUnavailable(Exception):  # noqa: N818 (the PRD's name)
    """No IFSC data is available (§23.7 step 3: ``error`` / ``ifsc_lookup_unavailable``)."""


class BankVerifier(ABC):
    """A bank account verifier. ``name`` is a class attribute; for provider adapters it is also the
    ``bank_validation.provider`` choice and the ``provider`` column value. ``is_async`` = results may arrive later
    through ``handle_callback``."""

    name: ClassVar[str]
    is_async: ClassVar[bool] = False

    @abstractmethod
    def verify(self, holder: str, account_number: str, ifsc: str) -> VerificationResult:
        """One check of the account (no value is ever logged)."""

    def handle_callback(self, headers: Mapping[str, str], body: bytes) -> tuple[str, VerificationResult]:
        """Optional: verifies the signature from the raw body and headers (``InvalidSignature`` otherwise) and returns
        ``(reference, result)``. Adapters without webhooks do not override it."""
        raise NotImplementedError

    @classmethod
    def has_callback(cls) -> bool:
        return cls.handle_callback is not BankVerifier.handle_callback
