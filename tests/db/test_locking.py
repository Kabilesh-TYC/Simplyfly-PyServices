"""Optimistic locking (PRD database §10.7, B21). Uses committed rows on its own engine, removed afterwards."""

import pytest
from sqlalchemy import Engine, delete, update
from sqlalchemy.orm import Session

from pyservices.core.exceptions import StaleRecord
from pyservices.core.ids import new_id
from pyservices.core.locking import check_and_bump
from pyservices.core.models.core import CoreSetting


def test_populate_existing_catches_an_edit_made_after_an_earlier_read(own_engine: Engine):
    row_id = new_id()
    with Session(own_engine) as session:
        session.add(CoreSetting(id=row_id, module="test", setting_key="locking.probe", value=1))
        session.commit()
    try:
        with Session(own_engine) as session:
            earlier = session.get(CoreSetting, row_id)  # an earlier read, still held (the identity map is weak)
            seen = earlier.lock_version
            with own_engine.begin() as other:  # someone else's edit commits in between
                other.execute(update(CoreSetting).where(CoreSetting.id == row_id).values(lock_version=seen + 1))

            stale = session.get(CoreSetting, row_id, with_for_update=True)
            assert stale is earlier and stale.lock_version == seen  # the trap: FOR UPDATE alone keeps the old copy

            row = session.get(CoreSetting, row_id, with_for_update=True, populate_existing=True)
            assert row.lock_version == seen + 1
            with pytest.raises(StaleRecord):
                check_and_bump(row, seen)
            check_and_bump(row, seen + 1)
            assert row.lock_version == seen + 2
            session.rollback()
    finally:
        with own_engine.begin() as connection:
            connection.execute(delete(CoreSetting).where(CoreSetting.id == row_id))
