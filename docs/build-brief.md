# PyServices — Build brief (prompts)

| | |
|---|---|
| Version | 1.14.0 · 2026-10-09 · for `prd-database.md` v2.3.3 and `prd-api.md` v2.3.19 |
| Who uses it | The person running the build. Each prompt below is pasted into a **new** Claude Code session started in `D:/SimplyFly/PyServices` (this repo). |
| Order | Part A (one-time set-up, done by you) → B0 → DB1 … DB5 → MS1 … MS9 → MS10 (other repo, needs Node team agreement) |

---

## How to run a step

1. Finish the previous step: its tests are green and you have committed it (or decided not to).
2. Start a **fresh** session in `D:/SimplyFly/PyServices` (one session per step; long sessions lose detail).
3. Paste the step's prompt as it is. Do not shorten it.
4. When the session reports "done", run the checks yourself (each step lists them), read its **Deviations / gaps**
   section, then optionally paste the **review prompt** (Part D) into another fresh session.
5. Commit when satisfied. Agents commit only when you say so; a suggested commit message is given per step.

Every milestone also builds the API §25 "v2.1 rules" and "v2.2 rules" tests whose sections it covers (the B-ids
name the sections in each PRD's change list).

If a session stops and reports a gap or contradiction in a PRD, bring it back to the planning session: the PRD is
fixed first, then the step is re-run. Never let a build session "decide" a design question.

---

## Part A — One-time set-up (you, before B0)

Agents never read `.env`, so these values must be in place before the build sessions start.

1. **Databases and users** (MySQL 8.0.16 or later for development — your local `MySQL80` service is 8.0.46;
   production targets 8.4 LTS, DB PRD §5): run the SQL in README
   section "Database (MySQL)" once as root, with the passwords you put in the `.env` URLs of step 2. It creates
   `pyservices` + `pyservices_app` (data only, plus six columns of Node's `Admins`), and the local-only test databases
   and test user. No server-wide setting is changed.
2. **`.env` keys** (add to `D:/SimplyFly/PyServices/.env`; existing keys stay):
   - `TEST_DATABASE_URL=mysql+pymysql://pyservices_test:<pw>@127.0.0.1:<port>/pyservices_test?charset=utf8mb4`
   - `TEST_NODE_DB_NAME=pyservices_test_node`
   - `NODE_DB_NAME=simplyfly` and `ACCESS_TOKEN_SECRET=<Node's access token secret>` (only needed for
     running the app against real Node logins; tests use their own values)
   - `ENCRYPTION_KEYS` and `HMAC_KEYS` — generate with the two commands in DB PRD §3 (development keys only; production
     keys are generated separately at go-live and stored in two places).
   - `STORAGE_BACKEND=local`
   - `DATABASE_URL=mysql+pymysql://pyservices_app:<pw>@127.0.0.1:3306/pyservices?charset=utf8mb4` (you choose the
     password; the script creates the user with it) and `MIGRATION_DATABASE_URL` = the same URL with your root
     account. Passwords with `@ : / ? # %` must be URL-encoded.
3. **Excel master file** (needed from MS3): put a copy of
   "India_Airports_and_Landing_Strips_Master_Database (FINAL ) (2).xlsx" at `D:/SimplyFly/PyServices/local/master.xlsx`
   (`local/` must be git-ignored — it holds real airport email addresses; B0 adds the ignore rule).
4. **Optional later:** `IFSC_DATA_FILE` (a CSV `IFSC,BANK,BRANCH`) for MS7; `ANTHROPIC_API_KEY` / `OPENAI_API_KEY`
   only when you want a real AI call outside tests (tests never use them).

---

## Part B — Database layer (DB PRD §13 phases)

Every prompt starts with the same rules block; it is repeated so each prompt stands alone.

### B0 — Pre-flight check

```text
You are starting the build of PyServices from its specifications. This step only checks readiness; it builds nothing.

Rules for this session: read CLAUDE.md first and follow it (never read .env, never print secrets, tests never touch
the network except the local MySQL test database, uv only, ruff line length 120, do not commit).

Do this:
1. Read docs/prd-database.md §0–§6 and §13–§15, and docs/prd-api.md §0–§3 and §27.
2. Run `uv sync`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` and report the results
   (the existing email tests must be green before anything is built).
3. Do not open or parse .env in any way. The keys from Part A of docs/build-brief.md are checked in DB1 (the db tests
   are skipped with "TEST_DATABASE_URL not set" when the key is missing).
4. Add `local/` to .gitignore if it is not there (it will hold the real Excel file).
5. Report: test/ruff results and anything in the PRDs that is unclear for the first phase. Do not build anything else.
```

Check: green output. Commit: `Ignore local/ data folder` (if changed).

### DB1 — Foundations

```text
Build phase 1 of docs/prd-database.md (§13 table, row 1). This task explicitly brings the database layer into scope
(CLAUDE.md "not yet in scope" no longer applies to it).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: names, signatures, types and
error messages exactly as written; do not add or leave out anything. Do not ask me about anything the PRD specifies;
if something is genuinely missing or contradictory, stop and report the section numbers.

Read first: prd-database.md §0, §0.1, §1–§4, §6, §10.1, §10.2, §10.3, §10.14, §13, §14.1, §15.

Build exactly:
- §2 dependencies (the exact `uv add` commands), console scripts, pytest marker.
- §2 also: `extend-exclude = [".venv", "out", "docs"]` in [tool.ruff] (the PRDs are never reformatted).
- §3 config keys in pyservices/core/config.py + .env.example (no values; comments as shown), all optional in
  Settings, secrets as SecretStr, format checks only in check_settings() (no pydantic validators), and `ConfigMissing`
  (the existing tests must stay green unchanged).
- §10.1 core/db.py, §10.2 core/ids.py, §10.3 core/clock.py, §10.14 core/exceptions.py.
- alembic.ini, migrations/env.py (version table alembic_version_pyservices, URL from MIGRATION_DATABASE_URL or
  `-x url=`), migrations/script.py.mako, an empty migrations/versions/.gitkeep. No migration file yet.
- tests/db/conftest.py with the §14.1 fixtures **except crypto / hmac** (those come in DB4), reading
  TEST_DATABASE_URL through get_settings() (skipped with "TEST_DATABASE_URL not set" when the key is absent), and
  tests/test_clock.py and tests/test_config.py (§14.2 rows; no db marker).

Done when: `uv run pytest` green (existing tests too), `uv run ruff check .` and `uv run ruff format --check .` clean,
the db-marked tests actually run (not skipped — if they are skipped with "TEST_DATABASE_URL not set", stop and tell me
to add the key), the session-scoped fixture's `alembic upgrade head` runs with no migrations, and a fresh connection
reports `@@session.time_zone = '+00:00'`.

Report: files created/changed, test output summary, and a "Deviations / gaps" section (empty if none).
```

Check: `uv run pytest -m db -q` and `uv run pytest -q`. Commit: `Add database foundations (config, db, ids, clock, alembic)`.

### DB2 — Core tables and history triggers

```text
Build phase 2 of docs/prd-database.md (§13 table, row 2).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; do not ask about anything it
specifies; stop and report section numbers for genuine gaps.

Read first: prd-database.md §0, §0.1, §6, §7 (all of it), §9.1, §13, §14.

Build exactly:
- First bring the phase-1 code in line with PRD v2.2.2: core/db.py `job_connection(engine: Engine | None = None)`
  (§10.1), and the HMAC_KEYS id check `^[a-z0-9]{1,20}$`, entries split at the first `:` (§3), with a test for each.
- §6 SQLAlchemy Base with the naming convention (core/models/__init__.py).
- The 11 core models (core/models/core.py) matching the §7 DDL column for column.
- migrations/versions/0001_initial.py, part 1: every §7 statement **verbatim** (op.execute with the exact SQL, in the
  §7 order), then the §9.1 trigger statements. Leave a clearly marked place between §7 and §9.1 where phase 3 inserts
  §8 and §9. downgrade(): exact reverse order (triggers, then tables).
- tests/db/test_schema.py (the core part of the §14.2 row) and tests/db/test_triggers.py.

The SQL must be copied character for character from the PRD; do not reformat, rename constraints or "improve" types.

Done when: the two test files pass on the test database, `uv run pytest` and ruff are green, upgrade → downgrade →
upgrade works on the test database.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add core tables, models and history triggers (0001 part 1)`.

### DB3 — Onboarding tables

```text
Build phase 3 of docs/prd-database.md (§13 table, row 3).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; do not ask about anything it
specifies; stop and report section numbers for genuine gaps.

Read first: prd-database.md §0, §0.1, "Changes in v2.2.3", §2, §6, §8 (all of it, including every table note), §9,
§9.1, §10.1, §13, §14, §16.

Build exactly:
- First bring the code in line with PRD v2.2.3 (B19): `uv add "fastapi>=0.121.1"` (§2); core/db.py `make_engine`
  pool arguments, `DbSession`, `get_session_factory` removed (§10.1); the leftover clean-up in `test_engine`
  (§14.1); the recovery steps of §16 in README.md "Database (MySQL)". A test for each: a commit failure inside
  `DbSession` gives a non-200 response (a small FastAPI app in the test), the pool arguments, and the clean-up
  recovering a half-applied schema.
- The 16 onboarding models in pyservices/modules/onboarding/models.py matching the §8 DDL column for column
  (generated columns as Computed, composite foreign keys as written).
- Insert §8 (in its order) and §9 (circular foreign keys) **verbatim** into migrations/versions/0001_initial.py at the
  marked place, before the §9.1 triggers. Extend downgrade() in exact reverse order (drop the §9 foreign keys before
  the tables).
- Complete tests/db/test_schema.py: every case of the §14.2 row (27 tables, model/DB comparison, every constraint name
  of §7–§9, and every listed refusal and allowed case).

Done when: test_schema.py and test_triggers.py pass; `alembic downgrade base` leaves no table; upgrade → downgrade →
upgrade works; `uv run pytest` and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add onboarding tables and circular keys (0001 complete)`.

### DB4 — Encryption, masking, history, locking

```text
Build phase 4 of docs/prd-database.md (§13 table, row 4).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; do not ask about anything it
specifies; stop and report section numbers for genuine gaps.

Read first: prd-database.md §0, §0.1, §7.4–§7.7, §8.10–§8.13, §10.4, §10.5, §10.6 (all rules, the recorded / not
recorded lists, the SENSITIVE_FIELDS registry, the airport-actor rule and the restore permission note), §10.7, §14.

Build exactly:
- First the PRD v2.3 change (B20, §8.13) to onboarding_answer_bank_accounts, exactly as the §8.13 DDL:
  ck_oba_position `position >= 1 AND (purpose = 'other_agency_fees' OR position <= 3)`; columns removed_at,
  removed_by_user_id and the generated live_marker; uq_onboarding_answer_bank_accounts_position on
  (answer_set_id, purpose, position, live_marker); ck_oba_removed_by. Edit migrations/versions/0001_initial.py and
  pyservices/modules/onboarding/models.py (no new migration: 0001 has run only on test databases), and the
  test_schema.py cases of §14.2: bank_aai_ans positions 2 and 3 accepted, 4 refused; a second live account at the same
  purpose/position refused but allowed once the first is removed; removed_at without removed_by_user_id refused, and
  removed_by_user_id without removed_at refused.
- PRD v2.3.1 (B21, DB4 review): ck_oba_position `position BETWEEN 1 AND 10 AND (purpose = 'other_agency_fees' OR
  position <= 3)` (other_agency_fees position 11 refused); §10.1 engine strict sql_mode + hide_parameters; §10.4
  ASCII check; §10.5 mask rules; §10.6 rules 3, 4 (fails closed), 5 (allow_nan=False), 10 (sizes); §10.7
  populate_existing. Each with a test.
- §10.4 core/crypto.py (MultiFernet with key ids, byte limits 31/319/800/1024, size formula, HMAC normalisation,
  token_hash, reencrypt).
- §10.5 core/masking.py.
- §10.6 core/history.py (ChangeRecorder: lazy change set, added / changed / removed / viewed / exported / added_record /
  diff, actor rules incl. the ValueError for an airport actor carrying user_id, name or email, IP rows only when
  privacy.record_ip is true) and pyservices/modules/onboarding/sensitive.py (SENSITIVE_FIELDS exactly as listed,
  incl. excel_description / excel_new_value).
- §10.7 core/locking.py.
- the crypto / hmac fixtures of §14.1 in tests/db/conftest.py (two generated keys each, never written to files).
- tests/db/test_crypto.py and tests/db/test_history.py with every case of their §14.2 rows.

Never log or include in exceptions any key, token, plaintext value or email.

Done when: those tests pass, `uv run pytest` and ruff green, and a grep of the pytest output (-s) for the test key
strings and the sample plaintext values finds nothing.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add encryption, masking, change history and locking services`.

### DB5 — Settings, permissions, Node lookup, storage, jobs, CLI

```text
Build phase 5 of docs/prd-database.md (§13 table, row 5) and finish the database layer.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; do not ask about anything it
specifies; stop and report section numbers for genuine gaps.

Read first: prd-database.md §0, §0.1 (F7), §7.1–§7.3, §7.8, §7.10, §7.11, §10.8–§10.13, §11 (every key, type, range,
default, group and meaning), §12, §14, §15, §16.

Build exactly:
- First, from the DB4 review: core/history.py reads `privacy.record_ip` / `privacy.ip_retention_days` from module
  "onboarding" whatever the recorder's module (§10.6 rule 6), with a test: a `core` recorder with an actor IP stores
  an IP row when the onboarding setting is true. The worker (run_job) and the CLI catch database errors themselves
  and log them only via `exc_info` / `db_error_summary` (§10.1 B21 note) — never `%s` of the exception — with a test
  that a duplicate-key error in the CLI prints no value.
- §10.8 core/settings_registry.py (SettingDef incl. max_length) + §11 catalogue in
  modules/onboarding/settings_defs.py; `description` of each setting = its Meaning text in §11.
- §10.9 core/permissions.py + §12 catalogue in modules/onboarding/permission_defs.py.
- §10.10 core/node_admins.py (six-column lookup, deletedAt rule, 60 s cache, check_schema). Tests use the stand-in
  Admins table of §14.1 only — never Node's real database.
- §10.11 core/storage.py (local backend + S3 backend; the S3 backend is tested with a fake client, never real AWS;
  SSE-S3 on put; key layout incl. form uploads under their email's prefix).
- §10.12 core/jobs.py (run_job with GET_LOCK on one connection, queue_manual_run, has_work contract of F7).
- §10.13 core/cli.py (`pyservices superadmins confirm|revoke|list`), writing history as specified.
- Tests: test_settings.py, test_permissions.py, test_node_admins.py, test_storage.py, test_jobs.py, test_cli.py with
  every case of their §14.2 rows.

Done when: every §15 acceptance criterion holds — all §14 tests pass, `uv run pytest` passes with and without
TEST_DATABASE_URL (db tests skipped without it), ruff clean, no secret/plaintext in captured output, CLI confirm works
against the test databases.

Report: files, test summary, a §15 checklist with each item ticked or explained, "Deviations / gaps".
```

Commit: `Add settings, permissions, Node admin lookup, storage, jobs and CLI`.

PRD v2.3.2 (B22) came out of the DB5 build and review: the fixes are in the DB5 follow-up message, not in the prompt
above (a fresh DB5 run would build v2.3.2 directly from §10.7–§10.13).

---

## Part C — API and worker (API PRD §27 milestones)

From here every session reads both PRDs: the API PRD for what to build and the DB PRD (§7–§12) for the tables and
core services it must use **as they are** (never change the schema for API convenience, API §0 rule 6).

### MS1 — Platform: middleware, errors, auth, health, me, permissions, meta

```text
Build milestone MS1 of docs/prd-api.md (§27 table): the API platform. This task explicitly brings JWT/admin auth into
scope.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: paths, fields, types, status
codes, error codes and side effects exactly as written; do not add or leave out anything. The database layer is
finished (DB PRD v2.3.3, phases 1-5 and B23 committed): use its models and core services as they are. Never change
the schema, a model or a core service's behaviour (API §0 rule 6); the only core changes are the ones listed below.
If something seems to need more, stop and report. Do not ask me about anything the PRDs specify; stop and report
section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.1", §0, §0.1, §1, §2, §3 (all), §4.1, §4.2 (option values for /meta), §4.5, §4.6,
  §5 (all), §25 (opening paragraph, "For every endpoint", "Cross-cutting"), §27, §28 item 4.
- prd-database.md §3 (config keys, check_settings, ConfigMissing), §10.1 (get_session, DbSession), §10.6 (Actor),
  §10.9, §10.10, §10.14, §12, §14.1.
- The code you build on: core/config.py, db.py, errors.py, exceptions.py, logging.py, permissions.py,
  node_admins.py, module.py, validators.py; main.py; modules/onboarding/__init__.py, router.py, dev_router.py,
  questions.py, permission_defs.py, models.py; core/models/core.py; tests/conftest.py, tests/db/conftest.py,
  tests/test_health.py.

Build exactly:
- §2 dependencies: the exact `uv add` line. Config: add IMAP_HOST, IMAP_PORT, IMAP_USERNAME, IMAP_PASSWORD,
  ANTHROPIC_API_KEY, OPENAI_API_KEY, IFSC_DATA_FILE to Settings (optional; passwords and API keys as SecretStr;
  blank = unset like the existing keys). The DB §3 keys already exist, and .env.example already lists every key, so
  check it and add nothing twice.
- questions/ package: move modules/onboarding/questions.py unchanged to questions/v3.py (git mv). Add
  QUESTIONNAIRE_VERSION = "v3" and QUESTION_STORAGE (§4.6). questions/__init__.py has CURRENT, get(version) (KeyError
  for an unknown version) and re-exports CURRENT's names, so every existing
  `from pyservices.modules.onboarding.questions import ...` keeps working. The golden snapshot tests stay green
  unchanged.
- core/validators.py EmailAddress per §3.1 (B16): ASCII only, at most 254 characters, the fixed message
  "invalid email address". Today's message echoes the input.
- §3, core/http.py:
  - request-id and access-log middleware, logging the route template, or null when no route matches;
  - Cache-Control: no-store, and CORS per §3.7;
  - CamelModel and the request base with extra="forbid", Page, and input normalisation;
  - every error of §3.3: domain exceptions, 400 for malformed JSON, 405, 415, 422 without echoing the input, the B11
    race mapping, 503 busy, and 500 without the exception text.
  X-Request-ID and no-store go on every response: 500s, unknown-path 404s, 405s and the 401 expired-token response
  included.
- §3.2, core/auth.py: current_user (steps 1-6), require, require_any, require_superadmin and get_node_admins, all
  with the B24 wiring:
  - current_user takes DbSession;
  - one directory per app, on app.state;
  - the secret is read from app.state.settings;
  - request.state.actor;
  - Module.permissions, with onboarding passing ONBOARDING_PERMISSIONS;
  - one PermissionService per module per request.
- §5:
  - GET /api/v1/health and GET /api/v1/me go in main.py.
  - GET /api/v1/onboarding/my-permissions and GET /api/v1/onboarding/meta go in modules/onboarding/routers/platform.py,
    with their models in schemas/platform.py; router.py includes them.
  - /meta option values: one tuple per list in one module of the onboarding package, in CHECK order, with a test that
    each tuple equals the IN (...) list of its model's CheckConstraint, order included.
- Start-up, in the lifespan (§5.1, B23): check_settings, then check_schema. Swagger only when
  ENVIRONMENT=development (P6); create_app already does this, so keep it.
- Dev-only routes keep their {"error": ...} bodies (§3.3, B24), and their tests stay green.

Tests, in tests/api/:
- Fixtures and settings:
  - Share the DB fixtures of tests/db/conftest.py with tests/api: move the shared ones to one place, never copy them.
  - Tests that need MySQL are marked db and skipped without TEST_DATABASE_URL, as in tests/db.
  - Override get_session (the §14.1 rolled-back session) and get_node_admins (a directory on the stand-in Admins
    table).
  - Use a test ACCESS_TOKEN_SECRET via Settings(_env_file=None, ...).
  - No test uses DATABASE_URL or Node's real database.
- §25 "For every endpoint", for the four endpoints. /meta needs `view`, which is always_on, so its 403 cases are
  only no token and an invalid token.
- §25 "Cross-cutting", in full:
  - each §3.2 auth rule is its own test;
  - the access log records the route template;
  - no token, body or query string appears in any captured log line.
- Conventions that MS1 has no endpoint for go on a test-only router added to the app inside the test:
  - a JSON body: 400 malformed, 415, 422 for an unknown field without echoing the input;
  - B11 races;
  - 503 busy;
  - each domain exception;
  - 500.
- Health:
  - every check ok → 200;
  - each check failing on its own → 503 with the same body;
  - no DATABASE_URL or NODE_DB_NAME → fail, never 500.
- Lifespan:
  - a malformed key refuses the start, naming the key only;
  - an unreadable Node schema logs the ERROR and the app still starts.
- The MS1 demo, end to end: a stand-in Node admin with a valid token gets 200 from /me; an expired token gets 401
  with exactly {"error":"expired token"}.
- Existing tests you may change, and only these assertions:
  - tests/test_health.py, the old {"status":"ok"} body and 200 without a database;
  - tests/modules/onboarding/test_dev_router.py, the health 200 without a database.
  Change them to the §5.1 contract and nothing else.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL. Without it the db tests are skipped. All
existing tests pass, including the email tests and golden snapshots. Ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), which CHECK feeds each /meta
option list, "Deviations / gaps".
```

Commit: `Add API platform: middleware, errors, auth, health, me, permissions, meta`.

### MS2 — Airports, recipients, mailing settings, history

```text
Build milestone MS2 of docs/prd-api.md (§27 table): airports, recipients, airport mailing settings and cycles (read
and cancel), and the history read API.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: paths, fields, types, status
codes, error codes and side effects exactly as written; do not add or leave out anything. The DB layer and the MS1
platform are committed: use their models, core services, core/http.py and core/auth.py as they are. Never change the
schema, a model or a core service's behaviour (API §0 rule 6); if something seems to need it, stop and report. Do not
ask me about anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.3", §0, §0.1, §3 (all, incl. the §3.6 lock order), §4.1-§4.4, §4.8, §7, §8, §9 (§9.6
  and §9.8 are MS4: read them for the shared rules only), §11.6 (the reject_answer_set helper), §15.1-§15.3 and
  §15.5 (only to compute `restorable`), §23.2 step 3 (recalculate_airport) and §23.3 step 4b (the window), §25, §27.
- prd-database.md §8.2-§8.6, §8.10 (lock order), §10.5, §10.6, §10.7, §11 (mailing.*, reminders.*, bounce.*), §12.
- The code you build on: core/http.py, core/auth.py, core/history.py, core/locking.py, core/masking.py,
  core/crypto.py (get_crypto), core/settings_registry.py, core/node_admins.py (lookup_any for UserRef),
  core/clock.py; modules/onboarding/models.py, sensitive.py, settings_defs.py, permission_defs.py, options.py,
  routers/platform.py; tests/conftest.py and tests/api/conftest.py.

Build exactly:
- Routers routers/airports.py, recipients.py, mailing.py, history.py; schemas/ one file per router; services
  airports.py, recipients.py, mailing.py, status.py, history_views.py. Endpoints:
  - §7: all seven airport endpoints, including the Location header, the `airport_deleted` / `iata_exists` /
    `icao_exists` cases, and delete steps 1-6 in the §3.6 lock order;
  - §8.1-§8.7, with the §8.8 rules in the same transaction and change set, and the `email_used_by_other_airport`
    warning;
  - §9.1-§9.5 and §9.7.
  Every change writes one change set (source, timeline airport, reason) with sensitive values only in secrets, and
  checks and bumps lockVersion with locking.check_and_bump.
- Shared helpers that later milestones reuse (B26), built once here:
  - jobs/scheduler.py: `recalculate_airport` = §23.2 step 3 exactly, used by §9.2, §9.4 and §9.7. The other steps
    and the job itself are MS4.
  - services/answers.py: `reject_answer_set(set, note, reviewer_user_id, recorder)` = §11.6, used by §7.6 step 2. The
    endpoints are MS6.
  - services/mailing.py: the sending-window functions (window open now; the next window opening; the next
    non-blackout opening; today's counted addresses), used by the §4.2 blockers now and by the sender in MS4.
  - services/restore.py: `is_restorable(field_change, current_state)` = §15.3 (B26). Preview and restore are MS8.
- §4.2 in services/status.py: answerStatus and mailingState as SQL expressions (filters, facets and paging in the
  database); blockers for AirportMailing.
- §15.1-§15.3: history list, airport timeline (F13), change-set detail. Masking per the §4.8 table, summary lines
  (B26), UserRef names via get_node_admins().lookup_any.
- Deleted airports per §7.3 (B26) in every /airports/{id}/... and /cycles/{id}... endpoint.
- Nothing that queues, renders or sends an email. §9.6 and §9.8 are MS4.

Tests, in tests/api/ (shared fixtures; test data inserted through the models where MS2 has no endpoint, e.g. cycles,
emails, answer sets):
- §25 "For every endpoint", for each endpoint above: success and shape; 403 without the permission (incl.
  `deleted=only` / `include` and `mailing` / `mailRole` without `airport_mailing.edit`); 404; one 422; every 409
  listed for it; the history rows it writes (source, actions, sensitive values only in secrets); no-store and
  X-Request-ID.
- Every §8.8 rule, both `bounce.no_to_action` values, and the auto-lift of only the `no_to_recipient` pause.
- recalculate_airport: one test per rule of §23.2 step 3.
- reject_answer_set: the B17 cases (cycle back to awaiting_answer; stays answer_received while another needs_review
  set of the cycle remains; attachments delete_after = now + 180 days).
- Status and blockers: each answerStatus and mailingState value and each blocker; the B17 use_cc case.
- Lock order: §7.6 with an email `sending` → 409 `email_sending` and nothing changed.
- Rule tests of §25 for these sections: restore reason 255 / 256 characters; B17 airport delete with an
  answer_received cycle; B12 history masking (excel_description → ••••); B26 restorable cases.
- The MS2 demo, end to end: add an airport with recipients, pause it, read the timeline.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green) and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), "Deviations / gaps".
```

Commit: `Add airports, recipients, mailing settings and history read API`.

### MS3 — Excel import

```text
Build milestone MS3 of docs/prd-api.md (§27 table): the Excel import, §19.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: paths, fields, types, status
codes, error codes and side effects exactly as written; do not add or leave out anything. The DB layer, MS1 and MS2
are committed: use their models, core services, core/http.py, core/auth.py and the MS2 services as they are. Never
change the schema, a model or a core service's behaviour (API §0 rule 6); if something seems to need it, stop and
report. Do not ask me about anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.5", §0, §0.1 (F12-F14, F17), §3 (all, incl. B19 in §3.6 / the request transaction),
  §4.8, §7.4 (the history rows of a new airport), §8.8, §19 (all), §25 (the B3, B4, B6, H3 rule tests and the import
  lines), §27.
- prd-database.md §8.1, §8.2 (the operator mapping), §8.3, §8.4, §8.16, §10.6, §10.11.
- The code you build on: core/storage.py (FileService.save / read, sniff_content_type, FileTooLarge, SIZE_LIMITS),
  core/history.py (ChangeRecorder: added, changed, viewed), core/locking.py, core/validators.py
  (validate_email_address), core/http.py (the uq_onboarding_imports_one_open → import_in_progress mapping),
  core/clock.py; modules/onboarding/models.py (OnboardingImport, OnboardingImportRow, airport / mailing / recipient
  models), sensitive.py, options.py (OPERATOR_TYPES), permission_defs.py; services/airports.py (create_airport is
  the §7.4 reference: same rows and history values, but it sets source 'manual' and takes a per-airport recorder,
  so do not call it for the import), services/recipients.py (apply_recipient_rules = §8.8), routers/airports.py
  (router, paging and UserRef patterns); tests/conftest.py and tests/api/conftest.py.

Build exactly:
- routers/imports.py, schemas/imports.py, services/imports.py: all ten §19 endpoints, permission import.upload.
- Upload (§19.1): multipart field `file`; not an .xlsx by sniff_content_type → 422; over 5 MiB → 413; open import →
  409 import_in_progress; parse error → 201 with status `failed` and a B28 safe text, never cell contents.
- Parsing (§19.2) with openpyxl (read-only, data_only), sheet format `2026-10-v1`: every step, the B28 rules
  (required / too-long cells, IATA incl. deleted airports and repeats, email normalisation and APD-wins, stored email
  sets, Changes-sheet ICAO resolution), the whole-word operator mapping with the exact regex of step 5, B6 operator
  entries, conflicts from core_field_changes whose change set source is not excel_import, and the fingerprint.
- Decisions (§19.3), rebuild preview (§19.4, keeping matching decisions), apply (§19.5): `applying` committed in its
  own short transaction, then one transaction for steps 1-5; the airports-sheet change set (none when nothing
  changed), one change set per Changes-sheet row with the fixed reason and sensitive texts (F14, F17), §8.8 per
  updated airport; on an exception the B19 pattern (rollback, reload, `failed` with the exception class name, return
  normally so the request commits it). Cancel (§19.6) incl. the 30-minute crashed-apply case. GET .../file per B28.
- Airports missing from a file are never deleted, paused or changed.

Tests, in tests/api/ (synthetic .xlsx fixtures built with openpyxl inside the tests: fake airports, example.com
addresses):
- §25 "For every endpoint", for each endpoint: success and shape; 403 without import.upload; 404; one 422; every 409
  listed for it; the history rows it writes (source, actions, sensitive values only in secrets); no-store and
  X-Request-ID.
- Parsing: each §19.2 step and each B28 rule; one test per operator rule 1-7 plus the whole-word cases (Bhalla,
  Statesman, KAAI, GUJSAIL); missing column → failed with the safe text.
- The §25 rule tests B3, B4, B6, H3 (same-file warning), import cancel, and "apply that fails returns 200 with status
  failed, committed".
- Re-import stability (B28): import, then a file with one APD address removed → that recipient mail_role 'none';
  importing the same second file again → the row is `unchanged`.
- The master file: local/master.xlsx (git-ignored, real email addresses). Never copy it into tests/ or the
  repository, never print its contents or addresses. Its test runs only when the file exists (skip otherwise) and
  asserts counts and ICAO codes only.
- The MS3 demo, end to end, on a synthetic file shaped like the master file: rows of four duplicate ICAOs and two
  invalid ICAOs skipped and the rest `add`; apply with startMailing=false (auto_mailing_enabled false everywhere,
  nothing due); a later file without some airports leaves them untouched.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green) and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), whether local/master.xlsx was
present and, if so, its counts (total / add / skip, the skipped ICAOs only), "Deviations / gaps".
```

Commit: `Add Excel import (preview, decisions, apply, cancel)`.

### MS4 — Worker, scheduler, sender, emails

```text
Build milestone MS4 of docs/prd-api.md (§27 table): the worker, the scheduler and sender jobs, queueing, the emails
group, the jobs endpoints, and §9.6 / §9.8. This task explicitly brings scheduling and the worker process into scope.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets or the SMTP password, never send real
email: tests use FakeMailer or the file mailer, no network in tests except the local MySQL test database, uv only,
ruff 120, do not commit). Follow the PRD literally: paths, fields, types, status codes, error codes and side effects
exactly as written; do not add or leave out anything. The DB layer, MS1, MS2 and MS3 are committed: use their models,
core services, core/http.py, core/auth.py and the MS2 services as they are. Never change the schema, a model or a core
service's behaviour (API §0 rule 6) except the §24.3 mailer rework, which the PRD orders; if something else seems to
need it, stop and report. Do not ask me about anything the PRDs specify; stop and report section numbers for genuine
gaps.

Read first:
- prd-api.md "Changes in v2.3.7", §0, §0.1, §3 (all, incl. the §3.6 lock order), §4.2 (blockers), §4.4 (Cycle,
  EmailListItem, EmailDetail), §9 (§9.6 and §9.8 are built now; §9.1-§9.5 and §9.7 exist), §10, §22, §23.1-§23.3,
  §24.1-§24.3, §25 (worker, scheduler, sender, emails, jobs, and the B9, B11, B17 rule tests), §27.
- prd-database.md §0.1 (F3, F4, F7), §8.3, §8.5-§8.7, §10.1, §10.4 (Hmac.email_token, token_hash), §10.6, §10.12,
  §11 (mailing.*, reminders.*, bounce.*, template.active).
- The code you build on: core/jobs.py (JOBS, JobContext, run_job, queue_manual_run, HasWork), core/mailer.py and
  tests/test_mailer.py (reworked per §24.3), core/crypto.py, core/addressing.py (plus_address), core/templates.py
  (render_email, html_size_bytes), core/permissions.py (jobs.run capability), core/clock.py; modules/onboarding/
  models.py, emails.py (render_onboarding_email, SUBJECT), context.py (OnboardingEmailContext), questions/ (get,
  CURRENT), settings.py (OnboardingSettings), dev_router.py, jobs/scheduler.py (recalculate_airport,
  reminder_limit_applies), services/mailing.py (window functions, todays_counted_addresses, email_list_items,
  cycle views), services/status.py (usable, blockers), services/recipients.py (apply_recipient_rules = §8.8);
  routers/mailing.py and routers/airports.py (patterns); tests/conftest.py and tests/api/conftest.py.

Build exactly:
- services/emails.py: queue_email (§24.1, §24.2), the render function shared by the sender and the preview (§24.3),
  and the §10 services. TEMPLATES has `reply` and `link` only (B30: bank_notice is MS7).
- core/mailer.py rework (§24.3): OutgoingEmail gains cc, text, message_id, reply_to; one attempt with the step-by-step
  smtplib calls; MailSendError(stage, smtp_code, temporary, error_class) with no server text, addresses or password;
  the given Message-ID exactly; QUIT failure after accepted data = success. Update tests/test_mailer.py to it and
  the dev test-email route per B30. FakeMailer in tests/fakes.py.
- core/templates.py: html_to_text (B30, the §23.5 step 1 method), used for every text part now and by MS5 later.
- jobs/scheduler.py: the job, steps 1, 2, 2a, 4, 5 around the existing recalculate_airport (step 3), one transaction
  per airport that first locks the airport row; B11 per-airport failures; history only for the D15/B7 events.
- jobs/sender.py: §23.3 steps 1-5 exactly, incl. both commits, the B9 outcome table (unknown is never retried and
  stops the run), the limits, the window, address resolution with use_cc, and tokens re-derived from the email id.
- worker.py (pyservices-worker entry already in pyproject): §23.1 loop, cadence, has_work per the table, manual runs
  first, SIGINT/SIGTERM, start-up checks, and the B30 registry with scheduler and sender only.
- Endpoints: §9.6, §9.8, §10.1-§10.5, §22 jobs endpoints (confirmed superadmin with jobs.run). The dev routes stay as
  they are apart from the B30 message_id change.

Tests, in tests/ (FakeMailer by default; one end-to-end test through the file mailer under tmp_path):
- §25 "For every endpoint", for each new endpoint: success and shape; 403; 404; one 422; every 409 listed for it in
  the PRD order; the history rows it writes; no-store and X-Request-ID. §9.6 / §9.8 races: two calls give one cycle /
  one reminder (lock order).
- Scheduler: one test per step 1, 2, 2a, 4 (request and reminder, ignoreWindow rules, no addresses → §8.8 step 2), the
  summary counts, B11 (one airport raising does not stop the others), and that it writes no field-level history.
- Sender: each row of the §23.3 outcome table via FakeMailer errors; stuck `sending` → `unknown`; window and blackout
  skip unless ignoreWindow; paused skip; withdrawn cases; daily and hourly limits stop the run; send_order; the same
  tokens and message_id on every attempt (B9); render_failed on a render error and on HTML over 90 000 bytes.
- Mailer: the stage of each failure, temporary vs permanent, no server text in the exception, QUIT after data.
- Worker: has_work per job, no run row without work, manual runs first, an unregistered job's manual run stays queued.
- Emails group: filters and sort, deleted airports only with records.delete, preview placeholders and CSP header and
  ?format=text, no access log, mark-sent and requeue rules (tokens and message_id kept).
- The MS4 demo, end to end: an airport with recipients; the scheduler starts a cycle; the sender delivers through the
  file mailer (the .eml has the stored Message-ID, To/Cc, Reply-To +onb- address); the daily limit and the window
  hold; a `sending` email older than 10 minutes becomes `unknown` and is never resent.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green), no test opens a network socket, and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), "Deviations / gaps".
```

Commit: `Add worker, scheduler, sender and emails API`.

### MS5 — Inbox, matching, parsing, files, replies

```text
Build milestone MS5 of docs/prd-api.md (§27 table): the inbox reader job (IMAP), matching, bounces, the rules parser,
create_answer_set with the bank validation chain on arrival, and the §13 files and §14 replies groups. This task
explicitly brings reading the inbox (IMAP) into scope.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, the IMAP password or a reply body,
no network in tests: IMAP is FakeImap serving .eml fixtures, uv only, ruff 120, do not commit). Follow the PRD
literally: paths, fields, types, status codes, error codes and side effects exactly as written; do not add or leave
out anything. The DB layer and MS1-MS4 are committed: use their models, core services, core/http.py, core/auth.py,
the MS2 services and the MS4 worker as they are. Never change the schema, a model or a core service's behaviour (API
§0 rule 6); if something seems to need it, stop and report. Do not ask me about anything the PRDs specify; stop and
report section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.9", §0, §0.1, §3, §4.5, §4.6, §4.7, §4.8 (Attachment, ReplyListItem, ReplyDetail and the
  masking table), §11.1 (value rules only), §13, §14, §23.1 (the inbox_reader has_work row), §23.4 (all), §23.5
  (all; AI is MS9, see B32), §23.7 step 1, §23.8 (the attachment file lifecycle line), §25 (inbox reader and parser
  cases, and the B3, B9, B10, B13, B14, B16, B17, B20 lines that concern replies, parsing and carry-over), §27.
- prd-database.md §8.8-§8.15 (holder_key in §8.13), §10.4 (Hmac.account, normalize_account_number), §10.6 (rules 4, 7, 8),
  §10.11 (FileService, raw_email / attachment purposes), §11 (inbox.*, bank_validation.*, retention values used here).
- The code you build on: core/config.py (IMAP_* settings exist; add them to .env.example if missing), core/crypto.py,
  core/storage.py (FileService, get_file_service, sniff_content_type, SIZE_LIMITS), core/templates.py (html_to_text,
  B30), core/history.py, core/locking.py, core/masking.py, core/jobs.py; pyservices/worker.py (registry, B30);
  modules/onboarding/models.py, sensitive.py, questions/ (CURRENT, v3 QUESTION_STORAGE, BANK_REPLY_FIELDS),
  emails.py (the reply draft labels the parser must read), services/answers.py (reject_answer_set),
  services/recipients.py (apply_recipient_rules = §8.8), services/emails.py and jobs/sender.py (message_id,
  reply tokens); routers/emails.py and routers/airports.py (patterns); tests/fakes.py, tests/conftest.py,
  tests/api/conftest.py, tests/jobs/conftest.py.

Build exactly:
- core/imap.py: the §23.4 IMAP4_SSL wrapper, EXAMINE only, BODY.PEEK only; FakeImap in tests/fakes.py.
- jobs/inbox_reader.py: fetch phase steps 1-6 (B10: 30 days on a fresh or reset folder, one bad message never blocks,
  an outage never advances) and processing phase step 7; jobs/matching.py: §23.4.1-§23.4.3; register inbox_reader in
  the worker registry with its has_work (B32).
- jobs/parsing.py: the §23.5 rules parser as pure functions (steps 1-8), html_to_text for step 1; carry-over (B13);
  the outcome rules. AI fallback off until MS9 (B32).
- services/answers.py: create_answer_set (steps 1-5) and the §11.1 value rules as plain functions; §23.7 step 1 a, b, c
  (B32), with carry-over recorded in the caller's recorder (B12 bank_status rows).
- §13 (services, router, schemas) and §14 (services, router, schemas), incl. the access change sets, the nh3 HTML
  sanitising and CSP of §14.3, and §14.5 step 1 with reject_answer_set.

Tests (fixtures use example.com addresses and fake bank numbers only; never a real reply):
- §25 "For every endpoint", for each endpoint of §13 and §14: success and shape; 403 (incl. bank.reveal for a bank
  question download); 404; one 422; every 409 / 410 listed for it; the history rows it writes; no-store and
  X-Request-ID.
- Inbox reader: relevance filter, EXAMINE and BODY.PEEK only, UIDVALIDITY reset, duplicate Message-ID across the two
  folders, too-large message, attachment rules (type, size, max 20), auto-reply never creates a set, a bounce marks
  email recipient and recipient and pauses an airport left without a To (§8.8), and every B10 case.
- Matching: token (incl. upper case), In-Reply-To, References last to first, sender (one airport, several, none), a
  match on a deleted airport skipped; the B9 case deferred from MS4: a reply to the first copy of a requeued email
  matches by token and by In-Reply-To.
- Parser: every fixture §25 lists (full draft, "short labels", "numbers only", bank five-field line, two 4.3 accounts,
  quoted text cut, HTML-only reply, "none available" flags, nothing found) and every B20 parser case.
- create_answer_set and carry-over: B3 (airport actor without name / email), B13, B14, B20 carry-over, §23.7 step 1
  a / b / c with bank_validation.enabled on and off, the attachment file lifecycle.
- The MS5 demo, end to end: a reply .eml fixture served by FakeImap is fetched, matched by its +onb- token, parsed and
  becomes a needs_review answer set on the airport's cycle (cycle answer_received), visible through §14.2.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green), no test opens a network socket, and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), "Deviations / gaps".
```

Commit: `Add inbox reader, matching, rules parser, files and replies API`.

### MS6 — Review and dashboard

```text
Build milestone MS6 of docs/prd-api.md (§27 table): the §11 answers and review group (queue, detail with comparison,
corrections, confirm, reject, current answers, admin edit) and the §6 dashboard.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets or decrypted bank values, no network
in tests except the local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: paths,
fields, types, status codes, error codes and side effects exactly as written; do not add or leave out anything. The
DB layer and MS1-MS5 are committed: use their models, core services, core/http.py, core/auth.py and the MS2-MS5
services as they are. Never change the schema, a model or a core service's behaviour (API §0 rule 6); if something
seems to need it, stop and report. Do not ask me about anything the PRDs specify; stop and report section numbers
for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.11", §0, §0.1, §3 (incl. §3.6 lock order), §4.2, §4.5, §4.6, §4.7, §4.8 (Attachment),
  §6, §11 (all, incl. the B34 build notes after §11.9), §23.2 step 3 (recalculate_airport), §23.3 (the window rule),
  §23.5 (create_answer_set and the B32 paragraph), §23.7 step 1 and "History of results", §25, §27.
- prd-database.md §8.10-§8.15, §10.4, §10.5 (masking), §10.6 (rules 7 and 8, diff), §10.7 (locking).
- The code you build on: services/answers.py (the §11.1 value rules, Submission / ContactValue / BankValue,
  current_content, create_answer_set, reject_answer_set), services/bank.py (validate_on_arrival, holder_key),
  services/status.py (§4.2), services/mailing.py (load_settings, window_open, next_window_opening),
  jobs/scheduler.py (recalculate_airport), services/replies.py (attachment_view), services/airports.py (lock_airport,
  UserRefs, invalid), core/history.py (added, changed, removed, diff), core/masking.py, core/locking.py, core/auth.py
  (superadmin_confirmed), routers/airports.py and routers/replies.py (patterns), tests/api/factory.py and the
  conftests.

Build exactly:
- §11 (routers/answers.py, services/answers.py additions, schemas/answers.py) and §6 (routers/dashboard.py,
  services/dashboard.py, schemas/dashboard.py), with BankAccountMasked (schemas/bank.py and a view function MS7
  reuses, B34).
- Every rejection goes through reject_answer_set; the §11.6 endpoint then calls recalculate_airport (B34).
- Confirm exactly as §11.5 (error order, transaction steps 1-11, the B5 diff with recorder.diff; contacts.* and bank.*
  values only in secrets). Admin edit as §11.9 with the B34 build notes: one admin_edit change set.
- §11.4 bank corrections as B34 (in place, fields not sent kept, step 1 re-run, earlier validations superseded).

Tests (fixtures use example.com addresses and fake bank numbers only):
- §25 "For every endpoint", for each endpoint of §6 and §11: success and shape; 403 (incl. bank.reveal when
  bankAccounts is sent); 404; one 422; every 409 listed for it; the history rows it writes; no-store and X-Request-ID.
- §11.2 filters (each, incl. hasBankWarnings, hasLowConfidence, aiSkippedBudget), sorts, deleted airports excluded.
- §11.3 comparison against current, previous and an answer set id; never the raw payload; masked bank values.
- §11.4: answers per key, a contact category replaced, remove and refill one position in one call, a partial bank
  correction keeps the other fields, a new holder name re-runs step 1 and supersedes a queued validation,
  field_meta admin/high, the rule 7 paths with sensitive values in secrets.
- §11.5: the error order (wrong_state, stale, mismatch_ack_required with details, data_changed), an earlier ack
  counts, version numbers 1, 2, 3, open cycle closed, a late answer, recalculate_airport, attachments kept, the
  review_confirmed change set with the field differences old -> new (added rows when there was no current set).
- §11.6: rejected, cycle back to awaiting_answer, not while another needs_review set of that cycle waits (B17),
  next send recalculated, attachments delete_after +180 d.
- §11.9: stale, deleted airport 404, copies (answers, contacts, accounts with encrypted values, HMAC, field_meta,
  acks), removeBankAccountIds, closeOpenCycle false and true, the cycle never moved otherwise, one change set with
  added rows, confirmation rows and differences.
- §6: every count with data for it, mailing window fields, worst inbox folder, jobs only for a confirmed
  superadmin, aiSpend without ai_spend.view and bankValidationSpend without bank.validate omitted.
- The MS6 demo, end to end: a needs_review set is confirmed; the airport's next request is scheduled 180 days after
  the confirmation; the airport timeline (§15) shows the field differences old -> new.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green) and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), "Deviations / gaps".
```

Commit: `Add answer review and dashboard API`.

### MS7 — Bank

```text
Build milestone MS7 of docs/prd-api.md (§27 table): the §12 bank group, the bank_validation worker job (§23.7
steps 2-6), the bank/ adapters package and the bank_notice email.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets — no bank value, name at bank or
provider reference in any log, error or test output —, no network in tests: verifiers are FakeVerifier /
ManualVerifier and IFSC data is CsvIfscLookup on a fixture CSV, uv only, ruff 120, do not commit). Follow the PRD
literally: paths, fields, types, status codes, error codes and side effects exactly as written; do not add or leave
out anything. The DB layer and MS1-MS6 are committed: use their models, core services and the MS2-MS6 services as they
are. Never change the schema, a model or a core service's behaviour (API §0 rule 6); if something seems to need it,
stop and report. Do not ask me about anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.17" (B40), §0, §0.1, §2 (bank/ layout, IFSC_DATA_FILE), §3 (incl. §3.6 lock order),
  §4.7, §10.3 (preview), §12 (all, with the B40 notes), §23.1 (registry, has_work for bank_validation), §23.3 (the
  sender's To / CC rule, §23.3 step 4c), §23.7 (whole: step 1 as built, history rules B7, steps 2-6, name_match,
  adapters), §24.1-§24.4, §25 (bank cases), §27.
- prd-database.md §8.13, §8.14, §10.4, §10.5 (masking), §10.6, §10.7 (locking), §11 (bank_validation.*).
- decisions.md B7, B11, B14, B17, B30, B34, B35, B37, B40.
- The code you build on: services/bank.py (validate_on_arrival, holder_key, bank_account_view with meta,
  also_used_by), services/answers.py (_supersede, the confirm ack check, field_meta), services/emails.py (TEMPLATES,
  queue_email, the preview), jobs/sender.py (render branch, To / CC), emails.py (render_onboarding_email and the
  template rules), worker.py (build_registry), services/dashboard.py (_month for the budget month), core/crypto.py,
  core/masking.py, core/history.py, routers/answers.py and routers/emails.py (patterns), tests/api/factory.py,
  tests/api/answer_data.py and the conftests.

Build exactly:
- modules/onboarding/bank/: base.py (BankVerifier, VerificationResult, InvalidSignature, IfscLookupUnavailable,
  IfscInfo / IfscLookup), manual.py (ManualVerifier), fake.py (FakeVerifier), ifsc.py (CsvIfscLookup, NullIfscLookup),
  name_match exactly as §23.7. The provider registry has FakeVerifier only (real providers are O8).
- §12 (routers/bank.py, schemas/bank.py additions, services/bank.py additions). §12.1 and every BankAccountMasked
  returned by §12 use bank_account_view with meta = the set's field_meta entry bank.<purpose>.<position> (B38).
  §12.2 / §12.4 reveals: change set access / viewed, committed. §12.10 webhook on its own router without the login
  dependency (B40).
- The bank_validation job (jobs/bank_validation.py) with steps 2-6 and the B40 rules, and its §23.1 has_work,
  registered in build_registry (B30).
- One function for step 5 (result) and one for step 6 (notice), used by the job, §12.6 and §12.10.
- bank_notice (B30): queue_email extended for it (B40), the TEMPLATES entry, email/bank_notice.html.j2 and .txt.j2
  with the §24.4 wording and template rules, the sender's render branch and subject, the §10.3 preview (masked values
  only — accountEnding and ifscMasked from render_context, never decrypted values).

Tests (fixtures use example.com addresses and fake bank numbers only; a fixture IFSC CSV in tests/):
- §25 "For every endpoint", for each endpoint of §12: success and shape; 403 (bank.reveal, bank.validate,
  bank_notices.approve); 404; one 422; every 409 listed for it; the history rows it writes; no-store and X-Request-ID.
- §12.2 / §12.4: each field, value in full, the access change set; a missing value gives value null.
- §12.5: each wrong_state case, validation_pending (queued, pending, manual pending), no_provider, budget_reached
  (price null, over budget, last month's spend not counted), removed account, allowed on a confirmed set.
- §12.6: completes a ManualVerifier pending row; a new row otherwise; other queued rows superseded; ack cleared;
  notice drafted for invalid / name_mismatch, its history row in this action's change set.
- §12.7 filters and sorts, purposes; §12.8 not a notice 404, wrong_state, not_mailable (deleted, inactive, no usable
  To, a CC enough with use_cc), stale lockVersion; §12.9.
- §12.10: unknown provider 404, bad signature 403 with nothing written, unknown reference ignored with the WARNING and
  no value logged, a match written as step 5, a match no longer latest leaves the account alone.
- Job: IFSC found / not found / unavailable; valid -> provider row (provider set) or ManualVerifier row (none);
  provider valid / invalid / name mismatch (FakeVerifier 1111) / pending + webhook / error; budget skip; the commit
  before the call (a failure in verify leaves cost counted and the row pending); interrupted after 60 min; withdrawn
  for a rejected set, a deleted airport and a removed account; a late older result never touches the account and
  drafts no notice; ack cleared by a new result; notice drafted once per set, a second account added to an
  awaiting notice, a sent notice not reused; history only for carry-overs and notice-producing results (B7).
- name_match: titles dropped, word order, punctuation, threshold boundary.
- Templates: renders with StrictUndefined, HTML <= 90 000 bytes, BANKING_NOTE verbatim, each problemText; the
  preview contains no full account number or IFSC.
- The MS7 demo, end to end: a reply set arrives, the job finds a name mismatch (FakeVerifier), confirm returns 409
  mismatch_ack_required until acknowledged with a reason; the drafted notice is awaiting_approval, the sender does not
  send it; after §12.8 approve the sender sends it (FakeMailer) with the masked account ending.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green), no test opens a network socket, and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), "Deviations / gaps".
```

Commit: `Add bank validation, reveals and bank notices`.

### MS8 — Restore, reveals, permissions, superadmins, settings

```text
Build milestone MS8 of docs/prd-api.md (§27 table): §15.4-§15.6 (history reveal, restore preview and restore, bank
access log), §16 (permissions and superadmins) and §17 (settings); plus two MS7 follow-ups (B41).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets or revealed values, no network in
tests except the local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: paths, fields,
types, status codes, error codes and side effects exactly as written; do not add or leave out anything. The DB layer
and MS1-MS7 are committed: use their models, core services and the MS2-MS7 services as they are. Never change the
schema, a model or a core service's behaviour (API §0 rule 6); if something seems to need it, stop and report. Do not
ask me about anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.18" (B41), §0, §0.1, §3 (incl. §3.6 lock order), §4.8, §7.5, §8.3-§8.5, §8.8, §9,
  §11.9 (with the B34 / B35 notes), §15 (all; §15.5 with the B41 build notes), §16, §17, §23.1 (bank_validation
  has_work), §23.7 step 6, §25 (incl. the v2.1 B2 rules), §27.
- prd-database.md §10.6 (history rules, secrets, truncation), §10.8, §10.9, §10.13, §11 (settings catalogue and
  groups), §12 (permissions, resolution, always_on).
- decisions.md B2, B12, B26, B27, B35, B41.
- The code you build on: services/restore.py (is_restorable, RESTORABLE_FIELDS), services/history_views.py and
  routers/history.py (§15.1-§15.3), core/history.py (secrets, truncation), core/permissions.py (PermissionService),
  core/settings_registry.py (SettingsService), core/node_admins.py (NodeAdminDirectory), core/auth.py
  (superadmin_confirmed), settings_defs.py, permission_defs.py, services/airports.py (update_airport),
  services/recipients.py (update_recipient, set_mail_role, set_do_not_contact), services/mailing.py (update_mailing,
  pause_mailing, resume_mailing), services/answers.py (admin_edit and its helpers), bank/__init__.py
  (provider_registry), jobs/bank_validation.py, services/bank.py (draft_notice, notice_candidates),
  tests/api/factory.py and the conftests.

Build exactly:
- §15.4, §15.5, §15.6 (routers/history.py additions, services/restore.py, schemas). Restore as the B41 notes:
  business records through their own edit services with the restore recorder (source='restore',
  restore_of_change_set_id); pause columns together; answer-set restore copies version N (reuse the admin_edit
  helpers, do not duplicate them); settings and permission rows by fieldChangeIds only, value or reset. The
  superadmin_required check comes first, for preview and restore.
- §16 (routers/permissions.py, schemas/permissions.py) and §17 (routers/settings.py, schemas/settings.py); §2 has no
  service file for them: use PermissionService, SettingsService and NodeAdminDirectory as they are;
  bank_validation.provider choices from the provider registry (B41).
- MS7 follow-ups (B41): the bank_validation has_work also true for an interrupted provider check; adding an account
  to a notice awaiting approval bumps its lock_version.

Tests (fixtures use example.com addresses and fake bank numbers only):
- §25 "For every endpoint", for each endpoint of §15.4-§15.6, §16 and §17: success and shape; 403; 404; one 422;
  every 409 listed for it; the history rows it writes; no-store and X-Request-ID.
- §15.4: old / new, a non-sensitive change 422, a truncated value with truncated true, the access row.
- §15.5: every restorable field of airports, recipients and mailing; iata_code only back to non-null while NULL;
  a truncated change not_restorable; fieldChangeIds of two entities 422; expectedLockVersion null for a business
  record 422 and stale 409; restoring auto_mailing_enabled recalculates next_send_due_at; restoring mail_role /
  do_not_contact runs §8.8; pause restored as a whole, an inconsistent selection 422; preview saves nothing and
  masks sensitive values; answer-set restore to version 1 while version 3 is current (accounts copied with their
  encrypted values, a removed account, acks kept / required); settings and permission rows: value back, reset when
  the old value was the default, a row deleted by a reset; core_superadmins not_restorable; the B2 cases.
- §15.6: each `what` kind, filters, never a value.
- §16: catalog order, defaults GET / PATCH (view false 422, unknown key 422, stale, delete -> code default),
  admins list (q, overrideCount, lastActivityAt), per-admin overrides (the three lockVersion mismatch cases, not a
  live admin 404, all-or-nothing), superadmins confirm (not_node_superadmin, upsert, lockVersion), revoke
  (last_superadmin, wrong_state), flagged.
- §17: a superadmin sees every key; an admin with one group permission sees and changes only that group; a key
  outside the user's groups 403 with nothing written; unknown key 422; value and reset together 422;
  invalid_settings with every error; stale; reset; provider choices with and without ENVIRONMENT=development.
- MS7 follow-ups: has_work true for an interrupted provider check alone; approve with the old lockVersion after an
  account was added -> 409 stale.
- The MS8 demo, end to end: restore a field; grant bank.reveal to an admin, who can then reveal; change a setting;
  an admin with history.restore cannot restore a settings change (403 superadmin_required).

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green) and ruff is clean.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), "Deviations / gaps".
```

Commit: `Add restore, reveals, permissions, superadmins and settings API`.

### MS9 — AI, usage, exports, public form, retention, re-encryption

```text
Build milestone MS9 of docs/prd-api.md (§27 table): §18 (usage), §20 (exports), §21 (public form), §23.6 (AI
fallback, core/ai/) and its hook in parsing, §23.8 (retention cleanup), §23.9 (re-encryption); plus three MS8
follow-ups (B42). This completes the backend.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, bank values, reply text, the export
password or an API key; no network in tests except the local MySQL test database — AI is FakeAiProvider, the
Anthropic / OpenAI adapters are tested with a mocked client, no real key is used; uv only, ruff 120, do not commit).
Follow the PRD literally: paths, fields, types, status codes, error codes and side effects exactly as written; do not
add or leave out anything. The DB layer and MS1-MS8 are committed: use their models, core services and services as
they are. Never change the schema, a model or a core service's behaviour (API §0 rule 6); if something seems to need
it, stop and report. Do not ask me about anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first:
- prd-api.md "Changes in v2.3.19" (B42), §0, §0.1, §2 (file layout), §3 (incl. §3.6 lock order, streaming
  responses), §4.5 (aiSkippedBudget), §11.1, §11.6 (reject_answer_set), §14.7, §15.1-§15.6 (with the B41 / B42
  notes), §18, §20, §21, §22 (nextScheduledAt), §23.1 (retention_cleanup and reencryption rows, B30), §23.5 (AI
  fallback with the B42 note, carry-over, create_answer_set), §23.6, §23.8, §23.9, §25, §27, §28.
- prd-database.md §7.5-§7.9, §8.8, §8.10, §8.13, §8.14, §10.4, §10.5, §10.6, §10.11, §10.12, §11 (ai.*, retention,
  privacy.*).
- decisions.md B3, B11, B13, B17, B23, B30, B32, B33, B41, B42.
- The code you build on: worker.py (registry, cadence, REGISTERED_JOBS, next_scheduled_at), core/jobs.py,
  core/crypto.py (reencrypt, Hmac), core/storage.py (FileService: save, delete_content, reencrypt), core/masking.py,
  core/history.py (exported), core/settings_registry.py, jobs/inbox_reader.py (process) and jobs/parsing.py
  (process_reply, parse_reply_text, carry_over), services/answers.py (create_answer_set, reject_answer_set, the §11.1
  value rules), services/replies.py (reprocess_reply), services/history_views.py (list_history, change-set detail, reveal,
  _bank_access_kinds), services/restore.py (is_restorable), services/bank.py (month_spend), services/emails.py
  (token_hash, form_url), routers/history.py, tests/api/factory.py and the conftests.

Build exactly:
- core/ai/ (§23.6, §2 files): AiProvider, the Anthropic / OpenAI / Fake adapters, masking, prompt, cost, budget, the
  core_ai_calls row; the B42 rules (no price / no key, leftover placeholders, provider errors).
- The AI hook in parsing as §23.5 with the B42 note: two transactions around the call, ai_call_id committed with the
  call row, AiCallInterrupted, the question as the unit of filling, then carry-over; parse_method rules_ai only when
  the call succeeded. §14.7 reprocess clears ai_call_id. Update the "until MS9" docstrings.
- §18 (routers/usage.py, schemas), §20 (routers/exports.py, services/exports.py, schemas), §21
  (routers/public_form.py, services/public_form.py, schemas, templates/public/form.html.j2, static/public/form.js
  and form.css; add the static files to pyproject package-data). The public router is mounted without login; the
  bank export is confirmed superadmin; its exported row exactly as the B42 §20.2 note.
- jobs/retention.py (§23.8) and jobs/reencryption.py (§23.9), registered in the worker (B30): retention_cleanup due
  at the first tick at/after 02:00 local (mailing.timezone) with its §23.1 has_work, nextScheduledAt = the next 02:00
  local; reencryption manual only. Re-encryption reads and writes each batch under FOR UPDATE in one transaction, so
  a value changed meanwhile is never overwritten with its old value.
- MS8 follow-ups (B42): §15.1 `module` (core for confirmed superadmins; §15.3 / §15.4 404 otherwise; the history
  export takes it too); is_restorable false for a core_admin_permissions row whose override row is gone.

Tests (fixtures use example.com addresses and fake bank numbers only):
- §25 "For every endpoint", for each endpoint of §18, §20 and §21: success and shape; 403 (none for the public form);
  404; one 422; every 409 / 410 / 413 listed; the history rows it writes; no-store and X-Request-ID.
- §23.6: each masking rule in order, the same value the same placeholder, no real value reaches FakeAiProvider (assert
  on what it received); unmasking; invalid AI parts dropped; leftover placeholder dropped; cost from ai.prices and
  price_snapshot; budget reached → skipped_budget, no call; no price / no key → error, no call; provider exception →
  error with the class name; provider is the configured value (never fake); nothing of the prompt or response stored
  or logged; the adapters with a mocked SDK client (temperature 0, max_tokens / response_format, timeout, model).
- §23.5 hook: ratio below / at the threshold; fallback off → no row; AI fills only empty questions (a question with a
  rules value keeps it, nothing mixed in a half-filled category); found 0 with AI values → a set, rules_ai; AI error
  → rules values, parse_method rules; ai_call_id set for every row incl. skipped_budget (aiSkippedBudget true); the
  call row survives a later failure; a received reply with a paid call → failed AiCallInterrupted with no second
  call; reprocess clears ai_call_id and parses again; carry-over after AI.
- §18: month default and boundaries in mailing.timezone, byDay / byModel, INR, budget left never below 0, filters,
  never content; bank-validation usage from the MS7 spend.
- §20.1: every dataset and its filters, CSV with BOM and XLSX, formula-injection prefix for each listed character,
  answers bank values masked, the 50 000 limit 422, the filename, the access row; history with module core (superadmin
  only). §20.2: the file opens only with X-Export-Password (msoffcrypto), the password in no row and no log line,
  airportIds null / given / bad 422, removed accounts left out, the exported row (what, rowCount, airportIds) found
  by §15.6, an admin without superadmin 403.
- §21: token shape 404 before hashing, unknown 404, expired 410, deleted airport 404, email not sent/unknown 404; the
  page (CSP and other headers, labels verbatim, intro text, no bank value, "Account ending"); data; files (type by
  content, 5 MiB 413, 20 per email, delete_after +1 day); submit (an earlier hosted_form needs_review set rejected via
  reject_answer_set, the new set as §21.4 with keepCurrent accounts, files linked and kept, a fileId of another email
  or already used 422, one change set with an airport actor without name / email / user id, the reference).
- §23.8: each step with a batch boundary (501 rows), needs_review evidence kept and removed on a later run after
  confirm / reject, counts in the summary, no history rows; has_work and the 02:00 due rule (a failed day retried at
  most hourly). §23.9: rows under an old key re-encrypted for every listed table and files, HMAC recomputed under a new
  HMAC key, decryptable after the old key is dropped, batch of 200, no lock_version or history change.
- MS8 follow-ups: GET /history?module=core lists a settings change for a superadmin, 403 for an admin; the change set
  detail 404 for an admin; a removed override restorable false.
- The MS9 demo, end to end: the full bank export opens only with the shown password; a reply below the threshold is
  parsed via FakeAiProvider with masking (no real value reaches the fake); a budget-exceeded parse is flagged
  aiSkippedBudget; a public form submission becomes a needs_review set.

Done when: `uv run pytest` passes with and without TEST_DATABASE_URL (db tests skipped without it; all existing tests
green) and ruff is clean; then go through prd-api.md §28 items 1, 3-5 and say which are met in code and which are
deployment tasks.

Report: files, test summary (passed / skipped, with and without TEST_DATABASE_URL), §28 status, "Deviations / gaps".
```

Commit: `Add AI fallback, usage, exports, public form, retention and re-encryption`.

### MS10 — Sample admin view (Node repo — only with the Node team's agreement)

Not run in PyServices. The Frontend belongs to the Node team: get their agreement first; the change goes to their
repository through them. Start the session in `D:/SimplyFly/Frontend` (or their checkout) and paste:

```text
Build the sample admin view described in D:/SimplyFly/PyServices/docs/prd-api.md §26 — nothing more. Read §26 and
the endpoint sections it names (§6, §7–§9, §11) and §3.2 (401 "expired token" behaviour). This is a sample, not the
production screens.

Rules: change only what §26 lists (src/pyservices/client.ts and the listed pages + their routes); reuse the app's
existing components, login and in-memory access token, and share the existing refresh-on-401 queue (one refresh, retry
once). No bank reveal. Times shown in Asia/Kolkata. Do not change existing behaviour, dependencies or the Node backend.
Do not commit or push. Report the files changed and how to run it against a local PyServices.
```

---

## Part D — Review prompt (optional, after any step)

```text
Review the work of step <STEP, e.g. DB3 or MS6> in this repository against its specification. Read-only: change no
files.

1. Find what changed for this step (`git status`, `git diff`, or the last commit if it is committed).
2. Read the sections of docs/prd-database.md / docs/prd-api.md that the step builds (see docs/build-brief.md for the
   list) and compare line by line: names, types, constraints, paths, fields, status and error codes, side effects,
   history writes, permissions, tests required by the PRD's test section.
3. Run `uv run pytest` and `uv run ruff check .`.
4. Report only problems: MISSING (in the PRD, not built), DIFFERENT (built otherwise than written), EXTRA (built but
   not in the PRD), UNTESTED (a required test case missing), each with the PRD section and file:line. Also report any
   secret, token, bank value or email body that can reach a log line or error message.
```

---

## Part E — After MS9

Go-live is not a build step: work through `prd-api.md` §28 with the server owner and the Node team (O1, O2, O11, O14
first). Production keys, the production database users (DB PRD §5) and nginx are set up by people, not by a build
session.
