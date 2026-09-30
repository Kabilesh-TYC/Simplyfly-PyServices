"""Reusable field validators."""

import re
from typing import Annotated

from pydantic import AfterValidator

# Deliberately strict for addresses we send to: one local part, a dotted domain, and no display
# names, lists or quoting.
_EMAIL_RE = re.compile(r"^[^@\s,;<>\"']+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9-]+)+$")


def validate_email_address(value: str) -> str:
    value = value.strip()
    if not _EMAIL_RE.fullmatch(value):
        raise ValueError(f"not a valid email address: {value!r}")
    return value


EmailAddress = Annotated[str, AfterValidator(validate_email_address)]
