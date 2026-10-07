"""Job tests (PRD database §14.2 ``test_jobs.py``). Phase 5 adds the ``run_job`` cases.

Lock tests use real connections outside the rollback transaction and write nothing (§14.1).
"""

import pytest
from sqlalchemy import Engine, text

from pyservices.core.db import job_connection
from pyservices.core.ids import new_id


def test_job_connection_frees_a_lock_that_was_never_released(own_engine: Engine, test_engine: Engine):
    name = f"pyservices:test:{new_id()}"

    with pytest.raises(RuntimeError), job_connection(own_engine) as connection:
        assert connection.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar_one() == 1
        raise RuntimeError("the job dies before RELEASE_LOCK")

    with test_engine.connect() as other:
        # A short wait covers the server finishing the disconnect; a lock kept by a pooled connection never frees.
        assert other.execute(text("SELECT GET_LOCK(:n, 5)"), {"n": name}).scalar_one() == 1
        other.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})


def test_job_connection_is_not_reused(own_engine: Engine):
    with job_connection(own_engine) as connection:
        first = connection.execute(text("SELECT CONNECTION_ID()")).scalar_one()
    with job_connection(own_engine) as connection:
        second = connection.execute(text("SELECT CONNECTION_ID()")).scalar_one()
    assert first != second
