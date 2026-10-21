# CLAUDE.md

Guidance for Claude Code when working in this repository.

## What this is

PyServices is a Python FastAPI microservice for SimplyFly, an aviation permit platform. It is one app holding one
module per feature: modules live in `pyservices/modules/<name>/` and are mounted at `/api/v1/<name>`. Shared code is in
`pyservices/core/`. The first module, `onboarding`, renders and sends emails asking Indian airport operators for
operational data. `README.md` is the full reference for settings, variants, endpoints and field names.

This is its own git repository. It runs beside the Node backend (separate repo, separate database) and will use Node
only for login. What is built today is the email part; the database, API, auth and jobs are designed but not built:

- `docs/decisions.md` — every agreed design decision, with the reason and its status (Decided / Tentative / Open).
- `docs/onboarding-data-model.md` — the approved table design (27 tables, v2.2), settings and permissions.
- `docs/onboarding-api.md` — the API design (conventions and all endpoint groups).
- `docs/prd-database.md` and `docs/prd-api.md` — **the build specifications** (v2.2): exact DDL, service interfaces,
  endpoint contracts, worker algorithms, tests and build order. **When building, follow the PRDs literally**; where
  they are more detailed than (or differ from) the design documents above, the PRDs win. Do not ask the user about
  anything they specify; report genuine gaps or contradictions with section numbers.

**Before changing any design, read `docs/decisions.md`.** If a task conflicts with it or with the data model, stop
and ask; do not "improve" a recorded decision on your own. A new design decision gets a new entry in
`docs/decisions.md`.

## Commands

uv manages the virtualenv and `uv.lock`. Never use `pip`; change dependencies with `uv add` / `uv add --dev`.

```sh
uv sync
uv run pytest
uv run pytest tests/modules/onboarding/test_emails.py -k reply   # one file / one test
uv run ruff check . && uv run ruff format --check .      # line length 120
uv run uvicorn pyservices.main:create_app --factory --reload --port 8080
uv run pyservices dev                                    # development: the API (8080) and the worker together (B76)
uv run python -m pyservices.modules.onboarding.cli render --variant all --out ./out
```

On Windows the shell may be PowerShell 5.1 or Git Bash. Paths like `/c/...` from Git Bash are misread by Windows
Python, so pass Windows paths (`C:\...`) to Python.

## Rules

- **Do exactly the task you were given.** Don't add routes, models, pages, scripts or refactors that weren't asked
  for; suggest them instead. Plan first for anything non-trivial and wait for approval. If something is ambiguous,
  ask rather than guess.
- **Never read `.env`** (it holds the Gmail app password and other credentials). Settings come from `.env` next to
  `pyproject.toml`, or the file named by `PYSERVICES_ENV_FILE`. See `.env.example` for the keys.
- **Never log, print, commit or return in an error:** passwords, API keys, encryption keys, tokens, email bodies or
  bank details.
- **Never send real email, and tests never touch the network.** `tests/conftest.py` replaces `smtplib.SMTP` so a real
  connection fails the test. Keep it. In tests, build settings with `Settings(_env_file=None, ...)` and override the
  `onboarding_settings` / `submission_store` dependencies, so the developer's `.env` and `out/` are never used.
  Later the same applies to S3, IMAP, AI and bank providers: use fakes, never real services. The **database is the
  exception**: tests use a separate local MySQL 8 test database (Docker or the local server, never a shared or
  production one), each test inside a transaction that is rolled back.
- **Letter text and question labels are verbatim** from "Airport Letter v3.docx". Don't reword them. The questionnaire
  exists once, as data, in `modules/onboarding/questions.py`. All email variants render from it.
- **Link and form email output is pinned** by `tests/modules/onboarding/golden/` (reply is not). If a template change
  is intended, regenerate the snapshots with no `ONBOARDING_*` settings set:
  `uv run python -m pyservices.modules.onboarding.cli render --variant <v> --out tests/modules/onboarding/golden`.
  Otherwise the test failing means you changed output.
- **Not yet in scope** unless a task asks for it: a database, JWT/admin auth, S3, queues, scheduling, reading the
  inbox (IMAP), AI parsing. They are designed in `docs/`; when a task asks for one, follow
  [Rules for the planned parts](#rules-for-the-planned-parts).
- **Commits:** only when asked. No `Co-Authored-By` trailer. Never push, force-push, rewrite history or delete
  branches unless asked.

## Architecture notes

- `main.create_app(settings)` imports `pyservices.modules.<name>` for each name in `ENABLED_MODULES` and expects it to
  export `module = Module(...)` (`core/module.py`: `router`, optional `template_dir`, `dev_router`). It mounts
  `dev_router` only when `ENVIRONMENT=development` and `DEV_API_KEY` is set; those routes also need the `X-Dev-Key`
  header (403 otherwise). Swagger (`/api/v1/docs`) is served only in development. Steps to add a module are in the
  README ("Add a module").
- `PUBLIC_BASE_URL` defaults to port 8000, but the dev command above uses 8080. Set it to match when testing the form
  variant, because the URL is baked into each email at send time. Dev test tokens and submissions are JSON files under
  `out/test-submissions/` (no database).
- `setup_logging()` replaces the root log handlers and detaches pytest's `caplog`. Tests that assert on logs stub
  `pyservices.main.setup_logging`.
- Email HTML: Jinja2 with autoescape and `StrictUndefined`, CSS written as classes and inlined by css-inline
  (`core.templates.render_email`). Only `@media` rules stay in `<style>`. Layout is tables with `bgcolor` attributes.
  Keep emails under `EMAIL_SIZE_BUDGET_BYTES` (90 KB; Gmail clips at about 102 KB).
- Email variants: `link` (buttons to the hosted form), `form` (experimental in-email `<form>`, dropped for now), and
  `reply` (answers by reply; per-email `Reply-To` plus address `<sender>+onb-<hex token>@…`, a `mailto:` draft kept
  at 2,000 characters or less). The code today calls `link` the production variant; the agreed plan makes the active
  template a setting with default `reply`, and no business logic may depend on which variant is active.
- Mail: `core.mailer.get_mailer` returns `FileMailer` (default, writes `.eml` files to `out/mail/`) or `SmtpMailer`
  (Gmail, STARTTLS, app password; Node itself now sends through Office 365, so this Gmail account is ours). Logs carry recipient counts and domains, never the password or HTML body.
- JSON errors are `{"error": "..."}` via `ApiError`, served with `charset=utf-8` (PowerShell 5.1 needs it).

## Rules for the planned parts

These apply once a task builds the part in question. Details and reasons are in `docs/`.

- **Node isolation.** Never read or write Node's database, except the login lookup: only `userId, firstName,
  lastName, email, role, deletedAt` from `Admins`, rows with `deletedAt IS NULL` only; 0 or more than 1 matching row
  → 403. Verify Node's access token exactly like Node: HS256 only, `userId` a string, `type == "access"`. Mirror
  Node's errors: expired token → `401 {"error":"expired token"}`, anything else → `403`. Only `Admins` rows with
  role `admin` or `superadmin` get in (never `UserAccounts`); a Node `superadmin` without an active
  `core_superadmins` row is treated as `admin`. Auth is the Bearer header only, never cookies.
- **Database.** Tables are prefixed `core_` (shared) or `onboarding_`. Follow the data-model conventions: UUIDv7
  ids (`uuid-utils`) as `CHAR(36) ascii_bin` on every id and reference, `ascii_bin` codes, `NULL` never `''`, UTC
  `DATETIME(6)`, `VARCHAR` + `CHECK` instead of `ENUM`, `lock_version`, soft delete only on airports and recipients,
  composite foreign keys that keep child rows on the same airport. Sync SQLAlchemy 2.0 + PyMySQL,
  `READ COMMITTED`; every connection runs `SET time_zone = '+00:00'`; a job run keeps one connection (its
  `GET_LOCK`). `lock_version` moves only on people's edits, not on worker updates. **Never change the fixed
  models for API convenience** — use the existing columns and statuses; a needed model change is a later migration
  with a new decision. Schema changes only through Alembic migrations in this repo (version table `alembic_version_pyservices`); never edit an applied
  migration.
- **History.** `core_change_sets` and `core_field_changes` are append-only and protected by triggers, with no
  exceptions. Sensitive values go to `core_field_change_secrets` (re-encryptable, never deleted) and IP addresses to
  `core_change_set_ips`. Every change by a person or a job to business data
  goes through the change-history service.
- **Bank details.** Each field encrypted separately (`MultiFernet`, `enc_key_id`), shown masked, revealed one field at
  a time behind a permission, and every reveal logged. Never in JSON columns, logs or realistic fixtures; account
  numbers, IFSC, emails and phones are masked before any AI call. Every stored file is encrypted.
- **Tokens.** Form and reply tokens are stored only as SHA-256 hashes. Never store rendered email HTML (it contains
  live tokens). A released template version is never edited; changes create a new version.
- **Time.** UTC in the database and in API times (ISO 8601 with `Z`); day and month boundaries (limits, budgets,
  sending window, blackout dates) in `mailing.timezone` via `zoneinfo`, never the server's local zone. Date-only
  values are `YYYY-MM-DD` strings meaning that date in Asia/Kolkata. Keep `tzdata` as a dependency.
- **API.** `page` / `limit` (1–100) → `{items, total, page, limit, totalPages}`. Errors
  `{"error", "message", "code"?, "details"?, "requestId"?}` with the same text in `error` and `message`, except
  `401 {"error":"expired token"}`. Plain JSON: no envelope, no body encryption. Never call SMTP, IMAP, the bank
  provider or AI inside a request: queue a row and return 202. Transport is HTTPS only (TLS 1.2+, HTTP redirected,
  HSTS) through nginx; uvicorn listens on 127.0.0.1 only; sensitive data never in URLs or logs.
- **Jobs.** Only the worker process runs jobs. Each run is a `core_job_runs` row and holds
  `GET_LOCK('pyservices:<job>', 0)`; if the lock is held, the run is `skipped`.
- **Logging.** Readable text lines by default, JSON lines with `LOG_FORMAT=json`; weekly files under
  `logs/<api|worker|job>/` (B69); a request ID per request (`X-Request-ID`); access lines use the route template,
  never the raw path (public form URLs contain tokens); SQL echo off.
- **Settings and permissions.** Business rules (intervals, limits, sending window, AI provider, budgets) are settings
  in `core_settings`, defined with defaults and validation in code, never hard-coded and never in `.env`. Every admin
  endpoint checks a permission key (e.g. `onboarding.answers.review`); superadmin has all.

## The neighbouring Node repo (not ours)

`D:\SimplyFly` holds the main SimplyFly repo (`Backend/` Node/Express, `Frontend/` React), owned by another team.
PyServices may sit inside that folder locally, but it is a separate repository and must not depend on that location.

- **Do not change its code.** Help only with local setup (their `Backend/.env`, environment variables, ports), and
  raise anything that needs a code change with that team.
- `Backend/.env` is local only and git-ignored. Never commit it, and never read or print its values.
- In `Backend/.env`, `PORT` is the Express server's port (3100; the frontend expects it with `DEV=1`), not MySQL's.
  The backend connects to MySQL on `localhost:3306` with no port setting.
