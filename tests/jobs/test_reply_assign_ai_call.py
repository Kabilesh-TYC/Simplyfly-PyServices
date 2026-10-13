"""B62 (PRD API §14.5): assigning a reply clears its ``ai_call_id`` (recorded with the other columns), so the next
inbox run parses it for the new airport with its own AI call instead of failing it as interrupted. ``FakeAiProvider``
only."""

from collections.abc import Callable

import pytest
from api.factory import Data
from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core.ai.fake import FakeAiProvider
from pyservices.core.history import Actor
from pyservices.core.models.core import CoreFieldChange
from pyservices.modules.onboarding.models import OnboardingAirport
from pyservices.modules.onboarding.schemas.replies import ReplyAssign
from pyservices.modules.onboarding.services.replies import assign_reply

from .test_ai_fallback import ai_answer, answer_set_of, calls, inbound, reply  # noqa: F401 (the fixture)


@pytest.fixture
def assigned(
    data: Data,
    reply: Callable,  # noqa: F811 - the imported fixture
    run_inbox: Callable,
    db_session: Session,
    node_admins: Callable,
) -> tuple[OnboardingAirport, str, FakeAiProvider]:
    """A reply parsed with the AI for one airport, then assigned by an admin to another; returns that airport, the
    first call's id and the provider."""
    reply()
    fake = FakeAiProvider(ai_answer)
    run_inbox(ai=fake)
    [first_call] = calls(db_session)
    assert inbound(db_session).ai_call_id == first_call.id
    other = data.airport()
    data.recipient(other)
    row = inbound(db_session)
    body = ReplyAssign.model_validate(
        {
            "airportId": other.id,
            "emailId": None,
            "reason": "Sent for the other airport",
            "lockVersion": row.lock_version,
        }
    )
    assign_reply(db_session, row.id, body, Actor(type="admin", user_id=node_admins(role="admin")))
    db_session.commit()
    return other, first_call.id, fake


def test_assign_clears_the_ai_call(assigned: tuple, db_session: Session) -> None:
    row = inbound(db_session)
    assert (row.matched_airport_id, row.processing_status, row.ai_call_id) == (assigned[0].id, "received", None)


def test_assign_records_the_cleared_call(assigned: tuple, db_session: Session) -> None:
    row = inbound(db_session)
    recorded = db_session.scalars(
        select(CoreFieldChange).where(CoreFieldChange.entity_id == row.id, CoreFieldChange.field == "ai_call_id")
    ).all()
    assert [(change.old_value, change.new_value) for change in recorded] == [(assigned[1], None)]


def test_the_next_run_parses_it_for_the_new_airport(assigned: tuple, run_inbox: Callable, db_session: Session) -> None:
    other, first_call_id, fake = assigned
    run = run_inbox(ai=fake)
    first, second = calls(db_session)
    row = inbound(db_session)
    assert (run.summary["repliesFailed"], first.id, row.ai_call_id) == (0, first_call_id, second.id)
    assert (row.processing_status, answer_set_of(db_session, other).airport_id) == ("answer_set_created", other.id)
