"""Airport onboarding: collects operational data from Indian airport operators."""

from pathlib import Path

from pyservices.core.module import Module
from pyservices.modules.onboarding.router import router

TEMPLATE_DIR = Path(__file__).parent / "templates"

module = Module(name="onboarding", router=router, template_dir=TEMPLATE_DIR)
