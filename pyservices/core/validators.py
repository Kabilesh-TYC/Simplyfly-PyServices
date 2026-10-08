"""Reusable field validators."""

import re
from typing import Annotated

from pydantic import AfterValidator

# Deliberately strict for addresses we send to: one local part, a dotted domain, and no display
# names, lists or quoting.
_EMAIL_RE = re.compile(r"^[^@\s,;<>\"']+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)+$")
EMAIL_MAX_LENGTH = 254
# B16: the message is fixed and never contains the input, so no address reaches an error body or a log.
INVALID_EMAIL_MESSAGE = "invalid email address"


def validate_email_address(value: str) -> str:
    value = value.strip()
    if len(value) > EMAIL_MAX_LENGTH or not value.isascii() or not _EMAIL_RE.fullmatch(value):
        raise ValueError(INVALID_EMAIL_MESSAGE)
    return value


EmailAddress = Annotated[str, AfterValidator(validate_email_address)]
