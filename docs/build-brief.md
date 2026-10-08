# PyServices — Build brief (prompts)

| | |
|---|---|
| Version | 1.5 · 2026-10-07 · for `prd-database.md` v2.3 and `prd-api.md` v2.3 |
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
Build milestone MS1 of docs/prd-api.md (§27 table). This task explicitly brings JWT/admin auth into scope.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally: paths, fields, types, status
codes, error codes and side effects exactly as written; do not add or leave out anything. Use the DB layer
(docs/prd-database.md §10) as built; never change the schema (API §0 rule 6). Do not ask me about anything the PRDs
specify; stop and report section numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §1, §2, §3 (all), §4.1, §4.5, §4.6, §5 (all), §25 (the "every endpoint" and
"cross-cutting" rules), §27, §28 item 4. DB PRD §10.9, §10.10, §10.14.

Build exactly:
- §2: dependencies (the exact uv add), new config keys, and the questions/ package: move today's
  modules/onboarding/questions.py unchanged to questions/v3.py, add QUESTIONNAIRE_VERSION and QUESTION_STORAGE
  (§4.6), questions/__init__.py with CURRENT and get(); every existing import keeps working; the golden snapshot
  tests stay green unchanged.
- §3: core/http.py (request id, access log with route templates, Cache-Control no-store, camelCase base models, Page
  model, error handlers with the exact bodies) and core/auth.py (§3.2 token checks, the exact 401
  {"error":"expired token"} body, 403 rules, permission dependencies, confirmed-superadmin dependency).
- §5: GET /api/v1/health (checks, version from importlib.metadata), GET /api/v1/me, GET /my-permissions, GET /meta.
- Swagger only when ENVIRONMENT=development (P6).
- B23: the app calls `check_settings()` at start-up (lifespan) and refuses to start on a format error (key names only
  in the message); the worker does the same when it is built.
- Tests under tests/api/ per §25 for these endpoints and the cross-cutting rules, plus the MS1 demo as an end-to-end
  test (stand-in Node admin token gets /me; expired token gets the exact 401 body).

Done when: `uv run pytest` (all, incl. existing email tests and golden snapshots) and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add API platform: middleware, errors, auth, health, me, permissions, meta`.

### MS2 — Airports, recipients, mailing settings, history

```text
Build milestone MS2 of docs/prd-api.md (§27 table).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; use the DB layer as built and
never change the schema (API §0 rule 6). Do not ask me about anything the PRDs specify; stop and report section
numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §4.1–§4.4, §4.8, §7, §8 (incl. §8.8 rules after every recipient change), §9.1–§9.5
and §9.7 (§9.6 and §9.8 queue emails — build their endpoints in MS4), §15.1–§15.3, §25, §27. DB PRD §8.2–§8.5, §10.6,
§10.7, §11, §12.

Build exactly the endpoints, services (services/airports.py, recipients.py, mailing.py, status.py, history_views.py)
and schemas of those sections, with every history write (sources, actions, sensitive values only in secrets),
lock_version handling, the restored-airport-comes-back-paused rule, ICAO immutable / IATA set-once, recipient email
fixed, auto-lift of the system no_to_recipient pause, and the timeline read. Nothing that queues or sends email yet.

Tests per §25 for each endpoint + the MS2 demo end-to-end (add an airport with recipients, pause it, see the timeline).

Done when: `uv run pytest` and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add airports, recipients, mailing settings and history read API`.

### MS3 — Excel import

```text
Build milestone MS3 of docs/prd-api.md (§27 table).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; use the DB layer as built and
never change the schema (API §0 rule 6). Do not ask me about anything the PRDs specify; stop and report section
numbers for genuine gaps.

Read first: prd-api.md §0, §0.1 (F12–F14, F17), §3, §19 (all: mainly a one-time seed; upload, same-file warning,
parsing rules incl. the whole-word operator mapping, decisions with keep_current default and the operator_type
choice, rebuild preview, apply incl. startMailing and the Changes sheet with fixed reason and sensitive texts, cancel),
§25 (v2.1 rules B3, B4, B6, H3), §27. DB PRD §8.1, §8.2, §8.4, §8.16, §10.6, §10.11.

Build exactly §19 (routers/imports.py, services/imports.py, schemas) with its tests.

Test data: build small synthetic .xlsx fixtures with openpyxl inside the tests (fake airports and example.com
addresses). The real master file is at local/master.xlsx (git-ignored, real email addresses): never copy it into
tests/ or the repository and never print its contents. The 209-row expectation test runs only when that file exists
(skip otherwise) and asserts counts and ICAO codes only.

Demo (end-to-end): the master file previews with VOKN, VEPU, VOHS, VIKG (duplicates) and VAHJR, VEKQI (invalid)
skipped and the rest `add`; apply with startMailing=false; airports missing from a later file stay untouched.

Done when: `uv run pytest` and ruff green.

Report: files, test summary, the demo's counts, "Deviations / gaps".
```

Commit: `Add Excel import (preview, decisions, apply, cancel)`.

### MS4 — Worker, scheduler, sender, emails

```text
Build milestone MS4 of docs/prd-api.md (§27 table). This task explicitly brings scheduling and the worker process
into scope.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, never send real email — tests use
the file mailer —, no network in tests except the local MySQL test database, uv only, ruff 120, do not commit).
Follow the PRD literally; use the DB layer as built and never change the schema (API §0 rule 6). Do not ask me about
anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §4.4, §9.6, §9.8, §10 (emails group), §22 (dev routes and jobs), §23.1–§23.3,
§24.1–§24.3 (queueing, render_context, rendering/sending, Gmail SMTP behind the Mailer interface, template version map,
questionnaire by recorded version), §25 (jobs: scheduler, sender), §27. DB PRD §0.1 (F3, F4, F7), §8.3, §8.5–§8.7,
§10.12, §11 (mailing.* and reminders.* settings).

Build exactly: worker.py (loop, has_work, run_job), jobs/scheduler.py, jobs/sender.py, services/emails.py (queue_email),
the §9.6 start-cycle-now and §9.8 send-reminder endpoints, the §10 emails endpoints (list, detail, preview re-rendered
with tokens shown as ••••, mark-sent, requeue), §22 jobs endpoints and the dev routes, the core/mailer.py rework of
§24.3 (one attempt, the given Message-ID, MailSendError; update tests/test_mailer.py to it) and FakeMailer in
tests/fakes.py.

Tests per §25 (scheduler and sender cases, and the v2.2 rules B9, B11, B17 that concern §9, §23.2, §23.3) + the MS4
demo end-to-end (first emails land in the file
mailbox; limits and window hold; a stuck email becomes `unknown` and is never resent).

Done when: `uv run pytest` and ruff green; no test opens a network socket.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add worker, scheduler, sender and emails API`.

### MS5 — Inbox, matching, parsing, files, replies

```text
Build milestone MS5 of docs/prd-api.md (§27 table). This task explicitly brings reading the inbox (IMAP) into scope.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests — IMAP is faked
with .eml fixtures —, uv only, ruff 120, do not commit). Follow the PRD literally; use the DB layer as built and never
change the schema (API §0 rule 6). Do not ask me about anything the PRDs specify; stop and report section numbers for
genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §4.5, §4.6, §4.8, §13 (files), §14 (replies), §23.4 (inbox reader: folders, EXAMINE
only, relevance filter, matching order, bounces, auto-replies, row values and truncation rules), §23.5 (parsing and
answer sets, airport actor without name/email, ASCII contact emails) — without AI —, §23.7 step 1 only (validation rows
created as `queued`), §25 (inbox reader and parser cases), §27. DB PRD §8.8–§8.15, §10.6, §10.11.

Build exactly: core/imap.py, jobs/inbox_reader.py, jobs/matching.py, jobs/parsing.py (rules parser), the §13 and §14
endpoints and services. AI fallback is MS9: where §23.5 calls it, use the "rules only" path.

Tests per §25 (all parser fixtures listed, inbox reader cases) + the MS5 demo end-to-end (a reply .eml fixture becomes
an answer set). Fixtures use example.com addresses and fake bank numbers only.

Done when: `uv run pytest` and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add inbox reader, matching, rules parser, files and replies API`.

### MS6 — Review and dashboard

```text
Build milestone MS6 of docs/prd-api.md (§27 table).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; use the DB layer as built and
never change the schema (API §0 rule 6). Do not ask me about anything the PRDs specify; stop and report section
numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §4.2, §4.5, §4.7, §6 (dashboard, blocks hidden without permission), §11 (all:
review queue incl. aiSkippedBudget filter, corrections, confirm transaction incl. step 11 answer differences, reject,
late answers, admin edit), §25, §27. DB PRD §8.10–§8.13, §10.6 (rule 7, diff), §10.7.

Build exactly §6 and §11 (routers, services/answers.py, services/dashboard.py, schemas) with their tests.

Demo end-to-end: confirm a set; the airport's next revalidation is scheduled 180 days later; the timeline shows the
field differences (old → new).

Done when: `uv run pytest` and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add answer review and dashboard API`.

### MS7 — Bank

```text
Build milestone MS7 of docs/prd-api.md (§27 table).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets — no bank value in any log, error or
test output —, no network in tests: providers are FakeVerifier / ManualVerifier and CsvIfscLookup on a fixture CSV,
uv only, ruff 120, do not commit). Follow the PRD literally; use the DB layer as built and never change the schema
(API §0 rule 6). Do not ask me about anything the PRDs specify; stop and report section numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §4.7, §12 (all, incl. validate refused when switched off, manual validation,
notices approve needs a usable To, webhook), §23.7 (whole chain, BankVerifier interface, ManualVerifier while
provider = none, carry-over, history only for carry-overs and notice-producing results), §24.2, §24.4 (bank_notice
template rules and draft wording), §25 (bank cases and v2.1 rules), §27. DB PRD §8.13, §8.14, §10.4, §10.6, §11
(bank_validation.*).

Build exactly §12, §23.7, the bank/ package, the bank_notice templates, with their tests.

Demo end-to-end: a name mismatch blocks confirm until acknowledged with a reason; a notice awaits approval and is
sent only after approval.

Done when: `uv run pytest` and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add bank validation, reveals and bank notices`.

### MS8 — Restore, reveals, permissions, superadmins, settings

```text
Build milestone MS8 of docs/prd-api.md (§27 table).

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests except the
local MySQL test database, uv only, ruff 120, do not commit). Follow the PRD literally; use the DB layer as built and
never change the schema (API §0 rule 6). Do not ask me about anything the PRDs specify; stop and report section
numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §4.8, §15.4–§15.6 (reveal, restore preview/restore incl. superadmin_required for
settings/permission rows, typed expectedLockVersion, bank access log), §16 (permissions incl. per-change lockVersion,
superadmins), §17 (settings: superadmin-only by default, group permissions, values and options separate), §25, §27.
DB PRD §10.6, §10.8, §10.9, §10.13, §11, §12.

Build exactly §15.4–§15.6, §16, §17 (routers, services/restore.py, schemas) with their tests.

Demo end-to-end: restore a field; grant bank.reveal to an admin; change a setting; an admin with history.restore
cannot restore a settings change (403 superadmin_required).

Done when: `uv run pytest` and ruff green.

Report: files, test summary, "Deviations / gaps".
```

Commit: `Add restore, reveals, permissions, superadmins and settings API`.

### MS9 — AI, usage, exports, public form, retention, re-encryption

```text
Build milestone MS9 of docs/prd-api.md (§27 table). This completes the backend.

Rules for this session: CLAUDE.md applies (never read .env, never print secrets, no network in tests — AI is
FakeAiProvider, no real API key is used —, uv only, ruff 120, do not commit). Follow the PRD literally; use the DB
layer as built and never change the schema (API §0 rule 6). Do not ask me about anything the PRDs specify; stop and
report section numbers for genuine gaps.

Read first: prd-api.md §0, §0.1, §3, §18 (usage), §20 (exports incl. the password-protected full bank export, password
shown once), §21 (public form: page served by PyServices, one file per upload, newer submission replaces pending one,
airport actor without name/email), §23.5 (AI fallback hook), §23.6 (provider from ai.provider, model, timeout,
masking always on, budget and cost, nothing stored), §23.8 (retention), §23.9 (re-encryption), §25, §27, §28.
DB PRD §7.9, §10.4, §10.5, §10.11, §11 (ai.*, retention).

Build exactly §18, §20, §21, §23.6 (core/ai/), §23.8, §23.9, the AI hook in parsing, with their tests.

Demo end-to-end: the full bank export opens only with the shown password; a reply below the rules threshold is parsed
via FakeAiProvider with masking (no real value reaches the fake); a budget-exceeded parse is flagged aiSkippedBudget.

Done when: `uv run pytest` and ruff green; then go through prd-api.md §28 items 1, 3–5 and report which ones are met
in code and which are deployment tasks.

Report: files, test summary, §28 status, "Deviations / gaps".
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
