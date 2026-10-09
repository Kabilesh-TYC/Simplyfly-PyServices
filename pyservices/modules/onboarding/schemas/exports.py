"""Models of the exports group (PRD API §20)."""

import uuid
from typing import Annotated

from pydantic import Field, StringConstraints

from pyservices.core.http import RequestModel

MAX_BANK_AIRPORTS = 500  # B42: airportIds null or 1-500 ids


class BankExportRequest(RequestModel):
    """§20.2 with B42: ``airportIds`` null (all live airports with a current set) or 1-500 ids; ``reason`` 1-255
    characters, stored as the change set's reason."""

    airport_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_BANK_AIRPORTS)] | None
    reason: Annotated[str, StringConstraints(min_length=1, max_length=255)]
