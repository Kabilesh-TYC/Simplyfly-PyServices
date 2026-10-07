"""Database errors are logged without their message (PRD database §10.1, B21)."""

import json
import logging
import sys

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pyservices.core.ids import new_id
from pyservices.core.logging import JsonFormatter
from pyservices.core.models.core import CoreSetting

SENTINEL = "dup-sentinel@example.org"  # stands in for an email repeated by MySQL's "Duplicate entry" message


def _duplicate_key_error(session: Session) -> IntegrityError:
    session.add(CoreSetting(id=new_id(), module="test", setting_key=SENTINEL, value=1))
    session.flush()
    session.add(CoreSetting(id=new_id(), module="test", setting_key=SENTINEL, value=2))
    with pytest.raises(IntegrityError) as excinfo:
        session.flush()
    session.rollback()
    assert SENTINEL in str(excinfo.value)  # MySQL repeats the value; hide_parameters cannot remove it
    return excinfo.value


def _log_line(exc: BaseException) -> str:
    try:
        raise RuntimeError("request failed") from exc  # a chained error, as an error handler would see it
    except RuntimeError:
        record = logging.getLogger("test").makeRecord("test", logging.ERROR, __file__, 1, "failed", (), None)
        record.exc_info = sys.exc_info()
    return JsonFormatter().format(record)


def test_integrity_error_logged_with_class_code_and_constraint_only(db_session: Session):
    line = _log_line(_duplicate_key_error(db_session))
    assert SENTINEL not in line
    exc_text = json.loads(line)["exc"]
    assert "IntegrityError (MySQL 1062, uq_core_settings_module_key)" in exc_text
    assert "RuntimeError: request failed" in exc_text
