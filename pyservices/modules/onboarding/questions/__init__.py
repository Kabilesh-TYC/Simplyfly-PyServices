"""Questionnaire versions (PRD API §2, B8): one module per version; a released module is never edited or removed.

New answer sets, ``/meta`` and the form use ``CURRENT``; anything re-rendered from a stored email uses
``get(render_context.questionnaireVersion)``. A wording change adds ``v4.py`` and moves ``CURRENT`` (and the re-export
below) to it.
"""

from types import ModuleType

from pyservices.modules.onboarding.questions import v3
from pyservices.modules.onboarding.questions.v3 import *  # noqa: F403 - CURRENT's names, for existing imports

CURRENT: ModuleType = v3

_VERSIONS: dict[str, ModuleType] = {v3.QUESTIONNAIRE_VERSION: v3}


def get(version: str) -> ModuleType:
    """The questionnaire module of ``version`` (``"v3"``); ``KeyError`` for an unknown version."""
    return _VERSIONS[version]
