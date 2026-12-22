from fastapi import APIRouter, Depends

from pyservices.core.auth import require
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.modules.onboarding.routers import (
    airports,
    answers,
    bank,
    dashboard,
    emails,
    exports,
    files,
    followups,
    history,
    imports,
    jobs,
    mail_accounts,
    mailing,
    permissions,
    platform,
    public_form,
    recipients,
    replies,
    settings,
    usage,
    vendors,
    zoho_forms,
)

# Mounted at /api/v1/onboarding; includes the group routers (PRD API §2).
router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)

# Access gate (§3.2, B44): every route that needs a login also needs `view`. The gate's current_user is FastAPI's
# cached one of the request, and its check uses the request's PermissionService, so it adds no query of its own.
gated = APIRouter(
    route_class=ApiRoute, default_response_class=Utf8JSONResponse, dependencies=[Depends(require("view"))]
)
gated.include_router(dashboard.router)
gated.include_router(airports.router)
gated.include_router(recipients.router)
gated.include_router(vendors.router)  # B107: third-party vendors
gated.include_router(mailing.router)
gated.include_router(history.router)
gated.include_router(imports.router)
gated.include_router(emails.router)
gated.include_router(answers.router)
gated.include_router(followups.router)  # §11.10-§11.13 (B75)
gated.include_router(bank.router)
gated.include_router(files.router)
gated.include_router(replies.router)
gated.include_router(jobs.router)
gated.include_router(permissions.router)
gated.include_router(settings.router)
gated.include_router(mail_accounts.router)  # B111: mail provider on the Settings page
gated.include_router(usage.router)
gated.include_router(exports.router)
gated.include_router(zoho_forms.router)  # §21a.2-§21a.4 (B73)

router.include_router(platform.router)  # §5.3 /my-permissions is not gated; /meta has its own require("view")
router.include_router(gated)
router.include_router(bank.webhook_router)  # §12.10: no login dependency (B40)
router.include_router(public_form.router)  # §21: no login; the token in the path is the key
router.include_router(zoho_forms.webhook_router)  # §21a.1: no login; the shared secret is the check (B73)
