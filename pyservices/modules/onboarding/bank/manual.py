"""``ManualVerifier`` (PRD API §23.7, V1): a person checks the account."""

from pyservices.modules.onboarding.bank.base import BankVerifier, VerificationResult


class ManualVerifier(BankVerifier):
    """No external call: the check is written as a validation row ``method='manual'``, ``provider`` NULL, ``pending``,
    ``triggered_by='system'``, completed by a person with §12.6. The active verifier while
    ``bank_validation.provider = 'none'``; not itself a ``bank_validation.provider`` choice."""

    name = "manual"
    is_async = True

    def verify(self, holder: str, account_number: str, ifsc: str) -> VerificationResult:
        return VerificationResult(status="pending")
