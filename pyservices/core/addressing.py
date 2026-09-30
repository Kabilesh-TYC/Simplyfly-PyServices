"""Email address helpers."""

import re

# RFC 5321 limit on the local part (before the "@").
MAX_LOCAL_PART = 64
_TAG_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def plus_address(base: str, tag: str) -> str:
    """``base`` with ``+tag`` added to its local part: ``ops@gmail.com`` + ``onb-1a2b`` → ``ops+onb-1a2b@gmail.com``.

    Gmail (and most providers) deliver ``local+anything@domain`` to ``local@domain`` and keep the full address
    in the To header, so the tag identifies which email a reply belongs to.
    """
    if base.count("@") != 1:
        raise ValueError(f"expected exactly one '@' in {base!r}")
    local, domain = base.split("@")
    if not local or not domain:
        raise ValueError(f"not an email address: {base!r}")
    if not _TAG_RE.fullmatch(tag):
        raise ValueError(f"tag must be letters, digits, '.', '_' or '-': {tag!r}")
    tagged = f"{local}+{tag}"
    if len(tagged) > MAX_LOCAL_PART:
        raise ValueError(f"local part {tagged!r} is longer than {MAX_LOCAL_PART} characters")
    return f"{tagged}@{domain}"
