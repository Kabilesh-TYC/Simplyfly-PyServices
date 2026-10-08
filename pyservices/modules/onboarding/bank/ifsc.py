"""The free IFSC check (PRD API §23.7 step 3): ``IfscLookup`` and its two implementations."""

import csv
from dataclasses import dataclass
from functools import lru_cache
from typing import Protocol

from pyservices.modules.onboarding.bank.base import IfscLookupUnavailable


@dataclass(frozen=True)
class IfscInfo:
    bank: str
    branch: str


class IfscLookup(Protocol):
    def lookup(self, ifsc: str) -> IfscInfo | None:
        """The bank and branch of ``ifsc``; ``None`` = not found; raises ``IfscLookupUnavailable`` when no data is
        available."""


@lru_cache(maxsize=4)
def _load(path: str) -> dict[str, IfscInfo]:
    """The CSV (header ``IFSC,BANK,BRANCH``), read once per path and process; an error is not cached."""
    with open(path, encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        if not {"IFSC", "BANK", "BRANCH"} <= set(reader.fieldnames or ()):
            raise ValueError("the IFSC file needs the columns IFSC, BANK, BRANCH")
        return {
            row["IFSC"].strip().upper(): IfscInfo(bank=row["BANK"].strip(), branch=row["BRANCH"].strip())
            for row in reader
            if row["IFSC"]
        }


class CsvIfscLookup:
    """Reads ``IFSC_DATA_FILE`` (loaded once); a missing or unreadable file → ``IfscLookupUnavailable``."""

    def __init__(self, path: str) -> None:
        self._path = path

    def lookup(self, ifsc: str) -> IfscInfo | None:
        try:
            data = _load(self._path)
        except (OSError, ValueError, csv.Error) as exc:
            raise IfscLookupUnavailable(type(exc).__name__) from None
        return data.get(ifsc.strip().upper())


class NullIfscLookup:
    """No IFSC data configured: every lookup is unavailable."""

    def lookup(self, ifsc: str) -> IfscInfo | None:
        raise IfscLookupUnavailable("no IFSC data file")
