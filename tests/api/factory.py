"""Test data for the MS2 API tests, inserted through the models where MS2 has no endpoint (cycles, emails, answer
sets, files). Everything goes into the rolled-back test session (DB §14.1); nothing is committed. Fixture values
are invented (no real person, address or bank value)."""

import hashlib
import itertools
import string
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from pyservices.core import clock
from pyservices.core.history import ChangeRecorder
from pyservices.core.ids import new_id
from pyservices.core.models.core import CoreChangeSet, CoreFieldChange, CoreFile, CoreSetting
from pyservices.modules.onboarding.models import (
    OnboardingAirport,
    OnboardingAirportMailing,
    OnboardingAnswerSet,
    OnboardingAttachment,
    OnboardingCycle,
    OnboardingEmail,
    OnboardingEmailRecipient,
    OnboardingRecipient,
)

_LETTERS = string.ascii_uppercase


class Data:
    """Builders for one test. Every builder commits (a savepoint of the test transaction, DB §14.1), so the rows exist
    for the API calls that follow and survive a request that fails and rolls its own work back."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self._codes = (f"V{a}{b}{c}" for a, b, c in itertools.product(_LETTERS, repeat=3))
        self._serial = itertools.count(1)

    def _flush(self, *rows: Any) -> None:
        self.session.add_all(rows)
        self.session.commit()

    def commit(self) -> None:
        """Keeps changes a test makes to fixture rows (see the class docstring)."""
        self.session.commit()

    def airport(self, *, mailing: dict[str, Any] | None = None, **values: Any) -> OnboardingAirport:
        defaults = {
            "id": new_id(),
            "icao_code": next(self._codes),
            "name": "Test Airport",
            "operator_name": "Test Operator Ltd",
            "operator_type": "private",
            "state": "Test State",
            "city": "Test City",
            "atc_satco_applicable": False,
            "email_contactable": True,
            "is_active": True,
            "source": "manual",
        }
        airport = OnboardingAirport(**(defaults | values))
        self._flush(airport)
        row = OnboardingAirportMailing(
            id=new_id(), airport_id=airport.id, **({"auto_mailing_enabled": True} | (mailing or {}))
        )
        self._flush(row)
        return airport

    def mailing(self, airport: OnboardingAirport) -> OnboardingAirportMailing:
        return self.session.scalars(
            select(OnboardingAirportMailing).where(OnboardingAirportMailing.airport_id == airport.id)
        ).one()

    def recipient(self, airport: OnboardingAirport, **values: Any) -> OnboardingRecipient:
        designation = values.get("designation", "apd")
        defaults = {
            "id": new_id(),
            "airport_id": airport.id,
            "name": "Test Person",
            "designation": designation,
            "designation_other": "Duty officer" if designation == "other" else None,
            "email": f"person{next(self._serial)}@example.org",
            "mail_role": "to" if designation == "apd" else "cc",
            "source": "manual",
        }
        recipient = OnboardingRecipient(**(defaults | values))
        self._flush(recipient)
        return recipient

    def cycle(self, airport: OnboardingAirport, **values: Any) -> OnboardingCycle:
        status = values.get("status", "awaiting_answer")
        number = self.session.scalar(
            select(OnboardingCycle.cycle_number)
            .where(OnboardingCycle.airport_id == airport.id)
            .order_by(OnboardingCycle.cycle_number.desc())
            .limit(1)
        )
        defaults = {
            "id": new_id(),
            "airport_id": airport.id,
            "cycle_number": (number or 0) + 1,
            "purpose": "first_request" if number is None else "revalidation",
            "status": status,
            "started_at": clock.utcnow(),
            "closed_at": None if status in ("awaiting_answer", "answer_received") else clock.utcnow(),
            "cancel_reason": "test" if status == "cancelled" else None,
        }
        cycle = OnboardingCycle(**(defaults | values))
        self._flush(cycle)
        return cycle

    def email(self, airport: OnboardingAirport, cycle: OnboardingCycle | None = None, **values: Any) -> OnboardingEmail:
        serial = f"{new_id()}"
        kind = values.get("kind", "request")
        defaults = {
            "id": new_id(),
            "airport_id": airport.id,
            "cycle_id": cycle.id if cycle is not None else None,
            "kind": kind,
            "sequence_in_cycle": 1 if kind == "request" else None,
            "triggered_by": "system",
            "template_key": "reply" if kind != "bank_validation_notice" else "bank_notice",
            "template_version": "1",
            "render_context": {"questionnaireVersion": "v3"},
            "subject": "Test subject",
            "form_token_hash": hashlib.sha256(f"form-{serial}".encode()).digest(),
            "reply_token_hash": hashlib.sha256(f"reply-{serial}".encode()).digest(),
            "link_expires_at": clock.utcnow(),
            "message_id": f"<{serial}@pyservices.test>",
            "status": "queued",
            "queued_at": clock.utcnow(),
            "settings_snapshot": {},
        }
        email = OnboardingEmail(**(defaults | values))
        self._flush(email)
        return email

    def email_recipient(self, email: OnboardingEmail, role: str = "to", **values: Any) -> OnboardingEmailRecipient:
        defaults = {
            "id": new_id(),
            "email_id": email.id,
            "role": role,
            "email_address": f"copy{next(self._serial)}@example.org",
        }
        row = OnboardingEmailRecipient(**(defaults | values))
        self._flush(row)
        return row

    def answer_set(self, airport: OnboardingAirport, **values: Any) -> OnboardingAnswerSet:
        status = values.get("status", "needs_review")
        defaults = {
            "id": new_id(),
            "airport_id": airport.id,
            "questionnaire_version": "v3",
            "channel": "email_reply",
            "parse_method": "rules",
            "status": status,
            "version_number": 1 if status == "confirmed" else None,
            "review_note": "test" if status == "rejected" else None,
            "submitted_at": clock.utcnow(),
        }
        answer_set = OnboardingAnswerSet(**(defaults | values))
        self._flush(answer_set)
        return answer_set

    def attachment(
        self,
        answer_set: OnboardingAnswerSet,
        *,
        delete_after: datetime | None = None,
        question_key: str = "slot_format",
        bank_position: int | None = None,
    ) -> CoreFile:
        file = CoreFile(
            id=new_id(),
            module="onboarding",
            purpose="attachment",
            storage_backend="local",
            storage_key=f"onboarding/attachment/{new_id()}",
            original_filename="slots.pdf",
            content_type="application/pdf",
            size_bytes=10,
            sha256=hashlib.sha256(b"test").digest(),
            enc_key_id="t1",
            delete_after=delete_after,
        )
        self._flush(file)
        self._flush(
            OnboardingAttachment(
                id=new_id(),
                file_id=file.id,
                answer_set_id=answer_set.id,
                source="form_upload",
                question_key=question_key,
                bank_position=bank_position,
            )
        )
        return file

    def setting(self, key: str, value: Any) -> None:
        """Stores the setting (a second call for the same key changes the value)."""
        row = self.session.scalar(
            select(CoreSetting).where(CoreSetting.module == "onboarding", CoreSetting.setting_key == key)
        )
        if row is None:
            self._flush(CoreSetting(id=new_id(), module="onboarding", setting_key=key, value=value))
        else:
            row.value = value
            self.commit()

    # --- History ------------------------------------------------------------------------------------------------

    def change_sets(self, airport_id: str) -> list[CoreChangeSet]:
        """The change sets on the airport's timeline, in recording order."""
        return list(
            self.session.scalars(
                select(CoreChangeSet)
                .where(CoreChangeSet.timeline_type == "airport", CoreChangeSet.timeline_id == airport_id)
                .order_by(CoreChangeSet.id)
            )
        )

    def field_changes(self, change_set_id: str) -> list[CoreFieldChange]:
        return list(
            self.session.scalars(
                select(CoreFieldChange)
                .where(CoreFieldChange.change_set_id == change_set_id)
                .order_by(CoreFieldChange.id)
            )
        )


def recorder(session: Session, actor: Any, airport_id: str, **values: Any) -> ChangeRecorder:
    """A recorder for the airport's timeline (source ``admin_edit`` unless given)."""
    defaults = {"module": "onboarding", "source": "admin_edit", "timeline": ("airport", airport_id)}
    return ChangeRecorder(session, actor=actor, **(defaults | values))
