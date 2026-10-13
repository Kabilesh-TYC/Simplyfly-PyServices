"""HTTP conventions for every ``/api/v1`` endpoint (PRD API §3): request ids, the access log, ``Cache-Control``, CORS,
the camelCase base models, ``Page``, input normalisation, and the error format with its handlers.

Error body (§3.3), for every error except the expired token (``core.auth``) and the dev-only routes (``ApiError``):
``{"error", "message", "code", "details"?, "requestId"}`` -- ``error`` and ``message`` hold the same safe text;
``details`` is an array and present only where §3.3 lists it. No body ever holds an input value, an exception text or a
database message.

Routers of the API use ``route_class=ApiRoute`` (415 for a non-JSON body on a JSON endpoint) and
``default_response_class=Utf8JSONResponse``.
"""

import logging
import math
import re
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from email.message import Message
from typing import Annotated, Any
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import AfterValidator, BaseModel, ConfigDict, model_validator
from pydantic.alias_generators import to_camel
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.types import Message as AsgiMessage

from pyservices.core.config import Settings
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.exceptions import (
    ConfigMissing,
    DomainError,
    FileContentDeleted,
    FileTooLarge,
    InvalidBankValue,
    NotFound,
    PermissionInvalid,
    PlaintextTooLong,
    SettingInvalid,
    SettingsInvalid,
    StaleRecord,
    UnknownPermission,
    WrongState,
)
from pyservices.core.logging import db_error_summary, format_exception_without_messages

logger = logging.getLogger(__name__)
access_logger = logging.getLogger("pyservices.access")

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")

# --- Messages (fixed texts; never a value) -------------------------------------------------------------------------

MSG_BAD_REQUEST = "The request is malformed."
MSG_FORBIDDEN = "You do not have access to this resource."
MSG_NOT_FOUND = "Not found."
MSG_METHOD_NOT_ALLOWED = "Method not allowed."
MSG_UNSUPPORTED_MEDIA_TYPE = "Unsupported content type; send application/json."
MSG_VALIDATION_FAILED = "The request is invalid."
MSG_INVALID_SETTINGS = "The settings are invalid."
MSG_INTERNAL = "Internal server error."
MSG_BUSY = "The server is busy. Try again shortly."  # exact text (B19)
MSG_CONFLICT = "The record was changed at the same time. Reload and try again."  # exact text (B11)

# B11: the unique keys whose duplicate means a known conflict; any other key -> "conflict".
UNIQUE_KEY_CODES: Mapping[str, tuple[str, str]] = {
    "uq_onboarding_airports_icao": ("icao_exists", "An airport with this ICAO code already exists."),
    "uq_onboarding_airports_iata": ("iata_exists", "An airport with this IATA code already exists."),
    "uq_onboarding_recipients_live_email": ("recipient_exists", "The airport already has a recipient with this email."),
    "uq_onboarding_cycles_one_open": ("cycle_open", "The airport already has an open cycle."),
    "uq_onboarding_imports_one_open": ("import_in_progress", "Another import is in progress."),
}
_DUPLICATE_KEY_RE = re.compile(r"for key '(?:[^'.]*\.)?([A-Za-z0-9_]+)'")
MYSQL_DUPLICATE_KEY = 1062
MYSQL_DEADLOCK = 1213
MYSQL_LOCK_WAIT_TIMEOUT = 1205

_STATUS_CODES: Mapping[int, tuple[str, str]] = {
    400: ("bad_request", MSG_BAD_REQUEST),
    403: ("forbidden", MSG_FORBIDDEN),
    404: ("not_found", MSG_NOT_FOUND),
    405: ("method_not_allowed", MSG_METHOD_NOT_ALLOWED),
    413: ("file_too_large", "The file is too large."),
    415: ("unsupported_media_type", MSG_UNSUPPORTED_MEDIA_TYPE),
}


# --- Errors --------------------------------------------------------------------------------------------------------


class HttpError(Exception):
    """Raise from a route or dependency to answer ``status_code`` with the §3.3 body. ``message`` is shown to the
    client, so it must never contain a value, a secret or personal data."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: list[dict[str, Any]] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details
        self.headers = headers


def forbidden() -> HttpError:
    return HttpError(403, "forbidden", MSG_FORBIDDEN)


def request_id_of(request: Request) -> str:
    """The request's id (set by the middleware; a new one if the middleware did not run)."""
    request_id = getattr(request.state, "request_id", None)
    if request_id is None:
        request_id = request.state.request_id = uuid.uuid4().hex
    return request_id


def error_body(request_id: str, code: str, message: str, details: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"error": message, "message": message, "code": code}
    if details is not None:
        body["details"] = details
    body["requestId"] = request_id
    return body


def error_response(
    request: Request,
    status_code: int,
    code: str,
    message: str,
    details: list[dict[str, Any]] | None = None,
    headers: Mapping[str, str] | None = None,
) -> Response:
    return Utf8JSONResponse(
        status_code=status_code,
        content=error_body(request_id_of(request), code, message, details),
        headers=dict(headers) if headers else None,
    )


def _internal_error(request: Request, exc: BaseException, **fields: Any) -> Response:
    """500 ``internal_error``: logged with the request id and the exception class (frames, no message)."""
    logger.error(
        "internal_error",
        extra={
            "requestId": request_id_of(request),
            "error": type(exc).__name__,
            "traceback": format_exception_without_messages(exc),
            **fields,
        },
    )
    return error_response(request, 500, "internal_error", MSG_INTERNAL)


# --- 422 details (B16: never echo input) ---------------------------------------------------------------------------

_LOCATIONS = ("body", "query", "path", "header", "cookie")


_FIELD_PART_RE = re.compile(r"^[A-Za-z0-9_]{1,80}$")
MASKED_FIELD_PART = "•••"

# Types whose message pydantic builds only from our schema or limits, never from the input: kept in full.
_SCHEMA_MESSAGE_TYPES = frozenset(
    {
        "missing",
        "extra_forbidden",
        "literal_error",
        "enum",
        "string_too_short",
        "string_too_long",
        "string_pattern_mismatch",
        "greater_than",
        "greater_than_equal",
        "less_than",
        "less_than_equal",
        "too_short",
        "too_long",
    }
)


def _field_path(loc: Sequence[int | str]) -> str:
    """``("body", "recipients", 0, "email")`` -> ``"recipients.0.email"``; query params by name. A string part that is
    not a plain name (e.g. a client's dict key such as an email) is shown as ``•••``."""
    parts = list(loc[1:]) if loc and loc[0] in _LOCATIONS else list(loc)
    shown = [
        str(part) if isinstance(part, int) or _FIELD_PART_RE.fullmatch(str(part)) else MASKED_FIELD_PART
        for part in parts
    ]
    return ".".join(shown) or (str(loc[0]) if loc else "")


def _safe_message(error: Mapping[str, Any]) -> str:
    """A message with nothing taken from the input (B16): our own ``ValueError`` texts (fixed texts only, e.g.
    ``core.validators``); pydantic's full message for the types built from our schema or limits; for every other type
    the part of pydantic's message before the first comma (``uuid_parsing`` quotes input characters after it)."""
    message = str(error.get("msg") or "Invalid value")
    error_type = error.get("type")
    if error_type == "value_error":
        return message.removeprefix("Value error, ")
    if error_type in _SCHEMA_MESSAGE_TYPES:
        return message
    return message.split(",", 1)[0]


def validation_details(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{"field": _field_path(error.get("loc", ())), "message": _safe_message(error)} for error in errors]


# --- Handlers ------------------------------------------------------------------------------------------------------


async def _http_error_handler(request: Request, exc: HttpError) -> Response:
    return error_response(request, exc.status_code, exc.code, exc.message, exc.details, exc.headers)


async def _starlette_http_handler(request: Request, exc: StarletteHTTPException) -> Response:
    # Routing 404 / 405 and the framework's own HTTP errors. The framework's detail text is replaced by a fixed one.
    code, message = _STATUS_CODES.get(exc.status_code, ("error", "The request could not be processed."))
    return error_response(request, exc.status_code, code, message, headers=getattr(exc, "headers", None))


async def _validation_handler(request: Request, exc: RequestValidationError) -> Response:
    errors = exc.errors()
    if any(error.get("type") == "json_invalid" for error in errors):
        return error_response(request, 400, "bad_request", "The request body is not valid JSON.")
    if any(error.get("loc", ("",))[0] == "path" for error in errors):
        return error_response(request, 400, "bad_request", "The id in the path is not valid.")
    return error_response(request, 422, "validation_failed", MSG_VALIDATION_FAILED, validation_details(errors))


def _domain_message(exc: DomainError, default: str) -> str:
    return str(exc) or default  # domain messages are safe to show (DB §10.14)


async def _domain_handler(request: Request, exc: DomainError) -> Response:
    if isinstance(exc, StaleRecord):
        return error_response(request, 409, "stale", _domain_message(exc, "The record was changed. Reload it."))
    if isinstance(exc, WrongState):
        return error_response(request, 409, "wrong_state", _domain_message(exc, "Not allowed in the current state."))
    if isinstance(exc, NotFound):
        return error_response(request, 404, "not_found", MSG_NOT_FOUND)
    if isinstance(exc, PlaintextTooLong | InvalidBankValue | UnknownPermission | PermissionInvalid):
        message = _domain_message(exc, MSG_VALIDATION_FAILED)
        details = [{"field": getattr(exc, "field", None), "message": message}]
        return error_response(request, 422, "validation_failed", MSG_VALIDATION_FAILED, details)
    if isinstance(exc, SettingInvalid | SettingsInvalid):
        errors = exc.errors if isinstance(exc, SettingsInvalid) else [exc]
        details = [{"field": error.key, "message": error.message} for error in errors]
        return error_response(request, 422, "invalid_settings", MSG_INVALID_SETTINGS, details)
    if isinstance(exc, FileTooLarge):
        return error_response(request, 413, "file_too_large", _domain_message(exc, "The file is too large."))
    if isinstance(exc, FileContentDeleted):
        return error_response(request, 410, "content_deleted", _domain_message(exc, "The content was deleted."))
    if isinstance(exc, ConfigMissing):
        return _internal_error(request, exc, key=str(exc))  # ConfigMissing carries the key name only
    return _internal_error(request, exc)  # DecryptionFailed, BlobMissing (and any other domain error)


def _mysql_code(exc: IntegrityError | OperationalError) -> int | None:
    args = getattr(exc.orig, "args", ())
    return args[0] if args and isinstance(args[0], int) else None


def is_lock_conflict(exc: OperationalError) -> bool:
    """A lock wait timeout (1205) or a deadlock (1213): the work met a concurrent writer (B11, B65)."""
    return _mysql_code(exc) in (MYSQL_DEADLOCK, MYSQL_LOCK_WAIT_TIMEOUT)


async def _integrity_handler(request: Request, exc: IntegrityError) -> Response:
    # B11: the session was rolled back by get_session before this runs. The server message holds the duplicated value,
    # so only the key name is read from it, and only db_error_summary is logged.
    if _mysql_code(exc) != MYSQL_DUPLICATE_KEY:
        return _internal_error(request, exc, db_error=db_error_summary(exc))
    args = getattr(exc.orig, "args", ())
    match = _DUPLICATE_KEY_RE.search(str(args[1])) if len(args) > 1 else None
    code, message = UNIQUE_KEY_CODES.get(match.group(1) if match else "", ("conflict", MSG_CONFLICT))
    logger.info("db_conflict", extra={"requestId": request_id_of(request), "db_error": db_error_summary(exc)})
    return error_response(request, 409, code, message)


async def _operational_handler(request: Request, exc: OperationalError) -> Response:
    if is_lock_conflict(exc):
        logger.info("db_conflict", extra={"requestId": request_id_of(request), "db_error": db_error_summary(exc)})
        return error_response(request, 409, "conflict", MSG_CONFLICT)
    return _internal_error(request, exc, db_error=db_error_summary(exc))


async def _busy_handler(request: Request, exc: PoolTimeoutError) -> Response:
    logger.warning("db_pool_timeout", extra={"requestId": request_id_of(request)})
    return error_response(request, 503, "busy", MSG_BUSY)


def install_error_handlers(app: FastAPI) -> None:
    """The §3.3 handlers. Unhandled exceptions become 500 in ``RequestContextMiddleware`` (so they keep its headers)."""
    app.add_exception_handler(HttpError, _http_error_handler)
    app.add_exception_handler(StarletteHTTPException, _starlette_http_handler)
    app.add_exception_handler(RequestValidationError, _validation_handler)
    app.add_exception_handler(DomainError, _domain_handler)
    app.add_exception_handler(IntegrityError, _integrity_handler)
    app.add_exception_handler(OperationalError, _operational_handler)
    app.add_exception_handler(PoolTimeoutError, _busy_handler)


# --- Middleware: request id, no-store, access log, 500 -------------------------------------------------------------


def route_template(scope: Scope) -> str | None:
    """The matched route's template (``/api/v1/onboarding/meta``), or None when no route matched.

    Since FastAPI 0.140 an included route keeps its own path (without the include prefixes); the full template is on
    FastAPI's effective route context. ``tests/api`` pins this, so an upgrade that moves it fails a test."""
    route = scope.get("route")
    if route is None:
        return None
    context = scope.get("fastapi", {}).get("effective_route_context")
    if context is not None and getattr(context, "original_route", None) is route:
        return getattr(context, "path_format", None)
    return getattr(route, "path_format", None) or getattr(route, "path", None)


def _incoming_request_id(scope: Scope) -> str | None:
    for name, value in scope.get("headers", ()):
        if name == b"x-request-id":
            candidate = value.decode("latin-1")
            return candidate if _REQUEST_ID_RE.fullmatch(candidate) else None
    return None


class RequestContextMiddleware:
    """Outermost middleware: sets ``request.state.request_id``, adds ``X-Request-ID`` and ``Cache-Control: no-store``
    to every response, turns an unhandled exception into the 500 body, and writes one access-log line per request.

    The access line never holds the raw path, the query string, a header, a body or a token (§3.7)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        state = scope.setdefault("state", {})
        state["request_id"] = request_id
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_with_headers(message: AsgiMessage) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers[REQUEST_ID_HEADER] = request_id
                headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, send_with_headers)
        except Exception as exc:
            if response_started:
                raise
            response = _internal_error(Request(scope), exc)
            await response(scope, receive, send_with_headers)
        finally:
            user = state.get("user")
            # CORS preflights are logged at DEBUG (B69), so the INFO log holds the real requests only.
            access_logger.log(
                logging.DEBUG if scope.get("method") == "OPTIONS" else logging.INFO,
                "request",
                extra={
                    "requestId": request_id,
                    "method": scope.get("method"),
                    "route": route_template(scope),
                    "status": status,
                    "durationMs": round((time.perf_counter() - started) * 1000, 1),
                    "userId": getattr(user, "user_id", None),
                },
            )


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def install_http(app: FastAPI, settings: Settings) -> None:
    """Error handlers, CORS (§3.7, only when the frontend is on another origin; never ``*``) and the request-context
    middleware, added last so it is the outermost and its headers reach every response, CORS preflights included."""
    install_error_handlers(app)
    frontend = _origin(settings.frontend_url) if settings.frontend_url else None
    if frontend and frontend != _origin(settings.public_base_url):
        app.add_middleware(
            CORSMiddleware,
            allow_origins=[frontend],
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
            expose_headers=[REQUEST_ID_HEADER, "X-Export-Password", "Content-Disposition"],
        )
    app.add_middleware(RequestContextMiddleware)
    # This middleware writes the access log; uvicorn's own access line holds the raw path and query string (§3.7).
    logging.getLogger("uvicorn.access").disabled = True


# --- Routes: 415 for a non-JSON body ---------------------------------------------------------------------------------


def _is_json(content_type: str | None) -> bool:
    if not content_type:
        return False
    message = Message()
    message["content-type"] = content_type
    subtype = message.get_content_subtype()
    return message.get_content_maintype() == "application" and (subtype == "json" or subtype.endswith("+json"))


def _has_body(request: Request) -> bool:
    length = request.headers.get("content-length")
    return "transfer-encoding" in request.headers or (length is not None and length.strip() not in ("", "0"))


class ApiRoute(APIRoute):
    """An API route whose JSON body must be sent as JSON: another content type -> 415 ``unsupported_media_type``.
    Routes without a body, and form uploads (``multipart/form-data``), are not checked."""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()
        body_field = self.body_field
        if body_field is None or type(body_field.field_info).__name__ in ("Form", "File"):
            return handler

        async def json_only(request: Request) -> Response:
            if _has_body(request) and not _is_json(request.headers.get("content-type")):
                raise HttpError(415, "unsupported_media_type", MSG_UNSUPPORTED_MEDIA_TYPE)
            return await handler(request)

        return json_only


# --- Models --------------------------------------------------------------------------------------------------------


class CamelModel(BaseModel):
    """camelCase on the wire (``by_alias`` responses), snake_case in Python (§3.1)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


def _normalise(value: Any) -> Any:
    """Every string trimmed, ``""`` -> None, in nested objects and lists too (§3.1)."""
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, list):
        return [_normalise(item) for item in value]
    if isinstance(value, dict):
        return {key: _normalise(item) for key, item in value.items()}
    return value


class RequestModel(CamelModel):
    """Base of every request body: unknown fields -> 422; strings trimmed and ``""`` -> null, so a required string
    that ends up null fails validation (422)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="forbid")

    @model_validator(mode="before")
    @classmethod
    def _normalise_input(cls, data: Any) -> Any:
        return _normalise(data) if isinstance(data, dict) else data


# ICAO / IATA / IFSC are uppercased (§3.1); the request base has trimmed them already.
Uppercase = Annotated[str, AfterValidator(str.upper)]


class Page[T](CamelModel):
    """``Page<T>`` (§3.5, §4.1)."""

    items: list[T]
    total: int
    page: int
    limit: int
    total_pages: int

    @classmethod
    def of(cls, items: list[T], *, total: int, page: int, limit: int) -> "Page[T]":
        total_pages = math.ceil(total / limit) if total else 0
        return cls(items=items, total=total, page=page, limit=limit, total_pages=total_pages)
