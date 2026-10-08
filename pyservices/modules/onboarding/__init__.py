"""Airport onboarding: collects operational data from Indian airport operators."""

from pyservices.core.module import Module
from pyservices.modules.onboarding.dev_router import dev_router
from pyservices.modules.onboarding.emails import TEMPLATE_DIR
from pyservices.modules.onboarding.permission_defs import ONBOARDING_PERMISSIONS
from pyservices.modules.onboarding.router import router

module = Module(
    name="onboarding",
    router=router,
    template_dir=TEMPLATE_DIR,
    dev_router=dev_router,
    permissions=ONBOARDING_PERMISSIONS,
)
