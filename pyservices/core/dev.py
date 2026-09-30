"""Development-only routes: guarded by ``X-Dev-Key`` and only mounted when enabled.

``create_app`` mounts a module's ``dev_router`` only when ``ENVIRONMENT=development`` and ``DEV_API_KEY``
is set; otherwise the routes do not exist at all (404, absent from OpenAPI). ``require_dev_api_key`` is
the second lock, for every request.
"""

import secrets

from fastapi import Request, Security
from fastapi.security import APIKeyHeader

from pyservices.core.config import Settings
from pyservices.core.errors import ApiError

DEV_KEY_HEADER = "X-Dev-Key"

# auto_error=False so a missing header gets our 403 body instead of FastAPI's default.
# Declaring it via Security() registers the scheme in OpenAPI, which adds Swagger's "Authorize" button.
_dev_key_header = APIKeyHeader(
    name=DEV_KEY_HEADER,
    scheme_name="DevKey",
    description="Development-only key (DEV_API_KEY).",
    auto_error=False,
)


def app_settings(request: Request) -> Settings:
    """The ``Settings`` the app was created with."""
    return request.app.state.settings


def require_dev_api_key(request: Request, provided: str | None = Security(_dev_key_header)) -> None:
    """403 ``{"error": "invalid dev key"}`` unless ``X-Dev-Key`` matches ``DEV_API_KEY``.

    403 rather than 401 so the frontend's token-refresh logic is never triggered by it.
    """
    expected = app_settings(request).dev_api_key
    if (
        not provided
        or expected is None
        or not secrets.compare_digest(provided.encode(), expected.get_secret_value().encode())
    ):
        raise ApiError(403, "invalid dev key")
