"""Group 1 — Platform, module part (PRD API §5.3, §5.4). ``/api/v1/health`` and ``/api/v1/me`` are in ``main.py``."""

from functools import lru_cache
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from pyservices.core.auth import CurrentUser, permission_service, require
from pyservices.core.db import DbSession
from pyservices.core.errors import Utf8JSONResponse
from pyservices.core.http import ApiRoute
from pyservices.core.permissions import AuthUser
from pyservices.modules.onboarding import options, questions
from pyservices.modules.onboarding.schemas.platform import (
    Meta,
    MetaAnswerKey,
    MetaQuestion,
    MetaSection,
    MyPermissions,
    Option,
)

router = APIRouter(route_class=ApiRoute, default_response_class=Utf8JSONResponse)


@router.get("/my-permissions", response_model=MyPermissions)
def my_permissions(request: Request, session: DbSession, user: CurrentUser) -> MyPermissions:
    service = permission_service(request, session)
    return MyPermissions(
        permissions=sorted(service.allowed_keys(user)), superadmin_capabilities=service.capabilities(user)
    )


@lru_cache
def build_meta() -> Meta:
    """``questions.CURRENT`` plus its ``QUESTION_STORAGE`` (labels verbatim) and the option lists of ``options``."""
    current = questions.CURRENT
    storage = current.QUESTION_STORAGE
    meta_questions: list[MetaQuestion] = []
    answer_keys: list[MetaAnswerKey] = []
    for section in current.QUESTIONNAIRE.sections:
        for index, question in enumerate(section.questions, start=1):
            stored = storage[question.key]
            meta_questions.append(
                MetaQuestion(
                    section=section.number,
                    number=f"{section.number}.{index}",
                    key=question.key,
                    label=question.label,
                    short_label=question.short_label,
                    answer_types=[str(answer_type) for answer_type in question.answer_types],
                    answer_keys=[answer_key.key for answer_key in stored.answer_keys],
                    contact_categories=list(stored.contact_categories),
                    bank_purpose=stored.bank_purpose,
                    max_accounts=stored.max_accounts,
                    attachments=stored.attachments,
                )
            )
            answer_keys.extend(
                MetaAnswerKey(
                    key=answer_key.key,
                    label=answer_key.label,
                    type=answer_key.type,
                    max_length=answer_key.max_length,
                    question=question.key,
                )
                for answer_key in stored.answer_keys
            )
    option_lists = {
        name: [Option(value=value, label=options.label(name, value)) for value in values]
        for name, values in options.OPTION_LISTS.items()
    }
    return Meta.model_validate(
        {
            "questionnaireVersion": current.QUESTIONNAIRE_VERSION,
            "sections": [
                MetaSection(number=section.number, title=section.title, intro=section.intro)
                for section in current.QUESTIONNAIRE.sections
            ],
            "questions": meta_questions,
            "answerKeys": answer_keys,
            **option_lists,
        }
    )


@router.get("/meta", response_model=Meta)
def meta(user: Annotated[AuthUser, Depends(require("view"))]) -> Meta:
    return build_meta()
