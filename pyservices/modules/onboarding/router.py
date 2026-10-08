from fastapi import APIRouter

from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.modules.onboarding.routers import (
    airports,
    answers,
    bank,
    dashboard,
    emails,
    files,
    history,
    imports,
    jobs,
    mailing,
    platform,
    recipients,
    replies,
)

# Mounted at /api/v1/onboarding; includes the group routers (PRD API §2).
router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)
router.include_router(platform.router)
router.include_router(dashboard.router)
router.include_router(airports.router)
router.include_router(recipients.router)
router.include_router(mailing.router)
router.include_router(history.router)
router.include_router(imports.router)
router.include_router(emails.router)
router.include_router(answers.router)
router.include_router(bank.router)
router.include_router(bank.webhook_router)  # §12.10: no login dependency (B40)
router.include_router(files.router)
router.include_router(replies.router)
router.include_router(jobs.router)
