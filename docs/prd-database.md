# PRD — PyServices database and core services (build specification)

| | |
|---|---|
| Version | 2.3 · 2026-10-07 · replaces PRD 2.1 (one DDL change: `fk_oas_based_on`); 2.2.1 = B0 pre-flight fixes, 2.2.2 = DB1 findings, 2.2.3 = connection pool and migration safety (DB2 review); **2.3** = several bank accounts for 4.1/4.2 (B20), DDL changes in `onboarding_answer_bank_accounts` only; **2.3.1** = DB4 review fixes (B21); **2.3.2** = DB5 build and review fixes (B22), no DDL change; **2.3.3** = DB-layer review fixes (B23), no DDL change; **2.3.4** = `view` grantable (B44), migration `0002`; **2.3.5** = AI defaults OpenAI (B51), no DDL change; **2.3.6** = request-bound Node lookups (B54), no DDL change; **2.3.7** = window edits store both keys (B63), no DDL change; **2.3.8** = forward to a colleague (B66), migration `0003`; **2.3.11** = follow-up on answers (B75), migration `0005`; **2.3.12** = default interval 60 days (B77), no DDL change; **2.3.13** = a cheque per bank account (B78), migration `0006`; **2.3.14** = answers entered on the hosted form by a person (B89), migration `0007`; **2.3.15** = a manual entry for the request the airport did not answer (B90), migration `0008`; **2.3.16** = a version setting per request template, to roll back (B94), no migration |
| Status | Approved design — **build exactly as written** |
| Scope | MySQL database `pyservices` (27 tables; 28 from migration `0004`, B73; 29 from `0007`, B89), users and grants, the first Alembic migration, history triggers, SQLAlchemy models, and the shared `core` services (time, ids, encryption, HMAC, masking, history, lock version, settings, permissions, Node admin lookup, file storage, job runner, superadmin CLI) |
| Next | [`prd-api.md`](prd-api.md) builds the API and the worker on top of this |
| Reasons | [`decisions.md`](decisions.md) (ids P, N, D, S, H; also A, B, E, V, O where cited). This document is self-contained: you do not need any other document to build it. |

**Changes in v2.3.17** (decision B96; no DDL change, no migration): §11 `template.version.reply` also offers `4`, `template.version.forward` also offers `3` (the versions without the question list, API §24.1).

**Changes in v2.3.16** (decision B94; no DDL change, no migration): §11 new settings `template.version.reply`, `template.version.link`, `template.version.zoho`, `template.version.forward` (enum, default `latest`): the version of each template that new emails use, to roll back to a released version; the choices are `latest` plus the versions of API §24.1 `TEMPLATES`.

**Changes in v2.3.15** (decision B90; migration `0008_manual_entry_cycle`): §8.18 new column `onboarding_manual_entries.cycle_id` — the cycle awaiting the airport's answer that the entry answers (the airport answered outside email and the forms); `fk_ome_cycle` keeps it on the same airport, `ck_ome_one_source` allows a reply or a cycle, not both. `0008` downgrade drops the CHECK, the key and the column (the answer sets keep their cycle).

**Changes in v2.3.14** (decision B89; migration `0007_manual_entries`): §8.18 new table `onboarding_manual_entries` — a single-use link to the hosted form for a person who enters an airport's answers from the airport page (API §21b): who opened it, the answer set it was opened on, the reply it was typed from and the answer set it created; the token only as its SHA-256 hash. `0007` downgrade refuses while the table has rows.

**Changes in v2.3.13** (decision B78; migration `0006_attachment_bank_position`): §8.15 `onboarding_attachments.bank_position SMALLINT NULL` — for an attachment of a bank question (4.1-4.3), the position of the account it belongs to (1-3, 1-10 for `other_agency_fees`), else NULL; `ck_oat_bank_position`. `0006` downgrade drops the CHECK and the column (the positions are lost; the attachments stay on their question).

**Changes in v2.3.12** (decision B77): §11 `mailing.default_interval_days` default **60** (was 180). No DDL change; a value already stored in `core_settings` is kept.

**Changes in v2.3.11** (decision B75; migration `0005_answers_followup`): §8.6 `onboarding_emails.kind`
`answers_followup` — like a bank notice it has no cycle, needs its answer set and may be `awaiting_approval` /
`discarded` (`ck_oe_kind`, `ck_oe_cycle_required`, `ck_oe_notice_answer_set`, `ck_oe_notice_only_status`). `0005`
downgrade refuses while such an email exists.

**Changes in v2.3.10** (decision B74; no DDL change, no migration): §11 `template.active` gets the choice `zoho`;
`zoho_forms.form_url` is the link of that template.

**Changes in v2.3.9** (decision B73; migration `0004_zoho_forms`): §8.10 `onboarding_answer_sets.channel` `zoho_form`
(parse method `form`); §8.15 `onboarding_attachments.source` `zoho_upload`; §8.17 new table
`onboarding_zoho_submissions` (one row per Zoho Forms delivery, API §21a); §11 setting `zoho_forms.form_url`;
§3 `ZOHO_FORMS_WEBHOOK_SECRET`. `0004` downgrade refuses while any row uses them.

**Changes in v2.3.8** (decision B66; migration `0003_forwarding`): §8.4 `onboarding_recipients.source` `forwarded` with `source_inbound_email_id` (the forward request; required for `forwarded`); §8.6 `onboarding_emails.kind` `forward` with `forward_recipient_id` and `forward_inbound_email_id` (both set exactly for `forward`); §8.8 `onboarding_inbound_emails.kind` `forward_request` with `forward_result` JSON; §9 the two foreign keys to `onboarding_inbound_emails`; §11 `mailing.max_forwards_per_cycle`.

**Changes in v2.3.7** (decision B63; no DDL change, no migration): §10.8 a write that sets either mailing-window key stores both keys (API §17, B63).

**Changes in v2.3.6** (decision B54; no DDL change, no migration): §10.10 `NodeAdminDirectory.bound(session)`; a
request's lookups run on its own session instead of a second pooled connection.

**Changes in v2.3.5** (decision B51; no DDL change, no migration): §11 defaults `ai.provider` = `"openai"`, `ai.model` = `"gpt-4o-mini"`.

**Changes in v2.3.4** (decision B44; one migration, no table change):

- §12: `view` is no longer always on and its admin default is ❌ (the onboarding access switch, API §3.2).
- §7.2 / §7.3: `ck_cpd_view_always_on` and `ck_cap_view_always_on` are dropped by the new migration
  `0002_view_grantable` (revision `0002`, down_revision `0001`): `ALTER TABLE … DROP CHECK …` for each; downgrade
  deletes the `onboarding.view` rows with `allowed = FALSE` from both tables, then adds both constraints back.
  `0001_initial` is not edited (it has run on developer databases with data). The models drop the two `Check`s.
- §10.9 is unchanged: `always_on` stays supported, no key uses it.

**Changes in v2.3.3** (review of the whole DB layer, decision B23; code only, no DDL change):

- Storage hooks act only when the **outermost** transaction ends; savepoints are handled on their own (§10.11).
- `timezone` settings: only names in `zoneinfo.available_timezones()` (no folders such as `America`, no spaces) (§10.8).
- Jobs: a run left `running` by a killed process is marked `failed` (`Interrupted`) by the next run that gets the
  lock; non-database job errors are logged without exception messages (§10.12).
- Permission rows: "already in effect" means the stored row already holds the value (§10.8).
- `PlaintextTooLong` carries the byte limit, not a column name (§10.14). §13 statuses updated.

**Changes in v2.3.2** (DB5 build and review, decision B22; code only, no DDL change):

- Stale rule written out once (§10.7) and used by settings, permission defaults **and permission overrides**:
  `OverrideChange` gets `lock_version`, as API §16 already requires (§10.9).
- Storage: pending blobs remember their own store, nothing is deleted at save time; `delete_content` deletes the blob
  only after the commit; local writes are fsynced; filenames lose control characters (§10.11).
- Settings: an out-of-range huge integer and a one-sided range give `SettingInvalid`, never a 500 (§10.8).
- CLI stores Node's spelling of `userId` (§10.13). History actions for setting / permission rows, permission
  descriptions, job error logging written down (§10.8, §10.9, §10.12).

**Changes in v2.3.1** (DB4 review, decision B21; one DDL change, made in `0001_initial` with the B20 change):

- `ck_oba_position` also caps every purpose at 10, so MySQL enforces the `other_agency_fees` limit (§8.13).
- Engine: strict `sql_mode` in `init_command` (a too-long value is refused, never cut) and `hide_parameters=True`
  (no value in a database error message) (§10.1).
- History fails closed: an unknown module or entity type raises `ValueError` instead of being treated as
  non-sensitive (§10.6 rule 4); labels are shortened to 255 characters, `field` must be ASCII ≤ 100 (rule 10);
  `changed` compares type as well as value (rule 3); JSON refuses NaN / infinity (rule 5).
- Locking loads the row with `populate_existing=True`, so a copy read earlier in the session is never trusted (§10.7).
- Masking: `mask_email` without `@` and `mask_account_number` under 8 characters give `••••` (§10.5);
  normalisation refuses non-ASCII input before uppercasing (§10.4).
- Any database that already ran `0001_initial` (developer machines) is rebuilt: `alembic downgrade base` then
  `alembic upgrade head` (no data is kept in it yet; §13).

**Changes in v2.3** (several answers per question, decision B20; DDL changes in one table):

- `ck_oba_position`: `bank_aai_ans` and `bank_landing_parking_housing` take positions 1–3 (was 1 only);
  `other_agency_fees` unchanged. Positions follow the airport's order; no account is marked preferred (§8.13).
- A reviewer can remove a wrong account: it is marked removed (`removed_at`, `removed_by_user_id`), never deleted,
  because its validations hold the bank spend (`cost_inr`); the unique position key counts live accounts only
  (`live_marker`); new check `ck_oba_removed_by` (§8.13).
- Both changed in `0001_initial` (it has run only on test databases) at the start of phase 4, with the model and the
  tests (§13, §14.2).
- Several emails or phones for one contact are stored as several `onboarding_answer_contacts` rows with the same
  organisation (no list in a row); one billing email per bank account (§8.12, §8.13; parser rules: API §23.5).

**Changes in v2.2.3** (DB2 review of connection pooling and migrations, decision B19; no DDL change):

- `job_connection` detaches its connection from the pool, so a `GET_LOCK` left by a job that died is freed when the
  connection closes; each run opens a new connection (§10.1, §10.12). Built in phase 2.
- `DbSession` (`Depends(get_session, scope="function")`, `fastapi>=0.121.1`): the request commit runs before the
  response is sent, so a failed commit is never answered with 200 (§2, §10.1).
- `get_session_factory` removed: a request never holds two connections (import apply writes `failed` on its own
  session, API §19.5) (§10.1, §14.1).
- Explicit pool: `pool_size=10, max_overflow=10, pool_timeout=10`; production sizing stays O17 (§10.1, §16).
- No code runs `SET time_zone`; pooled connections are reset by rollback only (§10.1).
- Every migration sets `lock_wait_timeout = 30` (§4, §6). Built in phase 2.
- A migration can stop half-way (MySQL commits each DDL statement): the test fixture cleans the test database
  itself; recovery steps for other databases (§14.1, §16).
- §6: the `ck` naming convention wraps explicit names, so CHECK names go through `conv()` (`Check()` helper).

**Changes in v2.2.2** (DB1 findings, decision B18; no DDL change):

- `job_connection(engine: Engine | None = None)`, so `run_job(engine=…)` can pass its engine (§10.1, §10.12).
- `HMAC_KEYS` ids follow the `ENCRYPTION_KEYS` id rule `^[a-z0-9]{1,20}$`; entries split at the first `:` (§3).

**Changes in v2.2.1** (B0 pre-flight findings, decision B18; no DDL change):

- ruff excludes `docs/` (the PRDs are specs copied verbatim, never reformatted) (§2).
- Secret `.env` values are `SecretStr`; format checks in `check_settings()`, never inside pydantic, so no error shows
  a value (§3, §14.2 `test_config.py`).
- `migrations/versions/.gitkeep` allowed until `0001_initial.py` exists (§4).
- `test_clock.py` moves to `tests/` without the `db` marker (§4, §14.2).
- Phase 1 builds §14.1 without the `crypto` / `hmac` fixtures; phase 4 adds them (§13, §14.1).
- `tests/db/conftest.py` reads `TEST_DATABASE_URL` / `TEST_NODE_DB_NAME` through `get_settings()` (loads `.env`);
  `test_config.py` patches `get_settings` (§14.1, §14.2).

**Changes in v2.2** (review of v2.1; decisions B9–B17). One DDL change, the rest are rules, interfaces and tests:

- B9 Email tokens derived from the email id and kept for every attempt; `message_id` set once (F3, §8.6, §10.4).
- B10 Inbox state: first read stores `uidvalidity` and reads the last 30 days; unknown/missing `From` stored safely;
  mail that is not a reply is not stored (§8.8, §8.9).
- B11 Lock order airport → cycle → email → answer set (§8.10). Paid calls committed before the call (§8.14).
- B12 History values: `json.dumps(ensure_ascii=False)`; contacts recorded **per field**
  (`contacts.<category>.<position>.<field>`); shortened values marked and never restorable; validation status path
  `bank_status.<purpose>.<position>` (not sensitive) (§10.6).
- B13 Reply answers not given are filled from the current set, `field_meta` source `carried` (§8.10).
- B14 Carry-over of a bank result also needs the same account holder name (§8.13).
- B15 Production targets MySQL **8.4 LTS**; test container `mysql:8.4` (§5, §15, §16).
- B16 Build/test infrastructure: `.env` keys optional in `Settings` and checked where used (`ConfigMissing`);
  `get_session_factory`; `run_job(engine=, connection=)`; lock names include database and module; a manual run that
  cannot get the lock stays `queued`; `created_at`/`updated_at` set from `clock.utcnow()`; blobs of rolled-back
  transactions deleted (§3, §6, §10.1, §10.11, §10.12, §10.14, §14).
- B17 `based_on_answer_set_id` must be on the same airport (**DDL**: `fk_oas_based_on` is now composite, plus index
  `ix_onboarding_answer_sets_based_on`); `inbound_email_id` and attachment links checked by the application (§8.10,
  §8.15). `lookup_any` order fixed (§10.10). Node-admin cache delay recorded as accepted (§16).

**Changes in v2.1** (rules, notes, interfaces and tests only — every SQL statement is byte-identical to v2.0):

- B2 Restoring settings, permission rows or superadmin rows needs a confirmed superadmin (§10.6, §12).
- B3 No airport staff personal data in immutable history columns: airport actors have NULL name/email/user id;
  Excel "Changes" description/new value (and unmapped change-log fields) stored as sensitive values (§7.4, §8.16,
  §10.6).
- B4 Excel import is mainly the one-time seed; conflicts default to `keep_current`, never block apply (§8.16).
- B5 Confirmation records field differences against the previous current answer set (§8.10, §10.6).
- B6 Operator-type mapping lists its exact tokens (same as API §19.2), matched as whole words; `other` rows get a manual
  choice in the preview, kept in `diffs` (§8.2, §8.16).
- B7 Bank validation results recorded only for carry-over and notice-producing results (§10.6).
- B8 `questionnaire_version` comes from `questions.CURRENT`, one questionnaire module per version (§8.10).
- V1 `ManualVerifier`: `manual` row in `pending` waits for a person while `bank_validation.provider = 'none'` (§8.14, §11).
- H5 Own IAM user limited to the S3 prefix, SSE-S3 (§3). S7 `privacy.record_ip` stays off until legal approval (§11).
- H3 Import specifics: 209 rows, skipped ICAOs, missing airports left alone (§8.16).
- "For now, build" line per open item (§16).
- Settings catalogue gets a Meaning column and notes (§11); `SettingDef.max_length` (§10.8).
- `has_work()` defined (F7, §10.12); `access` source in the recorded list (§10.6).
- Answer-set history entity type and consistent sensitive registry (§10.6).
- ASCII / length handling for inbound headers and email columns (§8.4, §8.8, §8.12).
- `link_expires_at` reset at send time (§8.6). Business rules from the design stated inline (§6, §8.x, §10.4,
  §10.11, F3); pointers to the API PRD replaced by inline rules. New tests (§14.2).

---

## 0. How to use this document (agents read first)

1. **Follow it literally.** Every table, column, type, constraint name, trigger, function signature, error and test
   listed here is required exactly as written. Do not rename, merge, split, add or drop anything.
2. **Do not ask the user about anything this document specifies.** If something is genuinely missing or two
   statements contradict each other, stop and report the exact section numbers; do not guess.
3. Build in the phase order of [§13](#13-build-phases). Finish each phase's checks before starting the next.
4. Repository rules from `CLAUDE.md` still apply: never read `.env`, never log secrets, never touch the network in
   tests (the local MySQL test database is the only exception), `uv add` for dependencies, ruff line length 120,
   commit only when asked.
5. Python names are snake_case; the API layer (next PRD) converts to camelCase. Nothing in this PRD exposes HTTP.

### 0.1 Details fixed by this specification

These were not spelled out in the data model v2.2 and are fixed here (apply them; they are part of the design):

| # | Detail |
|---|---|
| F1 | `core_change_sets.reason` is required by the database only for `source = 'restore'`. Where the API needs a reason, the API enforces it. |
| F2 | `onboarding_airport_mailing.pause_code` also allows `no_response` (used when `reminders.after_max = pause_airport`). |
| F3 | Email tokens and Message-ID are **fixed per email** (B9), so every copy that reaches the airport — including one sent by an attempt that ended `unknown` — has a working form link, reply address and Message-ID. At queue time the tokens are derived from the email id with the current HMAC key (`Hmac.email_token`, §10.4) and only their hashes are stored (the plaintext tokens are never stored). Formats: form token = URL-safe base64 without padding of `HMAC-SHA256(key, "onb-email-token\|form\|" + email_id)` (43 characters); reply token = the first 20 lowercase hex characters of `HMAC-SHA256(key, "onb-email-token\|reply\|" + email_id)` (used in the Reply-To `…+onb-<token>@…`); stored hash = `token_hash(token)` (§10.4). The sender re-derives the tokens at every attempt by trying each configured HMAC key until `token_hash` equals the stored hash (a key rotation between attempts keeps the links); if no key matches (the key was removed), it derives new tokens with the current key and stores the new hashes. `message_id` is generated once at queue time and never changed. |
| F4 | `onboarding_emails.settings_snapshot` always contains `"ignoreWindow": true/false`; the sender uses it to decide whether the sending window applies. |
| F5 | History `entity_label` never contains a person's name, email or phone (use ICAO + record kind + role/position, e.g. `VOMM: recipient (APD)`), because labels are stored in the immutable table. |
| F6 | `onboarding_inbound_emails.from_address`, `from_name` and `from_normalized` are `utf8mb4` (incoming addresses are not guaranteed ASCII). |
| F7 | The worker writes a `core_job_runs` row for a scheduled run only when the job has work: each job has a function `has_work(session) -> bool`, implemented in the worker (API §23.1), which the worker calls **before** inserting the run row; `False` → no row and no run. Manual runs always have a row (inserted by the API). The scheduler's `has_work()` is always true, so it is recorded every run. |

---

## 1. Goal

A database and core services that make wrong data hard to store (MySQL enforces types, checks, uniqueness and
same-airport links), keep bank and personal data encrypted, keep the change history impossible to alter, and give
every module one tested set of tools. Everything is verified against a real MySQL 8.

**Out of scope here:** HTTP endpoints, the worker loop and its jobs' business logic, email parsing, bank providers,
screens, the Excel import logic (the API PRD builds these). Node is never changed.

---

## 2. Dependencies

Add with uv (exact commands):

```sh
uv add "sqlalchemy>=2.0.36,<2.1" "pymysql>=1.1.1" "alembic>=1.14" "uuid-utils>=0.10" "tzdata>=2024.2" "cryptography>=43" "boto3>=1.35"
uv add --dev "pytest-mock>=3.14"
```

Add console scripts to `pyproject.toml`:

```toml
[project.scripts]
pyservices = "pyservices.core.cli:main"
pyservices-worker = "pyservices.worker:main"   # the worker module is built by the API PRD; leave the entry now
```

Add a pytest marker in `[tool.pytest.ini_options]`: `markers = ["db: needs the local MySQL test database"]`.

In `[tool.ruff]` set `extend-exclude = [".venv", "out", "docs"]` (B18): ruff also formats Python blocks inside
Markdown, and the PRDs are specifications whose code and DDL are copied character for character — they are never
reformatted.

v2.2.3 (B19, built in phase 3): `uv add "fastapi>=0.121.1"` — the first release whose `Depends(scope="function")`
works for a dependency without parameters such as `get_session` (`DbSession`, §10.1).

---

## 3. Configuration (`.env` keys)

Add these fields to `pyservices/core/config.py` (`Settings`, pydantic-settings) and to `.env.example` **without
values** (comments as shown). Never log any of them.

| Key | Type / format | Needed for | Meaning |
|---|---|---|---|
| `DATABASE_URL` | `mysql+pymysql://pyservices_app:<pw>@<host>:3306/pyservices?charset=utf8mb4` | yes | App user (no DDL) |
| `MIGRATION_DATABASE_URL` | same form, user `pyservices_migrator` | for migrations | Used only by Alembic |
| `TEST_DATABASE_URL` | same form, user `pyservices_test`, database `pyservices_test` | tests | Local test database |
| `NODE_DB_NAME` | `^[A-Za-z0-9_]{1,64}$` | yes | Node's database name (validated by that regex) |
| `TEST_NODE_DB_NAME` | same regex | tests | Stand-in Node database for tests, default `pyservices_test_node` |
| `ACCESS_TOKEN_SECRET` | string | yes | Node's access-token secret (HS256) |
| `ENCRYPTION_KEYS` | `id:key[,id:key…]`, id `^[a-z0-9]{1,20}$`, key = Fernet key | yes | **First entry is the current key** (encrypts); all entries decrypt |
| `HMAC_KEYS` | `id:base64[,…]`, id `^[a-z0-9]{1,20}$` (same rule as `ENCRYPTION_KEYS`; fits `hmac_key_id VARCHAR(20)`), each entry split at its **first** `:` (base64 never contains `:`), ≥ 32 decoded bytes each | yes | First entry is current |
| `STORAGE_BACKEND` | `local` · `s3` | yes | Default `local` |
| `STORAGE_LOCAL_DIR` | path | local | Default `out/storage` (relative to the PyServices folder) |
| `S3_BUCKET` | string | s3 | |
| `S3_PREFIX` | string | s3 | Default `pyservices` |
| `AWS_REGION` | string | s3 | Credentials come from the standard AWS environment / instance role: PyServices' **own** IAM user (or role), allowed only on `S3_BUCKET` / `S3_PREFIX` (`pyservices/…`), never Node's credentials or its `uploads/` prefix. Objects are stored with S3 server-side encryption (SSE-S3, `ServerSideEncryption="AES256"`, §10.11) on top of the application encryption |
| `ZOHO_FORMS_WEBHOOK_SECRET` | ≥ 32 printable ASCII characters, no spaces | Zoho Forms | The `X-Zoho-Secret` header of the Zoho webhook (B73, API §21a.1); not set = the webhook answers 404 |
| `TZ` | must be `UTC` in deployment | — | Documented in `.env.example` as a comment only |

All keys are **optional in `Settings`** (default `None`, or the default shown), so code and tests that do not use
them run without them (B16; the existing tests build `Settings(_env_file=None, …)` without these keys and must keep
passing). "yes" in the table means the running API/worker needs the key. When a key is present its format is validated
at start-up (raise `ValueError` with the key name only, never the value): malformed `ENCRYPTION_KEYS` / `HMAC_KEYS`,
duplicate key ids, invalid `NODE_DB_NAME`.

**No value in any error (B18):** `DATABASE_URL`, `MIGRATION_DATABASE_URL`, `TEST_DATABASE_URL`, `ACCESS_TOKEN_SECRET`,
`ENCRYPTION_KEYS` and `HMAC_KEYS` are `pydantic.SecretStr | None` fields (pydantic shows `**********` for them); the other
keys are plain `str | None` (or the default shown). Settings fields have **no** format validators — pydantic's
`ValidationError` would print the input. The format rules above live in one plain function in `core/config.py`:

```python
def check_settings(settings: Settings) -> None
    # raises ValueError(f"{KEY} is malformed") (key name only, `from None` so no cause carries the value);
    # called at API start-up (lifespan) and worker start-up; Crypto/Hmac.from_settings and NodeAdminDirectory
    # apply the same checks to the key they use
```

Code reads secrets with `.get_secret_value()` only where it needs them, never in logs or messages. A component that needs a missing key raises `ConfigMissing(key)` (§10.14)
when it is first used: `get_engine` (`DATABASE_URL`), `Crypto.from_settings` (`ENCRYPTION_KEYS`), `Hmac.from_settings`
(`HMAC_KEYS`), `NodeAdminDirectory` (`NODE_DB_NAME`), auth (`ACCESS_TOKEN_SECRET`, API §3.2). The API still starts
without them (its health check then reports `fail`, API §5.1); `pyservices-worker` refuses to start (exit code 2, key
names only) without `DATABASE_URL`, `NODE_DB_NAME`, `ENCRYPTION_KEYS` and `HMAC_KEYS`.

Generate keys (document in `.env.example` comments):
`python -c "from cryptography.fernet import Fernet; print('k1:' + Fernet.generate_key().decode())"` and
`python -c "import os,base64; print('h1:' + base64.b64encode(os.urandom(32)).decode())"`.

---

## 4. File layout (create exactly these)

```
alembic.ini                                  # script_location = migrations; no URL inside (env.py sets it)
migrations/env.py                            # uses MIGRATION_DATABASE_URL (or -x url=… for tests); version_table = alembic_version_pyservices; lock_wait_timeout 30 s (§6)
migrations/script.py.mako
migrations/versions/.gitkeep                 # empty placeholder so the folder exists in git (phase 1); removed in phase 2
migrations/versions/0001_initial.py          # §7–§9 verbatim, statement by statement
migrations/versions/0002_view_grantable.py   # B44: drops the two view CHECKs (v2.3.4)
pyservices/core/db.py                        # engine, sessions, job connection          (§10.1)
pyservices/core/ids.py                       # new_id()                                    (§10.2)
pyservices/core/clock.py                     # UTC/IST helpers                             (§10.3)
pyservices/core/crypto.py                    # Fernet, limits, HMAC                         (§10.4)
pyservices/core/masking.py                   # display masks                               (§10.5)
pyservices/core/history.py                   # change-history service                      (§10.6)
pyservices/core/locking.py                   # lock_version helper                          (§10.7)
pyservices/core/settings_registry.py         # setting definitions + service               (§10.8)
pyservices/core/permissions.py               # permission definitions + resolution         (§10.9)
pyservices/core/node_admins.py               # Node Admins lookup                          (§10.10)
pyservices/core/storage.py                   # encrypted file storage                       (§10.11)
pyservices/core/jobs.py                      # job runner with GET_LOCK                     (§10.12)
pyservices/core/cli.py                       # `pyservices superadmins …`                   (§10.13)
pyservices/core/exceptions.py                # domain exceptions                            (§10.14)
pyservices/core/models/__init__.py           # Base + naming convention                     (§6)
pyservices/core/models/core.py               # the 11 core_* models
pyservices/modules/onboarding/models.py      # the 16 onboarding_* models
pyservices/modules/onboarding/settings_defs.py     # onboarding setting catalogue          (§11)
pyservices/modules/onboarding/permission_defs.py   # onboarding permission catalogue       (§12)
pyservices/modules/onboarding/sensitive.py         # sensitive history fields              (§10.6)
tests/db/__init__.py                          # empty: tests/db/test_cli.py vs tests/modules/onboarding/test_cli.py
tests/db/conftest.py                          # test database fixtures                       (§14)
tests/db/test_schema.py, test_triggers.py, test_crypto.py, test_history.py, test_settings.py,
tests/db/test_permissions.py, test_node_admins.py, test_jobs.py, test_storage.py, test_cli.py
tests/test_config.py                          # optional keys, ConfigMissing (no database needed)          (§3)
tests/test_clock.py                           # clock helpers (no database needed)                         (§10.3)
```

---

## 5. Server set-up SQL (run once as a MySQL administrator)

Production / shared server (names fixed; passwords chosen by the operator):

```sql
CREATE DATABASE pyservices CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'pyservices_migrator'@'%' IDENTIFIED BY '<strong password>';
CREATE USER 'pyservices_app'@'%'      IDENTIFIED BY '<strong password>';
GRANT ALL PRIVILEGES ON pyservices.* TO 'pyservices_migrator'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON pyservices.* TO 'pyservices_app'@'%';
-- Node login lookup: these six columns of Node's Admins table and nothing else.
GRANT SELECT (userId, firstName, lastName, email, role, deletedAt) ON `<NODE_DB_NAME>`.`Admins` TO 'pyservices_app'@'%';
-- Only if binary logging is on and the migrator lacks SUPER (server-wide; agree with the server owner first):
-- SET GLOBAL log_bin_trust_function_creators = 1;
```

Replace `'%'` with the application host where known. `GET_LOCK` needs no grant.

**MySQL version (B15):** production targets **MySQL 8.4 LTS** (8.0 reached end of life in April 2026). The test
container uses `mysql:8.4`; a developer's existing local 8.0 (8.0.16 or later) is accepted for development. 8.4 uses
`caching_sha2_password` by default; PyMySQL supports it through the `cryptography` package (already a dependency, §2).
Nothing in this PRD depends on 8.0-only behaviour.

Local test database (developer machine or Docker):

```sh
docker run -d --name pyservices-mysql-test -p 3307:3306 -e MYSQL_ROOT_PASSWORD=<pw> mysql:8.4 --log-bin-trust-function-creators=1
```

```sql
CREATE DATABASE pyservices_test      CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE pyservices_test_node CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'pyservices_test'@'%' IDENTIFIED BY '<pw>';
GRANT ALL PRIVILEGES ON pyservices_test.*      TO 'pyservices_test'@'%';
GRANT ALL PRIVILEGES ON pyservices_test_node.* TO 'pyservices_test'@'%';
```

---

## 6. Conventions and the SQLAlchemy base

| Item | Rule |
|---|---|
| Id | `CHAR(36) CHARACTER SET ascii COLLATE ascii_bin`, UUIDv7 string (lowercase, hyphenated) from `core.ids.new_id()`. Every referencing column has exactly the same type. |
| Text | Table default `utf8mb4` / `utf8mb4_0900_ai_ci`. |
| Codes | `VARCHAR(n) CHARACTER SET ascii COLLATE ascii_bin`, constrained with `CHECK (col IN (…))`. Never `ENUM`. |
| Empty | No value = `NULL`. The application converts `''` and whitespace-only strings to `NULL` before writing. |
| Time | `DATETIME(6)`, UTC. Python values are timezone-aware UTC `datetime`; the model layer strips/attaches `tzinfo=UTC` (custom `UtcDateTime` `TypeDecorator`). Naive datetimes raise `ValueError`. |
| Boolean | `BOOLEAN` (`TINYINT(1)`). |
| Hash | `BINARY(32)`. |
| Encrypted | Raw Fernet token bytes in `VARBINARY(n)` / `MEDIUMBLOB`; the row's `enc_key_id` names the key. |
| FKs | No `ON DELETE` / `ON UPDATE` clause (MySQL default = RESTRICT). |
| Engine | Every table: `ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci`. |

**Soft delete** (D9) only for `onboarding_airports` (restore only: the ICAO stays unique across deleted rows; adding an
ICAO that belongs to a deleted airport offers "restore" instead, so its history stays in one place) and
`onboarding_recipients` (unique among live rows via `alive_marker`; a deleted address can be added again). No other
table has soft delete: configuration and 1:1 rows are updated in place (with history); other records end by status
(cycle `cancelled`, answer set `rejected`, email `discarded`, import `cancelled`), never by deletion. The only physical
`DELETE`s: setting / permission rows on reset or override removal (history `removed`), the contacts of a
`needs_review` answer set replaced during review, and `core_change_set_ips` / `core_job_runs` rows removed by the
retention job.

**Constraint names** are given explicitly in the DDL (§7–§9). Prefixes: `uq_` unique, `ix_` index, `ck_` check,
`fk_` foreign key; all ≤ 64 characters. The models must declare the same names
(`UniqueConstraint(..., name=…)`, `Index(...)`, `CheckConstraint(..., name=…)`, `ForeignKeyConstraint(..., name=…)`).

`pyservices/core/models/__init__.py`:

```python
from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}

class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
```

The convention is a fallback only; every constraint in this PRD has an explicit name. Explicit names pass the `ix`,
`uq`, `fk` and `pk` templates unchanged, but the `ck` template contains `%(constraint_name)s` and would wrap an
explicit name (`ck_<table>_ck_…`), so CHECK names go through `conv()`: helper `Check(sql, name)` in
`core/models/__init__.py` (B19). Import
`pyservices.core.models.core` and `pyservices.modules.onboarding.models` in `migrations/env.py` so
`target_metadata = Base.metadata` sees all 29 tables (27 of `0001`, one of `0004`, one of `0007`).

**Models mirror the DDL exactly** (same columns, types, nullability, server defaults, generated columns via
`Computed("…", persisted=True)`). Generated columns are never written by the application.

**Migration `0001_initial`** executes §7, §8, §9 and §9.1 statement by statement with `op.execute(...)` in the
order given. `downgrade()` drops the triggers, then the circular foreign keys (§9), then the tables in reverse order.
The DDL below is authoritative; models are checked against it by `tests/db/test_schema.py` (§14).

**Every migration run (B19):** `migrations/env.py` executes `SET SESSION lock_wait_timeout = 30` before the
migrations (online and offline). A DDL statement that waits for another transaction's metadata lock blocks every new
query on that table while it waits (MySQL's default wait is a year); with the setting it fails after 30 s instead
(error 1205), and the migration is run again when the table is free. MySQL commits each DDL statement at once, so a
migration that fails part-way leaves what it already created: see §16 for recovery.

Standard columns: tables marked **[std]** carry `created_at`, `created_by`, `updated_at`, `updated_by`,
`lock_version`; airports and recipients also `deleted_at`, `deleted_by`. Insert-only tables carry `created_at` only.
`*_by` columns hold the Node `Admins.userId`, `NULL` for system actions.

**Timestamps from the application clock (B16):** the models set `created_at` on insert and `updated_at` on every update
from `clock.utcnow()` (`default=` / `onupdate=` on the mapped columns), so rules that read them follow the patched clock
in tests; the DDL defaults stay only as a fallback (an explicitly written value wins over `ON UPDATE
CURRENT_TIMESTAMP(6)`).

**The DDL in §7–§9 was executed and verified on MySQL 8.0.46** (27 tables, 6 triggers, 54 constraint checks passed;
v2.2's composite `fk_oas_based_on` re-verified there, including the refusal of another airport's set). Phase 3 runs it
again on `mysql:8.4` in the test container (B15). Copy it verbatim into the migration.

## 7. DDL — core tables (create in this order)

### 7.1 `core_settings`

```sql
CREATE TABLE core_settings (
  id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  module        VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  setting_key   VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  value         JSON         NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_settings_module_key (module, setting_key)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One row per changed setting; **a missing row means the code default applies** (§11). `value` is the JSON value validated by the setting definition before saving. Secrets are never stored here.
- Writes go through `SettingsService` (§10.8) only; every change is recorded in the history (`source='settings'`).

### 7.2 `core_permission_defaults`

```sql
CREATE TABLE core_permission_defaults (
  id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  module          VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  permission_key  VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  allowed         BOOLEAN      NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_permission_defaults_module_key (module, permission_key)
  -- ck_cpd_view_always_on: created by 0001_initial, dropped by 0002_view_grantable (B44)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Overrides the code default of a permission for **all** admins of the module. `permission_key` is the full key (`onboarding.bank.reveal`). Written only by confirmed superadmins (capability `permissions.manage`) through `PermissionService.set_defaults` (§10.9; endpoint API §16), each change recorded with `source='permissions'`. Per-admin overrides (§7.3) likewise, through `set_overrides`.

### 7.3 `core_admin_permissions`

```sql
CREATE TABLE core_admin_permissions (
  id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  module          VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  admin_user_id   VARCHAR(255) NOT NULL,
  permission_key  VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin   NOT NULL,
  allowed         BOOLEAN      NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_admin_permissions_module_user_key (module, admin_user_id, permission_key),
  KEY ix_core_admin_permissions_user (admin_user_id)
  -- ck_cap_view_always_on: created by 0001_initial, dropped by 0002_view_grantable (B44)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Per-admin override. `allowed = false` removes a permission even if the default allows it. Removing an override deletes the row (history records `removed`). Resolution order: admin row → default row → code default (§10.9).

### 7.4 `core_change_sets`

```sql
CREATE TABLE core_change_sets (
  id                        CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  module                    VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  occurred_at               DATETIME(6)   NOT NULL,
  actor_type                VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  actor_user_id             VARCHAR(255)  NULL,
  actor_name                VARCHAR(255)  NULL,
  actor_email               VARCHAR(254)  NULL,
  actor_role                VARCHAR(20)   NULL,
  source                    VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  reason                    VARCHAR(2000) NULL,
  timeline_type             VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  timeline_id               CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  related_type              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  related_id                CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  restore_of_change_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  created_at                DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_core_change_sets_timeline (timeline_type, timeline_id, occurred_at),
  KEY ix_core_change_sets_module_occurred (module, occurred_at),
  KEY ix_core_change_sets_actor (actor_user_id),
  KEY ix_core_change_sets_source (source),
  KEY ix_core_change_sets_related (related_type, related_id),
  CONSTRAINT fk_ccs_restore_of FOREIGN KEY (restore_of_change_set_id) REFERENCES core_change_sets (id),
  CONSTRAINT ck_ccs_actor_type CHECK (actor_type IN ('admin','system','airport')),
  CONSTRAINT ck_ccs_admin_has_user CHECK (actor_type <> 'admin' OR actor_user_id IS NOT NULL),
  CONSTRAINT ck_ccs_source CHECK (source IN ('admin_edit','review_confirmed','review_rejected','airport_submission','settings','permissions','superadmins','system','excel_import','restore','access')),
  CONSTRAINT ck_ccs_restore_reason CHECK (source <> 'restore' OR (reason IS NOT NULL AND restore_of_change_set_id IS NOT NULL)),
  CONSTRAINT ck_ccs_timeline_pair CHECK ((timeline_type IS NULL) = (timeline_id IS NULL)),
  CONSTRAINT ck_ccs_related_pair CHECK ((related_type IS NULL) = (related_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One "commit" of the history. **Insert-only and immutable** (triggers §9.1). Written only by `ChangeRecorder` (§10.6).
- `actor_*` columns are a snapshot taken at write time (from the Node lookup) for `actor_type='admin'`; `system` actors carry only `actor_name` (`system`, `cli`). `actor_type='airport'` is used for submissions from airports: `actor_user_id`, `actor_name` and `actor_email` are **always NULL** (no airport staff personal data in immutable columns; `ChangeRecorder` raises otherwise, §10.6 rule 8). Such change sets have `related = ('answer_set', <set id>)`; screens label them from `source` + the related set's `channel` ("Airport reply" for `email_reply`, "Airport web form" for `hosted_form`; API §4.8); the sender's address is read from the related row (`onboarding_answer_sets.submitted_by_email`, `onboarding_inbound_emails.from_address`), which are ordinary, erasable rows.
- `timeline_type`/`timeline_id`: the main record, always `('airport', <airport id>)` for anything belonging to an airport (recipients, mailing, cycles, emails, answer sets, replies) — **exception:** the Excel import change set, which touches many airports, has timeline NULL. The airport timeline therefore shows change sets whose timeline is the airport **or** that contain field changes of that airport, its recipients or its mailing row (API F13), so one import change set appears on every airport it touched. `related_type`/`related_id`: the cause (`answer_set`, `inbound_email`, `import`, `email`, `bank_validation`).

### 7.5 `core_change_set_ips`

```sql
CREATE TABLE core_change_set_ips (
  change_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  ip_address     VARCHAR(45) CHARACTER SET ascii    NOT NULL,
  delete_after   DATETIME(6)  NOT NULL,
  created_at     DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (change_set_id),
  KEY ix_core_change_set_ips_delete_after (delete_after),
  CONSTRAINT fk_ccsip_change_set FOREIGN KEY (change_set_id) REFERENCES core_change_sets (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Written only when setting `privacy.record_ip` is `true`. `delete_after = occurred_at + privacy.ip_retention_days`. Rows are **deleted** by the retention job (this table has no trigger).

### 7.6 `core_field_changes`

```sql
CREATE TABLE core_field_changes (
  id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  change_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  entity_type    VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  entity_id      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  entity_label   VARCHAR(255)  NULL,
  field          VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin    NULL,
  action         VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  old_value      JSON          NULL,
  new_value      JSON          NULL,
  is_sensitive   BOOLEAN       NOT NULL DEFAULT FALSE,
  created_at     DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_core_field_changes_change_set (change_set_id),
  KEY ix_core_field_changes_entity (entity_type, entity_id),
  CONSTRAINT fk_cfc_change_set FOREIGN KEY (change_set_id) REFERENCES core_change_sets (id),
  CONSTRAINT ck_cfc_action CHECK (action IN ('added','changed','removed','viewed','exported')),
  CONSTRAINT ck_cfc_sensitive_no_values CHECK (is_sensitive = FALSE OR (old_value IS NULL AND new_value IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One "diff line". **Insert-only and immutable.** `old_value`/`new_value` hold the JSON value; **both are NULL when `is_sensitive`** (the values are then in `core_field_change_secrets`).
- `field` is the snake_case column name (or an answer-set path of §10.6 rule 7: `answers.<key>`, `contacts.<category>.<position>.<field>`, `bank.<purpose>.<position>.<field>`, `bank_status.<purpose>.<position>`, `extra_answers.<key>`); for `viewed` it names the revealed part (e.g. `account_number`, `body`, `download`) or is NULL; NULL for `exported` and whole-record `added_record` rows. `entity_label` never contains personal data (F5).

### 7.7 `core_field_change_secrets`

```sql
CREATE TABLE core_field_change_secrets (
  field_change_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NOT NULL,
  old_value_enc    VARBINARY(1536)  NULL,
  new_value_enc    VARBINARY(1536)  NULL,
  enc_key_id       VARCHAR(20) CHARACTER SET ascii        NOT NULL,
  created_at       DATETIME(6)      NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (field_change_id),
  KEY ix_core_field_change_secrets_key (enc_key_id),
  CONSTRAINT fk_cfcs_field_change FOREIGN KEY (field_change_id) REFERENCES core_field_changes (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Encrypted old/new values of sensitive field changes, each the Fernet token of the JSON-encoded value (≤ 1024 bytes; string values are shortened by characters before encoding, DB §10.6 rule 4). Rows can be re-encrypted (UPDATE of the value columns and `enc_key_id`) but never deleted or re-pointed.

### 7.8 `core_files`

```sql
CREATE TABLE core_files (
  id                  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  module              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  purpose             VARCHAR(30) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  storage_backend     VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  storage_key         VARCHAR(500) CHARACTER SET ascii    NOT NULL,
  original_filename   VARCHAR(255)  NOT NULL,
  content_type        VARCHAR(100) CHARACTER SET ascii    NOT NULL,
  size_bytes          INT           NOT NULL,
  sha256              BINARY(32)    NOT NULL,
  enc_key_id          VARCHAR(20) CHARACTER SET ascii     NOT NULL,
  scan_status         VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL DEFAULT 'not_scanned',
  scanned_at          DATETIME(6)   NULL,
  delete_after        DATETIME(6)   NULL,
  content_deleted_at  DATETIME(6)   NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_files_storage_key (storage_key),
  KEY ix_core_files_sha256 (sha256),
  KEY ix_core_files_retention (delete_after, content_deleted_at),
  KEY ix_core_files_key (enc_key_id),
  CONSTRAINT ck_cf_purpose CHECK (purpose IN ('attachment','raw_email','excel_import')),
  CONSTRAINT ck_cf_backend CHECK (storage_backend IN ('local','s3')),
  CONSTRAINT ck_cf_scan_status CHECK (scan_status IN ('not_scanned','clean','infected','error')),
  CONSTRAINT ck_cf_size CHECK (size_bytes >= 0 AND size_bytes <= (CASE purpose WHEN 'raw_email' THEN 26214400 ELSE 5242880 END))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Every stored file; **all are encrypted** before storage. `size_bytes` and `sha256` are of the plaintext. `storage_key` layout: §10.11. Purpose limits enforced by `ck_cf_size`: attachments and Excel ≤ 5 MiB, raw emails ≤ 25 MiB.
- Retention: `delete_after` set → the retention job deletes the stored object and sets `content_deleted_at`; the row stays.

### 7.9 `core_ai_calls`

```sql
CREATE TABLE core_ai_calls (
  id                   CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  module               VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  purpose              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  related_type         VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NULL,
  related_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  provider             VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  model                VARCHAR(100)   NOT NULL,
  status               VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  input_tokens         INT            NULL,
  cached_input_tokens  INT            NULL,
  output_tokens        INT            NULL,
  estimated_cost_usd   DECIMAL(10,6)  NULL,
  price_snapshot       JSON           NULL,
  masked_values_count  SMALLINT       NULL,
  duration_ms          INT            NULL,
  error                VARCHAR(1000)  NULL,
  created_at           DATETIME(6)    NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_core_ai_calls_module_created (module, created_at),
  KEY ix_core_ai_calls_related (related_type, related_id),
  CONSTRAINT ck_cai_status CHECK (status IN ('success','error','skipped_budget')),
  CONSTRAINT ck_cai_provider CHECK (provider IN ('anthropic','openai'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One row per AI call (including calls skipped for budget). **Prompts and responses are never stored.** `error` never contains reply text.

### 7.10 `core_job_runs`

```sql
CREATE TABLE core_job_runs (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  module                VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  job                   VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  run_trigger           VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  requested_by          VARCHAR(255)   NULL,
  status                VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL DEFAULT 'queued',
  queued_manual_marker  TINYINT        GENERATED ALWAYS AS (IF(run_trigger = 'manual' AND status = 'queued', 1, NULL)) STORED,
  started_at            DATETIME(6)    NULL,
  finished_at           DATETIME(6)    NULL,
  summary               JSON           NULL,
  error                 VARCHAR(1000)  NULL,
  created_at            DATETIME(6)    NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_job_runs_one_queued_manual (module, job, queued_manual_marker),
  KEY ix_core_job_runs_module_job_created (module, job, created_at),
  KEY ix_core_job_runs_status (status),
  CONSTRAINT ck_cjr_job CHECK (job IN ('scheduler','sender','inbox_reader','bank_validation','retention_cleanup','reencryption')),
  CONSTRAINT ck_cjr_trigger CHECK (run_trigger IN ('schedule','manual')),
  CONSTRAINT ck_cjr_status CHECK (status IN ('queued','running','succeeded','failed','skipped')),
  CONSTRAINT ck_cjr_manual_has_user CHECK (run_trigger <> 'manual' OR requested_by IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One row per job run. Scheduled runs are inserted by the worker with `status='running'`; manual runs are inserted by the API with `status='queued'` and picked up by the worker. At most one queued manual run per job (`uq_core_job_runs_one_queued_manual`). `summary` holds counts only; `error` never holds secrets, email content or bank data. Rows older than 180 days are deleted by the retention job.

### 7.11 `core_superadmins`

```sql
CREATE TABLE core_superadmins (
  id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  admin_user_id  VARCHAR(255)  NOT NULL,
  active         BOOLEAN       NOT NULL,
  reason         VARCHAR(500)  NOT NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_superadmins_user (admin_user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- A Node `superadmin` is a PyServices superadmin only with an `active = TRUE` row here. Rows are never deleted; revoking sets `active = FALSE`. First row via the CLI (§10.13).

---

## 8. DDL — onboarding tables (create in this order, after §7)

Order matters: `onboarding_imports` first (airports and recipients reference it), answer sets after emails and inbound emails. The four circular foreign keys are added afterwards (§9).

### 8.1 `onboarding_imports`

```sql
CREATE TABLE onboarding_imports (
  id                      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  file_id                 CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  sheet_format_version    VARCHAR(20) CHARACTER SET ascii      NOT NULL,
  status                  VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  uploaded_by_user_id     VARCHAR(255)   NULL,
  applied_by_user_id      VARCHAR(255)   NULL,
  cancelled_by_user_id    VARCHAR(255)   NULL,
  applied_at              DATETIME(6)    NULL,
  cancelled_at            DATETIME(6)    NULL,
  preview_fingerprint     BINARY(32)     NULL,
  rows_total              INT            NOT NULL DEFAULT 0,
  rows_added              INT            NOT NULL DEFAULT 0,
  rows_updated            INT            NOT NULL DEFAULT 0,
  rows_unchanged          INT            NOT NULL DEFAULT 0,
  rows_skipped            INT            NOT NULL DEFAULT 0,
  rows_conflicts          INT            NOT NULL DEFAULT 0,
  changes_sheet_imported  BOOLEAN        NOT NULL DEFAULT FALSE,
  change_set_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  error                   VARCHAR(1000)  NULL,
  open_marker             TINYINT        GENERATED ALWAYS AS (IF(status IN ('uploaded','preview_ready','applying'), 1, NULL)) STORED,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_imports_one_open (open_marker),
  KEY ix_onboarding_imports_created (created_at),
  CONSTRAINT fk_oim_file FOREIGN KEY (file_id) REFERENCES core_files (id),
  CONSTRAINT fk_oim_change_set FOREIGN KEY (change_set_id) REFERENCES core_change_sets (id),
  CONSTRAINT ck_oim_status CHECK (status IN ('uploaded','preview_ready','applying','applied','cancelled','failed'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One Excel upload. `open_marker` allows only one import in `uploaded` / `preview_ready` / `applying` at a time. `preview_fingerprint` = SHA-256 over the canonical JSON of all rows' `raw_values` plus the current values of the airports they touch and their `lock_version`; apply is refused when it no longer matches.

### 8.2 `onboarding_airports`

```sql
CREATE TABLE onboarding_airports (
  id                      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  icao_code               CHAR(4) CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  iata_code               CHAR(3) CHARACTER SET ascii COLLATE ascii_bin NULL,
  name                    VARCHAR(200)  NOT NULL,
  operator_name           VARCHAR(255)  NOT NULL,
  operator_type           VARCHAR(30) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  state                   VARCHAR(100)  NOT NULL,
  city                    VARCHAR(150)  NOT NULL,
  atc_satco_applicable    BOOLEAN       NOT NULL,
  email_contactable       BOOLEAN       NOT NULL,
  not_contactable_reason  VARCHAR(255)  NULL,
  is_active               BOOLEAN       NOT NULL DEFAULT TRUE,
  current_answer_set_id   CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  last_confirmed_at       DATETIME(6)   NULL,
  source                  VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  source_import_id        CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  deleted_at   DATETIME(6)  NULL,
  deleted_by   VARCHAR(255) NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_airports_icao (icao_code),
  UNIQUE KEY uq_onboarding_airports_iata (iata_code),
  KEY ix_onboarding_airports_state (state),
  KEY ix_onboarding_airports_operator_type (operator_type),
  KEY ix_onboarding_airports_active_contactable (is_active, email_contactable),
  KEY ix_onboarding_airports_current_set (current_answer_set_id, id),
  CONSTRAINT fk_oa_source_import FOREIGN KEY (source_import_id) REFERENCES onboarding_imports (id),
  CONSTRAINT ck_oa_icao CHECK (REGEXP_LIKE(icao_code, '^[A-Z]{4}$', 'c')),
  CONSTRAINT ck_oa_iata CHECK (iata_code IS NULL OR REGEXP_LIKE(iata_code, '^[A-Z]{3}$', 'c')),
  CONSTRAINT ck_oa_operator_type CHECK (operator_type IN ('aai','private','state_govt','psu','defence','civil_defence_joint','other')),
  CONSTRAINT ck_oa_source CHECK (source IN ('excel_import','manual')),
  CONSTRAINT ck_oa_not_contactable_reason CHECK (email_contactable = TRUE OR not_contactable_reason IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- `icao_code` unique **including deleted rows** (restore only; never re-created). `iata_code` unique when set; set once, then fixed (API rule). `atc_satco_applicable` defaults from `operator_type` (`defence`, `civil_defence_joint` → TRUE, else FALSE) when not given. IATA uniqueness includes deleted airports.
- `current_answer_set_id` = the confirmed answer set that is the airport's current data (composite FK §9 keeps it on the same airport). Soft delete via `deleted_at`.
- **Operator-type mapping** used by the import, on the trimmed `Name of Airport Operator` text. Tokens match **case-insensitively as whole words**, never as substrings: "contains `T`" = `T` occurs with no letter or digit directly before or after it (`re.search(r"(?<![A-Za-z0-9])" + re.escape(T) + r"(?![A-Za-z0-9])", text, re.IGNORECASE)`), so `HAL` does not match `Bhalla`, `State` not `Statesman`, `AAI` not `KAAI`, `SAIL` not `GUJSAIL`; "starts with `T`" = the same whole-word match at position 0. Token lists (identical in API §19.2 step 5):
  - JOINT_DEFENCE = `IAF`, `Air Force`, `Navy`, `INS`, `Coast Guard`
  - DEFENCE = JOINT_DEFENCE + `Army`, `Defence`
  - AAI = `AAI`, `Airports Authority`
  - STATE = `Govt`, `Government`, `MADC`, `GUJSAIL`, `KSIIDC`, `PSCA`, `APADCL`, `State`
  - PSU = `SAIL`, `HAL`, `NLC`, `BPCL`, `ONGC`, `Limited (PSU)`
  - PRIVATE = `Ltd`, `Limited`, `Private`, `GMR`, `Adani`, `BIAL`, `CIAL`, `Tata`, `MIAL`, `DIAL`, `HIAL`

  Rules, first match wins: (1) contains a JOINT_DEFENCE token **and** a civil token (a private/state operator = any AAI, STATE or PRIVATE token, anywhere in the text) → `civil_defence_joint`; (2) contains a DEFENCE token and no civil token → `defence`; (3) contains `Airports Authority of India` or the whole text is exactly `AAI` → `aai`; (4) starts with `Govt` / `Government`, or contains `MADC`, `GUJSAIL`, `KSIIDC`, `PSCA`, `APADCL` or `State` → `state_govt`; (5) contains a PSU token → `psu`; (6) contains a PRIVATE token → `private`; (7) else `other`. Rows mapped to `other` are shown in the import preview with a decidable operator type (any value of `ck_oa_operator_type`; left untouched = `other`; stored in the row's `diffs` as the `operator_type` entry, §8.16); see API §19.2 / §19.3.

### 8.3 `onboarding_airport_mailing`

```sql
CREATE TABLE onboarding_airport_mailing (
  id                      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  airport_id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  auto_mailing_enabled    BOOLEAN       NOT NULL,
  interval_days_override  SMALLINT      NULL,
  paused_until            DATETIME(6)   NULL,
  pause_code              VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  pause_reason            VARCHAR(255)  NULL,
  pause_source            VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  next_send_due_at        DATETIME(6)   NULL,
  next_send_kind          VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NULL,
  last_sent_at            DATETIME(6)   NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_airport_mailing_airport (airport_id),
  KEY ix_onboarding_airport_mailing_due (auto_mailing_enabled, next_send_due_at),
  CONSTRAINT fk_oam_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT ck_oam_interval CHECK (interval_days_override IS NULL OR interval_days_override BETWEEN 1 AND 730),
  CONSTRAINT ck_oam_pause_code CHECK (pause_code IS NULL OR pause_code IN ('admin','no_to_recipient','restored','no_response')),
  CONSTRAINT ck_oam_pause_source CHECK (pause_source IS NULL OR pause_source IN ('admin','system')),
  CONSTRAINT ck_oam_pause_until_needs_code CHECK (pause_code IS NOT NULL OR paused_until IS NULL),
  CONSTRAINT ck_oam_pause_code_source_pair CHECK ((pause_code IS NULL) = (pause_source IS NULL)),
  CONSTRAINT ck_oam_next_kind CHECK (next_send_kind IS NULL OR next_send_kind IN ('request','reminder')),
  CONSTRAINT ck_oam_next_pair CHECK ((next_send_due_at IS NULL) = (next_send_kind IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Exactly one row per airport, created with the airport. `auto_mailing_enabled` on creation: TRUE when the airport has a usable `to` recipient (§8.4), else FALSE; the Excel import additionally requires its `startMailing` choice (A31). **Paused** = `pause_code IS NOT NULL AND (paused_until IS NULL OR paused_until > now)`. A dated pause whose `paused_until` has passed is cleared by the scheduler (all four pause columns set to NULL). `pause_code` drives logic; `pause_reason` is display text only.
- Worker updates of `next_send_due_at`, `next_send_kind`, `last_sent_at` and pause clearing **do not** increment `lock_version` and are not recorded in the history, except the business events listed in §10.6.

### 8.4 `onboarding_recipients`

```sql
CREATE TABLE onboarding_recipients (
  id                     CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  airport_id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  name                   VARCHAR(150)  NULL,
  designation            VARCHAR(30) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  designation_other      VARCHAR(100)  NULL,
  email                  VARCHAR(254) CHARACTER SET ascii    NOT NULL,
  email_normalized       VARCHAR(254) CHARACTER SET ascii    GENERATED ALWAYS AS (LOWER(TRIM(email))) STORED NOT NULL,
  phone                  VARCHAR(20)   NULL,
  mail_role              VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  do_not_contact         BOOLEAN       NOT NULL DEFAULT FALSE,
  do_not_contact_reason  VARCHAR(255)  NULL,
  bounced_at             DATETIME(6)   NULL,
  bounce_reason          VARCHAR(500)  NULL,
  bounce_count           SMALLINT      NOT NULL DEFAULT 0,
  source                 VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  source_import_id       CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  source_inbound_email_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  deleted_at   DATETIME(6)  NULL,
  deleted_by   VARCHAR(255) NULL,
  alive_marker           TINYINT       GENERATED ALWAYS AS (IF(deleted_at IS NULL, 1, NULL)) STORED,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_recipients_live_email (airport_id, email_normalized, alive_marker),
  KEY ix_onboarding_recipients_email (email_normalized),
  KEY ix_onboarding_recipients_airport_role (airport_id, mail_role),
  KEY ix_onboarding_recipients_source_inbound (source_inbound_email_id),
  CONSTRAINT fk_orc_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_orc_source_import FOREIGN KEY (source_import_id) REFERENCES onboarding_imports (id),
  CONSTRAINT ck_orc_designation CHECK (designation IN ('apd','terminal_manager','other')),
  CONSTRAINT ck_orc_designation_other CHECK (designation <> 'other' OR designation_other IS NOT NULL),
  CONSTRAINT ck_orc_mail_role CHECK (mail_role IN ('to','cc','none')),
  CONSTRAINT ck_orc_dnc_reason CHECK (do_not_contact = FALSE OR do_not_contact_reason IS NOT NULL),
  CONSTRAINT ck_orc_source CHECK (source IN ('excel_import','manual','forwarded')),
  CONSTRAINT ck_orc_forwarded_inbound CHECK (source <> 'forwarded' OR source_inbound_email_id IS NOT NULL),
  CONSTRAINT ck_orc_bounce_count CHECK (bounce_count >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- `email` is fixed after insert (a new address = a new recipient). Unique among **live** rows per airport (`alive_marker`). The column is ASCII: the application rejects a non-ASCII address before writing (admin input → 422; the Excel import treats it as not a valid address). **Usable** = `deleted_at IS NULL AND do_not_contact = FALSE AND mail_role <> 'none' AND bounced_at IS NULL`. Default `mail_role`: `apd` → `to`, others → `cc`.
- B66: `forwarded` = added from a forward request (API §23.4.4): designation `other` ("Forwarded contact"), `mail_role` `cc`, no name; `source_inbound_email_id` = that request (foreign key in §9).

### 8.5 `onboarding_cycles`

```sql
CREATE TABLE onboarding_cycles (
  id                     CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  airport_id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  cycle_number           SMALLINT      NOT NULL,
  purpose                VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  status                 VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  started_at             DATETIME(6)   NOT NULL,
  closed_at              DATETIME(6)   NULL,
  reminders_sent         SMALLINT      NOT NULL DEFAULT 0,
  last_reminder_at       DATETIME(6)   NULL,
  closing_answer_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  cancel_reason          VARCHAR(255)  NULL,
  open_marker            TINYINT       GENERATED ALWAYS AS (IF(status IN ('awaiting_answer','answer_received'), 1, NULL)) STORED,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_cycles_id_airport (id, airport_id),
  UNIQUE KEY uq_onboarding_cycles_airport_number (airport_id, cycle_number),
  UNIQUE KEY uq_onboarding_cycles_one_open (airport_id, open_marker),
  KEY ix_onboarding_cycles_closing_set (closing_answer_set_id, airport_id),
  CONSTRAINT fk_ocy_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT ck_ocy_number CHECK (cycle_number >= 1),
  CONSTRAINT ck_ocy_purpose CHECK (purpose IN ('first_request','revalidation')),
  CONSTRAINT ck_ocy_status CHECK (status IN ('awaiting_answer','answer_received','closed','no_response','cancelled')),
  CONSTRAINT ck_ocy_cancel_reason CHECK (status <> 'cancelled' OR cancel_reason IS NOT NULL),
  CONSTRAINT ck_ocy_closed_at CHECK ((status IN ('awaiting_answer','answer_received')) = (closed_at IS NULL)),
  CONSTRAINT ck_ocy_reminders CHECK (reminders_sent >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One round of asking an airport. At most one open cycle (`awaiting_answer` or `answer_received`) per airport. `cycle_number` = previous max + 1 per airport. `closed_at` is set exactly when the status leaves the open states (`ck_ocy_closed_at`); a rejected review moves `answer_received` back to `awaiting_answer` and clears nothing else.
- Rules: reminders stop while `answer_received`; confirming an answer set closes the airport's open cycle (`closed`, `closing_answer_set_id`) and the next interval counts from the confirmation date (`mailing.cycle_anchor = 'confirmed'`); after `no_response` the next cycle starts `mailing.no_response_retry_days` after `closed_at`; after `cancelled` (only from `awaiting_answer`) one interval after the cancel date.

### 8.6 `onboarding_emails`

```sql
CREATE TABLE onboarding_emails (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  airport_id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  cycle_id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  answer_set_id         CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  kind                  VARCHAR(25) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  sequence_in_cycle     SMALLINT       NULL,
  triggered_by          VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  triggered_by_user_id  VARCHAR(255)   NULL,
  template_key          VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  template_version      VARCHAR(20) CHARACTER SET ascii      NOT NULL,
  render_context        JSON           NOT NULL,
  subject               VARCHAR(500)   NOT NULL,
  form_token_hash       BINARY(32)     NOT NULL,
  reply_token_hash      BINARY(32)     NOT NULL,
  link_expires_at       DATETIME(6)    NOT NULL,
  message_id            VARCHAR(255) CHARACTER SET ascii     NOT NULL,
  status                VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  approved_by_user_id   VARCHAR(255)   NULL,
  approved_at           DATETIME(6)    NULL,
  discarded_by_user_id  VARCHAR(255)   NULL,
  discarded_at          DATETIME(6)    NULL,
  discard_reason        VARCHAR(500)   NULL,
  queued_at             DATETIME(6)    NULL,
  sending_started_at    DATETIME(6)    NULL,
  sent_at               DATETIME(6)    NULL,
  failed_at             DATETIME(6)    NULL,
  attempt_count         SMALLINT       NOT NULL DEFAULT 0,
  last_error            VARCHAR(1000)  NULL,
  html_size_bytes       INT            NULL,
  settings_snapshot     JSON           NOT NULL,
  forward_recipient_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  forward_inbound_email_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin          NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_emails_id_airport (id, airport_id),
  UNIQUE KEY uq_onboarding_emails_message_id (message_id),
  UNIQUE KEY uq_onboarding_emails_form_token (form_token_hash),
  UNIQUE KEY uq_onboarding_emails_reply_token (reply_token_hash),
  KEY ix_onboarding_emails_status_queued (status, queued_at),
  KEY ix_onboarding_emails_sent (sent_at),
  KEY ix_onboarding_emails_airport_sent (airport_id, sent_at),
  KEY ix_onboarding_emails_cycle (cycle_id, airport_id),
  KEY ix_onboarding_emails_answer_set (answer_set_id, airport_id),
  KEY ix_onboarding_emails_forward_recipient (forward_recipient_id),
  KEY ix_onboarding_emails_forward_inbound (forward_inbound_email_id),
  CONSTRAINT fk_oe_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_oe_cycle FOREIGN KEY (cycle_id, airport_id) REFERENCES onboarding_cycles (id, airport_id),
  CONSTRAINT fk_oe_forward_recipient FOREIGN KEY (forward_recipient_id) REFERENCES onboarding_recipients (id),
  CONSTRAINT ck_oe_kind CHECK (kind IN ('request','reminder','bank_validation_notice','forward','answers_followup')),
  CONSTRAINT ck_oe_forward CHECK ((kind = 'forward') = (forward_recipient_id IS NOT NULL AND forward_inbound_email_id IS NOT NULL)),
  CONSTRAINT ck_oe_status CHECK (status IN ('awaiting_approval','queued','sending','sent','failed','unknown','discarded')),
  CONSTRAINT ck_oe_triggered_by CHECK (triggered_by IN ('system','admin')),
  CONSTRAINT ck_oe_admin_has_user CHECK (triggered_by <> 'admin' OR triggered_by_user_id IS NOT NULL),
  CONSTRAINT ck_oe_cycle_required CHECK (kind IN ('bank_validation_notice','answers_followup') OR cycle_id IS NOT NULL),
  CONSTRAINT ck_oe_notice_answer_set CHECK (kind NOT IN ('bank_validation_notice','answers_followup') OR answer_set_id IS NOT NULL),
  CONSTRAINT ck_oe_notice_only_status CHECK (status NOT IN ('awaiting_approval','discarded') OR kind IN ('bank_validation_notice','answers_followup')),
  CONSTRAINT ck_oe_discard_reason CHECK (status <> 'discarded' OR discard_reason IS NOT NULL),
  CONSTRAINT ck_oe_attempts CHECK (attempt_count >= 0)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Every email sent or drafted. `render_context` = the template values **without tokens, form URL or the `+onb-` address**. Keys (values: API §24.2): `request`/`reminder` → `questionnaireVersion`, `airportName`, `icaoCode`, `recipientName`, `cin`, `gstin`, `senderName`, `contactEmail`, `contactPhone`, `websiteUrl`; `bank_validation_notice` → `questionnaireVersion`, `airportName`, `icaoCode`, `recipientName`, `senderName`, `contactEmail`, `contactPhone`, `accounts` (list of `{bankAccountId, purpose, purposeLabel, position, problem, accountEnding, ifscMasked}`, masked values only); `questionnaireVersion` = `questions.CURRENT.QUESTIONNAIRE_VERSION` at queue time (both kinds). `settings_snapshot` = the settings in force when queued plus `ignoreWindow` (F4). Token hashes: F3. `message_id` = `<{uuid4 hex}@pyservices.simplyfly>` generated **once** when queued and never changed (B9), so a copy delivered by an attempt that ended `unknown` still matches replies and bounces.
- `link_expires_at`: the queue-time value is provisional (queue time + `mailing.link_validity_days`); the sender sets it again (send time + `mailing.link_validity_days`) at every send attempt, so the validity counts from the latest sending. The tokens themselves never change (F3).
- Rules: the daily / hourly limits count the **addresses** (`onboarding_email_recipients` rows) of emails in `sending`, `sent` or `unknown`; an `unknown` email is **never resent automatically** (an admin marks it sent or requeues it); bank validation notices are drafted by the system for the results in `bank_validation.notice_on` (default `invalid`, `name_mismatch`), wait in `awaiting_approval` and are queued only by a person with `onboarding.bank_notices.approve` (discard needs a reason); the rendered HTML is **not stored** (it contains live tokens) — "view sent email" re-renders `template_key` + `template_version` + `render_context` with tokens shown as `••••`; released template versions and questionnaire versions are never edited (a change adds a version).
- Status flow: `awaiting_approval` → (`queued` | `discarded`); `queued` → `sending` → (`sent` | `failed` | back to `queued` on a temporary error before the message data was sent | `unknown` when the message data may have been delivered — timeout or lost connection during or after it, B9); `queued` → `failed` (withdrawn); `sending` older than 10 minutes → `unknown`; `unknown` → `sent` (mark-sent) or `queued` (requeue); `failed` → `queued` (requeue); otherwise final.
- B75: `answers_followup` = a reviewer's follow-up on an airport's current confirmed answer set (API §11.10): no
  cycle, its answer set, drafted in `awaiting_approval` and queued by a person with `onboarding.answers.review`
  (discard needs a reason); `render_context` keys: API §24.2 (question keys, labels and problems, never values).
- B66: `forward` = the request sent to one colleague named in a forward request (API §23.4.4): a cycle email with `sequence_in_cycle` NULL (it is neither a request nor a reminder: it never counts toward reminders or blocks one), the request's template and subject, `recipientName` = the recipient's name or `Sir/Madam`; it goes to `forward_recipient_id` only.

### 8.7 `onboarding_email_recipients`

```sql
CREATE TABLE onboarding_email_recipients (
  id             CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  email_id       CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  recipient_id   CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  role           VARCHAR(5) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  email_address  VARCHAR(254) CHARACTER SET ascii    NOT NULL,
  bounced_at     DATETIME(6)   NULL,
  bounce_reason  VARCHAR(500)  NULL,
  created_at     DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_email_recipients_email_address (email_id, email_address),
  KEY ix_onboarding_email_recipients_recipient (recipient_id),
  CONSTRAINT fk_oer_email FOREIGN KEY (email_id) REFERENCES onboarding_emails (id),
  CONSTRAINT fk_oer_recipient FOREIGN KEY (recipient_id) REFERENCES onboarding_recipients (id),
  CONSTRAINT ck_oer_role CHECK (role IN ('to','cc'))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Exact To/CC addresses, written by the sender when it takes the email (insert-only; a requeue adds missing addresses with `INSERT IGNORE` semantics and never removes rows). Bounce columns updated by the inbox reader.

### 8.8 `onboarding_inbound_emails`

```sql
CREATE TABLE onboarding_inbound_emails (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  received_via          VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  mailbox               VARCHAR(254)   NULL,
  folder                VARCHAR(100)   NULL,
  imap_uidvalidity      BIGINT         NULL,
  imap_uid              BIGINT         NULL,
  provider_event_id     VARCHAR(255)   NULL,
  message_id            VARCHAR(255) CHARACTER SET ascii     NOT NULL,
  in_reply_to           VARCHAR(255) CHARACTER SET ascii     NULL,
  references_header     TEXT           NULL,
  kind                  VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  from_address          VARCHAR(254)   NOT NULL,
  from_name             VARCHAR(200)   NULL,
  from_normalized       VARCHAR(254)   GENERATED ALWAYS AS (LOWER(TRIM(from_address))) STORED NOT NULL,
  to_addresses          JSON           NOT NULL,
  cc_addresses          JSON           NULL,
  subject               VARCHAR(1000)  NULL,
  received_at           DATETIME(6)    NOT NULL,
  fetched_at            DATETIME(6)    NOT NULL,
  match_status          VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  matched_by            VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NULL,
  matched_by_user_id    VARCHAR(255)   NULL,
  matched_airport_id    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  matched_email_id      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  processing_status     VARCHAR(25) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  processing_error      VARCHAR(1000)  NULL,
  parse_method          VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin      NULL,
  rules_fields_found    SMALLINT       NULL,
  ai_call_id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  text_body_enc         MEDIUMBLOB     NULL,
  html_body_enc         MEDIUMBLOB     NULL,
  raw_file_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  skipped_attachments   JSON           NULL,
  enc_key_id            VARCHAR(20) CHARACTER SET ascii      NULL,
  content_delete_after  DATETIME(6)    NULL,
  content_deleted_at    DATETIME(6)    NULL,
  forward_result        JSON           NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_inbound_emails_imap (mailbox, folder, imap_uidvalidity, imap_uid),
  UNIQUE KEY uq_onboarding_inbound_emails_event (provider_event_id),
  UNIQUE KEY uq_onboarding_inbound_emails_message_id (message_id),
  KEY ix_onboarding_inbound_emails_match (match_status, received_at),
  KEY ix_onboarding_inbound_emails_processing (processing_status),
  KEY ix_onboarding_inbound_emails_from (from_normalized),
  KEY ix_onboarding_inbound_emails_retention (content_delete_after),
  KEY ix_onboarding_inbound_emails_airport (matched_airport_id, received_at),
  KEY ix_onboarding_inbound_emails_matched_email (matched_email_id, matched_airport_id),
  CONSTRAINT fk_oie_airport FOREIGN KEY (matched_airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_oie_email FOREIGN KEY (matched_email_id, matched_airport_id) REFERENCES onboarding_emails (id, airport_id),
  CONSTRAINT fk_oie_ai_call FOREIGN KEY (ai_call_id) REFERENCES core_ai_calls (id),
  CONSTRAINT fk_oie_raw_file FOREIGN KEY (raw_file_id) REFERENCES core_files (id),
  CONSTRAINT ck_oie_received_via CHECK (received_via IN ('imap','webhook')),
  CONSTRAINT ck_oie_kind CHECK (kind IN ('reply','auto_reply','bounce','other','forward_request')),
  CONSTRAINT ck_oie_match_status CHECK (match_status IN ('matched','unmatched','ambiguous','ignored')),
  CONSTRAINT ck_oie_matched_by CHECK (matched_by IS NULL OR matched_by IN ('token','in_reply_to','sender','admin')),
  CONSTRAINT ck_oie_matched_needs_airport CHECK (match_status <> 'matched' OR (matched_airport_id IS NOT NULL AND matched_by IS NOT NULL)),
  CONSTRAINT ck_oie_email_needs_airport CHECK (matched_email_id IS NULL OR matched_airport_id IS NOT NULL),
  CONSTRAINT ck_oie_admin_match_user CHECK (matched_by IS NULL OR matched_by <> 'admin' OR matched_by_user_id IS NOT NULL),
  CONSTRAINT ck_oie_processing CHECK (processing_status IN ('received','parsed','answer_set_created','failed','ignored')),
  CONSTRAINT ck_oie_parse_method CHECK (parse_method IS NULL OR parse_method IN ('rules','rules_ai')),
  CONSTRAINT ck_oie_body_key CHECK ((text_body_enc IS NULL AND html_body_enc IS NULL) OR enc_key_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Mail read from the mailbox: only **relevant** mail is stored — an address in To/Cc/Delivered-To/X-Original-To contains `+onb-`; or In-Reply-To/References contains a `message_id` of `onboarding_emails`; or it is a bounce (From local part `mailer-daemon`/`postmaster`, or `multipart/report; report-type=delivery-status`). All other mail is left untouched (read-only, never marked read; API §23.4) — including an airport's **fresh email that is not a reply** and carries neither the `+onb-` address nor our Message-ID: it is not stored and does not appear in PyServices; reviewers see it only in the mailbox (accepted, B10). `from_address`: a missing or unparseable `From` → `(missing)`; longer than 254 characters → cut to 254. `message_id` unique (dedupes across folders; when the header is missing, non-ASCII or longer than 255 characters, store `<missing-{uuid4 hex}@pyservices.local>`). `in_reply_to` non-ASCII or longer than 255 characters → NULL (`references_header` keeps the text). `from_name` longer than 200 characters → cut to 200. Bodies encrypted, plaintext ≤ 5 MiB each (longer bodies are cut and `processing_error` notes it).
- Matching order: token (`+onb-<token>` → `onboarding_emails.reply_token_hash`) → In-Reply-To / References → sender (`from_normalized` = a live recipient of exactly one live airport) → admin. Auto-replies (`kind='auto_reply'`) never create answer sets. Bounces that reference our Message-IDs set `bounced_at` / `bounce_reason` on the `onboarding_email_recipients` rows and on their `onboarding_recipients` (`bounce_count += 1`). The plaintext `+onb-` token in `to_addresses` is an **accepted risk** (it is not a link; a reply still needs review).
- Retention: `content_delete_after = received_at + 180 days`; the retention job sets the body columns to NULL, deletes the raw file content and sets `content_deleted_at`.
- B66: `forward_request` = a message to a `+onb-<token>-fwd` address; `forward_result` = `{refused: "forwarding_off"|"airport_not_mailable"|"no_open_cycle"|"no_address"|null, addresses: [{address, outcome: "forwarded"|"already_recipient"|"invalid"|"limit_reached", recipientId, emailId}]}` (API §23.4.4).

### 8.9 `onboarding_inbox_state`

```sql
CREATE TABLE onboarding_inbox_state (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  mailbox               VARCHAR(254)   NOT NULL,
  folder                VARCHAR(100)   NOT NULL,
  uidvalidity           BIGINT         NULL,
  last_seen_uid         BIGINT         NULL,
  last_checked_at       DATETIME(6)    NULL,
  last_success_at       DATETIME(6)    NULL,
  last_error            VARCHAR(1000)  NULL,
  consecutive_failures  SMALLINT       NOT NULL DEFAULT 0,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_inbox_state_mailbox_folder (mailbox, folder)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One row per mailbox and folder (`[Gmail]/All Mail`, `[Gmail]/Spam`), created by the inbox reader on first use with `uidvalidity` = the folder's current value and `last_seen_uid = NULL` (B10).
- `last_seen_uid = NULL` means "read the last 30 days" (API §23.4 step 3): on first use, and after a real `UIDVALIDITY` change (the stored value differs from a non-NULL stored one). Messages read twice are deduplicated by `message_id`.

### 8.10 `onboarding_answer_sets`

```sql
CREATE TABLE onboarding_answer_sets (
  id                        CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  airport_id                CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NOT NULL,
  cycle_id                  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  email_id                  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  inbound_email_id          CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  based_on_answer_set_id    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin             NULL,
  questionnaire_version     VARCHAR(20) CHARACTER SET ascii      NOT NULL,
  channel                   VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  parse_method              VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  status                    VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin      NOT NULL,
  version_number            INT            NULL,
  submitted_at              DATETIME(6)    NULL,
  submitted_by_email        VARCHAR(254)   NULL,
  raw_payload_enc           MEDIUMBLOB     NULL,
  raw_payload_delete_after  DATETIME(6)    NULL,
  raw_payload_deleted_at    DATETIME(6)    NULL,
  extra_answers             JSON           NULL,
  field_meta                JSON           NULL,
  reviewed_by_user_id       VARCHAR(255)   NULL,
  reviewed_at               DATETIME(6)    NULL,
  review_note               VARCHAR(2000)  NULL,
  enc_key_id                VARCHAR(20) CHARACTER SET ascii      NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_answer_sets_id_airport (id, airport_id),
  UNIQUE KEY uq_onboarding_answer_sets_airport_version (airport_id, version_number),
  KEY ix_onboarding_answer_sets_status_submitted (status, submitted_at),
  KEY ix_onboarding_answer_sets_airport_status (airport_id, status),
  KEY ix_onboarding_answer_sets_inbound (inbound_email_id),
  KEY ix_onboarding_answer_sets_cycle (cycle_id, airport_id),
  KEY ix_onboarding_answer_sets_email (email_id, airport_id),
  KEY ix_onboarding_answer_sets_raw_retention (raw_payload_delete_after),
  KEY ix_onboarding_answer_sets_based_on (based_on_answer_set_id, airport_id),
  CONSTRAINT fk_oas_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_oas_cycle FOREIGN KEY (cycle_id, airport_id) REFERENCES onboarding_cycles (id, airport_id),
  CONSTRAINT fk_oas_email FOREIGN KEY (email_id, airport_id) REFERENCES onboarding_emails (id, airport_id),
  CONSTRAINT fk_oas_inbound FOREIGN KEY (inbound_email_id) REFERENCES onboarding_inbound_emails (id),
  CONSTRAINT fk_oas_based_on FOREIGN KEY (based_on_answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT ck_oas_channel CHECK (channel IN ('hosted_form','email_reply','admin_edit','zoho_form')),
  CONSTRAINT ck_oas_parse_method CHECK (parse_method IN ('form','rules','rules_ai','manual')),
  CONSTRAINT ck_oas_channel_method CHECK ((channel = 'hosted_form' AND parse_method = 'form') OR (channel = 'email_reply' AND parse_method IN ('rules','rules_ai')) OR (channel = 'admin_edit' AND parse_method = 'manual') OR (channel = 'zoho_form' AND parse_method = 'form')),
  CONSTRAINT ck_oas_status CHECK (status IN ('needs_review','confirmed','rejected')),
  CONSTRAINT ck_oas_version_iff_confirmed CHECK ((status = 'confirmed') = (version_number IS NOT NULL)),
  CONSTRAINT ck_oas_reject_note CHECK (status <> 'rejected' OR review_note IS NOT NULL),
  CONSTRAINT ck_oas_payload_key CHECK (raw_payload_enc IS NULL OR enc_key_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One submission and its review. `version_number` is set **only** on confirmation and only confirmed sets have one. `inbound_email_id` is the only link between answer sets and replies. `based_on_answer_set_id` is on the same airport (composite `fk_oas_based_on`, B17). `inbound_email_id` is **not** tied by a foreign key to the reply's airport, because a person may move a reply to another airport after a confirmed set was created from it (API §14.5); the application checks instead that, when the set is created, the reply's `matched_airport_id` equals the set's `airport_id` (`create_answer_set` raises `ValueError` otherwise). Confirmed and rejected sets are locked (except the bank validation columns of their bank accounts and the raw-payload retention columns).
- **Lock order** for every transaction that changes an airport's data (B11): the airport row first (`SELECT … FROM onboarding_airports WHERE id = :airport FOR UPDATE`), then its cycle, then its emails, then its answer sets. API and worker follow it (API §3.6), so two actions on one airport are serialised and cannot deadlock each other.
- **Confirm transaction** (one transaction, `READ COMMITTED`, this lock order): `SELECT … FROM onboarding_airports WHERE id = :airport FOR UPDATE`; the set `FOR UPDATE` (re-check `needs_review` and `lock_version`); `SELECT MAX(version_number) FROM onboarding_answer_sets WHERE airport_id = :airport FOR UPDATE` → `version_number = MAX + 1` (1 for the first); status `confirmed`, reviewer; airport `current_answer_set_id`, `last_confirmed_at`; the airport's open cycle `closed` with `closing_answer_set_id`. Two reviewers confirming at once are serialised; the second sees the change (endpoint: API §11.5).
- **Late answers** (D14): a set may arrive for a cycle that is no longer open, or after a newer cycle started; it is reviewed normally, and confirming it closes the airport's open cycle (if any) and the next interval counts from that confirmation. A pending set overtaken by a newer confirmation stays `needs_review` and shows the "data changed since this arrived" warning (there is no `superseded` status).
- Reviewer corrections while `needs_review` are each recorded and set the field's `field_meta` source to `admin`. `admin_edit` sets are confirmed on save.
- **History of confirmations (B5):** confirming (`review_confirmed`) and saving an `admin_edit` set also record field-level differences between the confirmed set and the airport's previous current set (`changed` rows, §10.6 rule 7 paths; `added` rows when there was none), so the airport timeline reads field, old → new, who, when. The `added` rows written at submission stay as they are.
- `questionnaire_version` = `questions.CURRENT.QUESTIONNAIRE_VERSION` (`v3`) when the set is created. Questionnaires live one module per version (`questions/v<N>.py`); a released version is never edited or removed.
- `raw_payload_enc` = exactly what was received (form JSON, or the reply text used for parsing), encrypted; `raw_payload_delete_after = submitted_at + 180 days` for every channel. The retention job then sets `raw_payload_enc = NULL` and `raw_payload_deleted_at = now` (the set and its parsed answers stay). `field_meta` = `{"<questionKey or contacts.<category> or bank.<purpose>.<position>>": {"source": "form|rules|ai|admin|carried", "confidence": "high|low"}}`. `carried` (B13) = an email reply did not answer this part, so the value was copied from the airport's current set when the set was created (API §23.5); the reviewer sees which parts came from the reply. `extra_answers` never contains bank data.
- B73 (`0004`): channel `zoho_form` (parse method `form`) = an answer from the Zoho Forms questionnaire (API §21a);
  `0001` created the two CHECKs without it. Its `raw_payload_enc` is the delivery's payload JSON.

### 8.11 `onboarding_answers`

```sql
CREATE TABLE onboarding_answers (
  answer_set_id                 CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  slot_format                   BOOLEAN       NULL,
  slot_followup                 BOOLEAN       NULL,
  ppr_mandatory                 BOOLEAN       NULL,
  landing_parking_restrictions  VARCHAR(500)  NULL,
  atc_satco_not_applicable      BOOLEAN       NULL,
  security_team_required        BOOLEAN       NULL,
  gha_none_available            BOOLEAN       NULL,
  catering_none_available       BOOLEAN       NULL,
  mro_none_available            BOOLEAN       NULL,
  PRIMARY KEY (answer_set_id),
  CONSTRAINT fk_oan_answer_set FOREIGN KEY (answer_set_id) REFERENCES onboarding_answer_sets (id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- 1:1 with the answer set (always inserted with it, all columns may be NULL). Columns are named after question keys; `atc_satco_not_applicable` and the three `*_none_available` flags — like `onboarding_answer_contacts.contact_person` and `onboarding_answer_bank_accounts.fee_description_enc` — are filled only by the reply parser, reviewers or admin edits (the letter does not ask for them).

### 8.12 `onboarding_answer_contacts`

```sql
CREATE TABLE onboarding_answer_contacts (
  id                 CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  answer_set_id      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  category           VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  position           SMALLINT      NOT NULL,
  organization_name  VARCHAR(200)  NULL,
  contact_person     VARCHAR(150)  NULL,
  email              VARCHAR(254) CHARACTER SET ascii    NULL,
  email_normalized   VARCHAR(254) CHARACTER SET ascii    GENERATED ALWAYS AS (LOWER(TRIM(email))) STORED,
  phone              VARCHAR(20)   NULL,
  phone_digits       VARCHAR(20) CHARACTER SET ascii     GENERATED ALWAYS AS (REGEXP_REPLACE(phone, '[^0-9]', '')) STORED,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_answer_contacts_position (answer_set_id, category, position),
  KEY ix_onboarding_answer_contacts_email (category, email_normalized),
  KEY ix_onboarding_answer_contacts_phone (phone_digits),
  CONSTRAINT fk_oac_answer_set FOREIGN KEY (answer_set_id) REFERENCES onboarding_answer_sets (id),
  CONSTRAINT ck_oac_category CHECK (category IN ('slot_request','slot_followup','aocc','atc','satco','security_org','gha','catering','mro')),
  CONSTRAINT ck_oac_position CHECK (position >= 1),
  CONSTRAINT ck_oac_email_or_phone CHECK (email IS NOT NULL OR phone IS NOT NULL),
  CONSTRAINT ck_oac_slot_request_email CHECK (category <> 'slot_request' OR email IS NOT NULL),
  CONSTRAINT ck_oac_slot_followup_phone CHECK (category <> 'slot_followup' OR phone IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Contact lists. Category ↔ question: `slot_request` 1.2, `slot_followup` 1.3, `aocc` 2.1, `atc` and `satco` 2.3, `security_org` 2.4, `gha` 3.1, `catering` 3.2, `mro` 3.3. `position` starts at 1 per category. `contact_person` is filled only by the parser, reviewers or admin edits (§8.11).
- **One email and one phone per row (B20).** A contact given with several emails or phones (e.g. `ops@…, duty@…`) is
  stored as several rows of the same category with the same `organization_name` / `contact_person`, never as a list
  in one row; so every address stays searchable through `email_normalized`. ≤ 10 rows per category (API §4.6).
- `email` is ASCII: the application rejects a non-ASCII address before writing — the reply parser drops that email and adds a parser warning (a contact left with neither email nor phone is dropped); admin / review input → 422.

### 8.13 `onboarding_answer_bank_accounts`

```sql
CREATE TABLE onboarding_answer_bank_accounts (
  id                       CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NOT NULL,
  answer_set_id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NOT NULL,
  purpose                  VARCHAR(40) CHARACTER SET ascii COLLATE ascii_bin        NOT NULL,
  position                 SMALLINT         NOT NULL,
  account_holder_enc       VARBINARY(1200)  NULL,
  bank_branch_enc          VARBINARY(1200)  NULL,
  account_number_enc       VARBINARY(128)   NULL,
  ifsc_enc                 VARBINARY(128)   NULL,
  billing_email_enc        VARBINARY(512)   NULL,
  fee_description_enc      VARBINARY(1200)  NULL,
  account_hmac             BINARY(32)       NULL,
  hmac_key_id              VARCHAR(20) CHARACTER SET ascii        NULL,
  enc_key_id               VARCHAR(20) CHARACTER SET ascii        NOT NULL,
  validation_status        VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin        NOT NULL DEFAULT 'not_validated',
  latest_validation_id     CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NULL,
  validated_at             DATETIME(6)      NULL,
  mismatch_ack_by_user_id  VARCHAR(255)     NULL,
  mismatch_ack_at          DATETIME(6)      NULL,
  mismatch_ack_reason      VARCHAR(500)     NULL,
  removed_at               DATETIME(6)      NULL,
  removed_by_user_id       VARCHAR(255)     NULL,
  live_marker              TINYINT          GENERATED ALWAYS AS (IF(removed_at IS NULL, 1, NULL)) STORED,
  created_at               DATETIME(6)      NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  updated_at               DATETIME(6)      NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_answer_bank_accounts_position (answer_set_id, purpose, position, live_marker),
  KEY ix_onboarding_answer_bank_accounts_hmac (account_hmac),
  KEY ix_onboarding_answer_bank_accounts_latest (latest_validation_id),
  KEY ix_onboarding_answer_bank_accounts_key (enc_key_id),
  CONSTRAINT fk_oba_answer_set FOREIGN KEY (answer_set_id) REFERENCES onboarding_answer_sets (id),
  CONSTRAINT ck_oba_purpose CHECK (purpose IN ('bank_aai_ans','bank_landing_parking_housing','other_agency_fees')),
  CONSTRAINT ck_oba_position CHECK (position BETWEEN 1 AND 10 AND (purpose = 'other_agency_fees' OR position <= 3)),
  CONSTRAINT ck_oba_fee_description CHECK (fee_description_enc IS NULL OR purpose = 'other_agency_fees'),
  CONSTRAINT ck_oba_hmac_pair CHECK ((account_hmac IS NULL) = (hmac_key_id IS NULL)),
  CONSTRAINT ck_oba_validation_status CHECK (validation_status IN ('not_validated','queued','pending','valid','invalid','name_mismatch','error','skipped_budget')),
  CONSTRAINT ck_oba_ack_reason CHECK (mismatch_ack_at IS NULL OR (mismatch_ack_reason IS NOT NULL AND mismatch_ack_by_user_id IS NOT NULL)),
  CONSTRAINT ck_oba_removed_by CHECK ((removed_at IS NULL) = (removed_by_user_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Bank accounts, each field encrypted separately with the current key (`enc_key_id`). Plaintext limits: account number ≤ 20 characters after normalisation (§10.4), IFSC exactly 11 (`^[A-Z]{4}0[A-Z0-9]{6}$`), billing email ≤ 254, names and fee description ≤ 800 bytes. `account_hmac` = HMAC over the normalised `IFSC|account_number` when both are present.
- **Several accounts (B20):** `bank_aai_ans` and `bank_landing_parking_housing` take up to 3 live accounts (positions 1–3,
  `ck_oba_position`), `other_agency_fees` up to 10 (both limits in `ck_oba_position`, B21). Positions follow the order
  the airport gave; no account is marked preferred — staff choose. Each account is validated on its own (one provider
  call each, within the budget). **One billing email per account**; a second address is not stored (API §23.5).
- **Removing an account (B20):** only while the set is `needs_review` (API §11.4 `removeBankAccountIds`). The row is
  marked removed (`removed_at`, `removed_by_user_id`) and **never deleted**: its validations stay, because their
  `cost_inr` counts toward the monthly bank spend (and `fk_obv_account` refers to the row). `live_marker` makes the
  position unique among live accounts only, so the position can be filled again. A removed account is ignored
  everywhere else: confirmation and mismatch acks, carry-over (as source and target), `alsoUsedBy`, bank notices,
  exports, answer-set copies (API §11.9, §23.5) and the B5 diff. A `queued` validation of a removed account is not
  started (it ends `error`, `error_code = 'account_removed'`); a result arriving later is stored on the validation
  only. "Accounts of a set" everywhere means its live accounts.
- `validation_status` mirrors the latest validation (`latest_validation_id`); `not_validated` until a check exists. `mismatch_ack_*` is required to confirm the answer set while the status is `name_mismatch`.
- **Carry-over** (no provider call, no cost; validation `method='carry_over'`): an account at the same purpose/position of the based-on set with the same `account_hmac` copies its result; otherwise any account with the same `account_hmac` and status `valid` gives `valid` (API §23.7 step 1). Both need the **same account holder name** as well (B14): `holder_key(a) == holder_key(b)`, where `holder_key` = the decrypted holder uppercased, punctuation removed, whitespace collapsed (both empty counts as equal); a different name → no carry-over, a normal check runs (`name_mismatch` depends on the name). The same `account_hmac` on another airport's answer set is shown as a review warning (`alsoUsedBy`, API §4.7). `fee_description_enc` is filled only by the parser, reviewers or admin edits (§8.11).

### 8.14 `onboarding_bank_validations`

```sql
CREATE TABLE onboarding_bank_validations (
  id                      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NOT NULL,
  bank_account_id         CHAR(36) CHARACTER SET ascii COLLATE ascii_bin               NOT NULL,
  method                  VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin        NOT NULL,
  provider                VARCHAR(30) CHARACTER SET ascii COLLATE ascii_bin        NULL,
  status                  VARCHAR(15) CHARACTER SET ascii COLLATE ascii_bin        NOT NULL,
  name_at_bank_enc        VARBINARY(1200)  NULL,
  name_match_score        TINYINT UNSIGNED NULL,
  ifsc_bank_name          VARCHAR(200)     NULL,
  ifsc_branch_name        VARCHAR(200)     NULL,
  provider_reference_enc  VARBINARY(512)   NULL,
  error_code              VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin        NULL,
  error_message           VARCHAR(1000)    NULL,
  cost_inr                DECIMAL(10,2)    NULL,
  triggered_by            VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin        NOT NULL,
  triggered_by_user_id    VARCHAR(255)     NULL,
  requested_at            DATETIME(6)      NOT NULL,
  completed_at            DATETIME(6)      NULL,
  enc_key_id              VARCHAR(20) CHARACTER SET ascii        NULL,
  created_at              DATETIME(6)      NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  KEY ix_onboarding_bank_validations_account (bank_account_id),
  KEY ix_onboarding_bank_validations_status_requested (status, requested_at),
  KEY ix_onboarding_bank_validations_requested (requested_at),
  CONSTRAINT fk_obv_account FOREIGN KEY (bank_account_id) REFERENCES onboarding_answer_bank_accounts (id),
  CONSTRAINT ck_obv_method CHECK (method IN ('ifsc_lookup','provider','manual','carry_over')),
  CONSTRAINT ck_obv_provider_needed CHECK (method <> 'provider' OR provider IS NOT NULL),
  CONSTRAINT ck_obv_status CHECK (status IN ('queued','pending','valid','invalid','name_mismatch','error','skipped_budget')),
  CONSTRAINT ck_obv_score CHECK (name_match_score IS NULL OR name_match_score <= 100),
  CONSTRAINT ck_obv_triggered_by CHECK (triggered_by IN ('system','admin')),
  CONSTRAINT ck_obv_admin_has_user CHECK (triggered_by <> 'admin' OR triggered_by_user_id IS NOT NULL),
  CONSTRAINT ck_obv_enc_key CHECK ((name_at_bank_enc IS NULL AND provider_reference_enc IS NULL) OR enc_key_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Every check attempt. Statuses: `queued` (waiting for the worker), `pending` (sent to an asynchronous provider, or a `manual` row written by `ManualVerifier` waiting for a person to record the result — API §23.7 / §12.6, which completes that row), then a result. Result columns are filled once when the check completes. Never contains plaintext account values; `error_message` never contains account values.
- **Flow** (run by our system, not by the airport or the bank): when an answer set with bank details arrives, each new or changed account with account number + IFSC is checked automatically — carry-over from the based-on set first (always, §8.13); then, only when `bank_validation.enabled`, carry-over from another `valid` account with the same HMAC, else the free IFSC lookup (`ifsc_lookup`, if `bank_validation.ifsc_lookup`), then the active provider (`provider`, if `bank_validation.provider <> 'none'`; over budget → `skipped_budget`); with `bank_validation.provider = 'none'`, a `ManualVerifier` row (`method='manual'`, `provider` NULL, `pending`) instead. Asynchronous providers answer `pending` and report back through a signed webhook. `manual` rows record a person's result. **Paid calls (B11):** before a `provider` call the worker sets the row to `pending` with `cost_inr` = the price and commits; only then it calls the provider (a crash cannot lead to paying twice; a `provider` row still `pending` without `provider_reference_enc` after 60 minutes becomes `error`, `error_code='interrupted'`, never retried automatically — API §23.7). A newer validation always wins: a result is written to the account only while `latest_validation_id` is still that validation's id. Adapters: `BankVerifier` (abstract base class), `ManualVerifier` (no external call; a person checks — active until a provider is chosen), `FakeVerifier` (development/tests), `IfscLookup` (free check); details API §23.7.

### 8.15 `onboarding_attachments`

```sql
CREATE TABLE onboarding_attachments (
  id                CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  file_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  answer_set_id     CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  inbound_email_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  source            VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  question_key      VARCHAR(50) CHARACTER SET ascii    NULL,
  bank_position     SMALLINT                           NULL,  -- B78, migration 0006
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_attachments_file (file_id),
  KEY ix_onboarding_attachments_answer_set (answer_set_id),
  KEY ix_onboarding_attachments_inbound (inbound_email_id),
  CONSTRAINT fk_oat_file FOREIGN KEY (file_id) REFERENCES core_files (id),
  CONSTRAINT fk_oat_answer_set FOREIGN KEY (answer_set_id) REFERENCES onboarding_answer_sets (id),
  CONSTRAINT fk_oat_inbound FOREIGN KEY (inbound_email_id) REFERENCES onboarding_inbound_emails (id),
  CONSTRAINT ck_oat_owner CHECK (answer_set_id IS NOT NULL OR inbound_email_id IS NOT NULL),
  CONSTRAINT ck_oat_source CHECK (source IN ('form_upload','email_attachment','zoho_upload')),
  CONSTRAINT ck_oat_source_owner CHECK (source <> 'email_attachment' OR inbound_email_id IS NOT NULL),
  CONSTRAINT ck_oat_bank_position CHECK (bank_position IS NULL OR (bank_position BETWEEN 1 AND 10 AND question_key IS NOT NULL AND question_key IN ('bank_aai_ans','bank_landing_parking_housing','other_agency_fees') AND (question_key = 'other_agency_fees' OR bank_position <= 3)))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Files attached to replies (`email_attachment`) or uploaded through the form (`form_upload`). `question_key` is a question key of the questionnaire (`questions/`, e.g. `slot_format`, `bank_aai_ans`) or NULL.
- Same airport (B17, checked by the application — the table has no `airport_id`): an `email_attachment` gets `answer_set_id` only for a set created from **its own** reply (`answer_set.inbound_email_id = inbound_email_id`); a `form_upload` only for the set of the form submission that referenced it (API §13.3, §21.4).
- Retention of the file (`core_files.delete_after`): +180 days when it arrives → cleared (NULL) when its answer set enters `needs_review` (a slow review never loses evidence) → +180 days again if the set is rejected → stays NULL once the set is confirmed. Form uploads never used by a submission: `delete_after` = upload + 1 day. The retention job then deletes the content (§7.8).
- B73 (`0004`): `zoho_upload` = a file of a Zoho Forms delivery (API §21a), linked only to the set made from that
  delivery; until then the file is listed in `onboarding_zoho_submissions.files` (`delete_after` = arrival + 180 days).
- B78 (`0006`): `bank_position` = the account of a bank question's attachment (a cheque per account): set by the hosted form (`files[].position`), by Zoho (`<question key>_file[_<n>]`: `<n>`, 1 without it) and by a reviewer (API §13.3); NULL for other questions, a reply's attachment until assigned, and files stored before `0006`. A file belongs to one set only (`uq_onboarding_attachments_file`), so an account kept or carried over keeps its cheque on the set it came with; the API shows it there (API §4.5 `earlierAttachments`).

### 8.16 `onboarding_import_rows`

```sql
CREATE TABLE onboarding_import_rows (
  id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  import_id    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NOT NULL,
  sheet        VARCHAR(50) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  excel_row    INT           NOT NULL,
  icao_code    VARCHAR(10)   NULL,
  action       VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin     NOT NULL,
  skip_reason  VARCHAR(255)  NULL,
  diffs        JSON          NULL,
  raw_values   JSON          NOT NULL,
  airport_id   CHAR(36) CHARACTER SET ascii COLLATE ascii_bin            NULL,
  created_at   DATETIME(6)   NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_import_rows_row (import_id, sheet, excel_row),
  KEY ix_onboarding_import_rows_action (import_id, action),
  CONSTRAINT fk_oir_import FOREIGN KEY (import_id) REFERENCES onboarding_imports (id),
  CONSTRAINT fk_oir_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT ck_oir_sheet CHECK (sheet IN ('airports','changes')),
  CONSTRAINT ck_oir_action CHECK (action IN ('add','update','unchanged','skip','conflict')),
  CONSTRAINT ck_oir_skip_reason CHECK (action <> 'skip' OR skip_reason IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- Per-row result of an import. `diffs` = `[{"field": "name", "excelValue": …, "currentValue": …, "decision": null|"use_excel"|"keep_current"}]` (editable until the import is applied); the `operator_type` entry of an `add` row mapped to `other` (§8.2, B6) holds an operator type (a `ck_oa_operator_type` value, default `"other"`) as its `decision` instead (JSON only, no CHECK). For the `changes` sheet, `action` is `add` (will be written to the history) or `skip`.
- The Excel import is **mainly the one-time initial seed** (master list "India_Airports_and_Landing_Strips_Master_Database", 209 rows); re-import is supported but rare and kept simple.
- Row rules: match on ICAO. Duplicate ICAO (every row of an ICAO that appears more than once; first file: VOKN, VEPU, VOHS, VIKG) or invalid ICAO (first file: VAHJR, VEKQI) → `skip`. IATA `None` / `N/A` / empty → NULL. Email cells without a valid address (e.g. `N/A (Military Base)`) → no recipient, and when neither column has one `email_contactable = FALSE` (`not_contactable_reason` = the APD cell text, else `No email address in the master list`). ICAO of a soft-deleted airport → `skip` with "restore" offered. Airports missing from the file are left alone (never deleted or paused).
- Re-import conflicts (a field also changed in PyServices): **default = keep the PyServices value** — the preview writes conflicts with `decision = "keep_current"` (a `null` is applied as `keep_current` too); conflicts are flagged in the preview and a person may switch single fields to `use_excel`; apply is never blocked by undecided conflicts. A changed email creates a new recipient; the old one gets `mail_role='none'` (not deleted).
- "Changes" sheet: imported **once** (`onboarding_imports.changes_sheet_imported`), one change set per row, dated at import (`occurred_at` = apply time) with the fixed reason `From Excel change log (original date unknown)` (no free text). The row's `Description / Reason` and, for `All Fields (New Entry)` rows, the `New Value` are recorded as **sensitive** field values `excel_description` / `excel_new_value` on `onboarding_airports` (B3, §10.6 registry), so they stay overwritable for erasure. A `Field / Column Changed` value outside the import's field mapping (API §19.5 step 4) writes **no** field change on a real column: the row is recorded only as `excel_description` (field, previous → new value and description in one text) and the preview lists it with a warning.

---

### 8.17 `onboarding_zoho_submissions` (migration `0004`, B73)

```sql
CREATE TABLE onboarding_zoho_submissions (
  id                    CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  received_at           DATETIME(6)    NOT NULL,
  entry_hash            BINARY(32)     NOT NULL,
  status                VARCHAR(20) CHARACTER SET ascii COLLATE ascii_bin    NOT NULL,
  error                 VARCHAR(100)   NULL,
  matched_by            VARCHAR(10) CHARACTER SET ascii COLLATE ascii_bin    NULL,
  matched_by_user_id    VARCHAR(255)   NULL,
  airport_id            CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  email_id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  answer_set_id         CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  submitted_by_email    VARCHAR(254)   NULL,
  files                 JSON           NULL,
  unknown_fields        JSON           NULL,
  warnings              JSON           NULL,
  payload_enc           MEDIUMBLOB     NULL,
  payload_delete_after  DATETIME(6)    NULL,
  payload_deleted_at    DATETIME(6)    NULL,
  enc_key_id            VARCHAR(20) CHARACTER SET ascii      NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_zoho_submissions_entry (entry_hash),
  KEY ix_onboarding_zoho_submissions_status (status, received_at),
  KEY ix_onboarding_zoho_submissions_airport (airport_id, received_at),
  KEY ix_onboarding_zoho_submissions_email (email_id, airport_id),
  KEY ix_onboarding_zoho_submissions_answer_set (answer_set_id, airport_id),
  KEY ix_onboarding_zoho_submissions_retention (payload_delete_after),
  CONSTRAINT fk_ozs_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_ozs_email FOREIGN KEY (email_id, airport_id) REFERENCES onboarding_emails (id, airport_id),
  CONSTRAINT fk_ozs_answer_set FOREIGN KEY (answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT ck_ozs_status CHECK (status IN ('answer_set_created','unmatched','no_answers','failed')),
  CONSTRAINT ck_ozs_answer_set_iff_created CHECK ((status = 'answer_set_created') = (answer_set_id IS NOT NULL)),
  CONSTRAINT ck_ozs_matched_by CHECK (matched_by IS NULL OR matched_by IN ('ref','admin')),
  CONSTRAINT ck_ozs_matched_needs_airport CHECK (matched_by IS NULL OR airport_id IS NOT NULL),
  CONSTRAINT ck_ozs_admin_user CHECK (matched_by IS NULL OR matched_by <> 'admin' OR matched_by_user_id IS NOT NULL),
  CONSTRAINT ck_ozs_email_needs_airport CHECK (email_id IS NULL OR airport_id IS NOT NULL),
  CONSTRAINT ck_ozs_set_needs_airport CHECK (answer_set_id IS NULL OR airport_id IS NOT NULL),
  CONSTRAINT ck_ozs_payload_key CHECK (payload_enc IS NULL OR enc_key_id IS NOT NULL)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

- One Zoho Forms webhook delivery (API §21a), stored before it is matched so nothing is lost. `entry_hash` = SHA-256
  of its fields and files (a re-push is the same entry). `error` = a code (`ref_missing`, `ref_unknown`,
  `airport_deleted`) or an exception class name; `warnings` = codes and `unknown_fields` = field names, never values.
  `files` = `[{"fileId", "questionKey"}]` of the stored files (no foreign key: JSON; each file keeps its own retention).
- `airport_id` is set when matched (`matched_by` `ref` = the email's reply token, `admin` = assigned by a person);
  the composite keys keep the email and the answer set on that airport (D10); the CHECKs make the airport required
  for them, because MySQL does not check a composite key with a NULL part.
- `payload_enc` = the delivery's fields and file list, encrypted; removed when its answer set is created (the set's
  `raw_payload_enc` keeps it), else deleted by the retention job after `payload_delete_after` (+180 days, H4).
- A person's assign moves `lock_version` (D15); the webhook's own writes do not. Not soft-deleted (D9).

### 8.18 `onboarding_manual_entries` (migration `0007`, B89; `cycle_id` from `0008`, B90)

```sql
CREATE TABLE onboarding_manual_entries (
  id                      CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  airport_id              CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NOT NULL,
  token_hash              BINARY(32)     NOT NULL,
  user_id                 VARCHAR(255)   NOT NULL,
  based_on_answer_set_id  CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  inbound_email_id        CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  expires_at              DATETIME(6)    NOT NULL,
  used_at                 DATETIME(6)    NULL,
  answer_set_id           CHAR(36) CHARACTER SET ascii COLLATE ascii_bin           NULL,
  created_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
  created_by   VARCHAR(255) NULL,
  updated_at   DATETIME(6)  NOT NULL DEFAULT CURRENT_TIMESTAMP(6) ON UPDATE CURRENT_TIMESTAMP(6),
  updated_by   VARCHAR(255) NULL,
  lock_version INT          NOT NULL DEFAULT 1,
  PRIMARY KEY (id),
  UNIQUE KEY uq_onboarding_manual_entries_token (token_hash),
  KEY ix_onboarding_manual_entries_airport (airport_id, created_at),
  KEY ix_onboarding_manual_entries_based_on (based_on_answer_set_id, airport_id),
  KEY ix_onboarding_manual_entries_inbound (inbound_email_id),
  KEY ix_onboarding_manual_entries_answer_set (answer_set_id, airport_id),
  CONSTRAINT fk_ome_airport FOREIGN KEY (airport_id) REFERENCES onboarding_airports (id),
  CONSTRAINT fk_ome_based_on FOREIGN KEY (based_on_answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT fk_ome_inbound FOREIGN KEY (inbound_email_id) REFERENCES onboarding_inbound_emails (id),
  CONSTRAINT fk_ome_answer_set FOREIGN KEY (answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id),
  CONSTRAINT ck_ome_used_iff_answer_set CHECK ((used_at IS NULL) = (answer_set_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
```

Migration `0008` (B90):

```sql
ALTER TABLE onboarding_manual_entries
  ADD COLUMN cycle_id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin NULL AFTER inbound_email_id,
  ADD KEY ix_onboarding_manual_entries_cycle (cycle_id, airport_id),
  ADD CONSTRAINT fk_ome_cycle FOREIGN KEY (cycle_id, airport_id) REFERENCES onboarding_cycles (id, airport_id),
  ADD CONSTRAINT ck_ome_one_source CHECK (inbound_email_id IS NULL OR cycle_id IS NULL);
```

- One opening of the hosted form by a person from the airport page (API §21b): the link is single-use, lives 2 hours,
  and its token is stored only as `token_hash` (SHA-256, like the email tokens). `user_id` = who opened it (a Node
  `Admins.userId`; their permission is checked again on every request of the link).
- `based_on_answer_set_id` = the airport's current answer set when the link was made: the form is pre-filled from it,
  and a submission is refused (`stale`) once another set has become current. `inbound_email_id` = the reply the
  answers are typed from (optional; matched to this airport when chosen). `cycle_id` (B90) = the cycle awaiting the
  airport's answer that the entry answers, when the airport answered outside email and the forms: the set is linked
  to it and closes it. A reply or a cycle, not both (`ck_ome_one_source`); neither = not from an email, and the open
  cycle stays open.
- `used_at` and `answer_set_id` are set together by the one successful submission (`ck_ome_used_iff_answer_set`);
  a used or expired link is refused. Uploads of the link are stored under `form-uploads/<id>` (API §21.3 rules).
- Not soft-deleted (D9); rows are kept as the record of who opened which entry.

## 9. DDL — circular foreign keys (after all tables)

```sql
ALTER TABLE onboarding_airports
  ADD CONSTRAINT fk_oa_current_answer_set FOREIGN KEY (current_answer_set_id, id) REFERENCES onboarding_answer_sets (id, airport_id);
ALTER TABLE onboarding_cycles
  ADD CONSTRAINT fk_ocy_closing_answer_set FOREIGN KEY (closing_answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id);
ALTER TABLE onboarding_emails
  ADD CONSTRAINT fk_oe_answer_set FOREIGN KEY (answer_set_id, airport_id) REFERENCES onboarding_answer_sets (id, airport_id);
ALTER TABLE onboarding_answer_bank_accounts
  ADD CONSTRAINT fk_oba_latest_validation FOREIGN KEY (latest_validation_id) REFERENCES onboarding_bank_validations (id);
```

B66 (migration `0003`) adds two more, in the same way:

```sql
ALTER TABLE onboarding_recipients
  ADD CONSTRAINT fk_orc_source_inbound FOREIGN KEY (source_inbound_email_id) REFERENCES onboarding_inbound_emails (id);
ALTER TABLE onboarding_emails
  ADD CONSTRAINT fk_oe_forward_inbound FOREIGN KEY (forward_inbound_email_id) REFERENCES onboarding_inbound_emails (id);
```

The first four keep: an airport's current set on the same airport; a cycle's closing set on the same airport; a notice's answer set on the same airport; a bank account's latest validation. In SQLAlchemy declare them with `use_alter=True` and the same names.

### 9.1 History triggers (after §9)

Execute each `CREATE TRIGGER` as **one** statement (`op.execute`); do not use `DELIMITER` (that is a mysql client command, not SQL).

```sql
CREATE TRIGGER trg_core_change_sets_no_update BEFORE UPDATE ON core_change_sets FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_change_sets is append-only';
CREATE TRIGGER trg_core_change_sets_no_delete BEFORE DELETE ON core_change_sets FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_change_sets is append-only';
CREATE TRIGGER trg_core_field_changes_no_update BEFORE UPDATE ON core_field_changes FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_changes is append-only';
CREATE TRIGGER trg_core_field_changes_no_delete BEFORE DELETE ON core_field_changes FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_changes is append-only';
CREATE TRIGGER trg_core_field_change_secrets_no_delete BEFORE DELETE ON core_field_change_secrets FOR EACH ROW
  SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_change_secrets rows are never deleted';
CREATE TRIGGER trg_core_field_change_secrets_keep_link BEFORE UPDATE ON core_field_change_secrets FOR EACH ROW
BEGIN
  IF NEW.field_change_id <> OLD.field_change_id THEN
    SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'core_field_change_secrets.field_change_id cannot change';
  END IF;
END;
```

No exceptions, no bypass flags. The app user (`pyservices_app`) has no `TRIGGER`/`DROP` privilege, so it cannot remove them.

**Downgrade order:** drop the 6 triggers; `ALTER TABLE … DROP FOREIGN KEY` the four §9 keys; drop tables in reverse creation order (27 → 1).

---

## 10. Core services (exact interfaces)

Signatures are Python 3.12 type-annotated and **must match** (names, parameters, return types). Private helpers are
free. Every service takes an explicit `Session` (no hidden global session).

### 10.1 `core/db.py`

```python
def make_engine(url: str) -> Engine
def get_engine() -> Engine                       # cached, built from Settings.database_url
SessionLocal: sessionmaker[Session]              # bound lazily to get_engine(), expire_on_commit=False
def get_session() -> Iterator[Session]           # FastAPI dependency: yields, commits on success, rolls back on exception, always closes
DbSession = Annotated[Session, Depends(get_session, scope="function")]
    # how every route takes its session (B19). scope="function" runs the exit code (the commit) when the route
    # function returns, before the response is sent, so a failed commit reaches the error handlers (409 / 500,
    # API §3.3) and is never answered with 200. Tests override get_session to bind to the test connection with
    # join_transaction_mode="create_savepoint", so nothing is committed to the test database (B16).
@contextmanager
def job_connection(engine: Engine | None = None) -> Iterator[Connection]
    # one dedicated connection for a whole job run (§10.12); engine None = get_engine(). Detached from the pool
    # (Connection.detach()) right after connecting, so it is really closed at the end of the run and MySQL frees any
    # GET_LOCK it still holds, even if RELEASE_LOCK never ran (B19). Each run therefore opens a new connection.
```

There is **no** `get_session_factory` (removed in v2.2.3, B19): one request uses one session and one connection, so
requests can never wait on each other for a second connection from the pool.

`make_engine` rules (all required):

- `create_engine(url, pool_pre_ping=True, pool_recycle=1800, pool_size=10, max_overflow=10, pool_timeout=10,
  isolation_level="READ COMMITTED", echo=False,
  hide_parameters=True,
  connect_args={"charset": "utf8mb4", "init_command": "SET time_zone = '+00:00', sql_mode = 'STRICT_ALL_TABLES,"
  "NO_ZERO_IN_DATE,NO_ZERO_DATE,ERROR_FOR_DIVISION_BY_ZERO,NO_ENGINE_SUBSTITUTION,ONLY_FULL_GROUP_BY'"})`.
- B21: strict mode on every connection, whatever the server default — a value too long for its column is refused,
  never cut (a cut encrypted value could never be decrypted). `hide_parameters=True` keeps query values out of
  database error messages. Code never logs the message of an `IntegrityError` (MySQL repeats the duplicate value,
  e.g. an email); it logs the exception class and the constraint name only. Every database error is logged as
  class, MySQL code and constraint / column name; uvicorn's loggers go through the same JSON formatter. The worker
  and the `pyservices` command catch database errors themselves, so no raw traceback reaches stderr.
- Pool (B19): at most 20 connections per process; a caller that waits 10 s for one gets
  `sqlalchemy.exc.TimeoutError` (the API answers 503 `busy`, API §3.3). Sizing for production against MySQL's
  `max_connections` (all uvicorn workers plus the worker process, next to Node's share) is O17 (§16).
- UTC holds for the life of a pooled connection only because nothing changes it (B19): no code runs
  `SET time_zone`, and returned connections are reset by rollback only (SQLAlchemy's default
  `reset_on_return="rollback"`; never a connection reset such as `COM_RESET_CONNECTION`, which would bring back the
  server's time zone).
- Also an `event.listens_for(engine, "connect")` handler that executes `SET time_zone = '+00:00'` (defence in depth;
  both must exist).
- URLs are never logged. `repr(engine.url)` hides the password already; do not log anything else.

### 10.2 `core/ids.py`

```python
def new_id() -> str        # str(uuid_utils.uuid7()), lowercase, 36 chars
```

Used for every primary key. Replace the body with `str(uuid.uuid7())` when moving to Python 3.14; nothing else changes.

### 10.3 `core/clock.py`

```python
IST: ZoneInfo = ZoneInfo("Asia/Kolkata")
def utcnow() -> datetime                                    # aware UTC; the ONLY way code reads the time (tests patch it)
def to_zone(dt: datetime, tz: str = "Asia/Kolkata") -> datetime
def local_date(dt: datetime, tz: str = "Asia/Kolkata") -> date
def day_bounds_utc(d: date, tz: str = "Asia/Kolkata") -> tuple[datetime, datetime]     # [start, end) of that local day, in UTC
def month_bounds_utc(year: int, month: int, tz: str = "Asia/Kolkata") -> tuple[datetime, datetime]
def parse_local_date(value: str) -> date                    # "YYYY-MM-DD", else ValueError
def parse_month(value: str) -> tuple[int, int]              # "YYYY-MM", else ValueError
def local_midnight_utc(d: date, tz: str = "Asia/Kolkata") -> datetime                  # 00:00 local of d, in UTC
def iso_z(dt: datetime | None) -> str | None                # "2026-10-05T06:12:00.123Z" (milliseconds, Z), None → None
```

Rules: naive datetimes raise `ValueError`; never call `datetime.now()` without a zone anywhere in the code base; the
zone name comes from setting `mailing.timezone` where the caller has it. Example that must hold:
`local_date(datetime(2026,10,4,23,30,tzinfo=UTC)) == date(2026,10,5)`.

### 10.4 `core/crypto.py`

```python
LIMIT_SHORT = 31          # account number, IFSC → VARBINARY(128)
LIMIT_EMAIL = 319         # billing email, provider reference → VARBINARY(512)
LIMIT_NAME = 800          # holder, bank & branch, fee description, name at bank → VARBINARY(1200)
LIMIT_HISTORY = 1024      # sensitive history values → VARBINARY(1536)
LIMIT_BODY = 5 * 1024 * 1024   # reply bodies, raw payloads → MEDIUMBLOB

class Crypto:
    def __init__(self, keys: list[tuple[str, bytes]]) -> None     # [(key_id, fernet_key)], first = current
    @classmethod
    def from_settings(cls, settings: Settings) -> "Crypto"        # parses ENCRYPTION_KEYS
    @property
    def current_key_id(self) -> str
    def encrypt_bytes(self, data: bytes, limit: int | None = None) -> bytes          # raises PlaintextTooLong
    def encrypt_text(self, value: str, limit: int) -> bytes                          # UTF-8 byte length checked against limit
    def decrypt_bytes(self, token: bytes) -> bytes                                   # MultiFernet; raises DecryptionFailed
    def decrypt_text(self, token: bytes) -> str
    def reencrypt(self, token: bytes) -> bytes                                       # MultiFernet.rotate

class Hmac:
    def __init__(self, keys: list[tuple[str, bytes]]) -> None
    @classmethod
    def from_settings(cls, settings: Settings) -> "Hmac"          # parses HMAC_KEYS (base64)
    @property
    def current_key_id(self) -> str
    @property
    def key_ids(self) -> list[str]                                                          # all ids, current first
    def account(self, ifsc: str, account_number: str, key_id: str | None = None) -> bytes   # 32 bytes
    def email_token(self, email_id: str, purpose: Literal["form", "reply"], key_id: str | None = None) -> str
        # F3/B9: deterministic per email and purpose; key_id None = current key; formats in F3

def normalize_account_number(value: str) -> str    # remove spaces and '-', keep letters/digits and leading zeros, uppercase; 1–20 chars else InvalidBankValue
def normalize_ifsc(value: str) -> str               # strip + uppercase; must match ^[A-Z]{4}0[A-Z0-9]{6}$ else InvalidBankValue
    # both: non-ASCII input → InvalidBankValue before uppercasing (B21: "ſ".upper() == "S")
def sha256(data: bytes) -> bytes
def token_hash(token: str) -> bytes                 # sha256(token.encode("ascii"))
```

- Limits are checked on the UTF-8 **byte** length of the plaintext. Each encrypted column is sized as the Fernet token
  length for its limit: `4 × ceil((57 + 16 × (floor(bytes / 16) + 1)) / 3)` → 31 → 120 (`VARBINARY(128)`),
  319 → 504 (`VARBINARY(512)`), 800 → 1164 (`VARBINARY(1200)`), 1024 → 1464 (`VARBINARY(1536)`).
- HMAC input: `normalize_ifsc(ifsc) + "|" + normalize_account_number(account_number)` encoded UTF-8, HMAC-SHA256 with
  the key. `account("sbin0001234", "0012 3456")` equals `account("SBIN0001234", "00123456")`.
- `email_token` uses the same keys with its own prefix (`onb-email-token|<purpose>|<email_id>`), so it can never
  equal an account fingerprint. A token is only as secret as `HMAC_KEYS`: the keys are kept like the encryption keys
  (never logged, backed up in two places).
- `Crypto` and `Hmac` are built once per process (module-level cache) and never log keys or plaintext. Exceptions
  carry no values.

### 10.5 `core/masking.py`

```python
def mask_account_number(v: str) -> str    # of the normalised value: "••••" + last 4; fewer than 8 chars → "••••"
def mask_ifsc(v: str) -> str              # first 4 + "0" + "••••••"        e.g. "SBIN0••••••"
def mask_name(v: str) -> str              # each word: first letter + "••••", joined by space  "R•••• K••••"
def mask_email(v: str) -> str             # first char of local part + "•••@" + domain      "a•••@example.org"; no "@" → "••••"
def mask_token(v: str) -> str             # "••••"
def mask_phone(v: str) -> str             # "••••" + last 2 digits
```

The bullet is U+2022. Bank/branch names and fee descriptions are **not** masked (shown in full).

### 10.6 `core/history.py` — change-history service

```python
@dataclass(frozen=True)
class Actor:
    type: Literal["admin", "system", "airport"]
    user_id: str | None = None
    name: str | None = None
    email: str | None = None
    role: str | None = None            # effective role: "admin" | "superadmin"
    ip: str | None = None              # stored only if privacy.record_ip is on

SYSTEM = Actor(type="system", name="system")

class ChangeRecorder:
    def __init__(self, session: Session, *, module: str, actor: Actor, source: str, reason: str | None = None,
                 timeline: tuple[str, str] | None = None, related: tuple[str, str] | None = None,
                 restore_of: str | None = None) -> None
    def added(self, entity_type: str, entity_id: str, label: str | None, values: Mapping[str, Any]) -> None
    def changed(self, entity_type: str, entity_id: str, label: str | None, field: str, old: Any, new: Any) -> None
    def removed(self, entity_type: str, entity_id: str, label: str | None, values: Mapping[str, Any]) -> None
    def viewed(self, entity_type: str, entity_id: str, label: str | None, field: str | None = None) -> None
    def exported(self, entity_type: str, entity_id: str, label: str | None, details: Mapping[str, Any]) -> None
        # one row, field NULL, new_value = details; for exports entity_type="export", entity_id=new_id()
    def added_record(self, entity_type: str, entity_id: str, label: str | None, summary: Any) -> None
        # one "added" row with field NULL and new_value = summary (whole-record entries); the summary never holds
        # personal data (Excel "All Fields (New Entry)" rows use the sensitive field excel_new_value instead)
    def diff(self, entity_type: str, entity_id: str, label: str | None, before: Mapping[str, Any],
             after: Mapping[str, Any]) -> list[str]      # records changed() for each differing key; returns the fields
    @property
    def change_set_id(self) -> str | None               # None until the first record call
```

Behaviour (all required):

1. The `core_change_sets` row is inserted **lazily on the first record call**; a recorder with no calls writes
   nothing. All rows go into the caller's transaction (no commit inside).
2. `occurred_at = clock.utcnow()`; `actor_*` from the `Actor`; `module`, `source`, `reason`, `timeline`, `related`,
   `restore_of` as given.
3. `added` writes one `added` row per key whose value is not `None` (field = key, `new_value` = value). `removed`
   writes one `removed` row per key with `old_value`. `changed` writes nothing when `old == new` **and** both have the same type (B21: `1` → `True` and `1` → `1.0` are
   changes).
4. **Fails closed (B21).** The recorder looks up the registry of its `module` (`modules/<module>/sensitive.py`;
   `core` uses `CORE_SENSITIVE_FIELDS` in `core/history.py`, all empty sets for `core_settings`,
   `core_admin_permissions`, `core_permission_defaults`, `core_superadmins`). An unknown module, or an `entity_type`
   that is not a key of that registry, raises `ValueError` before anything is written — a typo never stores a value
   in plain text. Every entity type a module records is a key (an empty set when nothing is sensitive); later phases
   add the keys they record. A value is **sensitive** when `(entity_type, field)` is listed — then `is_sensitive = TRUE`, `old_value`/`new_value` NULL, and a
   `core_field_change_secrets` row holds `Crypto.encrypt_bytes(json.dumps(v, ensure_ascii=False,
   separators=(",", ":")).encode())` for each side present (B12: `ensure_ascii=False`, so a Devanagari character takes
   3 bytes, not a 6-byte `\uXXXX` escape); current key id. If the encoded JSON is over 1024 bytes and `v` is a string,
   the string is shortened (by characters) and stored as the **marked** value `{"__truncated__": "<shortened text>"}`
   until it fits; the reveal (API §15.4) returns the text with `truncated: true`, and a truncated value is never
   restored (API §15.5). Any other value over 1024 bytes raises `ValueError` (a programming error: no recorded path
   holds a list or object that large, rule 7).
5. Values are converted to JSON: `datetime` → `iso_z`, `date` → `YYYY-MM-DD`, `Decimal` → string, `bytes` → never
   allowed (raise `TypeError`; `json.dumps(..., allow_nan=False)`, so NaN / infinity raise `ValueError`; encrypted columns are recorded by their **decrypted** value through the sensitive path).
6. If `actor.ip` and setting `privacy.record_ip` is `true` → insert `core_change_set_ips` with
   `delete_after = occurred_at + privacy.ip_retention_days`. Both settings are always read from module
   `"onboarding"` (§11), whatever the recorder's module — a `core` change set (settings, permissions) uses them too.
   No stored row → the §11 default (`false`, `365`).
7. `field` names are the snake_case column names. **Answer-set content** (answers, contacts, bank accounts, extra
   answers) is always recorded with `entity_type = "onboarding_answer_sets"`, `entity_id` = the answer set id and the
   paths `answers.<column>`, `contacts.<category>.<position>.<field>` (B12: one value per contact field —
   `organization_name`, `contact_person`, `email`, `phone`; `position` = 1, 2, … as stored), `bank.<purpose>.<position>.<field>`
   (field without `_enc`), `bank_status.<purpose>.<position>` (the validation status — carry-overs and notice results,
   below; **not** sensitive), `extra_answers.<key>`; the set's own columns keep their names (`status`,
   `version_number`, `submitted_by_email`, …). Every recorded value is therefore one column value, at most 800 bytes of
   text. The child tables appear as `entity_type` only for
   `viewed` rows (e.g. bank reveal: `onboarding_answer_bank_accounts`, field = column without `_enc`). On
   confirmation (`review_confirmed`) and on saving an `admin_edit` set, the caller also records the differences to the
   airport's previous current set with `diff(...)` over these paths (`changed` rows, old → new; `added(...)` when the
   airport had no current set); sensitive paths go through rule 4.
8. `actor.type == "airport"` with `user_id`, `name` or `email` set → `ValueError` before anything is written (no
   airport staff personal data in the immutable `core_change_sets`; the sender is found through `related`).
9. Prefix entries of the registry end in `.*` and match on the text before the `*` **including the dot** (`bank.*`
   matches `bank.bank_aai_ans.1.ifsc`, not `bank_status.bank_aai_ans.1`).
10. Sizes (B21): `entity_label` longer than 255 characters is shortened to 255; a `field` that is not ASCII or longer
    than 100 characters raises `ValueError` before anything is written (callers turn non-ASCII keys such as
    `extra_answers.<key>` into ASCII keys).

`modules/onboarding/sensitive.py`:

```python
SENSITIVE_FIELDS: dict[str, frozenset[str]] = {
    "onboarding_airports": frozenset({"apd_email", "terminal_manager_email",              # pseudo-fields: Excel
                                      "excel_description", "excel_new_value"}),           # "Changes" sheet only
    "onboarding_recipients": frozenset({"name", "email", "phone"}),
    "onboarding_answer_contacts": frozenset({"organization_name", "contact_person", "email", "phone"}),
    "onboarding_answer_sets": frozenset({"contacts.*", "bank.*", "submitted_by_email"}),   # prefix match on "*"
    "onboarding_answer_bank_accounts": frozenset({"account_holder", "bank_branch", "account_number", "ifsc",
                                                  "billing_email", "fee_description"}),
    "onboarding_bank_validations": frozenset({"name_at_bank", "provider_reference"}),
    "export": frozenset(),                                                               # exported(), B21
}
```

Registry notes: `onboarding_answer_sets` paths follow rule 7; every `contacts.<category>.<position>.<field>` value is
sensitive (`organization_name` included, for consistency with `onboarding_answer_contacts`); `bank_status.*` is not
sensitive (a status is no personal data). `onboarding_airports` has no columns of these names: they are
**pseudo-fields used only by the Excel "Changes" sheet history** (API F14, API §19.5) — `apd_email` /
`terminal_manager_email` hold the old/new email cell text, `excel_description` the row's `Description / Reason` (for a field outside the import's mapping: field, previous → new
value and description in one text, §8.16),
`excel_new_value` the `New Value` of an `All Fields (New Entry)` row (B3). Sensitive values stay overwritable in
`core_field_change_secrets`, so a later erasure (DPDP Act, O10) needs no change to the immutable tables.

**What is recorded**: every change a person makes (or an action on their behalf); every reveal, download and export
(source `access`, action `viewed` for a reveal or download, `exported` for an export); and these business events by
the system: answer set created from a reply or form (`airport_submission`); confirmation differences (rule 7);
automatic pause, lift and dated-pause expiry (`system`); cycle started by the scheduler and cycle closed as
`no_response` (`system` — visible milestones on the airport timeline; the scheduler's field-level updates are not
recorded); recipient marked bounced (`system`); bank validation results **only** when carried over (`changed` row
`bank_status.<purpose>.<position>`, new value "carried over from version N", in the change set of the action
that caused it) or when the result drafts a bank notice (status in `bank_validation.notice_on`, default `invalid` /
`name_mismatch`; `system`); Excel import apply (`excel_import`).
**Not recorded:** scheduler fields (`next_send_*`, `last_sent_at`), email sending status changes (including `unknown`),
other system bank validation results (statuses not in `notice_on`: `valid`, `queued`, `pending`, `skipped_budget`,
and `error` by default — routine background updates, D15), parsing progress, job runs, retention deletions and
re-encryption (counts are in the job run summary).

**Restore permission** (B2; enforced by the restore endpoint, API §15.5): restoring a change set whose field changes
concern `core_settings`, `core_admin_permissions`, `core_permission_defaults` or `core_superadmins` needs a
**confirmed superadmin** (N6); `history.restore` alone (A27) covers business records only. (`core_superadmins` changes are then still refused as not
restorable — confirm / revoke instead, API §15.5.) A restore is always a new
change set (`source='restore'`, `restore_of`, reason required — `ck_ccs_restore_reason`).

### 10.7 `core/locking.py`

```python
def check_and_bump(row: Any, expected: int) -> None
    # row must have been loaded with SELECT … FOR UPDATE:
    # session.get(Model, id, with_for_update=True, populate_existing=True) — B21: without populate_existing a copy
    # read earlier in the session is returned unchanged and an out-of-date lock_version would pass;
    # raises StaleRecord if row.lock_version != expected, else row.lock_version += 1
def check_upsert_version(row: Any | None, expected: int | None) -> None
    # stale rule for "upsert" changes (settings, permission defaults, permission overrides; B22): a row exists and
    # expected is None, or no row exists and expected is not None, or the numbers differ → StaleRecord
def bump(row: Any) -> None        # people's edits that carry no expected version (e.g. reason-only actions)
```

Rules: call `check_and_bump` **only** for people's edits; the worker never changes `lock_version`.

### 10.8 `core/settings_registry.py`

```python
SettingType = Literal["bool", "int", "number", "string", "enum", "time", "weekdays", "dates", "timezone",
                      "string_list", "enum_list", "prices"]
SettingGroup = Literal["mailing_toggle", "mailing", "ai", "superadmin"]

@dataclass(frozen=True)
class SettingDef:
    key: str
    type: SettingType
    default: Any
    group: SettingGroup
    description: str
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] | None = None
    nullable: bool = False
    max_length: int | None = None       # string settings only: maximum length in characters (None → 200)

class SettingsService:
    def __init__(self, session: Session, module: str, defs: Sequence[SettingDef]) -> None
    def get(self, key: str) -> Any                      # stored value or default; KeyError for unknown keys
    def get_all(self) -> dict[str, Any]
    def rows(self) -> dict[str, CoreSetting]            # stored rows by key (for isDefault/updatedAt/lockVersion)
    def validate(self, key: str, value: Any) -> Any     # returns the normalised value or raises SettingInvalid(key, message)
    # History identity: entity_type "core_settings", entity_id = the row id (the new row's id on first change,
    # the deleted row's id on reset), label = setting key, field = setting key. Permission rows likewise
    # ("core_permission_defaults" / "core_admin_permissions", label and field = permission key).
    def apply(self, changes: Sequence[SettingChange], recorder: ChangeRecorder) -> None
        # SettingChange(key, value=None, reset=False, lock_version=None); all-or-nothing:
        # validate everything first (collect all errors → SettingsInvalid([...])), then write;
        # stale lock_version on any row → StaleRecord (rule in §10.7); reset deletes the row (history: removed)
```

History actions (B22), settings and permission rows alike: a new row → `added`, an update → `changed`, a delete →
`removed`; a change to the value already in effect writes nothing — for settings "in effect" includes the default
(no row is created for it); for permission rows it means the stored row already holds that value (a row that pins the
current code default is still written, B23). Validation never raises anything but
`SettingInvalid` for a bad value: a number too large for a float (`10**400`) is invalid, not an `OverflowError`; a
range with only `min` or only `max` is checked on that side alone (the message names only the given limit).

Validation per type: `bool` JSON true/false; `int` integer within min/max; `number` int or float within min/max;
`string` non-empty, at most `max_length` characters (200 when `None`) — for strings the limits are lengths
(minimum 1, maximum `max_length`) and `min`/`max` stay `None`; `enum` in `choices`; `time` `HH:MM` 00:00–23:59; `weekdays` non-empty list of distinct
`mon`…`sun`; `dates` list of distinct `YYYY-MM-DD`, sorted on save; `timezone` a valid IANA name (`ZoneInfo`);
(B23: valid only when `value in zoneinfo.available_timezones()` — a folder such as `America` or a name with spaces
is invalid, and no `OSError` ever escapes); `string_list` non-empty list of non-empty strings ≤ 100 chars; `enum_list` list of distinct `choices`; `prices` object
`{"<model>": {"input": number ≥ 0, "output": number ≥ 0, "cachedInput": number ≥ 0}}` (USD per 1M tokens). `nullable`
allows JSON `null`. Extra rule (B63: a write that sets either window key stores both, creating the missing row with its effective value, `window_start` first): `mailing.window_start` < `mailing.window_end` (checked across the change set
and stored values).

### 10.9 `core/permissions.py`

```python
@dataclass(frozen=True)
class PermissionDef:
    key: str                 # without module prefix, e.g. "bank.reveal"
    label: str
    description: str
    admin_default: bool
    always_on: bool = False
    group: str = "general"

SUPERADMIN_CAPABILITIES = ("permissions.manage", "superadmins.manage", "bank.export_full", "jobs.run")

@dataclass(frozen=True)
class AuthUser:
    user_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    node_role: Literal["admin", "superadmin"]
    superadmin_confirmed: bool
    @property
    def role(self) -> Literal["admin", "superadmin"]     # "superadmin" only if node_role == superadmin and confirmed
    @property
    def display_name(self) -> str                        # "first last".strip() or email or user_id (B106)

class PermissionService:
    def __init__(self, session: Session, module: str, defs: Sequence[PermissionDef]) -> None
    def effective(self, user: AuthUser) -> dict[str, tuple[bool, str]]
        # key → (allowed, source); source ∈ "superadmin" | "always_on" | "admin" | "default" | "code"
    def allowed_keys(self, user: AuthUser) -> set[str]
    def has(self, user: AuthUser, key: str) -> bool
    def capabilities(self, user: AuthUser) -> list[str]  # SUPERADMIN_CAPABILITIES if user.role == superadmin else []
    def set_defaults(self, changes: Sequence[PermissionChange], recorder: ChangeRecorder) -> None
        # PermissionChange(key, allowed: bool | None, lock_version: int | None); None deletes the default row
    def set_overrides(self, admin_user_id: str, changes: Sequence[OverrideChange], recorder: ChangeRecorder) -> None
        # OverrideChange(key, allowed: bool | None, lock_version: int | None); None deletes the row (history: removed)
        # both: stale rule of §10.7 per row (B22; API §16 PATCH /admins/{userId}/permissions)
```

Resolution: confirmed superadmin → everything (`source = "superadmin"`); `always_on` key → `True` (`always_on`);
`core_admin_permissions` row → its value (`admin`); `core_permission_defaults` row → its value (`default`);
else `admin_default` (`code`). Unknown keys raise `UnknownPermission`. Setting an `always_on` key to `false` raises
`PermissionInvalid`. Results cached per request only (no cross-request cache). `description` = `label` (§12 has no
description column).

### 10.10 `core/node_admins.py`

```python
@dataclass(frozen=True)
class NodeAdmin:
    user_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    role: str
    deleted: bool
    @property
    def display_name(self) -> str        # "first last".strip() or email or user_id (B106)

class NodeAdminDirectory:
    def __init__(self, engine: Engine, node_db: str, ttl_seconds: int = 60) -> None
    def lookup_live(self, user_id: str) -> NodeAdmin | None
        # SELECT userId, firstName, lastName, email, role FROM `<node_db>`.`Admins` WHERE userId = %s AND deletedAt IS NULL
        # 0 rows → None; >1 rows → None and log WARNING "node_admin_duplicate_user_id" with user_id; cached ttl per user_id (also negative results)
    def lookup_any(self, user_id: str) -> NodeAdmin | None      # same, without the deletedAt filter, for display names:
        # ORDER BY deletedAt IS NULL DESC, deletedAt DESC LIMIT 1 (the live row first, else the most recently deleted;
        # only the six granted columns are used, §5)
    def list_live(self) -> list[NodeAdmin]                      # role IN ('admin','superadmin') AND deletedAt IS NULL, ordered by firstName, lastName
    def check_schema(self) -> bool                              # SELECT the 6 columns LIMIT 0; False on any error (logged without details)
    def clear_cache(self) -> None
    def bound(self, session: Session) -> NodeAdminDirectory    # the same directory (same cache and lock) whose
        # lookup_live / lookup_any / list_live run on session.connection() instead of a new engine connection (B54)
```

`node_db` must match `^[A-Za-z0-9_]{1,64}$` (else `ValueError`); it is the only value formatted into SQL, inside
backticks. The cache means an admin deleted in Node keeps access for at most `ttl_seconds` (60 s) — accepted (B17, §16). Uses the app engine (the column grant is on `pyservices_app`); inside a request it is used through `bound(session)`, so the lookups share the request's one connection (API §3.6, B54). Thread-safe cache (`threading.Lock`).
Called by the auth dependency (API §3.2) with this decision: `None` → 403; `role` not in `admin`/`superadmin` → 403;
`superadmin_confirmed` = an active `core_superadmins` row exists.

### 10.11 `core/storage.py`

```python
class BlobStore(Protocol):
    def put(self, key: str, data: bytes) -> None
    def get(self, key: str) -> bytes            # raises BlobMissing
    def delete(self, key: str) -> None          # idempotent

class LocalBlobStore:  # root = STORAGE_LOCAL_DIR; key → root / key (reject "..", absolute keys); atomic write:
                       # tmp, flush + os.fsync(tmp), os.replace, then fsync the folder (POSIX only; skipped on Windows)
class S3BlobStore:     # boto3 client; bucket = S3_BUCKET; ServerSideEncryption="AES256" on put

def get_blob_store(settings: Settings) -> BlobStore

class FileService:
    def __init__(self, session: Session, store: BlobStore, crypto: Crypto, backend: str, prefix: str) -> None
    def save(self, *, module: str, purpose: Literal["attachment", "raw_email", "excel_import"], filename: str,
             data: bytes, key_folder: str | None = None, delete_after: datetime | None = None,
             created_by: str | None = None) -> CoreFile
    def read(self, file: CoreFile) -> bytes              # raises FileContentDeleted if content_deleted_at is set
    def delete_content(self, file: CoreFile) -> None     # content_deleted_at = utcnow(); store.delete after commit (B22)
    def reencrypt(self, file: CoreFile) -> None          # read, re-encrypt with the current key, put, update enc_key_id

def sniff_content_type(data: bytes, filename: str) -> str
    # %PDF- → application/pdf; \x89PNG\r\n\x1a\n → image/png; \xff\xd8\xff → image/jpeg;
    # PK\x03\x04 and the zip contains "[Content_Types].xml" and a name starting "xl/" →
    #   application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;
    # a filename ending ".eml" → message/rfc822; otherwise application/octet-stream (the filename is used for
    # nothing else; save() always stores raw_email as message/rfc822)
```

`save`: checks the purpose limit (5 MiB / 25 MiB) → `FileTooLarge`; computes `sha256` of the plaintext; encrypts with
`Crypto.encrypt_bytes`; key = `{prefix}/{module}/{folder}/{id}` where `folder` = `key_folder` if given, else
`attachments/YYYY/MM`, `raw-emails/YYYY/MM` or `imports/YYYY/MM` (UTC year/month); `prefix` = `S3_PREFIX` for s3,
`""` for local (no leading slash); stores the blob **before** inserting the row; filename: path separators and
control characters (< 0x20, 0x7f) removed, stripped, cut to 255 characters, `file` when nothing is left. Raw emails
are always stored as `message/rfc822`. **Rolled-back transactions (B16, B22):** `save` appends `(store, key)` to
`session.info["pyservices_new_blobs"]` — each entry keeps its own store, and nothing is ever deleted at save time.
Session events (`after_commit`, `after_rollback`, registered once per session by `save` / `delete_content`) do the
rest: on rollback the new blobs are deleted (best effort; a failure is logged as WARNING `blob_cleanup_failed` with
the key only); on commit the list is cleared. `delete_content` likewise appends `(store, key)` to
`session.info["pyservices_deleted_blobs"]`: deleted **after** the commit (failure → the same WARNING; an encrypted
leftover is retried by the retention job), forgotten on rollback. A session closed without commit or rollback leaves
an unused encrypted blob (no caller does this; comment only).
**Savepoints (B23):** SQLAlchemy fires `after_commit` / `after_rollback` for savepoints too, so the hooks act on the
lists above only when `session.in_nested_transaction()` is false inside the hook (the outermost transaction ended).
Each savepoint records the two list lengths when it begins (`after_transaction_create` with `transaction.nested`); when
it rolls back, the new blobs added since then are deleted and the deletes queued since then are dropped; when it is
released, nothing happens. Form uploads pass `key_folder = f"form-uploads/{email_id}"`; a form submission may only
reference files stored under **its own email's** folder (`…/onboarding/form-uploads/<email_id>/`) — any other file id
is refused (API §21.4). `S3BlobStore` runs with PyServices' own IAM user limited to `S3_BUCKET`/`S3_PREFIX` (§3).

### 10.12 `core/jobs.py`

```python
JOBS = ("scheduler", "sender", "inbox_reader", "bank_validation", "retention_cleanup", "reencryption")

@dataclass
class JobContext:
    session: Session            # bound to the job's dedicated connection
    run_id: str
    trigger: Literal["schedule", "manual"]
    summary: dict[str, int]     # the job adds counts here

# API field JobRun.requestedAt = core_job_runs.created_at
def queue_manual_run(session: Session, module: str, job: str, requested_by: str) -> tuple[CoreJobRun, bool]
    # returns (run, created). If a queued manual run exists (unique key) returns it with created=False.
    # Implementation: SELECT the queued manual run FOR UPDATE; if none INSERT; on IntegrityError re-select.

def run_job(module: str, job: str, fn: Callable[[JobContext], None], *, trigger: Literal["schedule", "manual"],
            run_id: str | None = None, engine: Engine | None = None,
            connection: Connection | None = None) -> CoreJobRun
    # connection given (tests): used as is, never closed here; else a new connection from engine (default get_engine())

def lock_name(connection: Connection, module: str, job: str) -> str
    # f"pyservices:{database}:{module}:{job}", database = SELECT DATABASE(); ValueError if longer than 64 characters
```

For scheduled runs the worker calls `run_job` only when the job's `has_work(session) -> bool` (worker code, API §23.1)
returns true (F7); manual runs are always run.

`run_job` steps (exact):

1. Connection: `connection` if given (tests pass the test connection inside its outer transaction; the session below
   then uses `join_transaction_mode="create_savepoint"`, so the job's commits are savepoints that the test rolls back —
   B16); else open `job_connection(engine)` (`None` = `get_engine()`; a new connection detached from the pool, §10.1).
2. `L = lock_name(connection, module, job)` — the name includes the database and the module, so a development and a
   test database on one server never block each other. `SELECT GET_LOCK(L, 0)`.
3. Lock not obtained (`0`/`NULL`): manual run (`run_id` given) → leave it `queued` (the worker tries again on its next
   tick) and return it; scheduled run → insert a run row `run_trigger='schedule'`, `status='skipped'`,
   `started_at = finished_at = now`, commit, return.
4. Lock obtained: first, every run of this module and job still `running` → `status='failed'`,
   `error='Interrupted'`, `finished_at=now` (holding the lock proves nothing runs it: its process was killed; B23).
   Then: manual run → load it; if its status is not `queued`, release the lock and return it unchanged; else
   `status='running'`, `started_at=now`. Scheduled run → insert a run row `run_trigger='schedule'`, `status='running'`,
   `started_at=now`. Commit.
5. Call `fn(ctx)` with a `Session(bind=connection)`. The job commits its own units of work.
6. Success → `status='succeeded'`, `summary=ctx.summary`, `finished_at`; exception → rollback, `status='failed'`,
   `error = f"{type(e).__name__}"` plus a safe message (never the exception text of SMTP/IMAP/DB errors that may
   contain addresses or values: use `type(e).__name__` only), commit. Logging (B22): a database error anywhere in the
   chain (`logging.contains_db_error`) is logged as `db_error_summary` only, without `exc_info`; any other error as
   its class names and traceback frames **without any exception message** (B23: SMTP / IMAP texts hold addresses). Job code therefore never puts an address or value in an exception message.
   Errors before step 5 (lock, database down) propagate to the worker loop (API §23).
7. `finally`: `SELECT RELEASE_LOCK(L)`; close the connection only if step 1 opened it.

### 10.13 `core/cli.py` — `pyservices` command

```
pyservices superadmins list
pyservices superadmins confirm <userId> --reason "<text>"
pyservices superadmins revoke  <userId> --reason "<text>"
```

- argparse; exit code 0 on success, 2 on usage errors, 1 on refusal (message on stderr, no secrets).
- `confirm`: Node lookup (`lookup_live`) must return exactly one admin with `role = 'superadmin'`, else refuse
  ("not a live Node superadmin"). Upsert `core_superadmins` with Node's spelling of the id (`admin.user_id`, not the
  typed one; B22) (`active = TRUE`, `reason`); already active → exit 0 "nothing changed", no history; history change set
  `source='superadmins'`, actor `Actor(type="system", name="cli")`, field change `active` false/None → true.
- `revoke`: requires an existing active row; sets `active = FALSE`; history likewise. (The CLI **may** revoke the last
  superadmin; the API may not.)
- `list`: prints `userId, active, reason, updated_at` and whether the user is currently a live Node superadmin.
- Uses `DATABASE_URL` (app user); missing `DATABASE_URL` / `NODE_DB_NAME` → exit 1 naming the key only. Database
  errors are caught and printed / logged as `db_error_summary` only.

### 10.14 `core/exceptions.py`

```python
class DomainError(Exception): code: str = "error"          # base; message safe to show
class StaleRecord(DomainError): code = "stale"
class WrongState(DomainError): code = "wrong_state"
class NotFound(DomainError): code = "not_found"
class PlaintextTooLong(DomainError): code = "too_long"      # carries the byte limit, never the value (B23)
class InvalidBankValue(DomainError): code = "invalid_bank_value"
class DecryptionFailed(DomainError): code = "decryption_failed"
class FileTooLarge(DomainError): code = "file_too_large"
class FileContentDeleted(DomainError): code = "content_deleted"
class BlobMissing(DomainError): code = "blob_missing"
class SettingInvalid(DomainError): code = "invalid_setting" # key + message
class SettingsInvalid(DomainError): code = "invalid_settings"  # list of SettingInvalid
class UnknownPermission(DomainError): code = "unknown_permission"
class PermissionInvalid(DomainError): code = "permission_invalid"
class ConfigMissing(DomainError): code = "config_missing"    # carries the .env key name only (§3, B16)
```

API §3.3 maps these to HTTP statuses. Messages never contain secrets, tokens, bodies, bank values or personal data.

---

## 11. Setting catalogue (`modules/onboarding/settings_defs.py`)

`ONBOARDING_SETTINGS: tuple[SettingDef, ...]` with exactly these entries (module `onboarding`). Group decides who may
read and change them (A30; endpoints API §17): a confirmed superadmin reads and changes every key; an admin holding
`mailing.toggle`, `mailing_settings.edit` or `ai_settings.edit` reads and changes **only** the keys of group
`mailing_toggle`, `mailing` or `ai` respectively; group `superadmin` (`bank_validation.*`, `privacy.*`) is confirmed
superadmins only; an admin with none of the three sees no settings.

| Key | Type | Default | Constraints | Group | Meaning |
|---|---|---|---|---|---|
| `mailing.enabled` | bool | `false` | | mailing_toggle | Master switch: when off, the scheduler queues nothing and the sender sends nothing (queued emails wait). |
| `mailing.default_interval_days` | int | `60` | 1–730 | mailing | Days between two cycles of an airport, unless the airport has `interval_days_override`. |
| `mailing.cycle_anchor` | enum | `"confirmed"` | `confirmed`, `last_sent` | mailing | What the interval counts from: the confirmation date of the airport's answers, or the sending date of the cycle's request. |
| `mailing.first_email` | enum | `"immediately"` | `immediately`, `next_window` | mailing | When a newly added airport's first request goes out: at once (ignoring the sending window), or in the next window. |
| `mailing.link_validity_days` | int | `30` | 1–180 | mailing | Days a form / reply link stays valid, counted from sending. |
| `mailing.timezone` | timezone | `"Asia/Kolkata"` | IANA | mailing | Zone of the sending window, blackout dates, and the day and month boundaries of limits and budgets. |
| `mailing.window_start` | time | `"10:00"` | < window_end | mailing | Start of the daily sending window (local time). |
| `mailing.window_end` | time | `"17:00"` | | mailing | End of the daily sending window (local time, exclusive). |
| `mailing.window_days` | weekdays | `["mon","tue","wed","thu","fri"]` | | mailing | Weekdays on which emails are sent. |
| `mailing.blackout_dates` | dates | `[]` | | mailing | Local dates on which nothing is sent. |
| `mailing.daily_limit` | int | `150` | 1–500 (addresses per local day) | mailing | Maximum number of addresses (To + CC) emailed per local day. |
| `mailing.hourly_limit` | int, nullable | `null` | 1–500 (addresses per rolling 60 min) | mailing | Maximum number of addresses (To + CC) per rolling 60 minutes; `null` = no hourly limit. |
| `mailing.no_response_retry_days` | int | `60` | 1–730 | mailing | Days after a cycle closed as `no_response` before a new cycle starts (tentative, O5). |
| `mailing.send_order` | enum | `"oldest_due"` | `oldest_due`, `requests_first`, `reminders_first` | mailing | Order in which queued emails are sent. |
| `reminders.enabled` | bool | `true` | | mailing | Whether automatic reminders are sent. |
| `reminders.interval_days` | int | `7` | 1–90 | mailing | Days after the cycle's last request or reminder before the next reminder. |
| `reminders.max_per_cycle` | int | `3` | 0–10 | mailing | Maximum reminders per cycle (manual reminders count). |
| `reminders.after_max` | enum | `"no_response"` | `no_response`, `pause_airport`, `keep_reminding` | mailing | After the last reminder's interval: close the cycle as `no_response`; also pause the airport; or keep sending reminders. |
| `mailing.max_forwards_per_cycle` | int | `3` | 0–10 | mailing | Maximum colleagues an airport can forward the request to per cycle (0 = forwarding off). |
| `bounce.no_to_action` | enum | `"pause_airport"` | `pause_airport`, `use_cc` | mailing | When no usable To address remains: pause the airport, or send to the CC addresses as To. |
| `template.active` | enum | `"reply"` | `reply`, `link`, `zoho` | mailing | Template for new requests and reminders: `reply` (answer by replying), `link` (our hosted form) or `zoho` (the Zoho Forms link of `zoho_forms.form_url`, B74); recorded on each email and never drives logic (E3). |
| `template.version.reply` | enum | `"latest"` | `latest`, `1`, `2`, `3`, `4` | mailing | Version of the `reply` template for new requests and reminders: `latest` (the newest) or a released version, to roll back (B94). Emails already queued keep their version. |
| `template.version.link` | enum | `"latest"` | `latest`, `1`, `2`, `3` | mailing | Version of the `link` template for new requests and reminders: `latest` (the newest) or a released version, to roll back (B94). Emails already queued keep their version. |
| `template.version.zoho` | enum | `"latest"` | `latest`, `1`, `2` | mailing | Version of the `zoho` template for new requests and reminders: `latest` (the newest) or a released version, to roll back (B94). Emails already queued keep their version. |
| `template.version.forward` | enum | `"latest"` | `latest`, `1`, `2`, `3` | mailing | Version of the `forward` template for new forwards: `latest` (the newest) or a released version, to roll back (B94). Emails already queued keep their version. |
| `zoho_forms.form_url` | string, nullable | `null` | ≤ 500 characters (`max_length=500`) | mailing | Public link of the Zoho Forms questionnaire (B73, B74), e.g. `https://forms.zohopublic.in/…/formperma/…`. The `zoho` template's buttons open it with the email's reference in `?ref=`; required while `template.active` is `zoho`. Must start with `https://`. |
| `inbox.check_interval_minutes` | int | `60` | 5–1440 | mailing | Minutes between two mailbox checks. |
| `inbox.folders` | string_list | `["[Gmail]/All Mail","[Gmail]/Spam"]` | | mailing | IMAP folders read for replies and bounces. |
| `ai.fallback_enabled` | bool | `true` | | ai | Use AI when the rules parser reads too few answers. |
| `ai.provider` | enum | `"openai"` | `anthropic`, `openai` | ai | The one active AI provider. |
| `ai.model` | string | `"gpt-4o-mini"` | ≤ 100 characters (`max_length=100`) | ai | Model name sent to the provider; also the key into `ai.prices`. |
| `ai.trigger_threshold_pct` | int | `70` | 0–100 | ai | AI is used when the rules read fewer than this percentage of the questions. |
| `ai.monthly_budget_usd` | number | `10` | 0–1000 | ai | AI spend cap per local month; once reached, AI calls are skipped (`skipped_budget`). |
| `ai.prices` | prices | `{"claude-haiku-4-5":{"input":1.0,"output":5.0,"cachedInput":0.1},"gpt-4o-mini":{"input":0.15,"output":0.6,"cachedInput":0.075}}` | | ai | List prices per model (USD per 1M tokens) used for cost estimates. |
| `ai.usd_to_inr` | number | `88` | 1–1000 | ai | Exchange rate used to show AI spend in ₹. |
| `ai.timeout_seconds` | int | `30` | 5–120 | ai | Timeout of one AI call. |
| `bank_validation.enabled` | bool | `true` | | superadmin | Automatic bank checks when answers arrive (carry-over from the based-on set always applies). |
| `bank_validation.provider` | enum | `"none"` | `none` + registered adapter names (`fake` only in development) | superadmin | Active verification provider adapter; `none` = no paid provider: IFSC lookup, then `ManualVerifier` (a person records the result, `manual` row in `pending`), until a provider is chosen. `manual` is not a choice. |
| `bank_validation.ifsc_lookup` | bool | `true` | | superadmin | Run the free IFSC lookup before the provider. |
| `bank_validation.name_match_threshold_pct` | int | `80` | 0–100 | superadmin | A name-match score below this turns a `valid` result into `name_mismatch`. |
| `bank_validation.monthly_budget_inr` | number | `0` | 0–1000000 | superadmin | Paid checks stop for the local month when reached (0 = no paid checks). |
| `bank_validation.price_per_check_inr` | number, nullable | `null` | 0–1000 | superadmin | Price of one paid check, from the chosen provider; `null` = no paid checks. |
| `bank_validation.notice_on` | enum_list | `["invalid","name_mismatch"]` | `invalid`, `name_mismatch`, `error` | superadmin | Results that draft a validation email to the airport (sent only after approval). |
| `privacy.record_ip` | bool | `false` | | superadmin | Store admins' IP addresses with their change sets (`core_change_set_ips`). Stays `false` until legal / compliance approval (DPDP Act 2023). |
| `privacy.ip_retention_days` | int | `365` | 30–3650 | superadmin | Days after which stored IP addresses are deleted. |

`description` for each = the Meaning text above (one plain sentence). AI prices are list prices to be checked before
go-live; they are settings, so changing them needs no code change. Further rules:

- The **first email** for a newly added airport ignores the sending window when `mailing.first_email = 'immediately'`
  (`ignoreWindow`, F4); the daily and hourly limits still apply. Reminders and revalidations follow the window.
- **Manual sends** ("send reminder now", "start a new cycle now") go out immediately, ignoring the window, and count
  towards the daily and hourly limits; manual reminders also count towards `reminders.max_per_cycle`.
- **Masking before AI is always on** (account numbers, IFSC, emails, phones); it is not a setting.
- `privacy.record_ip` must stay `false` until legal / compliance approval (DPDP Act 2023); only a confirmed superadmin
  can switch it on.

## 12. Permission catalogue (`modules/onboarding/permission_defs.py`)

`ONBOARDING_PERMISSIONS: tuple[PermissionDef, ...]`, exactly these 20 (keys stored with prefix `onboarding.`):

| Key | Label | Admin default | Always on | Group |
|---|---|---|---|---|
| `view` | View onboarding data | ❌ | | general |
| `history.view` | View change history | ✅ | | history |
| `bank_access_log.view` | View bank access log | ❌ | | bank |
| `bank.reveal` | Show full bank details | ❌ | | bank |
| `ai_spend.view` | View AI spend | ❌ | | ai |
| `answers.review` | Review answers | ✅ | | answers |
| `replies.match` | Match replies to airports | ✅ | | answers |
| `reminders.send` | Send reminders now | ✅ | | mailing |
| `airport_mailing.edit` | Edit airport mailing | ❌ | | mailing |
| `mailing.toggle` | Switch automatic mailing on/off | ❌ | | settings |
| `mailing_settings.edit` | Edit mailing and inbox settings | ❌ | | settings |
| `ai_settings.edit` | Edit AI settings | ❌ | | settings |
| `airports.edit` | Add and edit airports and recipients | ❌ | | airports |
| `import.upload` | Import the airport Excel | ❌ | | airports |
| `answers.edit` | Edit answers directly | ❌ | | answers |
| `history.restore` | Restore from history | ❌ | | history |
| `bank.validate` | Run and record bank checks | ❌ | | bank |
| `bank_notices.approve` | Approve bank validation emails | ✅ | | bank |
| `data.export` | Export data (masked) | ❌ | | data |
| `records.delete` | Delete and restore airports and recipients | ❌ | | airports |

Superadmin-only capabilities (never grantable, not in the catalogue): `permissions.manage`, `superadmins.manage`,
`bank.export_full`, `jobs.run`.

Permission defaults and per-admin overrides are written only by confirmed superadmins (`permissions.manage`, §7.2).
`history.restore` restores business records only: restoring a change set of `core_settings`,
`core_admin_permissions`, `core_permission_defaults` or `core_superadmins` additionally needs a confirmed superadmin
(B2, §10.6).

---

## 13. Build phases

One Claude session prompt per phase. Each phase ends green (`uv run pytest`, `uv run ruff check .`,
`uv run ruff format --check .`).

| Phase | Build | Done when | Status |
|---|---|---|---|
| 1 | §2 dependencies, ruff exclude; §3 config keys + `check_settings` + `.env.example`; §10.1 `db.py`; §10.2 `ids.py`; §10.3 `clock.py`; §10.14 exceptions; `alembic.ini` + `migrations/env.py` + `migrations/versions/.gitkeep`; test fixtures §14.1 **except** `crypto` / `hmac` | `tests/test_clock.py` and `tests/test_config.py` pass; `alembic upgrade head` runs (empty) against the test DB | **Done** 2026-10-07 (`26aad81`). The two v2.2.2 follow-ups (`job_connection(engine=None)`, `HMAC_KEYS` id test) were built in phase 2 |
| 2 | §6 base; core models (§7); migration part 1: §7 tables + §9.1 triggers | `test_schema.py` (core part) and `test_triggers.py` pass | **Done** 2026-10-07 (commit "Add core tables, models and history triggers (0001 part 1)"), including the two v2.2.2 follow-ups. Also built ahead of v2.2.3: `job_connection` detaches its connection (a lost `GET_LOCK` is freed), migrations set `lock_wait_timeout = 30` |
| 3 | Onboarding models (§8, §9); migration part 2 (same `0001_initial` file, before the triggers): §8 tables + §9. First the v2.2.3 code (B19): §2 FastAPI floor; §10.1 pool arguments, `DbSession`, `get_session_factory` removed; §14.1 leftover clean-up; §16 recovery steps in `README.md` | `test_schema.py` complete; upgrade → downgrade → upgrade works; the v2.2.3 tests pass | **Done** 2026-10-07 (`875c5c4`), incl. the v2.2.3 code |
| 4 | First the v2.3 change (B20) in `0001_initial` and the model (§8.13): `ck_oba_position`, the columns `removed_at` / `removed_by_user_id` / `live_marker`, the unique key on live accounts, `ck_oba_removed_by`; their `test_schema.py` cases (§14.2). Then §10.4 crypto, §10.5 masking, §10.6 history + `sensitive.py`, §10.7 locking; the `crypto` / `hmac` fixtures of §14.1 | `test_crypto.py`, `test_history.py` pass | **Done** 2026-10-07 (`7a7b369`), incl. v2.3.1 (B21) |
| 5 | §10.8 + §11 settings, §10.9 + §12 permissions, §10.10 Node lookup, §10.11 storage (local + S3 class, S3 tested with a fake client), §10.12 jobs, §10.13 CLI | all tests in §14 pass | **Done** 2026-10-08 (`207abf9`), incl. v2.3.2 (B22); v2.3.3 (B23) follow-up |

`0001_initial` is **one** migration file containing, in order: §7, §8, §9, §9.1. Phases 2–3 build it up; it is not
applied anywhere but the test database until phase 3 is done.

## 14. Tests (required, in `tests/db/`)

### 14.1 Fixtures (`tests/db/conftest.py`)

- All tests in `tests/db/` are marked `db`. If `TEST_DATABASE_URL` is not set, they are **skipped** with the reason
  "TEST_DATABASE_URL not set" (never fail, never fall back to another database).
- `TEST_DATABASE_URL` and `TEST_NODE_DB_NAME` are read through `get_settings()`, which loads `.env` (the local test
  database is the allowed exception in `CLAUDE.md`); the code reads the values, never prints them. Tests that need
  "no key set" patch `get_settings` instead (B18).
- Session-scoped `test_engine`: drops and recreates every table by running `alembic downgrade base` then
  `alembic upgrade head` against `TEST_DATABASE_URL`; creates the stand-in Node table:
  `CREATE TABLE IF NOT EXISTS {TEST_NODE_DB_NAME}.Admins (id INT AUTO_INCREMENT PRIMARY KEY, userId VARCHAR(255),
  firstName VARCHAR(255), lastName VARCHAR(255), email VARCHAR(255), role VARCHAR(50), deletedAt DATETIME NULL,
  password VARCHAR(255))`.
- Leftover clean-up (B19): a run that stopped part-way leaves tables or triggers without a matching version row (MySQL
  commits each DDL statement). If `downgrade base` or the following `upgrade head` fails, `test_engine` drops every
  `core_*` / `onboarding_*` trigger and table and empties `alembic_version_pyservices` (with
  `FOREIGN_KEY_CHECKS = 0`, because the §9 keys are circular), then runs `upgrade head` once more. It does this only
  in the test database (`SELECT DATABASE()` must equal the database named in `TEST_DATABASE_URL`) and never drops
  anything else.
- Function-scoped `db_session`: `connection.begin()`; `Session(bind=connection, join_transaction_mode=
  "create_savepoint")`; yields; rolls back. Trigger tests that expect errors use savepoints so the session stays usable.
- `crypto` / `hmac` fixtures with generated test keys (two keys, to test rotation). Test keys are generated in the
  fixture, never written to files. **Added in phase 4** with `core/crypto.py` (§13); phase 1 builds the other
  fixtures.
- Job tests call `run_job(..., connection=<the test connection>)` (§10.12 step 1), so everything a job commits is
  rolled back with the test (B16). API tests override `get_session` (§10.1) the same way.
  Nothing a test does is committed to the test database, because history rows (triggers) could never be removed again.
- Job-lock tests use two real connections outside the rollback transaction, write **no** history, and clean up their
  own `core_job_runs` rows (job runs have no trigger).
- Time: tests patch `clock.utcnow`; because the models set `created_at`/`updated_at` from it (§6), rules that read
  those columns follow the patched time.

### 14.2 Required test cases

| File | Cases |
|---|---|
| `test_schema.py` | 29 tables exist (27 + `0004`, B73, + `0007`, B89); for every table the column names/types/nullability equal the models (inspect + compare); every constraint name listed in §7–§9 exists; `alembic downgrade base` leaves no table; migrations set `lock_wait_timeout = 30` (B19); the fixture's leftover clean-up recovers a half-applied schema (B19); refusals: invalid ICAO (`vomm`, `VOM1`), invalid IATA, duplicate ICAO incl. soft-deleted, duplicate IATA, missing not-contactable reason, second open cycle, email pointing to another airport's cycle, request email without cycle, `current_answer_set_id` of another airport, second live recipient with the same normalised email (but allowed after soft delete), `hosted_form` + `rules`, confirmed without version, `slot_request` contact without email, `bank_aai_ans` position 4 (positions 2 and 3 allowed, B20), a second live account at the same purpose and position (allowed once the first has `removed_at`), `removed_at` without `removed_by_user_id`, sensitive field change with values, second queued manual job run (but a second scheduled one is fine), `onboarding.view` stored as false, `paused_until` without `pause_code`, attachment > 5 MiB, second open import, `based_on_answer_set_id` of another airport's set (B17); `phone_digits` of `+91 98-765 43210` is `919876543210`; `SELECT @@session.time_zone` is `+00:00` on a fresh connection |
| `test_triggers.py` | UPDATE / DELETE on `core_change_sets` and `core_field_changes` fail with SQLSTATE 45000; secrets: update of values + key id works, update of `field_change_id` fails, delete fails |
| `test_crypto.py` | round trip text/bytes; limit 31 accepts 31 bytes and rejects 32; `LIMIT_NAME` accepts a 200-character Devanagari name (600 bytes) and rejects 201 four-byte emoji (804 bytes); token sizes fit their columns at each limit (31→≤128, 319→≤512, 800→≤1200, 1024→≤1536 bytes); old key decrypts after rotation; `reencrypt` uses the new key; HMAC equal for `0012 3456`/`00123456` and `sbin…`/`SBIN…`, different for another IFSC, different with another key; `normalize_ifsc("SBIN000123")` raises; **B9:** `email_token` is the same for the same email id, purpose and key, differs per purpose, email id and key; form token is 43 URL-safe characters, reply token 20 lowercase hex characters |
| `test_history.py` | lazy change set; `added`/`changed`/`removed` rows; no row when old == new; sensitive recipient email → secrets row, no plaintext in `core_field_changes`; actor snapshot; IP row only when `privacy.record_ip` true; restore recorder requires reason + restore_of; **B3:** `Actor(type="airport", email=…)` (or `name` / `user_id`) → `ValueError` and nothing written, `Actor(type="airport")` → `actor_user_id`/`actor_name`/`actor_email` NULL; `excel_description` / `excel_new_value` on `onboarding_airports` → sensitive (secrets row); **B5:** `diff()` of two answer-set snapshots (rule 7 paths) writes `changed` rows only for differing paths, `contacts.*` and `bank.*` sensitive, `answers.*` plain; **B12:** contacts recorded per field (`contacts.gha.2.email`); a 300-character Devanagari value is stored as UTF-8 (no `\u` escapes, ≤ 1024 bytes); a longer string is stored as `{"__truncated__": …}`; a 2000-byte list raises `ValueError`; `bank_status.bank_aai_ans.1` is **not** sensitive while `bank.bank_aai_ans.1.ifsc` is |
| `test_settings.py` | defaults without rows; validation per type (one valid + one invalid case each); window start ≥ end refused; all-or-nothing (one bad key → nothing written); reset deletes the row; stale lock version refused; `ai.model` of 100 characters accepted, 101 refused (`max_length`); empty string refused |
| `test_permissions.py` | code default; default row beats code; admin row beats default; `view` cannot be false; unconfirmed Node superadmin = admin defaults; confirmed superadmin has all + 4 capabilities; override `None` deletes the row |
| `test_node_admins.py` | live admin found; deleted admin → None; `lookup_any` returns the live row before a deleted one with the same userId, else the most recently deleted (B17); duplicate userId → None + warning logged; `role='user'` returned but the auth rule refuses it; cache hit within TTL (second call does no query); `check_schema` false when a column is missing (rename it in the stand-in table inside the test, restore after) |
| `test_jobs.py` | a run records `running` → `succeeded` with summary; exception → `failed` with the exception class name only; two concurrent scheduled runs of one job → one `skipped`; a manual run whose lock is held stays `queued`; lock released after failure; `lock_name` contains the database and module names; `queue_manual_run` twice → same run, `created=False`; a run with `connection=` leaves no rows after the test's rollback (B16); **B19:** `job_connection` frees a lock that was never released, and two runs never share a connection |
| `test_storage.py` | local save/read round trip; stored bytes on disk are not the plaintext; `sha256` of plaintext; size limit; `delete_content`; `..` key refused; sniffing for PDF/PNG/JPEG/XLSX/other; form-upload key layout; a blob saved in a transaction that rolls back is deleted (B16) |
| `test_clock.py` (in `tests/`, no `db` marker) | IST date of 23:30 UTC; day and month bounds (Oct 2026 IST starts 2026-09-30T18:30Z); naive datetime refused; `iso_z` format |
| `test_config.py` (in `tests/`, no `db` marker) | `Settings(_env_file=None)` without any DB-PRD key works (B16); `check_settings` with a malformed `ENCRYPTION_KEYS`, `HMAC_KEYS` or `NODE_DB_NAME` raises `ValueError` naming the key, and neither `str()` nor `repr()` of the error (nor its `__cause__` / `__context__`) contains the value; `repr(Settings(...))` and a pydantic `ValidationError` on a secret field show no secret value; `get_engine()` without `DATABASE_URL` raises `ConfigMissing("DATABASE_URL")` (with `get_settings` patched, so the real `.env` never supplies it) |
| `test_cli.py` | confirm refuses a non-superadmin / deleted / duplicate user; confirm writes row + history; revoke; list output contains no email addresses |

Tested in the API test suite (API §25), because the logic lives in API services, not in this layer: **B2** restore of
a `core_settings` / `core_admin_permissions` / `core_permission_defaults` / `core_superadmins` change set by an admin
with `history.restore` but without confirmed superadmin → 403, by a confirmed superadmin → works; **B5** confirming an
answer set (and saving an `admin_edit` set) writes the difference rows against the previous current set (`added` for
the first set); **B7** only carry-over results and results that draft a bank notice create change sets (`valid`,
`pending`, `skipped_budget` from the worker → none). B8 needs no DB test.

## 15. Acceptance criteria

The layer is accepted when, on a fresh local MySQL 8 (the `mysql:8.4` test container, B15; a local 8.0.16 or later
is accepted for development):

1. `uv run alembic upgrade head` (migrator user) creates exactly the 29 tables (27 + `0004` + `0007`), 4 circular keys and 6 triggers of
   §7–§9.1; `uv run alembic downgrade base` removes all of them.
2. Every test of §14 passes; `uv run pytest` passes without `TEST_DATABASE_URL` too (db tests skipped).
3. `uv run ruff check .` and `uv run ruff format --check .` pass.
4. No log line, exception message or test output contains a key, token, password, plaintext bank value or email body
   (checked by grepping the pytest log output for the test keys and sample values).
5. `pyservices superadmins confirm` works against the test databases.

## 16. Risks and dependencies

| Item | Effect | Mitigation / owner |
|---|---|---|
| Production MySQL < 8.0.16 or no trigger rights (O1) | Migration fails | Check `SELECT VERSION()` and trigger creation on the target before go-live (server owner) |
| Node changes `Admins` (`sequelize.sync()`) | Logins fail | `check_schema()` at start-up (logs `ERROR node_admins_schema_unreadable`, the app still starts) and in `GET /api/v1/health` (`checks.nodeAdmins = "fail"` → 503; API §5.1) |
| Lost encryption key | Data unreadable | Keys backed up in two places before go-live; never only in `.env` |
| Erasure request (DPDP, O10) | Must overwrite staff details | Sensitive values are in `core_field_change_secrets` (overwritable) |
| Admin deleted in Node | Keeps PyServices access for up to 60 s (Node-lookup cache, §10.10) | Accepted (B17): Node's own 15-minute access tokens are the larger window |
| Migration stops part-way (lost connection, missing trigger rights, an 8.4 difference) | MySQL commits each DDL statement: tables stay without a version row; `upgrade` then fails with "table already exists" and `downgrade` does nothing | Before migrating a server, create and drop a test trigger as the migrator (API §28); recovery below; the test database cleans itself (§14.1) (B19) |

**Recovery from a migration that stopped part-way (B19; also in `README.md` "Database (MySQL)"):** as the migrator,
(1) look at what exists: `SHOW TABLES`, `SHOW TRIGGERS`, `SELECT * FROM alembic_version_pyservices`; (2) fix the
cause (rights, connection, lock); (3) for `0001_initial` on a database without data: drop the triggers that exist,
`SET FOREIGN_KEY_CHECKS = 0`, drop the `core_*` / `onboarding_*` tables, `SET FOREIGN_KEY_CHECKS = 1`, empty the
version table, then `alembic upgrade head`; for a later migration: undo only the statements of that migration that
ran (compare with its `upgrade()`), then `alembic upgrade head`. Never drop tables that hold data without a backup.

**Open items — what to build for now** (ids from `decisions.md` §11; none blocks building):

| # | Open item | For now, build |
|---|---|---|
| O1 | Database / user names, MySQL version and trigger rights | Names exactly as §5 (`pyservices`, `pyservices_migrator`, `pyservices_app`); target MySQL 8.4 LTS (B15); check `SELECT VERSION()` and trigger creation on the target before go-live |
| O2 | Backup policy | Nothing in code; agree before go-live |
| O3 | Target time for reviewing answer sets | Nothing (no deadline column or alert) |
| O4 | Inbound webhook | IMAP polling only (`received_via='imap'`); `webhook` and `provider_event_id` stay unused |
| O5 | Client confirmation of scheduling rules | Every rule is a setting with the §11 defaults |
| O6 | Login approach | §10.10 / API §3.2 exactly as written |
| O7 | Duplicate / invalid ICAO rows in the Excel | Skip them on import (§8.16) |
| O8 | Bank validation provider | `ManualVerifier` + `FakeVerifier` (development/tests) + `IfscLookup`; `bank_validation.provider = 'none'` |
| O9 | Source of the IFSC lookup data | `CsvIfscLookup` (`IFSC_DATA_FILE`, columns `IFSC,BANK,BRANCH`) or `NullIfscLookup` (API §23.7) |
| O10 | Erasure vs permanent history | S9 only: staff details and Excel change-log text as sensitive (overwritable) history values; no erasure tool |
| O11 | Node `POST /admin/create` fix | Nothing in Node; `core_superadmins` backstop (§7.11, §10.13) |
| O12 | Office 365 mailbox | Gmail SMTP / IMAP behind the `Mailer` interface (API) |
| O13 | Domain layout | Nothing in this layer (API CORS rule) |
| O14 | Admins in Node `UserAccounts` | Read only `Admins` (§10.10); `UserAccounts` never grants access |
| O15 | Production admin screens | Nothing in this layer (sample view only, API §26) |
| O16 | Admin upload of attachments | Not built (needs a new `onboarding_attachments.source` value — later migration) |
| O17 | Production MySQL location: same VM or a separate server / RDS; TLS to MySQL and connection-pool size | Local only: `make_engine` exactly as §10.1 (no `ssl` connect args; pool 10 + 10 per process, B19). TLS and the production pool size decided at deployment |
