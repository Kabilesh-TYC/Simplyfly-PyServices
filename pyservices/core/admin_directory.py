"""The active admin directory, chosen by ``AUTH_SOURCE`` (plan-pyservices-login §3.1, B104).

``node``: Node's ``Admins`` table (``NODE_DB_NAME``). ``local``: PyServices' own ``accounts_admins`` (the ``accounts``
package); ``NODE_DB_NAME`` is not needed and Node's database is never read. Both directories have the same methods and
return ``NodeAdmin`` records. Used by the API (``core/auth.py``) and the CLI (``core/cli.py``). This is the only place
``core`` reaches into ``accounts``.
"""

from sqlalchemy import Engine

from pyservices.accounts.directory import LocalAdminDirectory
from pyservices.core.config import Settings
from pyservices.core.exceptions import ConfigMissing
from pyservices.core.node_admins import NodeAdminDirectory

AdminDirectory = NodeAdminDirectory | LocalAdminDirectory


def build_admin_directory(settings: Settings, engine: Engine) -> AdminDirectory:
    """``LocalAdminDirectory`` for ``AUTH_SOURCE=local``; otherwise ``NodeAdminDirectory`` on ``NODE_DB_NAME``
    (``ConfigMissing("NODE_DB_NAME")`` when not set, ``ValueError("NODE_DB_NAME is malformed")`` naming the key
    only)."""
    if settings.auth_source == "local":
        return LocalAdminDirectory(engine)
    if settings.node_db_name is None:
        raise ConfigMissing("NODE_DB_NAME")
    return NodeAdminDirectory(engine, settings.node_db_name)
