"""Alembic environment for the PyServices database (PRD database §4).

The URL comes from ``-x url=...`` (tests, or a DBA running the migration) or else from ``MIGRATION_DATABASE_URL``.
It is never written to alembic.ini and never logged. Alembic's own version table is ``alembic_version_pyservices``.
"""

from logging.config import fileConfig

from alembic import context

from pyservices.core.config import get_settings
from pyservices.core.db import make_engine
from pyservices.core.exceptions import ConfigMissing

VERSION_TABLE = "alembic_version_pyservices"

config = context.config

# Callers that manage logging themselves (the test fixtures) set attributes["configure_logging"] = False.
if config.config_file_name is not None and config.attributes.get("configure_logging", True):
    fileConfig(config.config_file_name, disable_existing_loggers=False)

# The models (pyservices.core.models.core, pyservices.modules.onboarding.models) do not exist yet (phase 2/3);
# then: target_metadata = Base.metadata.
target_metadata = None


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
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_database_url())
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata, version_table=VERSION_TABLE)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
