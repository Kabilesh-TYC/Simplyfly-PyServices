# PyServices — Build brief (prompts)

| | |
|---|---|
| Version | 1.26.0 · 2026-10-13 · MS22 airport page with a side menu and the airport's contacts (B68); B66 / B67 (forward to a colleague) were built directly, without a step · for `prd-database.md` v2.3.8 and `prd-api.md` v2.3.33 |
| Who uses it | The person running the build. Each prompt below is pasted into a **new** Claude Code session started in `D:/SimplyFly/PyServices` (this repo). |
| Order | Part A (one-time set-up, done by you) → B0 → DB1 … DB5 → MS1 … MS9 → MS10 → MS11 (other repo, needs Node team agreement) → MS12 → MS13 → MS14 → MS15 (other repo) → MS16 → MS15b → MS17 → MS18 (other repo) → MS19a → MS19 (other repo) → MS20 → MS21 → MS21b (other repo) → MS22 (other repo) |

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
Build the sample admin view described in D:/SimplyFly/PyServices/docs/prd-api.md §26 — nothing more. Read §26, the
endpoint sections it names (§6, §7–§9, §11), §3.2 (the 401 body) and §3.7 (CORS). This is a sample, not the
production screens. Read the files below before changing anything.

Files you may change, and only these:
1. src/service/axios.ts — add one export, `refreshAccessToken(): Promise<string>`, that uses the existing
   isRefreshing / waiters queue and refreshClient: if a refresh is in flight it waits for it, otherwise it starts one.
   Move the interceptor's refresh branch onto it so there is still exactly one refresh path. The Node client's
   behaviour must not change (same skip list, same `_retry`, same onAuthFailure on a dead refresh token).
2. src/pyservices/client.ts (new) — its own axios instance, `baseURL = import.meta.env.VITE_PYSERVICES_URL` (e.g.
   http://localhost:8000/api/v1), no `withCredentials`. Request interceptor: `Authorization: Bearer
   ${getAccessToken()}`. Response interceptor: only a 401 whose body is exactly `{"error":"expired token"}` calls
   refreshAccessToken() and retries that request once; every other error (403 included) is returned to the caller.
   Send no headers besides Authorization and Content-Type (PyServices' CORS allows only those and X-Request-Id).
3. src/pages/pyservices/* (new) — the pages of §26, using the app's existing components (antd is installed):
   Dashboard, Airports list, Airport detail (pause / resume, send reminder), Review queue, Answer set detail
   (comparison, confirm with the mismatch acknowledgements, reject). Request and response shapes come from the
   PRD sections, not guesses; send `lockVersion` where the PRD asks for it and show 409 / 422 error bodies as
   messages.
4. src/index.tsx — add the routes to `adminRoutes` (superadmins inherit them) under `/onboarding/...`;
   `/dashboard` is already taken by the Node admin dashboard.
5. .env.example (if the app has one) — `VITE_PYSERVICES_URL`. Never open or edit the real .env files.

Rules: no bank reveal, bank values only as PyServices returns them (masked). Times through
`Intl.DateTimeFormat('en-IN', {timeZone: 'Asia/Kolkata'})`. No new dependencies, no changes to Backend/ or other
pages. `npm run lint` and `npm run build` must pass with no new errors (note any that existed before). Do not commit
or push.

Report: the files changed, what `refreshAccessToken` changed in axios.ts, and how to run it locally (PyServices with
`FRONTEND_URL=http://localhost:5174`, Vite on 5174, `VITE_PYSERVICES_URL`), plus "Deviations / gaps".
```

### MS11 — Onboarding module (Frontend, Node repo — only with the Node team's agreement; B43)

Not run in PyServices. Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Turn the uncommitted MS10 sample (src/pages/pyservices/, src/pyservices/client.ts, the refreshAccessToken export in
src/service/axios.ts, the routes in src/index.tsx, the Onboarding item in src/components/sidenavbar/SideNavBar.tsx)
into the onboarding module of D:/SimplyFly/PyServices/docs/prd-api.md §26 — nothing more. Read §26, §16 (Access
page endpoints), §5 (/me, /my-permissions) and the decision B43 in docs/decisions.md. Read the files above and src/Page.tsx before
changing anything.

1. Move src/pages/pyservices/* into src/modules/onboarding/ (pages/, components/, types.ts, format.ts); remove
   src/pages/pyservices/. Keep src/pyservices/client.ts and src/service/axios.ts as they are.
2. src/modules/onboarding/OnboardingApp.tsx: own header (SimplyFly logo, "Onboarding", the user's name, a "Back to
   SimplyFly" link to /dashboard) and menu (Dashboard, Airports, Review queue, Access); nested routes under
   /onboarding/*. On load it gets GET /me and GET /onboarding/my-permissions: without `view` (or on 403) a "no access"
   page. The Access menu item and route only when /me `role` is "superadmin" (a confirmed superadmin).
3. src/Page.tsx: for paths starting with /onboarding render the routes only (no Sidebar, no Footer). src/index.tsx:
   the five /onboarding routes become one `/onboarding/*` → OnboardingApp in adminRoutes (superadmins inherit it).
4. SideNavBar.tsx: the Onboarding item opens /onboarding in a new tab (window.open with "_blank", "noopener") instead
   of navigating; it is shown only when GET /onboarding/my-permissions (through src/pyservices/client.ts, once per
   login) includes `view`, hidden while loading and on any error.
5. Access page (src/modules/onboarding/pages/Access.tsx), §16:
   - Superadmins: GET /onboarding/admins + GET /onboarding/superadmins. Waiting = nodeRole "superadmin" and not
     superadminConfirmed → Confirm (reason required; lockVersion of the /superadmins row when one exists). Confirmed →
     Revoke (reason, lockVersion; show 409 last_superadmin). Flagged rows marked.
   - Admins (nodeRole "admin"): "Onboarding access" switch = permission `view`, and the other catalogue permissions
     with their labels (GET /onboarding/permissions/catalog), each showing allowed and source; changes through PATCH
     /onboarding/admins/{userId}/permissions ({changes: [{key, allowed, lockVersion}], reason}; allowed null = back to
     the default). Until PyServices MS12, PyServices answers a `view` change with 422 ("always on"): show the message.
   - Show every 409 / 422 body as a message; reload after a change.
6. Times through Intl.DateTimeFormat('en-IN', {timeZone: 'Asia/Kolkata'}). No bank reveal. No new dependencies, no
   changes to Backend/ or permit pages beyond the files named here. `npm run lint` and `npm run build`: no new errors.
   Do not commit or push.

Report: files moved / changed / added, how the new tab gets its login, what the Access page calls, and "Deviations /
gaps".
```

### MS12 — Access gate (PyServices; B43, B44)

Run in `D:/SimplyFly/PyServices`. Paste:

```text
Build MS12 of docs/build-brief.md: the onboarding access gate of decisions B43 and B44 — nothing more. Specification:
docs/prd-api.md v2.3.21 §3.2 "Access gate", §5.3, §6.1 (superadmins.awaitingConfirmation), §16 (`view` may be false)
and docs/prd-database.md v2.3.4 (changes block, §7.2, §7.3, §12). Read those sections and these files before changing
anything: pyservices/modules/onboarding/router.py, routers/platform.py, routers/dashboard.py, services/dashboard.py,
schemas/dashboard.py, permission_defs.py, pyservices/core/permissions.py, pyservices/core/models/core.py,
migrations/env.py, migrations/versions/0001_initial.py, tests/api/conftest.py.

1. Migration migrations/versions/0002_view_grantable.py (revision "0002", down_revision "0001"), following 0001's
   conventions: upgrade drops ck_cpd_view_always_on (core_permission_defaults) and ck_cap_view_always_on
   (core_admin_permissions); downgrade deletes the onboarding.view rows with allowed = FALSE from both tables, then adds
   both constraints back exactly as 0001 created them. Do not edit 0001_initial. Remove the two Check(...) from the
   models.
2. permission_defs.py: `view` admin_default False, always_on False (DB §12 table; tests/db/test_permissions.py compares
   the code with that table). Keep the always_on mechanism in core/permissions.py (no key uses it now).
3. core/permissions.py: allowed_keys(user) returns an empty set when `view` is not allowed for the user; effective()
   and has() unchanged.
4. router.py: one gated APIRouter(dependencies=[Depends(require("view"))]) includes every group router that needs a
   login; platform.router (my-permissions; /meta keeps its own require("view")), bank.webhook_router and
   public_form.router stay outside it. Check that the dependency is resolved once per request with the route's own
   permission (FastAPI caches current_user per request) and that an expired token still gets the exact 401 body.
5. Dashboard §6.1: superadmins = { awaitingConfirmation } only for a confirmed superadmin (same omission pattern as
   jobs): live Node admins with role superadmin (NodeAdminDirectory.list_live()) without an active core_superadmins row.
6. Tests:
   - The API tests' admins get `view` through one shared fixture (a core_permission_defaults row onboarding.view = TRUE
     in the test session), so existing tests keep testing their own permission; tests that check defaults, sources,
     /my-permissions or the catalogue are updated to the new values instead of using that fixture.
   - New: an admin without view gets 403 on a sample route of every gated router (one route per router file) and an
     empty /my-permissions; the same admin with a view override reaches them; a confirmed superadmin is not affected;
     /my-permissions, the public form and the bank webhook still work without view; view can be set false and true
     through PATCH /permissions/defaults and PATCH /admins/{userId}/permissions (no more 422); the dashboard count
     (0, 1 waiting, a confirmed one not counted, a non-superadmin not counted; key absent for an admin);
     upgrade → downgrade → upgrade with a view = FALSE row present.
   - tests/db/test_schema.py: the two constraints are gone after head.
7. Run `uv run alembic upgrade head` against the local DB (MIGRATION_DATABASE_URL) only after the tests pass, and
   report its output. Never print .env values.

Rules: no other behaviour changes; no change to response shapes beyond §6.1; ruff (line length 120) clean; run
`uv run pytest -q -p no:cacheprovider` with and without TEST_DATABASE_URL (never two DB runs at once). Do not commit.

Report: files, migration up/down result, test summary (passed / skipped, both runs), the list of routers behind the
gate and those outside it, "Deviations / gaps".
```

Commit: `Make view the onboarding access gate (MS12, B44)`.

### MS13 — Operations pages (Frontend, Node repo; B45)

Not run in PyServices. Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Add the four operations pages of D:/SimplyFly/PyServices/docs/prd-api.md §26 "Operations pages (B45)" to the
onboarding module in src/modules/onboarding/ — nothing more. Read first: §26, §3.1, §3.3–§3.6 (errors, conflict codes,
lists, lockVersion), §5.3, §10.1 and §10.3, §12.7–§12.9, §14, §17, §19 (all of it) and decision B45 in
docs/decisions.md. The request and response models are in D:/SimplyFly/PyServices/pyservices/modules/onboarding/
schemas/ (imports.py, settings.py, replies.py, bank.py, emails.py); read them — field names are camelCase on the wire.
Read OnboardingApp.tsx, types.ts, format.ts, pages/AirportDetail.tsx and pages/Access.tsx before changing anything and
follow their patterns (antd, errorText, formatDateTime, the reason Modal). All calls go through
src/pyservices/client.ts with paths under /onboarding.

0. OnboardingApp.tsx: keep the `permissions` array of GET /onboarding/my-permissions (a confirmed superadmin gets every
   key) and pass it to the pages (prop or a small context). Menu items and routes, in this order after Review queue:
   Import (/onboarding/import, /onboarding/import/:id) with `import.upload`; Replies (/onboarding/replies,
   /onboarding/replies/:id) and Bank notices (/onboarding/bank-notices) for everyone with access; Settings
   (/onboarding/settings) for role "superadmin" or any of `mailing.toggle`, `mailing_settings.edit`,
   `ai_settings.edit`; then Access as today. Action buttons a user lacks the permission for are hidden; a 403 from
   the API is still shown as a message.

1. Import (pages/Import.tsx, pages/ImportDetail.tsx), §19:
   - /import: an upload box (.xlsx only, ≤ 5 MiB checked before sending; antd Upload with beforeUpload returning false,
     then POST /imports as FormData field `file` — let the browser set the multipart Content-Type) and the list
     GET /imports (Page<Import>, paging): uploaded at, file name, status, counts, uploaded by, applied at; a row opens
     /import/:id. If the newest import is `uploaded`, `preview_ready` or `applying`, show a link to it above the upload
     box (a new upload would be 409 import_in_progress). After a 201 go to /import/:id (a `failed` import also returns
     201: its page shows `error`).
   - /import/:id: GET /imports/{id}. Header: status tag, file name and size, uploaded/applied/cancelled by and at,
     counts (total, added, updated, unchanged, skipped, conflicts) and changesSheetRows / changesSheetImported;
     `warnings` code same_file_already_imported as a warning Alert (with its appliedAt); `error` as an error Alert.
     "Download file" = GET /imports/{id}/file with responseType "blob", saved with the filename from
     Content-Disposition (exposed by CORS; fall back to file.originalFilename). A blob error body must be read
     (await blob.text(), JSON.parse) before errorText; on a 401 call refreshAccessToken() from src/service/axios.ts
     and retry once (the client's expired-token check cannot read a Blob).
   - Rows: GET /imports/{id}/rows with Tabs for sheet airports / changes and a multi-select action filter (add, update,
     unchanged, skip, conflict → `action` comma list), paging 50. Columns: excelRow, icaoCode, action tag, skipReason,
     rawValues["Airport Name"] (rawValues keys are the sheet headers), rawValues._warnings (list), diffs. Diffs: field,
     excelValue, currentValue (arrays joined with ", "). Only while status is preview_ready:
     - a `conflict` row's compared fields (not apd_emails / terminal_manager_emails, those are not decidable) get a
       Radio use_excel / keep_current → PATCH /imports/{id}/rows/{rowId} { decisions: { [field]: value } };
     - a diff with field `operator_type` gets a Select of the operator types (labels from GET /onboarding/meta
       `operatorTypes`) → PATCH … { operatorType };
     - replace the row with the returned ImportRow. No lockVersion on these (§3.6).
   - Buttons (only preview_ready, except Cancel): "Use Excel for all conflicts" / "Keep current for all" →
     POST /imports/{id}/decide-all { decision } (shown when counts.conflicts > 0); "Rebuild preview" →
     POST /imports/{id}/preview; "Apply" → Modal: reason (required, ≤ 2000), a Switch "Start mailing for the new
     airports" OFF by default with the note that nothing is sent while the setting mailing.enabled is off, then
     POST /imports/{id}/apply { reason, startMailing, lockVersion }; 409 data_changed → message plus the Rebuild
     button; after 200 show the result and a link to the Airports list. "Cancel import" (uploaded, preview_ready,
     applying) → Modal reason → POST /imports/{id}/cancel { reason }; show 409 wrong_state. Reload the import and rows
     after every action.

2. Settings (pages/Settings.tsx), §17: GET /settings and GET /settings/options (visible keys only), grouped by
   `group` with the description under each key; isDefault, updatedAt and updatedBy shown. One control per `type`:
   bool Switch; int / number InputNumber with min / max; enum Select of choices; string Input; time Input "HH:MM";
   timezone Select (showSearch) of Intl.supportedValuesOf("timeZone") plus the current value; weekdays multi-select
   mon…sun; enum_list multi-select of choices; string_list and dates as a Select mode="tags"; prices (and any type
   not listed) a JSON TextArea that must parse. Nullable keys can be cleared to null. Edited keys are collected; one
   "Save" opens a Modal for the reason, then PATCH /settings { changes: [{ key, value, lockVersion }], reason }, where
   lockVersion is that key's lockVersion from GET /settings (null when isDefault). A "Reset to default" per non-default
   key sends { key, reset: true, lockVersion } in the same way. Replace the list with the 200 response. 422
   invalid_settings: show each details[] message next to its key; 409 stale: message and reload. Do not hide the
   mailing.enabled switch behind any extra confirm beyond the reason.

3. Replies (pages/Replies.tsx, pages/ReplyDetail.tsx), §14:
   - /replies: GET /replies with a matchStatus multi-select (default unmatched, ambiguous; values from GET /meta
     matchStatuses), `sort` -receivedAt, paging. Columns: receivedAt, fromName / fromAddress, subject, kind,
     matchStatus, airport ICAO, processingStatus, attachmentCount. Above it GET /inbox: each folder's lastSuccessAt
     and consecutiveFailures (warning tag when > 0) and lastError.
   - /replies/:id: GET /replies/{id}: the ReplyDetail fields (to/cc as returned, processingError, parseMethod, aiCall,
     attachments names, skippedAttachments, answerSets as links to /onboarding/answer-sets/:id). "Show text" (with
     `answers.review`) → GET /replies/{id}/body?format=text with responseType "text", shown in a <pre> (410
     content_deleted shown). Never request or render format=html.
   - With `replies.match`: "Assign" → Modal: airport Select searching GET /airports?q=<text>&limit=20 (debounced, q
     1–100 chars), then an optional email Select from GET /emails?airportId=<id>&kind=request,reminder&limit=20
     (subject + sentAt; empty = null), reason → POST /replies/{id}/assign { airportId, emailId, reason, lockVersion }
     (202 ReplyDetail; show `warnings` confirmed_answer_set_stays as an Alert). "Ignore" → reason → POST
     /replies/{id}/ignore { reason, lockVersion }. "Reprocess" (only when matchStatus is matched) → reason and a
     checkbox "treat as a reply" (kind "reply" when ticked, else omit) → POST /replies/{id}/reprocess. Show 409
     answer_set_exists / wrong_state. Reload after each action.

4. Bank notices (pages/BankNotices.tsx), §12.7–§12.9: GET /bank-notices with a status multi-select (default
   awaiting_approval; allowed awaiting_approval, queued, sending, sent, failed, unknown, discarded), paging. Columns:
   createdAt, airport ICAO + name, purposes (labels from GET /meta bankPurposes), status, recipients counts, a link to
   the answer set. "Preview" → GET /emails/{id}/preview?format=text (responseType "text") in a Modal <pre>. With
   `bank_notices.approve` and status awaiting_approval: "Approve" → GET /emails/{id} for its lockVersion, a confirm
   Modal, POST /bank-notices/{id}/approve { lockVersion } (202) — show 409 not_mailable / wrong_state / stale;
   "Discard" → reason (required, ≤ 500) → POST /bank-notices/{id}/discard { reason, lockVersion }. Reload after.

5. Dashboard.tsx: make review.bankNoticesAwaitingApproval link to /onboarding/bank-notices and replies.unmatched to
   /onboarding/replies. types.ts: add the types of the schemas used (Import, ImportRow, ImportDiff, SettingItem,
   SettingOption, ReplyListItem, ReplyDetail, InboxFolder, BankNoticeItem, EmailDetail fields used).

Rules: no new dependencies; change only files in src/modules/onboarding/ (client.ts and axios.ts unchanged).
No bank reveal; no HTML rendering of email or reply content (no dangerouslySetInnerHTML, no iframe). Never log
response bodies to the console. Reasons are trimmed and required where the API requires them. Times through
formatDateTime. `npm run lint` and `npm run build`: no new errors (note the ones that existed before). Do not commit
or push.

Report: files added / changed, the calls each page makes (method, path, body), how menu visibility is decided, and
"Deviations / gaps".
```

Test in the browser against the local PyServices (8080) with the master Excel kept outside the repo
(`PyServices/local/`): upload → preview counts as §19.5 "Expected result" → apply with start mailing off.

Commit (Node repo, with the Node team's agreement): `Add import, settings, replies and bank notice pages to the
onboarding module (MS13, B45)`.

### MS14 — Airport editing (Frontend, Node repo; B46)

Not run in PyServices. Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Add airport editing to the airport detail page of the onboarding module, as D:/SimplyFly/PyServices/docs/prd-api.md
§26 "Airport editing (B46)" — nothing more. Read first: §26, §3.1 (input rules, reason lengths), §3.3–§3.6, §4.3
(Airport, AirportMailing, Recipient), §7.3, §7.5, §8 (all of it, including the §8.8 rules), §9.1–§9.2 and decision
B46 in docs/decisions.md. The request models are in D:/SimplyFly/PyServices/pyservices/modules/onboarding/schemas/
airports.py (AirportUpdate), recipients.py (RecipientCreate, RecipientUpdate, MailRoleChange, DoNotContactChange,
ReasonAndVersion) and mailing.py (MailingUpdate); read them — camelCase on the wire, request models reject unknown
fields (422). Read pages/AirportDetail.tsx, access.ts, meta.ts, components/ActionModal.tsx, types.ts and format.ts
before changing anything and follow their patterns (useCan, useMeta, errorText, the reason modal). All calls through
src/pyservices/client.ts under /onboarding. Option labels (operatorTypes, designations, mailRoles) from GET /meta.

1. Edit airport (button on the Airport card, with `airports.edit`; not for a deleted airport): a Modal form with
   name (≤ 200), operatorName (≤ 255), operatorType (Select), atcSatcoApplicable (Switch, placed next to the
   operator type with the note "not changed automatically when the operator type changes"), state (≤ 100), city
   (≤ 150), iataCode (3 letters, editable only while the stored value is null — §7.5 answers 422 otherwise),
   emailContactable (Switch) with notContactableReason (≤ 255, required when off), isActive (Switch), and an
   optional reason. PATCH /airports/{id} with lockVersion and ONLY the fields that changed (never icaoCode; never
   send null for a non-nullable field). 200 replaces the airport; show 409 stale / iata_exists and 422 details.

2. Recipients card (§8): keep the table; add per-row actions by permission, each through a modal and the
   recipient's own lockVersion; reload the airport and the recipients after each one (the §8.8 rules can pause or
   unpause the airport's mailing):
   - "Add recipient" (`airports.edit`): name, designation (Select; designationOther required when "other", ≤ 100),
     email, phone (§3.1 phone rule), and mailRole (Select) shown only with `airport_mailing.edit` — omit the key
     otherwise (the default is to for apd, else cc). POST /airports/{id}/recipients. Show a 201 `warnings` code
     email_used_by_other_airport with its icaoCodes; show 409 recipient_exists.
   - "Edit" (`airports.edit`): name, designation, designationOther, phone, optional reason → PATCH /recipients/{id}
     (the email is shown read-only; it cannot change).
   - "Mail role" (`airport_mailing.edit`): to / cc / none, optional reason → POST /recipients/{id}/mail-role.
   - "Do not contact" on / off (`airport_mailing.edit`): reason required when turning on (≤ 255) →
     POST /recipients/{id}/do-not-contact { doNotContact, reason?, lockVersion }.
   - "Clear bounce" (`airport_mailing.edit`, only when bounce.bouncedAt is set): reason → POST
     /recipients/{id}/clear-bounce.
   - "Delete" (`records.delete`): reason → POST /recipients/{id}/delete.
   Show 409 wrong_state / stale and 422 details as messages.

3. Mailing card (§9.2, `airport_mailing.edit`): "Edit mailing" → autoMailingEnabled (Switch) and
   intervalDaysOverride (InputNumber 1–730, empty = null = use the setting; effectiveIntervalDays shown), optional
   reason → PATCH /airports/{id}/mailing with lockVersion = airport.mailing.lockVersion and only the changed keys.
   Keep the existing pause / resume / send reminder buttons, now hidden without their permissions
   (`airport_mailing.edit` for pause / resume, `reminders.send` for send reminder).

4. types.ts: add the request shapes used. No other page changes.

Rules: no new dependencies; change only files in src/modules/onboarding/ (client.ts and axios.ts unchanged). Trim
inputs; empty optional text → null. Times through formatDateTime. Never log bodies to the console. `npm run lint`
and `npm run build`: no new errors. Do not commit or push.

Report: files changed, the calls each action makes (method, path, body), which permission shows each button, and
"Deviations / gaps".
```

Test in the browser on a seeded airport: change one of the four `other` operator types (and ATC / SATCO); on a
not-contactable airport add an APD with an invented `example.org` address, switch contactable on and automatic mailing
on — nothing is sent while `mailing.enabled` is off. Undo with the same screens.

Commit (Node repo, with the Node team's agreement): `Add airport, recipient and mailing editing to the onboarding
module (MS14, B46)`.

### MS15 — History (Frontend, Node repo; B47)

Not run in PyServices. Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Add read-only history to the onboarding module, as D:/SimplyFly/PyServices/docs/prd-api.md §26 "History (B47)" —
nothing more. Read first: §26, §3.3, §3.5 (lists), §4.8 (ChangeSetItem, FieldChange, the masking table and the
airport actor), §15.1–§15.3 and decision B47 in docs/decisions.md. The response models are in
D:/SimplyFly/PyServices/pyservices/modules/onboarding/schemas/history.py and the query parameters in
routers/history.py (history_filters); read them — camelCase on the wire. Read OnboardingApp.tsx, access.ts, meta.ts,
format.ts, types.ts and pages/AirportDetail.tsx before changing anything and follow their patterns. All calls through
src/pyservices/client.ts under /onboarding. Everything here needs `history.view`: without it, no menu item, no route,
no card.

1. components/ChangeSetTable.tsx (shared): a table of Page<ChangeSetItem> with paging (50): occurredAt, who (actor:
   name and role for an admin, "System" for type system, actor.name for type airport — it is computed, e.g. "Airport
   reply"), source (label from GET /meta historySources), airport (timeline.label linking to
   /onboarding/airports/{timeline.id} when timeline.type is "airport"), reason, and the `summary` lines. A row expands
   (Table expandable) and then loads GET /change-sets/{id} once: its fieldChanges as a small table — entityLabel,
   field, action, oldValue → newValue (formatPlain; null as "—"; values already masked by the API stay as they are,
   isSensitive shown as a "masked" tag). Never show restore or reveal controls; ignore `restorable`.

2. Airport detail page: a "History" card at the bottom, GET /airports/{id}/timeline (page, limit 50) in
   ChangeSetTable. Reload it after every successful edit on the page (the MS14 actions), so a change appears at once.

3. pages/History.tsx, route /onboarding/history, menu item "History" after Bank notices: GET /history with filters —
   source (multi-select from meta historySources; empty = no filter; "access" only when chosen), actorType (admin /
   system / airport, empty = all), occurredFrom / occurredTo (antd DatePicker, sent as YYYY-MM-DD), airport (the
   debounced GET /airports?q= search of ReplyDetail, sent as airportId). For role "superadmin" only: a toggle
   "Onboarding data / Settings and access" sending module=onboarding | core (core: the airport filter is hidden — it
   matches nothing there). Show 403 / 422 bodies as messages.

4. types.ts: ChangeSetItem, ChangeSetDetail, FieldChange.

Rules: no new dependencies; change only files in src/modules/onboarding/ (client.ts and axios.ts unchanged). No
POST calls at all in this milestone. Times through formatDateTime. Never log bodies to the console. `npm run lint`
and `npm run build`: no new errors. Do not commit or push.

Report: files added / changed, the calls (method, path, query), how the permission hides each part, and "Deviations /
gaps".
```

Test in the browser: the VEKB and VEAL timelines show the MS14 browser-test changes with old → new values; the
History page filters by source and date; a non-superadmin does not see the core toggle.

Commit (Node repo, with the Node team's agreement): `Add history to the onboarding module (MS15, B47)`.

### MS16 — Airport-scoped history reads (PyServices; B48)

Run in `D:/SimplyFly/PyServices`:

```text
Implement decision B48 in docs/decisions.md: docs/prd-api.md §4.8 (ChangeSetItem.actionCounts), §15.1 (the B48
paragraph: `actions` filter and the airport scope), §15.2 and §15.3 (`airportId`) — nothing more. Read those sections,
F13 and pyservices/modules/onboarding/services/history_views.py, routers/history.py, schemas/history.py and
tests/api/test_history*.py before changing anything. Read side only: no model, migration, recorder or storage change.

1. schemas/history.py: ActionCounts(added, changed, removed, viewed, exported: int); ChangeSetItem.action_counts.
2. history_views.py: `_items(session, change_sets, scope_airport_id=None)` computes count, actionCounts and the first
   five summary rows per change set in one grouped query each (no per-change-set queries). With a scope airport, a
   change set whose timeline is not ("airport", that id) uses only the rows of the airport row, its recipients (all,
   deleted included) and its mailing row — reuse the entity conditions of airport_condition (factor them out).
3. list_history: `actions` filter (HistoryFilters.actions: tuple | None) as an EXISTS on field changes with those
   actions, airport-scoped the same way when airport_id is set; the timeline (§15.2) and GET /history?airportId= pass
   the scope to _items.
4. GET /change-sets/{id}?airportId=: visible_airport as §7.3 (deleted → 404 without records.delete); 404 when the
   change set does not match airport_condition; fieldChanges filtered to the scope as in 2 (and _current_state only for
   the entities shown). Without airportId nothing changes.
5. routers/history.py: `actions` query (comma_list over the five actions, unknown → 422) in history_filters; `airportId`
   query on change_set.
6. Tests (tests/api/test_history_scope.py, built on the existing builders): an import-like change set touching two
   airports shows on each timeline with its own count / actionCounts / summary only; `actions=changed,removed` hides a
   creation-only change set and keeps an edit; GET /change-sets/{id}?airportId= returns only that airport's rows, 404
   for an airport it does not touch and for a deleted airport without records.delete; actionCounts on the plain list;
   no `airportId` → unchanged output (existing tests pass). Query count: the timeline page does not grow with the
   number of change sets.

`uv run ruff check`, `uv run ruff format --check`, `uv run mypy pyservices` (if configured),
`uv run pytest -q -p no:cacheprovider` with the DB and `TEST_DATABASE_URL= uv run pytest -q -p no:cacheprovider`
without it (one DB run at a time). Do not commit.

Report: files, the queries added, test summary (both runs), "Deviations / gaps".
```

Commit: `Add airport-scoped history reads and action counts (MS16, B48)`.

### MS15b — Condensed history display (Frontend, Node repo; B48, after MS16)

Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Condense the history display of the onboarding module per decision B48 in D:/SimplyFly/PyServices/docs/decisions.md
and prd-api.md §4.8 (actionCounts), §15.1–§15.3 (the B48 paragraphs) — nothing more. Read
components/ChangeSetTable.tsx, pages/History.tsx, pages/AirportDetail.tsx and types.ts first. GET calls only.

1. types.ts: ChangeSetItem.actionCounts.
2. A switch "Show creations and access" above both tables, off by default. Off: send actions=changed,removed (the
   airport timeline and the History page); on: send no `actions`. Remember it per tab (useState only).
3. ChangeSetTable rows: when actionCounts.changed + removed = 0 and added > 0, the Changes column shows one line
   "Created — N fields" (N = added) instead of the summary lines; otherwise the summary lines as now. Sources keep their
   labels.
4. Expanded detail: on the airport page call GET /change-sets/{id}?airportId=<airport id> (the History page with an
   airport filter does the same; without one, no airportId). Group the field changes by record (entityType +
   entityId): a record whose rows are all `added` is one line "<entityLabel>: created (N fields)" that expands to its
   fields; `changed` / `removed` rows are listed one by one as now. When fieldChangeCount > 300 (no airport scope),
   do not load on expand — show "Large change set (N field changes); open it from an airport's page" instead.

Rules as MS15: only files in src/modules/onboarding/, no new dependencies, no POST, lint and build with no new errors.
Do not commit.

Report: files changed, the calls, "Deviations / gaps".
```

Test in the browser: VEKB's timeline shows the MS14 edits by default; with the switch on, the import shows as "Created —
N fields" with only VEKB's rows (about 13 + 5 per recipient + the change-log rows), not 4,189.

Commit (Node repo): `Condense the onboarding history display (MS15b, B48)`.

### MS17 — Emails and exports (Frontend, Node repo; B49)

Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Add the Emails page and exports to the onboarding module, as D:/SimplyFly/PyServices/docs/prd-api.md §26 "Emails and
exports (B49)" — nothing more. Read first: §26, §3.3–§3.6, §4.4 (EmailListItem, EmailDetail), §5.4 (meta emailKinds,
emailStatuses), §10 (all), §20 (all, including the B42 paragraph) and decision B49 in docs/decisions.md. Request and
response models: D:/SimplyFly/PyServices/pyservices/modules/onboarding/schemas/common.py (EmailListItem),
schemas/emails.py, schemas/exports.py; query parameters: routers/emails.py (Filters) and routers/exports.py — read
them, camelCase on the wire. Read OnboardingApp.tsx, access.ts, meta.ts, raw.ts, format.ts, types.ts,
components/ActionModal.tsx and pages/AirportsList.tsx, History.tsx, Replies.tsx, ReplyDetail.tsx, AirportDetail.tsx before
changing anything and follow their patterns. All calls through src/pyservices/client.ts under /onboarding.

1. Emails page, route /onboarding/emails, menu item "Emails" after Airports (`view`): GET /emails with filters status
   and kind (multi-selects from meta emailStatuses / emailKinds), triggeredBy (system / admin), hasBounces (switch),
   sentFrom / sentTo (DatePicker, YYYY-MM-DD), airport (the debounced airport search of History.tsx); `?airportId=` in
   the URL presets the airport filter. Sort -createdAt (default) or -sentAt. Columns: created, airport (link), kind,
   sequenceInCycle, status (statusColor), subject, to / cc / bounced, sentAt, attemptCount, triggered by. Paging 50.
2. Email detail, route /onboarding/emails/:id: GET /emails/{id} — the fields of EmailDetail (addresses with role,
   bouncedAt and bounceReason; queued / sending started / sent / failed times; lastError; approved / discarded; link
   expiry) and the text preview (GET /emails/{id}/preview?format=text via getRaw, shown in a <pre>, never HTML).
   With `airport_mailing.edit`: "Requeue" (status unknown or failed) and "Mark sent" (status unknown), each through
   ActionModal with a required reason and the email's lockVersion → POST /emails/{id}/requeue (202) /
   POST /emails/{id}/mark-sent (200); then reload. The requeue modal says the airport may receive the email twice.
   Show 409 wrong_state / not_mailable / stale and 422 as messages. Add types.ts fields of EmailDetail as needed.
3. Airport detail page: a link "Emails" on the Mailing card to /onboarding/emails?airportId=<id>.
4. Exports (`data.export`; buttons hidden without it): an "Export" dropdown (CSV / XLSX) on the Airports list, the
   Emails page and the History page (History also needs `history.view`) calling GET /exports/airports | emails |
   history with exactly the filters that list sends now plus `format` (no page / limit). Download with getRaw(…,
   "blob"), the name from dispositionFilename, saveBlob. Show 422 (over 50 000 rows) and 403 as messages.
5. Exports page, route /onboarding/exports, menu item "Exports" (shown with `data.export` or role "superadmin"):
   - Answers (`data.export`): CSV / XLSX → GET /exports/answers (bank accounts are masked in it).
   - Recipients (`data.export`): CSV / XLSX, a "Include deleted" switch shown only with `records.delete` →
     GET /exports/recipients?deleted=include|exclude.
   - Bank export (role "superadmin" only): "All airports with answers" or chosen airports (multi-select with the
     debounced airport search, ≤ 500), a required reason (≤ 255) → POST /exports/bank { airportIds: null | ids,
     reason } with responseType blob. Save the file, then show X-Export-Password in a Modal with a copy button and
     the text "Shown once — it is not stored anywhere. Send it separately from the file." Keep the password only in
     that modal's state and clear it on close; never put it in a URL, the console, storage or a message toast. The
     POST error body is a Blob: parse it as JSON like raw.ts does (export a helper from raw.ts if needed) and retry
     once on 401 "expired token" through refreshAccessToken.

Rules: no new dependencies; change only files in src/modules/onboarding/ (client.ts and axios.ts unchanged). Times
through formatDateTime. Never log bodies, addresses or the password to the console. `npm run lint` and
`npm run build`: no new errors. Do not commit or push.

Report: files added / changed, the calls (method, path, query/body), which permission shows each part, and
"Deviations / gaps".
```

Test in the browser: the Emails page lists the emails visible to you (`mailing.enabled` stays off — nothing is sent);
an airports CSV with a filter has only the filtered rows; a superadmin bank export downloads and the shown password
opens it. Each export writes an `access` change set (History with "Show creations and access" and source Access).

Commit (Node repo): `Add emails page and exports to the onboarding module (MS17, B49)`.

### MS18 — Airports and cycles (Frontend, Node repo; B50)

Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Add airport creation, delete / restore and cycle actions to the onboarding module, as
D:/SimplyFly/PyServices/docs/prd-api.md §26 "Airports and cycles (B50)" — nothing more. Read first: §26, §3.1,
§3.3–§3.6, §4.3 (Airport, AirportMailing, Cycle, CycleDetail), §7.1, §7.3, §7.4, §7.6, §7.7 (and the B26 paragraph
of §7.3), §9.5–§9.7 and decision B50 in docs/decisions.md. Request models:
D:/SimplyFly/PyServices/pyservices/modules/onboarding/schemas/airports.py (AirportCreate and the delete / restore
body) and schemas/mailing.py (cycle start / cancel) — read them, camelCase on the wire, unknown fields → 422. Read
pages/AirportsList.tsx, pages/AirportDetail.tsx, components/AirportEditModal.tsx, components/ActionModal.tsx,
access.ts, meta.ts, format.ts and types.ts before changing anything and follow their patterns. All calls through
src/pyservices/client.ts under /onboarding.

1. Add airport (button "Add airport" on the Airports list, `airports.edit`): a Modal form — icaoCode (4 letters,
   uppercased), iataCode (optional, 3 letters), name (≤ 200), operatorName (≤ 255), operatorType (Select from meta),
   state (≤ 100), city (≤ 150), atcSatcoApplicable (Switch; leave it out unless the user touched it, so the operator
   type's default applies), emailContactable (Switch) with notContactableReason (≤ 255, required when off),
   isActive (default on). POST /airports WITHOUT `recipients` and WITHOUT `mailing` (reuse AirportEditModal's fields
   if that stays simple). 201 → navigate to /onboarding/airports/{id}, with a note "Add the recipients and set the
   mailing on this page". 409 icao_exists / iata_exists as messages; 409 airport_deleted → a message with a link to
   /onboarding/airports/{details[0].airportId} ("restore it there").
2. Airports list: with `records.delete`, a Segmented "Live / Deleted" sending deleted=only for Deleted (the export
   button sends it too); deleted rows link to their page.
3. Airport page, delete / restore (`records.delete`): "Delete airport" (live airport) through ActionModal with a
   required reason and the airport's lockVersion → POST /airports/{id}/delete. The modal lists the effects of §7.6
   (answer sets waiting for review are rejected, the open cycle is cancelled, notices awaiting approval are
   discarded, queued emails are withdrawn; recipients and history stay). 409 email_sending / stale / wrong_state as
   messages. For a deleted airport (deletedAt set): a red "Deleted on … by …" banner, a "Restore airport" button
   (reason, lockVersion → POST /airports/{id}/restore), and NO other write button on the page (edit, recipients,
   mailing, pause / resume, reminder, start / cancel cycle) — read parts stay.
4. Cycles card on the airport page (`airport_mailing.edit` for the buttons):
   - "Start cycle now" (live airport, no cycle awaiting_answer): ActionModal with a required reason and the text
     "Queues the request email at once, outside the sending window." → POST /airports/{id}/cycles (202). Show each
     409 code of §9.6 as its own plain message (not_mailable, cycle_open, paused, no_to_recipient, mailing_disabled
     — "Mailing is switched off in Settings", daily_limit).
   - "Cancel" on a cycle with status awaiting_answer: reason, the cycle's lockVersion → POST /cycles/{id}/cancel;
     409 wrong_state / email_sending / stale as messages.
   - A cycle row expands (load once) to GET /cycles/{id}: its emails (oldest first) — kind, sequence, status,
     sentAt, a link to /onboarding/emails/{id}.
   Reload the airport, cycles and history after every action.
5. types.ts: CycleDetail and the request shapes used.

Rules: no new dependencies; change only files in src/modules/onboarding/ (client.ts and axios.ts unchanged). Trim
inputs; empty optional text → null or left out as the request model wants. Times through formatDateTime. Never log
bodies to the console. `npm run lint` and `npm run build`: no new errors. Do not commit or push.

Report: files changed, the calls each action makes (method, path, body), which permission shows each button, and
"Deviations / gaps".
```

Test in the browser (with your OK — these write history): add a test airport `ZZMS` (invented, not contactable, no
recipients), delete it, add `ZZMS` again (409 `airport_deleted` with the link), restore it, delete it again; on a seeded
airport "Start cycle now" answers 409 `mailing_disabled` (mailing stays off — nothing is sent).

Commit (Node repo): `Add airport creation, delete / restore and cycle actions to the onboarding module (MS18, B50)`.

### MS19a — AI defaults: OpenAI (PyServices; B51)

Start the session in `D:/SimplyFly/PyServices` and paste:

```text
Change the AI defaults to OpenAI, as decision B51 in docs/decisions.md and docs/prd-database.md §11 (v2.3.5) —
nothing more. In pyservices/modules/onboarding/settings_defs.py: `ai.provider` default "openai" (was "anthropic"),
`ai.model` default "gpt-4o-mini" (was "claude-haiku-4-5"). Leave the choices, `ai.prices` (both models stay priced),
the Anthropic adapter and every other setting unchanged. No migration (defaults are not stored as rows).

Then fix the tests that depend on the old defaults (e.g. tests/api/test_usage.py asserts provider / model from the
defaults; tests/jobs/test_ai_fallback.py takes its price from the claude-haiku-4-5 default). Where a test is about
Anthropic on purpose, set the `ai.*` settings explicitly in that test instead of relying on the default. Tests never
touch the network and never read the developer's .env.

`uv run pytest`, `uv run ruff check .` and `uv run ruff format --check .`: all green. Do not commit or push.

Report: files changed, which tests changed and why, and "Deviations / gaps".
```

Commit: `Default the AI provider to OpenAI gpt-4o-mini (MS19a, B51)`.

### MS19 — AI usage page (Frontend, Node repo; B52)

Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Add the AI usage page to the onboarding module, as D:/SimplyFly/PyServices/docs/prd-api.md §26 "AI usage (B52)" —
nothing more. Read first: §26, §3.1, §4.3 (Page), §18 and decision B52 in docs/decisions.md. Response models:
D:/SimplyFly/PyServices/pyservices/modules/onboarding/schemas/usage.py and routers/usage.py — read them (camelCase on
the wire, the exact field names, the `related` types and the filters of GET /ai/calls). Read OnboardingApp.tsx,
access.ts, meta.ts, format.ts, types.ts and pages/Emails.tsx (a filtered, paged list) before changing anything and
follow their patterns. All calls through src/pyservices/client.ts under /onboarding.

1. Route /onboarding/ai-usage and a menu item "AI usage", both only when the user has `ai_spend.view` (as the other
   permission-gated routes in OnboardingApp.tsx).
2. A month picker (antd DatePicker picker="month"), default the current month, sent as month=YYYY-MM; no future
   months.
3. Summary from GET /ai/usage?month=: provider and model; calls, succeeded, errors, skipped for budget; input, cached
   input and output tokens; estimated cost in USD and ₹; budget and budget left (a Progress of spent / budget, red when
   nothing is left). By day and by model as small tables (no chart library).
4. Calls from GET /ai/calls (month and an optional status filter; newest first; server-side paging as Emails.tsx):
   occurredAt, provider, model, status (Tag), tokens in / cached / out, estimated cost USD, masked values count,
   duration, and a link to the related record when `related` is present (use the routes that already exist for that
   type; no link for a type without a page).
5. types.ts: the response shapes used.

Rules: no new dependencies; change only files in src/modules/onboarding/ (client.ts and axios.ts unchanged). Times
through formatDateTime; money with 2 decimals for ₹ and 4 for USD. No content is shown (the API returns none). Never
log bodies to the console. `npm run lint` and `npm run build`: no new errors. Do not commit or push.

Report: files changed, the calls the page makes, which permission shows the menu item, and "Deviations / gaps".
```

Test in the browser: open AI usage for the current month (provider `openai` once MS19a runs and the worker is
restarted); after a reply parsed with AI, its call appears with a link to the reply or answer set.

Commit (Node repo): `Add the AI usage page to the onboarding module (MS19, B52)`.

### MS20 — One connection per request, import apply re-check (PyServices; B54, B55)

Start the session in `D:/SimplyFly/PyServices` and paste:

```text
Implement decisions B54 and B55 in docs/decisions.md: docs/prd-api.md §3.6 (the Sessions bullet), §19.5 (the B55
paragraph and "On any other exception") and docs/prd-database.md §10.10 (`bound`) — nothing more. Read those
sections, then pyservices/core/node_admins.py, core/auth.py, core/db.py, main.py (health), the routers that take
NodeAdmins (airports.py and its UserRefs in services/airports.py, permissions.py, dashboard.py),
services/imports.py (apply_import, _apply, _rows_of, fingerprint, _update_airport, lock_import) and
services/airports.py lock_airport, and the tests that cover them, before changing anything. No migration, no
endpoint or response change.

Part 1 — B54, Node lookups on the request's connection:
1. NodeAdminDirectory.bound(session) returns a directory with the same cache and the same lock whose lookup_live,
   lookup_any and list_live run their (unchanged) SQL on session.connection(); the unbound directory keeps using
   self._engine. check_schema and clear_cache stay engine-only / shared. Keep the cache semantics exactly (TTL,
   negative results, one cache per app).
2. core/auth.py: get_node_admins takes the route's session (DbSession; FastAPI gives every dependency of a request
   the same session) and returns app_node_admins(request.app).bound(session). resolve_node_admins (health, lifespan)
   keeps the unbound directory. Test overrides of get_node_admins (with `request` or no parameter) must keep working
   unchanged.
3. Nothing else changes: the routes keep calling node_admins.lookup_* / list_live as now. Check that no job or service
   outside a request reaches get_node_admins.

Part 2 — B55, import apply re-check:
4. In _apply, right after lock_import and _rows_of and before step 1: lock the airport of every airports-sheet row
   with action update / conflict, deduplicated and sorted by id, with lock_airport(..., deleted_ok=True); then
   fingerprint(session, rows) again; if it differs from record.preview_fingerprint, raise a new ImportDataChanged
   exception (module-level in services/imports.py). The later lock_airport calls in the update loop stay (a no-op
   re-lock in the same transaction).
5. In apply_import: catch ImportDataChanged before the generic handler: session.rollback(), load the import again
   (populate_existing), status "preview_ready", updated_by = the actor, session.commit(), then raise the same
   HttpError(409, "data_changed", ...) as the first check (one shared message constant). The generic handler stays as
   it is for every other exception. Keep the first check before the `applying` commit.

Tests (new files tests/api/test_request_connection.py and tests/api/test_import_apply_recheck.py, built on the
existing fixtures and builders; never the real master file, never the network):
- B54: with the real NodeAdminDirectory against TEST_NODE_DB_NAME (not the fake) and its cache cleared, count the
  test engine's checked-out connections with pool "checkout" / "checkin" events; PATCH /airports/{id}, superadmin
  confirm and revoke, GET /superadmins, the admins list and GET /dashboard as a confirmed superadmin each peak at
  exactly 1. A second call within the TTL still uses the cache (no query). /health is unchanged.
- B55: wrap services.imports._apply so that, before the real one runs, a second session (its own connection) edits a
  use_excel field of an update-row airport through update_airport and commits. Expect 409 data_changed, the import
  preview_ready, the airport keeping the admin's value, no airport added by the import, no excel_import change set;
  then rebuild and apply → 200 applied. The same with the airport deleted in that window → 409 data_changed (not
  failed, not 404). The up-front locks are taken in ascending id order (spy on lock_airport). A normal apply is
  unchanged (the existing import tests pass).

`uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy pyservices` (if configured),
`uv run pytest -q -p no:cacheprovider` with the DB and `TEST_DATABASE_URL= uv run pytest -q -p no:cacheprovider`
without it (one DB run at a time). Do not commit or push.

Report: files changed, how the session reaches the directory, the lock order of _apply, test summary (both runs),
and "Deviations / gaps".
```

Commit: `Run Node lookups on the request's connection and re-check an import after locking (MS20, B54, B55)`.

### MS21 — DB review fixes (PyServices; B56-B65)

Start the session in `D:/SimplyFly/PyServices` and paste:

```text
Implement decisions B56 to B65 in docs/decisions.md (API PRD v2.3.31: the "B5x (v2.3.31)" paragraphs in §10.5, §14.5,
§15.1, §15.3, §17, §19.3, §19.5, §20.1, §23.2, §23.3, §23.7; DB PRD v2.3.7 §10.8) — nothing more. Read each decision,
its PRD paragraph and the section around it, and the code and tests it touches, before changing anything. No
migration, no new setting, no endpoint or response-shape change. Where the code and a decision disagree, the decision
wins; where a decision is unclear, stop and report instead of choosing.

Code to read first: jobs/bank_validation.py (step 2, has_work), jobs/scheduler.py (_reminder_limit_reached,
_never_delivered, _ended_at), services/emails.py (requeue, _lock_email), services/mailing.py (send_reminder's
already_queued check), routers/history.py, services/history_views.py (list_history, change_set_detail,
airport_condition), routers/exports.py and services/exports.py (history), services/imports.py (decide_row,
decide_all, _update_airport), services/replies.py (assign_reply, reprocess_reply), core/settings_registry.py (upsert,
_check_window), jobs/sender.py (run, candidates, process, _lock, _finish, _sent, _outcome), core/http.py (the
IntegrityError / OperationalError handlers).

1. B56: CALLBACK_TIMEOUT = 24 h in jobs/bank_validation.py; step 2 also ends referenced pending provider checks
   requested before now - CALLBACK_TIMEOUT with error_code "no_callback" (notice as for "interrupted"); has_work
   counts them. Webhook unchanged.
2. B57: _reminder_limit_reached uses the newest email's end time (sent_at / failed_at / sending_started_at by status,
   extend _ended_at); step 2a stays first.
3. B58: requeue of a request / reminder locks airport, cycle, email in that order; 409 not_mailable unless the cycle
   is awaiting_answer; 409 already_queued (reuse the §9.8 message constant) when another request / reminder of the
   cycle is queued or sending.
4. B59: one helper for "a deleted airport is hidden without records.delete"; GET /history with airportId uses
   visible_airport like the timeline; without airportId and without records.delete leave out change sets whose
   timeline airport is deleted; GET /change-sets/{id} without airportId → 404 in that case; the history export
   follows GET /history.
5. B60: decide_row and decide_all bump(record) and set updated_by.
6. B61: in _update_airport, before the mail_role "none" loop, move a live apd / terminal_manager recipient
   (mail_role <> 'none') listed only in the other file column: designation and default mail_role, recorded changed,
   bump(recipient). Only for a column that has a diff (the existing condition).
7. B62: assign_reply adds "ai_call_id": None to the recorded values.
8. B63: in the settings upsert, when a window key is set (not reset) and the other has no row, create it with its
   effective value (recorded added), window_start inserted before window_end; the existing check stays.
9. B64: candidates() in pages of 200 leaving out ids already handled in the run, until empty, at most 2000 per run;
   keep the send_order ordering.
10. B65: _finish locks only the email row FOR UPDATE and writes the outcome; _sent's last_sent_at + recalculate_airport
    move to a follow-up transaction (airport, then mailing) whose failure is rolled back, logged
    sender_after_send_failed and skipped; step 1b at the start of run() redoes the follow-up for emails sent in the
    last 24 h with sent_at later than their mailing's last_sent_at (or NULL); in process(), an OperationalError with
    MySQL code 1205 or 1213 → rollback, WARNING sender_email_lock_failed (email id, class), summary lockFailed, next
    email. Check and say in the report that no admin path writes an email while it is `sending`.

Tests (new file per decision group, built on the existing fixtures and builders; never the network, never the real
master file; one assertion target per case):
- B56: a referenced pending check 25 h old → error no_callback and a drafted notice; 23 h old → untouched; has_work.
- B57: limit reached with the last reminder failed / unknown → cycle no_response after the interval; not before it;
  all failed still takes step 2a.
- B58: requeue refused with another reminder queued (already_queued) and for an answer_received cycle (not_mailable);
  allowed otherwise; a notice is unaffected.
- B59: as a user without records.delete: /history?airportId=<deleted> 404; unfiltered list hides its change sets;
  change set detail 404; history export leaves them out; with records.delete all visible.
- B60: decide-row and decide-all bump lockVersion; an apply with the earlier version → 409 stale.
- B61: TM address moved to the APD column → same recipient, designation apd, mail_role to, history rows; the reverse;
  an address in both columns is unchanged; a mail_role none recipient is not moved.
- B62: assign of an AI-parsed reply clears ai_call_id and the next process_reply parses it (fake AI provider).
- B63: a window edit with no rows stores both; a second edit with the other key against the stored rows still
  validates; the duplicate-insert path answers 409 conflict (simulate the competing insert in a savepoint).
- B64: 200+ queued emails of paused airports older than one sendable email → the sendable one is sent in one run;
  the 2000 cap.
- B65: commit 2 takes no airport lock (spy on the lock helpers); a failing follow-up leaves the email sent and step 1b
  of the next run sets last_sent_at; a simulated 1205 on one email → lockFailed and the next email is still sent.

`uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest -q -p no:cacheprovider` with the DB and
`TEST_DATABASE_URL= uv run pytest -q -p no:cacheprovider` without it (one DB run at a time). Do not commit or push.

Report: files changed per decision, test summary (both runs), the check on `sending` emails, and "Deviations / gaps".
```

Commit: `Fix the DB review findings: bank callbacks, reminders, requeue, history gate, imports, sender (MS21, B56-B65)`.

### MS21b — Import decisions reload (Frontend, Node repo; B60, after MS21)

Start the session in `D:/SimplyFly/Frontend` and paste:

```text
Implement the Frontend part of decision B60 in D:/SimplyFly/PyServices/docs/decisions.md (API PRD v2.3.31 §19.3) —
nothing more. In src/modules/onboarding/pages/ImportDetail.tsx: after a row decision (decide, PATCH
/imports/{id}/rows/{rowId}) succeeds, reload the import and its rows with the page's existing load(), as decide-all
already does through run(); on an apply that answers 409 with code "stale", close the modal, show "The decisions
changed since this page was loaded. Check them and apply again." and reload. Keep the existing data_changed
handling. Read the whole file first and follow its patterns; change no other file. No new dependencies. Plain
words only in the UI (no API keys or codes shown). `npm run lint` and `npx tsc --noEmit -p tsconfig.app.json`: no new
errors. Do not commit or push.

Report: what changed, how it was checked in the browser (a decision, then apply), and "Deviations / gaps".
```

Commit (Node repo): `Reload the import after each decision and explain a stale apply (MS21b, B60)`.

### MS22 — Airport page with a side menu and the airport's contacts (Frontend, Node repo; B68)

Built in the session that wrote B68 (the first prompt showed all the current answers on the airport page; the user
then chose this layout). For a rebuild, start the session in `D:/SimplyFly/Frontend` and paste:

```text
Implement decision B68 in D:/SimplyFly/PyServices/docs/decisions.md (PRD API §11.7 GET /airports/{id}/answers,
§4.5 AnswerSet) — nothing more. Frontend only: no API change.

Read first, in full: src/modules/onboarding/pages/AirportDetail.tsx, pages/AnswerSetDetail.tsx, components/
RevealValue.tsx, StatusTag.tsx, InfoRow.tsx, format.ts, labels.ts, meta.ts and the AnswerSet / Contact /
BankAccountMasked / Attachment types in types.ts.

1. Shared sections. Move the Answers table, the Contacts table, the Bank accounts table (with its reveal buttons, bank
   check status, accepted mismatch and "Also used by") and the Attachments list out of AnswerSetDetail.tsx into
   components/AnswerSections.tsx, with two optional props: `comparison` (given, even null: the "Current" and "Compared
   with current" columns) and `review` (low-confidence row colours, "Please check" tags, bank warning row colours).
   Without `comparison` the contacts table has one row per category that has contacts. Move answerLabel and
   purposeLabel into meta.ts. AnswerSetDetail.tsx passes both props and must look and behave exactly as before.
2. AirportDetail.tsx: one page with a side menu.
   - Parts, in order, each a <section id="airport-<key>" className="scroll-mt-4">: Overview (the existing airport
     details and mailing cards), Contacts, Recipients (the existing card), Cycles and emails (the existing request
     cycles card).
   - Menu: a <nav className="hidden lg:block"> column (11rem) beside the content, with a sticky antd Anchor
     (offsetTop 16, targetOffset 16) linking to the four sections; Recipients shows its count.
   - Contacts card: GET /onboarding/airports/{id}/answers only when airport.currentAnswerSet is set, inside load()
     with its own try/catch (a failure is an Alert in this card only; 404 no_current_answers counts as none). Header
     extra "From version N of the answers"; body ContactsTable without comparison or review; without a current set
     "No confirmed answers yet, so no contacts."
   - Details card, "Current answers" row: keep the link to the current set; when the newest item of GET
     /airports/{id}/answer-sets is needs_review, add an "Answers waiting for review" link to it.
   - Remove from this page: the list of answer sets ("Answers received"), the history card with its timeline request,
     state and refresh calls.
3. Plain words only (no API keys, codes or "_" in the UI, no arrows); keep the page's patterns. No new dependencies.

Check: `npm run lint` and `npx tsc --noEmit -p tsconfig.app.json` with no new errors. In the browser at a wide window
(the menu shows from the lg breakpoint): the four parts and the menu, a click on each menu entry scrolls there and is
highlighted; an airport with confirmed answers shows its contacts; the answer set page looks and works as before.
Do not commit or push.

Report: files changed, what moved into AnswerSections.tsx, what you checked in the browser, and "Deviations / gaps".
```

Commit (Node repo): `Airport page with a side menu and the airport's contacts (MS22, B68)`.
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
