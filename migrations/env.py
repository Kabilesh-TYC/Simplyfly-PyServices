"""Alembic environment for the PyServices database (PRD database §4).

The URL comes from ``-x url=...`` (tests, or a DBA running the migration) or else from ``MIGRATION_DATABASE_URL``.
It is never written to alembic.ini and never logged. Alembic's own version table is ``alembic_version_pyservices``.
"""

from logging.config import fileConfig

from alembic import context

from pyservices.accounts import models as _accounts_models  # noqa: F401 - registers the accounts_* tables (B104)
from pyservices.core.config import get_settings
from pyservices.core.db import VERSION_TABLE, make_engine
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.models import Base
from pyservices.core.models import core as _core_models  # noqa: F401 - registers the core_* tables
from pyservices.modules.onboarding import models as _onboarding_models  # noqa: F401 - registers the onboarding_* tables

# DDL waits for other transactions' metadata locks, and while it waits every new query on that table queues behind it
# (MySQL's default wait is a year). Fail after 30 s instead: production stays up, a test run fails instead of hanging.
SET_LOCK_WAIT_TIMEOUT = "SET SESSION lock_wait_timeout = 30"

config = context.config

# Callers that manage logging themselves (the test fixtures) set attributes["configure_logging"] = False.
if config.config_file_name is not None and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# All models are imported above, so Base.metadata sees all 27 tables (§6).
target_metadata = Base.metadata


def _database_url() -> str:
    url = context.get_x_argument(as_dictionary=True).get("url")
    if url:
        return url
    migration_url = get_settings().migration_database_url
    if migration_url is None:
        raise ConfigMissing("MIGRATION_DATABASE_URL")
    return migration_url.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        version_table=VERSION_TABLE,
    )
    with context.begin_transaction():
        context.execute(SET_LOCK_WAIT_TIMEOUT)
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_database_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata, version_table=VERSION_TABLE)
            with context.begin_transaction():
                context.execute(SET_LOCK_WAIT_TIMEOUT)
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
