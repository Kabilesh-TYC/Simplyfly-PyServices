"""PyServices' own login (plan-pyservices-login §3.3; B104): the ``accounts_*`` tables of ``pyservices/accounts``,
used only when ``AUTH_SOURCE=local``.

New tables, nothing existing changes:

- ``accounts_admins``: the onboarding admins who sign in to PyServices itself. ``user_id`` keeps Node's
  ``Admins.userId`` for admins copied from Node, so superadmin rows, permission switches and history stay theirs after
  a switch. ``password_hash`` is a bcrypt hash (Node's format, so hashes move between the two). ``email`` is lowercased.
- ``accounts_refresh_tokens``: one stored refresh token per admin (a new login replaces it), as its SHA-256 hash.
- ``accounts_password_otps``: one password-reset code per email, as an HMAC; ``verified_at`` is set by
  ``/user/verify`` and the row is deleted by ``/user/update``, which needs it.
- ``accounts_login_failures``: failed logins per email, for the lockout; pruned during login.

downgrade() refuses while ``accounts_admins`` has rows (accounts and their passwords would be lost); otherwise it drops
the four tables.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-16

"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ADMINS_TABLE = """CREATE TABLE accounts_admins (
  id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  user_id        VARCHAR(255)  NOT NULL,
  first_name     VARCHAR(255)  NULL,
  last_name      VARCHAR(255)  NULL,
  email          VARCHAR(254)  NOT NULL,
  password_hash  VARCHAR(255) CHARACTER SET ascii COLLATE ascii_bin  NOT NULL,
  role           VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  deleted_at   DATETIME(6)  NULL,
  deleted_by   VARCHAR(255) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_accounts_admins_user (user_id),
  UNIQUE KEY uq_accounts_admins_email (email),
  CONSTRAINT ck_aa_role CHECK (role IN ('admin','superadmin')),
  CONSTRAINT ck_aa_email_lower CHECK (email = LOWER(email))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""

REFRESH_TOKENS_TABLE = """CREATE TABLE accounts_refresh_tokens (
  id          CHAR(36) CHARACTER SET ascii COLLATE ascii_bin  NOT NULL,
  user_id     VARCHAR(255)  NOT NULL,
  token_hash  BINARY(32)    NOT NULL,
  expires_at  DATETIME(6)   NOT NULL,
  created_at  DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_accounts_refresh_tokens_user (user_id),
  UNIQUE KEY uq_accounts_refresh_tokens_token (token_hash)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""

PASSWORD_OTPS_TABLE = """CREATE TABLE accounts_password_otps (
  id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin  NOT NULL,
  email        VARCHAR(254)  NOT NULL,
  otp_hash     BINARY(32)    NOT NULL,
  expires_at   DATETIME(6)   NOT NULL,
  attempts     SMALLINT      NOT NULL DEFAULT 0,
  verified_at  DATETIME(6)   NULL,
  created_at   DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_accounts_password_otps_email (email),
  CONSTRAINT ck_apo_attempts CHECK (attempts >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""

LOGIN_FAILURES_TABLE = """CREATE TABLE accounts_login_failures (
  id         CHAR(36) CHARACTER SET ascii COLLATE ascii_bin  NOT NULL,
  email      VARCHAR(254)  NOT NULL,
  failed_at  DATETIME(6)   NOT NULL,
  PRIMARY KEY (id),
  KEY ix_accounts_login_failures_email (email, failed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci"""

TABLES = (ADMINS_TABLE, REFRESH_TOKENS_TABLE, PASSWORD_OTPS_TABLE, LOGIN_FAILURES_TABLE)


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)


def downgrade() -> None:
    if op.get_bind().execute(text("SELECT EXISTS (SELECT 1 FROM accounts_admins)")).scalar():
        raise RuntimeError("PyServices admin accounts exist; remove them first")
    for table in ("accounts_login_failures", "accounts_password_otps", "accounts_refresh_tokens", "accounts_admins"):
        op.execute(f"DROP TABLE {table}")
