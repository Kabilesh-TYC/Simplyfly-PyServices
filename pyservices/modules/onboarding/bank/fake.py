"""``FakeVerifier`` (PRD API §23.7): development and tests only, never a real bank call.

By the account number's ending: ``0000`` → invalid; ``1111`` → valid with the name ``SOMEONE ELSE`` (a name
mismatch); ``2222`` → pending, its result sent later to the webhook; else valid with the holder's name.

Its webhook (§12.10) takes a JSON body ``{"reference", "status", "nameAtBank"?, "errorCode"?}`` signed with
HMAC-SHA256 of the raw body in the header ``X-Fake-Signature`` (hex)."""

import hashlib
import hmac
import json
import uuid
from collections.abc import Mapping

from pyservices.modules.onboarding.bank.base import BankVerifier, InvalidSignature, VerificationResult

SIGNATURE_HEADER = "x-fake-signature"
OTHER_NAME = "SOMEONE ELSE"
# The fake is registered in development only (bank/__init__.py), so its webhook secret is not a credential.
DEVELOPMENT_SECRET = b"fake-verifier-development-only"
_STATUSES = ("valid", "invalid", "pending", "error")


def sign(secret: bytes, body: bytes) -> str:
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


class FakeVerifier(BankVerifier):
    name = "fake"
    is_async = True

    def __init__(self, secret: bytes = DEVELOPMENT_SECRET) -> None:
        self._secret = secret

    def verify(self, holder: str, account_number: str, ifsc: str) -> VerificationResult:
        if account_number.endswith("0000"):
            return VerificationResult(status="invalid")
        if account_number.endswith("1111"):
            return VerificationResult(status="valid", name_at_bank=OTHER_NAME)
        if account_number.endswith("2222"):
            return VerificationResult(status="pending", reference=f"fake-{uuid.uuid4().hex}")
        return VerificationResult(status="valid", name_at_bank=holder)

    def handle_callback(self, headers: Mapping[str, str], body: bytes) -> tuple[str, VerificationResult]:
        signature = next((value for key, value in headers.items() if key.lower() == SIGNATURE_HEADER), None)
        if signature is None or not hmac.compare_digest(signature, sign(self._secret, body)):
            raise InvalidSignature
        try:
            payload = json.loads(body)
            reference, status = payload["reference"], payload["status"]
        except (ValueError, TypeError, KeyError):
            raise InvalidSignature from None
        if not isinstance(reference, str) or status not in _STATUSES:
            raise InvalidSignature
        return reference, VerificationResult(
            status=status, name_at_bank=payload.get("nameAtBank"), error_code=payload.get("errorCode")
        )
