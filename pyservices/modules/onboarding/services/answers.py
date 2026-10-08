"""Answer sets (PRD API §11). MS2 builds only ``reject_answer_set`` (§11.6, B17, B26); the endpoints are MS6."""

from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import object_session

from pyservices.core import clock
from pyservices.core.exceptions import WrongState
from pyservices.core.history import ChangeRecorder
from pyservices.core.models.core import CoreFile
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
)

ANSWER_SETS = "onboarding_answer_sets"
CYCLES = "onboarding_cycles"
REJECTED_FILE_RETENTION = timedelta(days=180)  # DB §8.15: +180 days again when the set is rejected


def reject_answer_set(
    answer_set: OnboardingAnswerSet,
    note: str,
    reviewer_user_id: str | None,
    recorder: ChangeRecorder,
) -> None:
    """§11.6: the one rejection helper (the reject endpoint, airport delete §7.6, reply reassignment §14.5, a newer
    form submission §21.4).

    - status ``rejected``, ``review_note = note``, reviewer (``reviewed_by_user_id``, ``reviewed_at = now``);
    - the set's cycle goes back to ``awaiting_answer`` when it was ``answer_received`` **and no other ``needs_review``
      set of that cycle remains** (B17);
    - the set's attachments: ``core_files.delete_after = now + 180 days``.

    Each change is recorded in ``recorder`` (the caller's change set). Only a ``needs_review`` set can be rejected
    (``WrongState`` otherwise). The caller holds the locks in the §3.6 order (airport, cycle, emails, answer sets),
    checks and bumps the set's ``lock_version`` when a person sent one, and commits.
    """
    if answer_set.status != "needs_review":
        raise WrongState("Only an answer set that needs review can be rejected.")
    session = object_session(answer_set)
    now = clock.utcnow()
    icao = session.scalar(select(OnboardingAirport.icao_code).where(OnboardingAirport.id == answer_set.airport_id))
    label = f"{icao}: answer set"
    for field, value in (("status", "rejected"), ("review_note", note), ("reviewed_by_user_id", reviewer_user_id)):
        recorder.changed(ANSWER_SETS, answer_set.id, label, field, getattr(answer_set, field), value)
        setattr(answer_set, field, value)
    answer_set.reviewed_at = now
    answer_set.updated_by = reviewer_user_id
    session.flush()

    if answer_set.cycle_id is not None:
        cycle = session.get(OnboardingCycle, answer_set.cycle_id)
        others_waiting = session.scalar(
            select(func.count()).where(
                OnboardingAnswerSet.cycle_id == cycle.id,
                OnboardingAnswerSet.status == "needs_review",
                OnboardingAnswerSet.id != answer_set.id,
            )
        )
        if cycle.status == "answer_received" and others_waiting == 0:
            recorder.changed(
                CYCLES, cycle.id, f"{icao}: cycle {cycle.cycle_number}", "status", cycle.status, "awaiting_answer"
            )
            cycle.status = "awaiting_answer"
            cycle.updated_by = reviewer_user_id

    file_ids = select(OnboardingAttachment.file_id).where(OnboardingAttachment.answer_set_id == answer_set.id)
    for file in session.scalars(select(CoreFile).where(CoreFile.id.in_(file_ids))):
        file.delete_after = now + REJECTED_FILE_RETENTION
    session.flush()
