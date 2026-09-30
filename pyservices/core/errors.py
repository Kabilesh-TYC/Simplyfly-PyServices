"""API errors returned as ``{"error": "..."}`` JSON."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel


class Utf8JSONResponse(JSONResponse):
    """JSON with an explicit charset: Windows PowerShell 5.1's Invoke-RestMethod otherwise decodes it as
    ISO-8859-1 and garbles non-ASCII text (e.g. the ’ in the email subject)."""

    media_type = "application/json; charset=utf-8"


class ErrorBody(BaseModel):
    error: str


class ApiError(Exception):
    """Raise from a route or dependency to return ``status_code`` with ``{"error": message}``.

    ``message`` is sent to the client, so it must never contain secrets.
    """

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


async def _api_error_handler(request: Request, exc: ApiError) -> JSONResponse:
    return Utf8JSONResponse(status_code=exc.status_code, content={"error": exc.message})


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_handler)
