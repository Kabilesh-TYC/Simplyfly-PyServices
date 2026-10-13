"""B56 (PRD API §23.7 step 2, §23.1): a ``provider`` check ``pending`` with a reference and no callback for more than
``CALLBACK_TIMEOUT`` (24 h) ends ``error`` ``no_callback``, with the notice as for ``interrupted``. The provider is
``FakeVerifier`` (an account number ending ``2222`` answers ``pending`` with a reference); nothing calls a real
bank."""

from collections.abc import Callable
from datetime import timedelta

from api.factory import Data
from sqlalchemy.orm import Session

from pyservices.modules.onboarding.jobs import bank_validation

from .conftest import NOW, Clock
from .test_bank_validation import latest, notices, provider_ready, run_bank  # noqa: F401 (the fixture)

PENDING_NUMBER = "9876542222"  # FakeVerifier: pending with a reference


def waiting_for_callback(run: Callable, data: Data, db_session: Session):
    """A provider check that answered ``pending`` with a reference at ``NOW``; notices drafted for ``error`` too."""
    data.setting("bank_validation.notice_on", ["invalid", "name_mismatch", "error"])
    airport, answer_set, row = provider_ready(data, db_session, PENDING_NUMBER)
    run()
    validation = latest(db_session, row)
    assert (validation.status, validation.provider_reference_enc is not None) == ("pending", True)
    return answer_set, row


def test_after_25_hours_it_ends_no_callback(
    run_bank: Callable,  # noqa: F811 - the imported fixture
    frozen: Clock,
    data: Data,
    db_session: Session,
) -> None:
    _, row = waiting_for_callback(run_bank, data, db_session)
    frozen.now = NOW + timedelta(hours=25)
    run_bank()
    validation = latest(db_session, row)
    assert (validation.status, validation.error_code, validation.completed_at) == ("error", "no_callback", frozen.now)


def test_after_25_hours_it_is_counted_no_callback(
    run_bank: Callable,  # noqa: F811 - the imported fixture
    frozen: Clock,
    data: Data,
    db_session: Session,
) -> None:
    waiting_for_callback(run_bank, data, db_session)
    frozen.now = NOW + timedelta(hours=25)
    run = run_bank()
    assert (run.summary["noCallback"], run.summary["interrupted"]) == (1, 0)


def test_after_25_hours_a_notice_is_drafted(
    run_bank: Callable,  # noqa: F811 - the imported fixture
    frozen: Clock,
    data: Data,
    db_session: Session,
) -> None:
    answer_set, row = waiting_for_callback(run_bank, data, db_session)
    frozen.now = NOW + timedelta(hours=25)
    run_bank()
    [notice] = notices(db_session, answer_set)
    assert (notice.status, notice.render_context["accounts"][0]["bankAccountId"]) == ("awaiting_approval", row.id)


def test_after_23_hours_it_is_untouched(
    run_bank: Callable,  # noqa: F811 - the imported fixture
    frozen: Clock,
    data: Data,
    db_session: Session,
) -> None:
    answer_set, row = waiting_for_callback(run_bank, data, db_session)
    frozen.now = NOW + timedelta(hours=23)
    run_bank()
    assert (latest(db_session, row).status, notices(db_session, answer_set)) == ("pending", [])


def test_has_work_counts_it(
    run_bank: Callable,  # noqa: F811 - the imported fixture
    frozen: Clock,
    data: Data,
    db_session: Session,
) -> None:
    waiting_for_callback(run_bank, data, db_session)
    frozen.now = NOW + timedelta(hours=23)
    assert bank_validation.has_work(db_session) is False
    frozen.now = NOW + timedelta(hours=25)
    assert bank_validation.has_work(db_session) is True
    run_bank()
    assert bank_validation.has_work(db_session) is False  # ended, and its notice drafted
