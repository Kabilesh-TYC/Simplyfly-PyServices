"""TEMPORARY, development-only file storage for test tokens and in-email form submissions (no database).

Form-variant tokens identify the capture URL; reply-variant tokens are the ``+onb-<token>`` part of the
Reply-To address (nothing reads replies yet).

Layout under ``root`` (default ``PyServices/out/test-submissions/``)::

    tokens.json                  {token: {created_at, expires_at, variant, recipients, airport_name[, reply_to]}}
    <token>/<timestamp>.json     one file per submission

Files survive ``--reload`` restarts. It is written for a single developer, so there's no locking.
"""

import json
import os
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pyservices.core.config import PROJECT_ROOT

DEFAULT_ROOT = PROJECT_ROOT / "out" / "test-submissions"
TOKEN_TTL = timedelta(days=7)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)  # atomic, so a crash never leaves a half-written file


@dataclass
class SubmissionStore:
    root: Path = DEFAULT_ROOT
    clock: Callable[[], datetime] = field(default=_utc_now, repr=False)

    @property
    def tokens_file(self) -> Path:
        return self.root / "tokens.json"

    def _load_tokens(self) -> dict[str, dict[str, Any]]:
        try:
            return json.loads(self.tokens_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def issue_token(
        self,
        *,
        variant: str,
        recipients: list[str],
        airport_name: str | None,
        token: str | None = None,
        reply_to: str | None = None,
    ) -> str:
        """Record a new test token (a random URL-safe one unless ``token`` is given) and return it."""
        token = token or secrets.token_urlsafe(24)
        self._token_dir(token)  # validates it
        now = self.clock()
        tokens = self._load_tokens()
        if token in tokens:
            raise ValueError("token already issued")
        tokens[token] = {
            "created_at": _iso(now),
            "expires_at": _iso(now + TOKEN_TTL),
            "variant": variant,
            "recipients": recipients,
            "airport_name": airport_name,
        }
        if reply_to:
            tokens[token]["reply_to"] = reply_to
        _write_json(self.tokens_file, tokens)
        return token

    def get_token(self, token: str) -> dict[str, Any] | None:
        """The token's record, or None if it is unknown or expired."""
        record = self._load_tokens().get(token)
        if record is None or datetime.fromisoformat(record["expires_at"]) <= self.clock():
            return None
        return record

    def _token_dir(self, token: str) -> Path:
        # Tokens come from token_urlsafe/token_hex, but the path segment is user input: never let it escape root.
        if not token or not all(c.isalnum() or c in "-_" for c in token):
            raise ValueError("invalid token")
        return self.root / token

    def save_submission(self, token: str, submission: dict[str, Any]) -> Path:
        now = self.clock()
        path = self._token_dir(token) / f"{now.strftime('%Y%m%dT%H%M%S_%fZ')}.json"
        _write_json(path, submission)
        return path

    def list_submissions(self, token: str) -> list[dict[str, Any]]:
        """Saved submissions for ``token``, newest first."""
        directory = self._token_dir(token)
        files = sorted(directory.glob("*.json"), reverse=True) if directory.is_dir() else []
        return [json.loads(f.read_text(encoding="utf-8")) for f in files]

    def summary(self) -> list[dict[str, Any]]:
        """Every issued token with its submission count and latest received time, newest token first."""
        now = self.clock()
        rows = []
        # tokens.json keeps insertion order, so reversing it gives newest first (created_at is per second).
        for token, record in reversed(self._load_tokens().items()):
            submissions = self.list_submissions(token)
            rows.append(
                {
                    "token": token,
                    **record,
                    "expired": datetime.fromisoformat(record["expires_at"]) <= now,
                    "submission_count": len(submissions),
                    "latest_received_at": submissions[0]["received_at"] if submissions else None,
                }
            )
        return rows
