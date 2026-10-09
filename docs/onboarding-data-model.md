# PyServices — Onboarding data model (v2.2)

Status: **approved design, not yet built** · Updated: 2026-10-05 · Scope: `core` (shared) + `onboarding` module

> **For building, use [`prd-database.md`](prd-database.md) (v2)** — it holds the verified DDL (executed on MySQL
> 8.0.46), the exact constraint names and the core service interfaces. Where it differs from this document (details
> F1–F7 there), the PRD wins.

This is the design reference behind the first Alembic migration in the PyServices repository. Every decision here was
agreed during planning (reasons in [`decisions.md`](decisions.md)); anything still open is listed in
[§12](#12-open-items).

**v2 changes:** independent review applied — Node admin lookup hardened (deleted admins, duplicate `userId`,
exact token checks); soft-delete policy per table; history fully immutable (IP addresses and sensitive values
moved to their own tables); exact id/code collations; composite keys so child rows always belong to their
airport; `superseded` and `bounced` statuses removed, `unknown` added; all files encrypted; 180-day retention
also covers raw submissions; one HMAC over IFSC + account number; byte-based sizes for encrypted columns;
automatic bank validation; inbox reads All Mail + Spam; "none available" for GHA and catering.

**v2.1 changes (alignment with Node, 2026-10-05):** `core_job_runs` (queued and scheduled job runs, "run now", job
health) and `core_superadmins` (PyServices-side confirmation of Node superadmins) — 27 tables; UTC session time
zone on every connection and Asia/Kolkata day boundaries; one MySQL lock per job run; admin list and startup
column check on Node's `Admins`.

**v2.2 changes (pre-build review, 2026-10-05):** database stack and test database decided; correct encrypted
size limits; `pause_code` and indefinite pauses without a sentinel date; form uploads tied to their email;
bank check statuses unified (`queued` added); `draft` and `manual_upload` removed; answer columns renamed to
their question keys; one-queued-run guard on jobs; reply body limit; staff personal details stored as
sensitive history values (erasure insurance); late answers and background-update rules.

---

## 1. Context

- **PyServices** is a separate FastAPI service in its **own git repository**, with its **own MySQL database** on
  the same MySQL server as Node.
- PyServices is **isolated from Node's data**. It relies on Node only for **authentication**: it verifies Node's
  HS256 access token and reads **6 columns** of Node's `Admins` table (see [§10](#10-database-setup)).
- The first module is **onboarding**: emailing Indian airports automatically, collecting their operational and
  banking details, validating bank accounts, reviewing every answer, and keeping a full change history.

## 2. Key decisions

| Topic | Decision |
|---|---|
| Schema style | Typed tables, no EAV. New questions go to `extra_answers` (JSON) until they get columns. Bank data never in JSON. |
| Table groups | `core_*` shared by all modules; `onboarding_*` for this module. |
| Airports | Owned by PyServices. Seeded from the Excel master list; Node's `Airports` is not read. |
| Mailing | Fully automatic, per airport, on a configurable schedule. Admins configure, they don't send batches. |
| Template | A setting only (`template.active`, default `reply`). Recorded on each email, never drives logic. |
| Answers | Every answer set (form or reply) waits for admin/superadmin review. Current data = the set in `airports.current_answer_set_id`. Confirmed sets are never edited. |
| Bank details | Each field encrypted separately (Fernet / MultiFernet). Masked on screen; "Show" reveals one field, permission-checked and logged. Keyed HMAC over IFSC + account number for duplicates and carry-over. |
| Bank validation | Run automatically by our system when an answer set arrives (new or changed accounts only): free IFSC lookup, then the active provider adapter. Results are review warnings; problems produce a validation email to the airport that an admin/superadmin approves first. |
| Replies | Read from Gmail (All Mail + Spam) over IMAP every 60 min (setting). Parsed by rules, AI fallback with mandatory masking. Content kept 180 days. |
| AI | One active provider at a time (Anthropic or OpenAI), switchable. Costs tracked per call, monthly budget cap. |
| History | Git-like change sets + field changes, append-only, kept forever, fully immutable (DB triggers). Sensitive values and IP addresses live in separate tables. Restore by field or whole record. |
| Roles | Node's `admin` and `superadmin` (from `Admins` only). A Node superadmin is a PyServices superadmin only once confirmed in `core_superadmins`, otherwise treated as admin. Superadmin has everything; admin permissions configurable per admin. |
| Time | Stored in UTC (every connection sets `time_zone = '+00:00'`); scheduling, day/month boundaries and display in `Asia/Kolkata` (same as Node's cron). |

## 3. Conventions

| Item | Rule |
|---|---|
| Ids | `id CHAR(36) CHARACTER SET ascii COLLATE ascii_bin` holding a UUIDv7 (time-ordered, generated with the `uuid-utils` package until Python 3.14's `uuid.uuid7()`). **Every column that references an id uses exactly the same type, charset and collation** (MySQL refuses foreign keys otherwise). |
| Text | `utf8mb4` / `utf8mb4_0900_ai_ci`. |
| Codes, emails, keys | `ascii`. Codes that must be exact (ICAO, IATA, setting and permission keys, status values) use `ascii_bin`, so checks like `REGEXP '^[A-Z]{4}$'` are case-sensitive. |
| Empty values | "No value" is always `NULL`, never an empty string (e.g. IATA "None" in the Excel → `NULL`). |
| Time | `DATETIME(6)`, always UTC. Every connection runs `SET time_zone = '+00:00'`, so `CURRENT_TIMESTAMP(6)` defaults are UTC whatever the server's zone. Day and month boundaries (limits, budgets, blackout dates) are computed in `mailing.timezone`. |
| Choices | `VARCHAR … ascii_bin` + `CHECK (col IN (...))`. No MySQL `ENUM`. |
| Booleans | `BOOLEAN`. Tri-state answers (Yes / No / not answered) = `true` / `false` / `NULL`. |
| User references | `*_user_id VARCHAR(255)` = Node `Admins.userId`. No foreign key (different database). |
| Hashes | `BINARY(32)` (SHA-256 or HMAC-SHA256). |
| Foreign keys | Real FKs inside the PyServices database, `ON DELETE RESTRICT`. |
| Same-airport rule | Tables that belong to an airport and are referenced by other airport rows (`cycles`, `emails`, `answer_sets`) have `UNIQUE (id, airport_id)`. Children reference them with **composite foreign keys** `(x_id, airport_id)`, so a row can never point at another airport's cycle, email or answer set. |
| Requires | MySQL **8.0.16+** (enforced `CHECK` constraints, generated columns, JSON). |

### Encrypted columns

- Suffix `_enc`. The **raw Fernet token** (base64url ASCII) is stored in `VARBINARY` (or `MEDIUMBLOB` for bodies),
  with `enc_key_id` on the row.
- Limits are checked on the **UTF-8 byte length of the plaintext** before encrypting. Column size =
  Fernet token length for that maximum: `4 × ceil((57 + 16 × (floor(bytes / 16) + 1)) / 3)`.

| Plaintext (max bytes) | Used for | Column |
|---|---|---|
| 31 | Account number (≤ 20), IFSC (11) | `VARBINARY(128)` |
| 319 | Billing email (≤ 254), references | `VARBINARY(512)` |
| 800 | Names: account holder, bank & branch, fee description, name at bank (200 characters × up to 4 bytes) | `VARBINARY(1200)` |
| 1024 | Sensitive history values | `VARBINARY(1536)` |

### Standard columns

| Tag | Columns |
|---|---|
| **[std]** | `created_at`, `created_by`, `updated_at`, `updated_by`, `lock_version INT NOT NULL DEFAULT 1` (optimistic locking: a stale save is refused with 409 "record changed, reload") |
| **[std+del]** | [std] + `deleted_at`, `deleted_by` (soft delete) |
| **[insert-only]** | `created_at` only; never updated by the application, except columns named in the table's notes |

`*_by` columns are `VARCHAR(255)` (Node user id), `NULL` for system actions.

**`lock_version` guards people's edits only.** It is incremented when a person (or an action on their behalf)
changes a human-editable field. Background updates by the worker — scheduler fields, email sending status,
parsing and bank check results — do not increment it, so admins are not shown "record changed, reload" because
of the scheduler. The same split decides the history: people's changes and business events (confirmations,
pauses by the system, bounces marking recipients) are recorded; routine background status updates are not.

**Soft delete is used only where it makes sense:**

| Table | Policy |
|---|---|
| `onboarding_airports` | Soft delete, **restore only**. The ICAO code stays unique across deleted rows; adding an airport whose ICAO belongs to a deleted one offers "restore" instead, so its history stays in one place. |
| `onboarding_recipients` | Soft delete. Uniqueness only among live rows (generated `alive_marker`), so a deleted address can be added again. |
| Everything else | No soft delete. Configuration and 1:1 rows are updated in place (with history); records are ended by status (cycle `cancelled`, answer set `rejected`, email `discarded`), never deleted. |

## 4. Entity overview

```mermaid
erDiagram
  onboarding_airports ||--|| onboarding_airport_mailing : has
  onboarding_airports ||--o{ onboarding_recipients : has
  onboarding_airports ||--o{ onboarding_cycles : has
  onboarding_airports ||--o{ onboarding_emails : has
  onboarding_airports ||--o{ onboarding_answer_sets : has
  onboarding_airports |o--o| onboarding_answer_sets : "current set"
  onboarding_cycles ||--o{ onboarding_emails : sends
  onboarding_cycles |o--o| onboarding_answer_sets : "closed by"
  onboarding_emails ||--o{ onboarding_email_recipients : "sent to"
  onboarding_recipients ||--o{ onboarding_email_recipients : "was"
  onboarding_emails ||--o{ onboarding_inbound_emails : "answered by"
  onboarding_inbound_emails ||--o{ onboarding_answer_sets : "source of (again after reprocessing)"
  onboarding_inbound_emails }o--o| core_files : "raw .eml"
  onboarding_inbound_emails }o--o| core_ai_calls : "parsed with"
  onboarding_answer_sets ||--|| onboarding_answers : has
  onboarding_answer_sets ||--o{ onboarding_answer_contacts : has
  onboarding_answer_sets ||--o{ onboarding_answer_bank_accounts : has
  onboarding_answer_bank_accounts ||--o{ onboarding_bank_validations : "checked by"
  onboarding_answer_sets ||--o{ onboarding_emails : "validation notice"
  onboarding_answer_sets ||--o{ onboarding_attachments : has
  onboarding_inbound_emails ||--o{ onboarding_attachments : has
  onboarding_attachments }o--|| core_files : stores
  onboarding_imports ||--o{ onboarding_import_rows : has
  onboarding_imports }o--|| core_files : "Excel file"
  core_change_sets ||--o{ core_field_changes : contains
  core_change_sets ||--o| core_change_set_ips : "IP (optional)"
  core_field_changes ||--o| core_field_change_secrets : "sensitive values"
```

`core_job_runs` and `core_superadmins` stand alone (no foreign keys).

### Table list (27)

| # | Table | Purpose |
|---|---|---|
| 1 | `core_settings` | Current value of each setting, per module |
| 2 | `core_permission_defaults` | Default admin permission set, per module |
| 3 | `core_admin_permissions` | Per-admin permission overrides |
| 4 | `core_change_sets` | History: one "commit" (immutable) |
| 5 | `core_change_set_ips` | IP address of an admin change set (optional, deletable after retention) |
| 6 | `core_field_changes` | History: one "diff line" (immutable) |
| 7 | `core_field_change_secrets` | Encrypted old/new values of sensitive field changes (re-encryptable) |
| 8 | `core_files` | Every stored file (all encrypted) |
| 9 | `core_ai_calls` | Every AI call, with tokens and cost |
| 10 | `core_job_runs` | Every job run, scheduled or requested ("run now"), with its result |
| 11 | `core_superadmins` | Node superadmins confirmed in PyServices |
| 12 | `onboarding_airports` | Airport master list |
| 13 | `onboarding_airport_mailing` | Per-airport mailing settings and schedule state |
| 14 | `onboarding_recipients` | People who receive the emails |
| 15 | `onboarding_cycles` | One round of asking an airport |
| 16 | `onboarding_emails` | Every email sent or drafted |
| 17 | `onboarding_email_recipients` | Exact To/CC addresses per email, with bounces |
| 18 | `onboarding_answer_sets` | One submission and its review |
| 19 | `onboarding_answers` | Single answers (1:1 with answer set) |
| 20 | `onboarding_answer_contacts` | Contact lists in the answers |
| 21 | `onboarding_answer_bank_accounts` | Bank accounts (encrypted) |
| 22 | `onboarding_bank_validations` | Every bank validation attempt |
| 23 | `onboarding_attachments` | Files attached to answers or replies |
| 24 | `onboarding_inbound_emails` | Replies and bounces read from Gmail |
| 25 | `onboarding_inbox_state` | Where the inbox reader stopped, per folder |
| 26 | `onboarding_imports` | Excel uploads |
| 27 | `onboarding_import_rows` | Per-row import results |

---

## 5. Core tables

### 5.1 `core_settings` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` | VARCHAR(50) ascii_bin | no | |
| `setting_key` | VARCHAR(100) ascii_bin | no | |
| `value` | JSON | no | Validated against the setting's definition in code before saving |

Unique (`module`, `setting_key`). A missing row means the code default applies. **Secrets are never stored here**
(SMTP/IMAP app password, AI and provider API keys, encryption keys stay in `.env`). Changes are recorded in the
history. Catalogue: [§7](#7-settings-catalogue).

### 5.2 `core_permission_defaults` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` | VARCHAR(50) ascii_bin | no | |
| `permission_key` | VARCHAR(100) ascii_bin | no | e.g. `onboarding.bank.reveal` |
| `allowed` | BOOLEAN | no | |

Unique (`module`, `permission_key`). Editable by superadmins only.

### 5.3 `core_admin_permissions` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` | VARCHAR(50) ascii_bin | no | |
| `admin_user_id` | VARCHAR(255) | no | Node `Admins.userId` |
| `permission_key` | VARCHAR(100) ascii_bin | no | |
| `allowed` | BOOLEAN | no | `true` grants; `false` removes, even if the default allows it |

Unique (`module`, `admin_user_id`, `permission_key`). Resolution order: admin row → default row → code default.
Always-on permissions (`onboarding.view`) cannot be stored as `false` — the API rejects it.
Catalogue: [§8](#8-permission-catalogue).

### 5.4 `core_change_sets` [insert-only, immutable]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` | VARCHAR(50) ascii_bin | no | |
| `occurred_at` | DATETIME(6) | no | |
| `actor_type` | VARCHAR(10) ascii_bin | no | `admin` · `system` · `airport` |
| `actor_user_id` | VARCHAR(255) | yes | |
| `actor_name` / `actor_email` / `actor_role` | VARCHAR(255) / VARCHAR(254) / VARCHAR(20) | yes | Snapshot at the time |
| `source` | VARCHAR(20) ascii_bin | no | `admin_edit` · `review_confirmed` · `review_rejected` · `airport_submission` · `settings` · `permissions` · `superadmins` · `system` · `excel_import` · `restore` · `access` |
| `reason` | VARCHAR(2000) | yes | Required for `admin_edit` and `restore` |
| `timeline_type` / `timeline_id` | VARCHAR(50) / id | yes | Main record, e.g. `airport` — drives the per-airport timeline |
| `related_type` / `related_id` | VARCHAR(50) / id | yes | Cause: answer set, inbound email, import… |
| `restore_of_change_set_id` | id | yes | FK → `core_change_sets` |

Indexes: (`timeline_type`, `timeline_id`, `occurred_at`), (`module`, `occurred_at`), `actor_user_id`, `source`.

### 5.5 `core_change_set_ips` (deletable)

| Column | Type | Null | Notes |
|---|---|---|---|
| `change_set_id` | id | no | PK + FK → `core_change_sets` |
| `ip_address` | VARCHAR(45) ascii | no | |
| `delete_after` | DATETIME(6) | no | `occurred_at` + `privacy.ip_retention_days` |

Written only when `privacy.record_ip` is on (off until legal approval). The retention job **deletes** expired
rows, so `core_change_sets` never needs an exception in its trigger.

### 5.6 `core_field_changes` [insert-only, immutable]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `change_set_id` | id | no | FK → `core_change_sets` |
| `entity_type` / `entity_id` | VARCHAR(50) ascii_bin / id | no | e.g. `onboarding_recipients` / id |
| `entity_label` | VARCHAR(255) | yes | Readable snapshot, e.g. "VOMM: GHA #2" |
| `field` | VARCHAR(100) | yes | Empty for whole-record actions |
| `action` | VARCHAR(10) ascii_bin | no | `added` · `changed` · `removed` · `viewed` · `exported` |
| `old_value` / `new_value` | JSON | yes | **Empty when `is_sensitive`** |
| `is_sensitive` | BOOLEAN | no | If true, the values are in `core_field_change_secrets`. Sensitive = bank fields **and personal details of airport staff** (recipient and contact names, emails, phones) |

Indexes: `change_set_id`, (`entity_type`, `entity_id`).

### 5.7 `core_field_change_secrets` (re-encryptable)

| Column | Type | Null | Notes |
|---|---|---|---|
| `field_change_id` | id | no | PK + FK → `core_field_changes` |
| `old_value_enc` / `new_value_enc` | VARBINARY(1536) | yes | 🔒 e.g. bank fields |
| `enc_key_id` | VARCHAR(20) ascii | no | |

**History protection (triggers):**
- `core_change_sets` and `core_field_changes`: `BEFORE UPDATE` and `BEFORE DELETE` triggers always raise an
  error. **No exceptions**, so columns added later are protected automatically.
- `core_field_change_secrets`: `BEFORE DELETE` always raises; `BEFORE UPDATE` raises if `field_change_id` changes.
  Only the encrypted values and `enc_key_id` can be rewritten — which is what key rotation needs, so an old or
  leaked key can be retired.
- **Erasure insurance:** because staff personal details are sensitive values here, a future erasure request
  (DPDP Act) can be met by overwriting those encrypted values with an "erased" marker — without touching the
  immutable tables or their triggers. Whether and when to erase is still a compliance decision (§12).

### 5.8 `core_files` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` | VARCHAR(50) ascii_bin | no | |
| `purpose` | VARCHAR(30) ascii_bin | no | `attachment` · `raw_email` · `excel_import` |
| `storage_backend` | VARCHAR(10) ascii_bin | no | `local` (development) · `s3` |
| `storage_key` | VARCHAR(500) ascii | no | Unique. e.g. `pyservices/onboarding/attachments/2026/10/<id>`. Public form uploads use `pyservices/onboarding/form-uploads/<email_id>/<id>`: a submission may only reference files under its own email's prefix |
| `original_filename` | VARCHAR(255) | no | Display only |
| `content_type` | VARCHAR(100) | no | Sniffed from the content |
| `size_bytes` | INT | no | Plaintext size. Limits per purpose: attachment 5 MB, raw email 25 MB |
| `sha256` | BINARY(32) | no | Of the **plaintext**, for spotting duplicates; indexed |
| `enc_key_id` | VARCHAR(20) ascii | no | **Every file is encrypted** (attachments often contain cancelled cheques or bank letters) |
| `scan_status` / `scanned_at` | VARCHAR(15) / DATETIME(6) | no / yes | `not_scanned` (default) · `clean` · `infected` · `error` |
| `delete_after` / `content_deleted_at` | DATETIME(6) | yes | Content removed from storage; row kept |

Index: (`delete_after`, `content_deleted_at`).

### 5.9 `core_ai_calls` [insert-only]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` / `purpose` | VARCHAR(50) ascii_bin | no | `onboarding` / `reply_parse` |
| `related_type` / `related_id` | VARCHAR(50) / id | yes | |
| `provider` / `model` | VARCHAR(20) / VARCHAR(100) | no | |
| `status` | VARCHAR(20) ascii_bin | no | `success` · `error` · `skipped_budget` |
| `input_tokens` / `cached_input_tokens` / `output_tokens` | INT | yes | |
| `estimated_cost_usd` | DECIMAL(10,6) | yes | |
| `price_snapshot` | JSON | yes | Prices used for the estimate |
| `masked_values_count` | SMALLINT | yes | |
| `duration_ms` | INT | yes | |
| `error` | VARCHAR(1000) | yes | Never contains reply text |

Index: (`module`, `created_at`). The prompt and the AI response are **never stored**.

### 5.10 `core_job_runs` [insert-only; the worker updates the run columns]

One row per job run, whether started by the schedule or requested from the API ("run now", decision A8).
The API queues a row and returns 202; the worker picks it up. Also feeds the dashboard's job health.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `module` | VARCHAR(50) ascii_bin | no | |
| `job` | VARCHAR(50) ascii_bin | no | `scheduler` · `sender` · `inbox_reader` · `bank_validation` · `retention_cleanup` · `reencryption` |
| `run_trigger` | VARCHAR(10) ascii_bin | no | `schedule` · `manual` |
| `queued_manual_marker` | generated TINYINT | yes | 1 while `run_trigger = manual` and `status = queued`, else NULL |
| `requested_by` | VARCHAR(255) | yes | Node user id for `manual`; `NULL` for the schedule |
| `status` | VARCHAR(15) ascii_bin | no | `queued` · `running` · `succeeded` · `failed` · `skipped` (lock held by another run) |
| `started_at` / `finished_at` | DATETIME(6) | yes | |
| `summary` | JSON | yes | Counts only (e.g. emails sent, replies read); never personal data |
| `error` | VARCHAR(1000) | yes | Never secrets, email content or bank data |

Index: (`module`, `job`, `created_at`), (`status`). Unique (`module`, `job`, `queued_manual_marker`) — at most one
queued manual run per job, enforced by the database; the API returns the existing queued run instead of adding another. Every run takes `GET_LOCK('pyservices:<job>', 0)`; if the lock is
held, the run ends as `skipped`. Operational data, not history: rows older than 180 days are deleted by the
retention cleanup.

### 5.11 `core_superadmins` [std]

PyServices-side backstop for Node's superadmin role (decision N6): a Node `superadmin` gets superadmin rights only
with an active row here; otherwise PyServices treats them as `admin`.

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `admin_user_id` | VARCHAR(255) | no | Unique. Node `Admins.userId` |
| `active` | BOOLEAN | no | `false` = revoked. Rows are never deleted |
| `reason` | VARCHAR(500) | no | Why confirmed or revoked |

The first row is created from the command line (`pyservices superadmins confirm <userId> --reason …`); after that a
confirmed superadmin can confirm or revoke others. Every change is recorded in the history.

---

## 6. Onboarding tables

### 6.1 `onboarding_airports` [std+del]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `icao_code` | CHAR(4) ascii_bin | no | Unique (including deleted rows — restore only). `CHECK (icao_code REGEXP '^[A-Z]{4}$')` |
| `iata_code` | CHAR(3) ascii_bin | yes | Unique when set; `NULL` when unknown. `CHECK (iata_code REGEXP '^[A-Z]{3}$')` |
| `name` | VARCHAR(200) | no | |
| `operator_name` | VARCHAR(255) | no | As written in the Excel |
| `operator_type` | VARCHAR(30) ascii_bin | no | `aai` · `private` · `state_govt` · `psu` · `defence` · `civil_defence_joint` · `other` |
| `state` | VARCHAR(100) | no | |
| `city` | VARCHAR(150) | no | |
| `atc_satco_applicable` | BOOLEAN | no | Default from `operator_type` (`defence`, `civil_defence_joint` → true); editable |
| `email_contactable` | BOOLEAN | no | |
| `not_contactable_reason` | VARCHAR(255) | yes | e.g. "N/A (Military Base)" |
| `is_active` | BOOLEAN | no | Default true |
| `current_answer_set_id` | id | yes | Composite FK (`current_answer_set_id`, `id`) → `onboarding_answer_sets` (`id`, `airport_id`); added after that table exists |
| `last_confirmed_at` | DATETIME(6) | yes | |
| `source` | VARCHAR(20) ascii_bin | no | `excel_import` · `manual` |
| `source_import_id` | id | yes | FK → `onboarding_imports` |

Indexes: unique `icao_code`, unique `iata_code`, `state`, `operator_type`, (`is_active`, `email_contactable`).

**Operator type mapping** (applied on import, reviewed in the preview):

| Operator name | Type |
|---|---|
| AAI only | `aai` |
| IAF / Navy / Coast Guard together with AAI or a civil operator | `civil_defence_joint` |
| IAF / Navy / Coast Guard only | `defence` |
| Govt of … / state bodies (MADC, GUJSAIL, KSIIDC, PSCA, APADCL…) | `state_govt` |
| Public sector companies (SAIL, HAL, NLC…) | `psu` |
| Private companies, "(Private)" (GMR, Adani, BIAL, CIAL, Tata…) | `private` |
| Anything else | `other` (manual choice in the preview) |

### 6.2 `onboarding_airport_mailing` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `airport_id` | id | no | Unique, FK |
| `auto_mailing_enabled` | BOOLEAN | no | Default true when the airport has a usable email |
| `interval_days_override` | SMALLINT | yes | Empty = global default |
| `paused_until` | DATETIME(6) | yes | End of a dated pause. `NULL` with `pause_code` set = paused until resumed |
| `pause_code` | VARCHAR(20) ascii_bin | yes | `admin` · `no_to_recipient` · `restored`. Set = paused. Logic uses only this column |
| `pause_reason` | VARCHAR(255) | yes | Free text shown to people; never used by logic |
| `pause_source` | VARCHAR(10) ascii_bin | yes | `admin` · `system` |
| `next_send_due_at` | DATETIME(6) | yes | Calculated; read by the scheduler |
| `next_send_kind` | VARCHAR(10) ascii_bin | yes | `request` · `reminder` |
| `last_sent_at` | DATETIME(6) | yes | |

Index: (`auto_mailing_enabled`, `next_send_due_at`). `CHECK (pause_code IS NOT NULL OR paused_until IS NULL)`.
Paused = `pause_code` set and (`paused_until` is `NULL` or in the future); a dated pause ends by itself. Changes by
people are recorded in the history; the scheduler's updates to `next_send_*` / `last_sent_at` are not and do not
increment `lock_version`.

### 6.3 `onboarding_recipients` [std+del]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `airport_id` | id | no | FK |
| `name` | VARCHAR(150) | yes | |
| `designation` | VARCHAR(30) ascii_bin | no | `apd` · `terminal_manager` · `other` |
| `designation_other` | VARCHAR(100) | yes | Required when `other` |
| `email` | VARCHAR(254) ascii | no | |
| `email_normalized` | generated `LOWER(TRIM(email))` | no | |
| `phone` | VARCHAR(20) | yes | |
| `mail_role` | VARCHAR(10) ascii_bin | no | `to` · `cc` · `none`. Default `to` for APD, `cc` for Terminal Manager |
| `do_not_contact` | BOOLEAN | no | Default false |
| `do_not_contact_reason` | VARCHAR(255) | yes | Required when `do_not_contact` |
| `bounced_at` / `bounce_reason` | DATETIME(6) / VARCHAR(500) | yes | Last bounce |
| `bounce_count` | SMALLINT | no | Default 0 |
| `source` | VARCHAR(20) ascii_bin | no | `excel_import` · `manual` |
| `source_import_id` | id | yes | FK |
| `alive_marker` | generated TINYINT | yes | 1 while `deleted_at IS NULL`, else NULL |

Indexes: unique (`airport_id`, `email_normalized`, `alive_marker`) — unique among live rows only;
`email_normalized`; (`airport_id`, `mail_role`).

### 6.4 `onboarding_cycles` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `airport_id` | id | no | FK |
| `cycle_number` | SMALLINT | no | Per airport |
| `purpose` | VARCHAR(20) ascii_bin | no | `first_request` · `revalidation` |
| `status` | VARCHAR(20) ascii_bin | no | `awaiting_answer` · `answer_received` · `closed` · `no_response` · `cancelled` |
| `started_at` / `closed_at` | DATETIME(6) | no / yes | |
| `reminders_sent` | SMALLINT | no | Default 0 |
| `last_reminder_at` | DATETIME(6) | yes | |
| `closing_answer_set_id` | id | yes | Composite FK (`closing_answer_set_id`, `airport_id`) → answer sets |
| `cancel_reason` | VARCHAR(255) | yes | Required when `cancelled` |
| `open_marker` | generated TINYINT | yes | 1 when `awaiting_answer` or `answer_received`, else NULL |

Unique (`id`, `airport_id`), (`airport_id`, `cycle_number`) and (`airport_id`, `open_marker`) — at most one open
cycle per airport. Rules: reminders stop while `answer_received`; a rejected review returns the cycle to
`awaiting_answer`; confirmation closes it and starts the next interval; after `no_response` the next cycle starts
`mailing.no_response_retry_days` (60, tentative) later.

### 6.5 `onboarding_emails` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `airport_id` | id | no | FK |
| `cycle_id` | id | yes | Composite FK (`cycle_id`, `airport_id`) → cycles. Required for `request` / `reminder` |
| `answer_set_id` | id | yes | Composite FK (`answer_set_id`, `airport_id`) → answer sets. Set for `bank_validation_notice` |
| `kind` | VARCHAR(25) ascii_bin | no | `request` · `reminder` · `bank_validation_notice` |
| `sequence_in_cycle` | SMALLINT | yes | 1 = request; empty for notices |
| `triggered_by` / `triggered_by_user_id` | VARCHAR(10) / VARCHAR(255) | no / yes | `system` · `admin` |
| `template_key` / `template_version` | VARCHAR(50) / VARCHAR(20) | no | History only |
| `render_context` | JSON | no | Values filled into the template, **without tokens and without the `+onb-` Reply-To address** |
| `subject` | VARCHAR(500) | no | |
| `form_token_hash` / `reply_token_hash` | BINARY(32) | no | Unique each; SHA-256 of high-entropy random tokens |
| `link_expires_at` | DATETIME(6) | no | |
| `message_id` | VARCHAR(255) ascii | no | Unique; generated before sending |
| `status` | VARCHAR(20) ascii_bin | no | `awaiting_approval` (notices only) · `queued` · `sending` · `sent` · `failed` · `unknown` · `discarded` (notices only) |
| `approved_by_user_id` / `approved_at` | VARCHAR(255) / DATETIME(6) | yes | Notices: who approved sending |
| `discarded_by_user_id` / `discarded_at` / `discard_reason` | VARCHAR(255) / DATETIME(6) / VARCHAR(500) | yes | Notices: reason required |
| `queued_at` / `sending_started_at` / `sent_at` / `failed_at` | DATETIME(6) | yes | |
| `attempt_count` | SMALLINT | no | |
| `last_error` | VARCHAR(1000) | yes | Never the password or body |
| `html_size_bytes` | INT | yes | |
| `settings_snapshot` | JSON | no | |

Unique (`id`, `airport_id`), `message_id`, `form_token_hash`, `reply_token_hash`. Indexes: (`status`,
`queued_at`); `sent_at`; (`airport_id`, `sent_at`). Checks: `cycle_id` required unless
`kind = bank_validation_notice`; `awaiting_approval` / `discarded` only for notices.

- **Bounces are per address** (in `onboarding_email_recipients`); the email itself stays `sent`. Lists show
  "has bounces" from its recipients.
- **Crash safety:** the sender sets `sending` + `sending_started_at` before talking to SMTP. A row still
  `sending` after 10 minutes becomes `unknown` and is **never resent automatically**; an admin decides (mark sent,
  or queue again).
- **Limits** count the addresses of emails that are `sending`, `sent` or `unknown` in the period, inside one
  transaction in the single worker process (decision P9).
- **Bank validation notices** are drafted by the system for `invalid` and `name_mismatch` results (account
  masked), wait in `awaiting_approval` until an admin or superadmin with `bank_notices.approve` approves
  (→ `queued`) or discards them (reason required), and count towards the limits when sent.
- The rendered HTML is **not stored** (it contains live tokens); "view sent email" re-renders `template_key` +
  `template_version` + `render_context` with tokens shown as `••••`. Released template versions are never edited.

### 6.6 `onboarding_email_recipients` [insert-only; bounce columns updated later]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `email_id` | id | no | FK |
| `recipient_id` | id | yes | FK |
| `role` | VARCHAR(5) ascii_bin | no | `to` · `cc` |
| `email_address` | VARCHAR(254) ascii | no | Exact address used |
| `bounced_at` / `bounce_reason` | DATETIME(6) / VARCHAR(500) | yes | |

Unique (`email_id`, `email_address`).

### 6.7 `onboarding_answer_sets` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `airport_id` | id | no | FK |
| `cycle_id` | id | yes | Composite FK (`cycle_id`, `airport_id`) → cycles |
| `email_id` | id | yes | Composite FK (`email_id`, `airport_id`) → emails |
| `inbound_email_id` | id | yes | FK → the reply it was read from. **The only link** between answer sets and replies |
| `based_on_answer_set_id` | id | yes | Current set when this one arrived |
| `questionnaire_version` | VARCHAR(20) ascii | no | From `questions.QUESTIONNAIRE_VERSION` (`v3`) |
| `channel` | VARCHAR(20) ascii_bin | no | `hosted_form` · `email_reply` · `admin_edit` |
| `parse_method` | VARCHAR(10) ascii_bin | no | `form` · `rules` · `rules_ai` · `manual` |
| `status` | VARCHAR(15) ascii_bin | no | `needs_review` · `confirmed` · `rejected` |
| `version_number` | INT | yes | Assigned on confirmation only |
| `submitted_at` / `submitted_by_email` | DATETIME(6) / VARCHAR(254) | yes | |
| `raw_payload_enc` | MEDIUMBLOB | yes | 🔒 Exactly what was received |
| `raw_payload_delete_after` / `raw_payload_deleted_at` | DATETIME(6) | yes | `submitted_at` + 180 days, for every channel |
| `extra_answers` | JSON | yes | Never bank data |
| `field_meta` | JSON | yes | Per field: `source` (`form`/`rules`/`ai`/`admin`), `confidence` (`high`/`low`) |
| `reviewed_by_user_id` / `reviewed_at` | VARCHAR(255) / DATETIME(6) | yes | |
| `review_note` | VARCHAR(2000) | yes | Required when `rejected` |
| `enc_key_id` | VARCHAR(20) ascii | yes | |

Unique (`id`, `airport_id`), (`airport_id`, `version_number`). Indexes: (`status`, `submitted_at`),
(`airport_id`, `status`).

- **There is no `superseded` status.** The current set is `airports.current_answer_set_id`; older confirmed sets
  stay `confirmed`. A pending set overtaken by a newer confirmation stays `needs_review` and shows the
  "data changed since this arrived" warning.
- **Confirming** runs in one transaction (isolation `READ COMMITTED`): `SELECT … FOR UPDATE` on the airport row,
  then `SELECT MAX(version_number) … FOR UPDATE`, `version_number = MAX + 1`, status `confirmed`,
  `current_answer_set_id`, `last_confirmed_at`, cycle closed. Two reviewers confirming at once are serialised;
  the second sees the change.
- **Late answers** (decision D14): an answer set may arrive for a cycle that is no longer open (`no_response`,
  `cancelled`, `closed`) or after a newer cycle has started; it is reviewed normally. Confirming it closes the
  airport's open cycle, if any, and the next interval counts from this confirmation.
- Reviewers may correct fields while `needs_review` (each correction recorded, source → `admin`).
  After `confirmed` / `rejected` the set and its child rows are locked, except the bank validation columns and the
  raw-payload retention columns. `admin_edit` sets are confirmed on save.

### 6.8 `onboarding_answers` (no standard columns; changes only with its answer set)

| Column | Type | Null | Question |
|---|---|---|---|
| `answer_set_id` | id | no | PK + FK |
| `slot_format` | BOOLEAN | yes | 1.1 |
| `slot_followup` | BOOLEAN | yes | 1.3 |
| `ppr_mandatory` | BOOLEAN | yes | 1.4 |
| `landing_parking_restrictions` | VARCHAR(500) | yes | 2.2 |
| `atc_satco_not_applicable` | BOOLEAN | yes | 2.3 |
| `security_team_required` | BOOLEAN | yes | 2.4 |
| `gha_none_available` | BOOLEAN | yes | 3.1 — "no approved GHAs" (vs not answered) |
| `catering_none_available` | BOOLEAN | yes | 3.2 — "no approved catering providers" |
| `mro_none_available` | BOOLEAN | yes | 3.3 |

Columns are named after the question keys in `questions.py`; contact categories and bank purposes map to their
questions through a field on `Question` (one explicit map in code). Values the letter does not ask for —
`atc_satco_not_applicable`, the three `*_none_available` flags, `contact_person` and `fee_description_enc` —
are filled by the reply parser or by reviewers / admin edits only (the letter text is verbatim and gains no
questions).

### 6.9 `onboarding_answer_contacts` (no standard columns; changes only with its answer set)

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `answer_set_id` | id | no | FK |
| `category` | VARCHAR(20) ascii_bin | no | `slot_request` (1.2) · `slot_followup` (1.3) · `aocc` (2.1) · `atc` · `satco` (2.3) · `security_org` (2.4) · `gha` (3.1) · `catering` (3.2) · `mro` (3.3) |
| `position` | SMALLINT | no | |
| `organization_name` | VARCHAR(200) | yes | |
| `contact_person` | VARCHAR(150) | yes | |
| `email` | VARCHAR(254) ascii | yes | |
| `email_normalized` | generated | yes | |
| `phone` | VARCHAR(20) | yes | As written |
| `phone_digits` | generated (digits only) | yes | |

Checks: `email` or `phone` required; `slot_request` requires `email`; `slot_followup` requires `phone`.
Unique (`answer_set_id`, `category`, `position`). Index (`category`, `email_normalized`).
One email and one phone per row: a contact with several emails or phones is several rows with the same organisation (B20).

### 6.10 `onboarding_answer_bank_accounts` (created/updated timestamps only; content locked with its answer set)

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `answer_set_id` | id | no | FK |
| `purpose` | VARCHAR(40) ascii_bin | no | Same as the question key: `bank_aai_ans` (4.1) · `bank_landing_parking_housing` (4.2) · `other_agency_fees` (4.3) |
| `position` | SMALLINT | no | `CHECK (position >= 1 AND (purpose = 'other_agency_fees' OR position <= 3))` (B20) |
| `account_holder_enc` | VARBINARY(1200) | yes | 🔒 ≤ 800 bytes |
| `bank_branch_enc` | VARBINARY(1200) | yes | 🔒 ≤ 800 bytes |
| `account_number_enc` | VARBINARY(128) | yes | 🔒 ≤ 20 characters after normalization |
| `ifsc_enc` | VARBINARY(128) | yes | 🔒 Validated `[A-Z]{4}0[A-Z0-9]{6}` before encryption |
| `billing_email_enc` | VARBINARY(512) | yes | 🔒 |
| `fee_description_enc` | VARBINARY(1200) | yes | 🔒 `CHECK (fee_description_enc IS NULL OR purpose = 'other_agency_fees')` |
| `account_hmac` | BINARY(32) | yes | HMAC-SHA256 of `IFSC|account_number` (normalized), separate key; never shown |
| `hmac_key_id` | VARCHAR(20) ascii | yes | Which HMAC key, so it can be rotated |
| `enc_key_id` | VARCHAR(20) ascii | no | |
| `validation_status` | VARCHAR(15) ascii_bin | no | `not_validated` (no check yet) or the status of the latest check: `queued` · `pending` · `valid` · `invalid` · `name_mismatch` · `error` · `skipped_budget` |
| `latest_validation_id` | id | yes | FK → `onboarding_bank_validations` (the full trail is there) |
| `validated_at` | DATETIME(6) | yes | |
| `mismatch_ack_by_user_id` / `mismatch_ack_at` / `mismatch_ack_reason` | VARCHAR(255) / DATETIME(6) / VARCHAR(500) | yes | Required to confirm the answer set while the status is `name_mismatch` |

Unique (`answer_set_id`, `purpose`, `position`) among live accounts; a reviewer's removal marks the row (`removed_at`, `removed_by_user_id`, `live_marker`) and keeps it for its validations (B20; columns in `prd-database.md` §8.13). Index (`account_hmac`).

- **Normalization before HMAC and storage:** account number — remove spaces and hyphens, keep digits and letters,
  **keep leading zeros**; IFSC — trim and uppercase. HMAC input = `IFSC + "|" + account_number`.
- **Carry-over:** same `account_hmac` as an already validated account → `valid` automatically (no new provider
  check, no cost), recorded in the history as "carried over from version N". The same HMAC also flags an account
  used by another airport.
- A name mismatch is a **warning**, never a block: confirming needs an acknowledgement with a reason.

### 6.11 `onboarding_bank_validations` [insert-only; result columns filled when the check completes]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `bank_account_id` | id | no | FK → `onboarding_answer_bank_accounts` |
| `method` | VARCHAR(15) ascii_bin | no | `ifsc_lookup` · `provider` · `manual` · `carry_over` |
| `provider` | VARCHAR(30) | yes | Adapter name, for `provider` |
| `status` | VARCHAR(15) ascii_bin | no | `queued` (waiting for the worker) · `pending` (sent to the provider, waiting for its callback) · `valid` · `invalid` · `name_mismatch` · `error` · `skipped_budget` |
| `name_at_bank_enc` | VARBINARY(1200) | yes | 🔒 Name returned by the provider |
| `name_match_score` | TINYINT | yes | 0–100, compared with the account holder the airport gave |
| `ifsc_bank_name` / `ifsc_branch_name` | VARCHAR(200) | yes | From the IFSC lookup (public data, not encrypted) |
| `provider_reference_enc` | VARBINARY(512) | yes | 🔒 |
| `error_code` / `error_message` | VARCHAR(50) / VARCHAR(1000) | yes | Never contains account values |
| `cost_inr` | DECIMAL(10,2) | yes | |
| `triggered_by` / `triggered_by_user_id` | VARCHAR(10) / VARCHAR(255) | no / yes | `system` · `admin` |
| `requested_at` / `completed_at` | DATETIME(6) | no / yes | |
| `enc_key_id` | VARCHAR(20) ascii | yes | |

Indexes: `bank_account_id`, (`status`, `requested_at`) for pending checks, `requested_at` for the monthly cost.

**Flow (run by our system, not by the airport or the bank):** when an answer set with bank details arrives, each
new or changed account is checked automatically: the free IFSC lookup first, then the active provider adapter
(a penny drop or penny-less check made with SimplyFly's own provider account). Accounts matching an already
validated one are carried over. Asynchronous providers report back through a signed webhook. Results show as
warnings on the answer set during review.

**Adapters:** `BankVerifier` (abstract base class: `verify(account) → VerificationResult`, optional
`handle_callback(request)`), `ManualVerifier` (an admin records the result), `FakeVerifier` (tests) and
`IfscLookup` (free check). Real provider adapters are added once the team has chosen; no data or API change needed.

### 6.12 `onboarding_attachments` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `file_id` | id | no | FK → `core_files` |
| `answer_set_id` / `inbound_email_id` | id | yes | At least one required (`CHECK`) |
| `source` | VARCHAR(20) ascii_bin | no | `form_upload` · `email_attachment` |
| `question_key` | VARCHAR(50) ascii | yes | e.g. `slot_format`; set during parsing or review |

**Retention:** files get `delete_after` (+180 days) when they arrive. It is **cleared as soon as their answer set
enters `needs_review`** (so a slow review never loses evidence), set again to +180 days if the set is rejected,
and stays cleared once the set is confirmed.

### 6.13 `onboarding_inbound_emails` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `received_via` | VARCHAR(15) ascii_bin | no | `imap` · `webhook` |
| `mailbox` / `folder` | VARCHAR(254) / VARCHAR(100) | yes | For `imap`, e.g. `[Gmail]/All Mail`, `[Gmail]/Spam` |
| `imap_uidvalidity` / `imap_uid` | BIGINT | yes | Unique (`mailbox`, `folder`, `imap_uidvalidity`, `imap_uid`) |
| `provider_event_id` | VARCHAR(255) | yes | Unique |
| `message_id` | VARCHAR(255) ascii | no | Unique (placeholder generated if missing) — also removes duplicates across folders |
| `in_reply_to` / `references_header` | VARCHAR(255) / TEXT | yes | |
| `kind` | VARCHAR(15) ascii_bin | no | `reply` · `auto_reply` · `bounce` · `other` |
| `from_address` / `from_name` | VARCHAR(254) / VARCHAR(200) | no / yes | |
| `from_normalized` | generated | no | |
| `to_addresses` / `cc_addresses` | JSON | no / yes | Plaintext; contain the `+onb-` reply token (low risk: not a link; see §9) |
| `subject` | VARCHAR(1000) | yes | |
| `received_at` / `fetched_at` | DATETIME(6) | no | |
| `match_status` | VARCHAR(15) ascii_bin | no | `matched` · `unmatched` · `ambiguous` · `ignored` |
| `matched_by` / `matched_by_user_id` | VARCHAR(15) / VARCHAR(255) | yes | `token` · `in_reply_to` · `sender` · `admin` |
| `matched_airport_id` | id | yes | FK |
| `matched_email_id` | id | yes | Composite FK (`matched_email_id`, `matched_airport_id`) → emails |
| `processing_status` | VARCHAR(25) ascii_bin | no | `received` · `parsed` · `answer_set_created` · `failed` · `ignored` |
| `processing_error` | VARCHAR(1000) | yes | |
| `parse_method` | VARCHAR(10) ascii_bin | yes | `rules` · `rules_ai` |
| `rules_fields_found` | SMALLINT | yes | |
| `ai_call_id` | id | yes | FK → `core_ai_calls` |
| `text_body_enc` / `html_body_enc` | MEDIUMBLOB | yes | 🔒 Plaintext ≤ 5 MB each (MEDIUMBLOB holds 16 MB; Fernet adds ~33 %); larger bodies are cut and flagged in `processing_error` |
| `raw_file_id` | id | yes | FK → `core_files` (encrypted `.eml`) |
| `skipped_attachments` | JSON | yes | Name, size, reason |
| `enc_key_id` | VARCHAR(20) ascii | yes | |
| `content_delete_after` / `content_deleted_at` | DATETIME(6) | yes | +180 days |

Indexes: (`match_status`, `received_at`), `processing_status`, `from_normalized`, `content_delete_after`.
The answer set created from a reply is found through `answer_sets.inbound_email_id` (one direction only).
Matching order: token → In-Reply-To → sender (unique to one airport) → admin. Auto-replies never create answer
sets. Bounces referencing our Message-IDs mark `onboarding_email_recipients` and `onboarding_recipients`.

### 6.14 `onboarding_inbox_state` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `mailbox` | VARCHAR(254) | no | |
| `folder` | VARCHAR(100) | no | `[Gmail]/All Mail` and `[Gmail]/Spam` (one row each) |
| `uidvalidity` / `last_seen_uid` | BIGINT | yes | |
| `last_checked_at` / `last_success_at` | DATETIME(6) | yes | |
| `last_error` | VARCHAR(1000) | yes | |
| `consecutive_failures` | SMALLINT | no | Default 0 |

Unique (`mailbox`, `folder`).

### 6.15 `onboarding_imports` [std]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `file_id` | id | no | FK → `core_files` |
| `sheet_format_version` | VARCHAR(20) | no | |
| `status` | VARCHAR(15) ascii_bin | no | `uploaded` · `preview_ready` · `applying` · `applied` · `cancelled` · `failed` |
| `uploaded_by_user_id` / `applied_by_user_id` / `cancelled_by_user_id` | VARCHAR(255) | yes | |
| `applied_at` / `cancelled_at` | DATETIME(6) | yes | |
| `preview_fingerprint` | BINARY(32) | yes | Apply refused if data changed since preview |
| `rows_total` / `rows_added` / `rows_updated` / `rows_unchanged` / `rows_skipped` / `rows_conflicts` | INT | no | |
| `changes_sheet_imported` | BOOLEAN | no | |
| `change_set_id` | id | yes | FK |
| `error` | VARCHAR(1000) | yes | |
| `open_marker` | generated TINYINT | yes | Unique — one import in progress at a time |

### 6.16 `onboarding_import_rows` [insert-only; `diffs` decisions editable until the import is applied]

| Column | Type | Null | Notes |
|---|---|---|---|
| `id` | id | no | PK |
| `import_id` | id | no | FK |
| `sheet` | VARCHAR(50) ascii_bin | no | `airports` · `changes` |
| `excel_row` | INT | no | Row number in the Excel sheet (`row_number` is reserved in MySQL 8) |
| `icao_code` | VARCHAR(10) | yes | As written |
| `action` | VARCHAR(10) ascii_bin | no | `add` · `update` · `unchanged` · `skip` · `conflict` |
| `skip_reason` | VARCHAR(255) | yes | |
| `diffs` | JSON | yes | Per field: Excel value, current value, decision (`use_excel` / `keep_current`) |
| `raw_values` | JSON | no | |
| `airport_id` | id | yes | FK |

Unique (`import_id`, `sheet`, `excel_row`).

**Import rules:** match on ICAO; duplicate or invalid ICAO rows are skipped (first file: VOKN, VEPU, VOHS, VIKG
duplicates; VAHJR, VEKQI invalid); "None" IATA → `NULL`; "N/A (…)" emails → no recipient,
`email_contactable = false`; an ICAO belonging to a soft-deleted airport → offered for restore. On re-import:
airports missing from the file are left alone; PyServices edits win and conflicts are flagged for a per-field
decision; a changed email creates a new recipient and sets the old one to `mail_role = none`. The "Changes" sheet
is imported once into the history, dated with the import date and labelled "From Excel change log (original
date unknown)", with each row's reason as the change set reason.

---

## 7. Settings catalogue

All in `core_settings`, module `onboarding`. Superadmin-only by default (see permissions).

| Key | Default | Allowed |
|---|---|---|
| `mailing.enabled` | `false` | bool |
| `mailing.default_interval_days` | `180` | 1–730 |
| `mailing.cycle_anchor` | `confirmed` | `confirmed` · `last_sent` |
| `mailing.first_email` | `immediately` | `immediately` · `next_window` |
| `mailing.link_validity_days` | `30` | 1–180 |
| `mailing.timezone` | `Asia/Kolkata` | IANA zone |
| `mailing.window_start` / `mailing.window_end` | `10:00` / `17:00` | HH:MM |
| `mailing.window_days` | `mon`–`fri` | weekdays |
| `mailing.blackout_dates` | `[]` | dates |
| `mailing.daily_limit` | `150` | 1–500 — **addresses** (To + CC) per day |
| `mailing.hourly_limit` | `null` | null or 1–500 — addresses per hour |
| `mailing.no_response_retry_days` | `60` (**tentative**) | 1–730 — days after a `no_response` cycle before a new cycle starts |
| `mailing.send_order` | `oldest_due` | `oldest_due` · `requests_first` · `reminders_first` |
| `reminders.enabled` | `true` | bool |
| `reminders.interval_days` | `7` | 1–90 |
| `reminders.max_per_cycle` | `3` | 0–10 |
| `reminders.after_max` | `no_response` | `no_response` · `pause_airport` · `keep_reminding` |
| `bounce.no_to_action` | `pause_airport` | `pause_airport` · `use_cc` |
| `template.active` | `reply` | existing templates |
| `inbox.check_interval_minutes` | `60` | 5–1440 |
| `inbox.folders` | `[Gmail]/All Mail`, `[Gmail]/Spam` | IMAP folder names |
| `ai.fallback_enabled` | `true` | bool |
| `ai.provider` | `openai` (B51) | `anthropic` · `openai` |
| `ai.model` | `gpt-4o-mini` (B51) | models of the provider |
| `ai.trigger_threshold_pct` | `70` | 0–100 |
| `ai.monthly_budget_usd` | `10` | 0–1000 |
| `ai.prices` | list prices | per model, USD per 1M input / output tokens |
| `ai.usd_to_inr` | `88` | number |
| `ai.timeout_seconds` | `30` | 5–120 |
| `bank_validation.enabled` | `true` | bool — automatic checks when answers arrive |
| `bank_validation.provider` | `none` | `none` (IFSC lookup only, until a provider is chosen) · adapter names |
| `bank_validation.ifsc_lookup` | `true` | bool |
| `bank_validation.name_match_threshold_pct` | `80` | 0–100 — below this the result is `name_mismatch` |
| `bank_validation.monthly_budget_inr` | `0` | number — paid checks stop for the month when reached (0 = no paid checks) |
| `bank_validation.price_per_check_inr` | `null` | number, from the chosen provider |
| `bank_validation.notice_on` | `[invalid, name_mismatch]` | results that create a validation email to the airport |
| `privacy.record_ip` | `false` | bool — enable only after legal/compliance approval |
| `privacy.ip_retention_days` | `365` | 30–3650 |

The first email for a newly added airport ignores the sending window (the daily limit still applies);
reminders and revalidations follow it. Limits count addresses: the sender sums `onboarding_email_recipients` rows
of emails `sending`, `sent` or `unknown` in the period. Manual reminders ("send reminder now") are sent
immediately (ignoring the window) and count towards `reminders.max_per_cycle` and the limits.
Masking before AI is always on (not a setting).

## 8. Permission catalogue

Superadmins have every permission. Four **superadmin-only capabilities** are not catalogue permissions and can
never be granted: `permissions.manage` (permissions and defaults), `superadmins.manage` (confirm / revoke),
`bank.export_full` (full bank export) and `jobs.run` (job endpoints); `bank_validation.*` and `privacy.*` settings
are superadmin-only too. In short: managing permissions and the default set, and **exporting full (unmasked)
bank values**, are superadmin-only and cannot be granted. Admin exports (`data.export`) are always masked.

| Key (`onboarding.` prefix) | Meaning | Admin default |
|---|---|---|
| `view` | View airports, recipients, emails, answers (bank masked) | ✅ always on (cannot be set to false) |
| `history.view` | Change history: timeline and activity feed | ✅ |
| `bank_access_log.view` | Bank "Show" and export log | ❌ |
| `bank.reveal` | "Show" full bank values | ❌ |
| `ai_spend.view` | AI spend dashboard | ❌ |
| `answers.review` | Confirm / reject answer sets | ✅ |
| `replies.match` | Assign / correct a reply's airport | ✅ |
| `reminders.send` | Send a reminder now | ✅ |
| `airport_mailing.edit` | Per-airport mailing settings and To/CC/none | ❌ |
| `mailing.toggle` | Switch automatic mailing on/off | ❌ |
| `mailing_settings.edit` | Global mailing and inbox settings | ❌ |
| `ai_settings.edit` | AI provider, fallback, budget, prices | ❌ |
| `airports.edit` | Add / edit airports and recipients | ❌ |
| `import.upload` | Upload and apply the airport Excel | ❌ |
| `answers.edit` | Edit answers directly (new `admin_edit` set) | ❌ |
| `history.restore` | Restore fields or records | ❌ |
| `bank.validate` | Re-run a bank check, record a manual result | ❌ |
| `bank_notices.approve` | Approve or discard validation emails to airports | ✅ |
| `data.export` | Export CSV / Excel | ❌ |
| `records.delete` | Soft delete airports and recipients | ❌ |

## 9. Security and encryption

| Item | Rule |
|---|---|
| Encryption | Fernet via `MultiFernet` (newest key first). Keys in `.env`, never in the database or shared with Node. `enc_key_id` per row; a re-encryption job moves rows to the newest key, after which an old key can be removed. |
| Encrypted data | All bank fields, name at bank, validation and provider references, raw submissions, reply bodies, **every stored file**, sensitive history values (`core_field_change_secrets`: bank fields and staff personal details). |
| HMAC | Separate key with `hmac_key_id`; `account_hmac` over normalized `IFSC|account_number`. |
| Tokens | Form token: 32 random bytes; reply token: random hex in `+onb-<token>`. Only SHA-256 hashes stored in `onboarding_emails`. The reply token also appears in plaintext in `inbound_emails.to_addresses`; accepted (it is not a link and only lets someone send a reply that still needs review). `render_context` stores neither token nor the `+onb-` address. |
| Reveal | Masked by default; "Show" returns one field, needs `bank.reveal`, logged as `viewed`, cleared from screen after ~30 s. |
| AI | Account numbers, IFSC, emails and phones replaced with placeholders before sending; real values restored locally. **Accepted risk:** account-holder names and bank / branch names are not masked and reach the AI provider. Prompts and responses not stored. |
| Bank validation provider | Must receive the real account number and IFSC (cannot be masked): only the active provider adapter gets them, never logs or AI. Needs a data-processing agreement (DPDP Act). Name at bank and provider reference stored encrypted. Webhooks signature-verified. |
| Retention | Reply bodies, raw `.eml`, unused email attachments and **raw submissions of every channel** deleted after 180 days (metadata kept). Answer sets, files of confirmed sets and history kept forever. IP addresses (if enabled) deleted after `privacy.ip_retention_days`. |
| Erasure | Permanent history vs. the right to erasure (DPDP Act) is open — see §12. |

## 10. Database setup

| Item | Proposal |
|---|---|
| Database | `pyservices` on the existing MySQL server (`utf8mb4`) |
| Connection | Every connection runs `SET time_zone = '+00:00'` (SQLAlchemy connect event). The Node database name is configuration (`NODE_DB_NAME`). |
| Stack | **Sync SQLAlchemy 2.0 + PyMySQL** (decision P12); transaction isolation **`READ COMMITTED`**. A job run uses **one dedicated connection** for its whole run, because `GET_LOCK` belongs to the connection. |
| Constraint names | An Alembic/SQLAlchemy naming convention gives every index, unique key, CHECK and FK a deterministic name of at most 64 characters (hashed suffix when longer). |
| Circular FKs | airports ↔ answer_sets, cycles ↔ answer_sets, emails ↔ answer_sets, bank accounts ↔ bank validations: the second FK of each pair is added in a separate step (`use_alter`). All FKs stay `ON DELETE RESTRICT` (MySQL forbids referential actions on columns used in CHECKs). |
| Tests | A separate local MySQL 8 test database (Docker or the developer's local server, decision P13); each test runs in a transaction that is rolled back. |
| Users | `pyservices_migrator`: DDL on `pyservices.*` (runs Alembic, creates triggers). `pyservices_app`: `SELECT, INSERT, UPDATE, DELETE` on `pyservices.*` only — it cannot drop the history triggers. |
| Node access | `GRANT SELECT (userId, firstName, lastName, email, role, deletedAt) ON <node_db>.Admins TO 'pyservices_app'@'<host>';` — nothing else from Node's database. |
| Alembic | Version table `alembic_version_pyservices`; migrations live only in the PyServices repo. |
| Triggers | Creating triggers with binary logging on may need `log_bin_trust_function_creators` or `SUPER`/`TRIGGER` rights for the migrator — check with whoever runs the MySQL server (the flag is server-wide, so it affects Node's server too). |
| Node schema check | Node changes its schema with `sequelize.sync()` (no migrations). At startup and in `/api/v1/health`, PyServices checks that the 6 granted `Admins` columns are readable and reports a failure instead of failing logins silently. |

**Authentication flow** (mirrors Node's `verifyToken` exactly):
1. Read `Authorization: Bearer <token>`; missing → 403.
2. Verify with `ACCESS_TOKEN_SECRET`, **HS256 only**; expired → `401 {"error":"expired token"}`; any other
   failure → 403.
3. The payload must have `userId` **as a string** and `type == "access"` — this also rejects the `{tokenId, query}`
   tokens Node signs with the same secret.
4. `SELECT userId, firstName, lastName, email, role FROM Admins WHERE userId = ? AND deletedAt IS NULL`
   (Node soft-deletes admins). 0 rows → 403. **More than one row → 403 and a warning log** (Node's `userId` is not
   unique); never guess.
5. `role` must be `admin` or `superadmin`; result cached ~60 s per `userId`. Only `Admins` counts — Node's
   `UserAccounts` never grants access.
6. A Node `superadmin` without an active `core_superadmins` row is treated as `admin`.
7. Permissions from `core_*_permissions`.

The same column grant serves the admin list on the permissions screen.

To be revisited later.

## 11. Background jobs (for later steps)

All jobs run in **one worker process** (decision P9). Every run is a `core_job_runs` row and holds
`GET_LOCK('pyservices:<job>', 0)` while it works. The API never calls SMTP, IMAP, the bank provider or AI itself: it
queues a row and returns 202 (decision A8). Day and month boundaries use `mailing.timezone`.

| Job | Schedule | Uses |
|---|---|---|
| Scheduler | Every few minutes | `onboarding_airport_mailing`, `onboarding_cycles`, `onboarding_emails`, settings |
| Sender | Short interval | `onboarding_emails` (`queued`), limits; turns `sending` older than 10 min into `unknown` |
| Inbox reader | `inbox.check_interval_minutes` (60) | `onboarding_inbox_state` (All Mail + Spam), `onboarding_inbound_emails`, `core_files`, `core_ai_calls` |
| Bank validation | On arrival of an answer set; webhooks | `onboarding_answer_bank_accounts`, `onboarding_bank_validations`, notices in `onboarding_emails` |
| Retention cleanup | Daily | `core_files.delete_after`, inbound email content, `answer_sets.raw_payload_*`, `core_change_set_ips`, `core_job_runs` older than 180 days |
| Re-encryption | On demand after a key change | every `_enc` column, `core_files`, `core_field_change_secrets` |

## 12. Open items

| # | Item | Status |
|---|---|---|
| 1 | Fix duplicate / invalid ICAO rows in the Excel | Later (skipped on import) |
| 2 | Inbound webhook (Gmail push / SES subdomain / IMAP IDLE) | Later; IMAP polling for now |
| 3 | Virus scanning of files | Later; `scan_status = not_scanned` |
| 4 | IP recording | Off until legal/compliance approval |
| 5 | Authentication approach | Revisit later |
| 6 | Client confirmation of scheduling rules | Pending; all rules are settings |
| 7 | AI model choice (Haiku vs OpenAI) | Test on real replies; check current prices |
| 8 | MySQL server version ≥ 8.0.16 and trigger rights | To check |
| 9 | Form variant | Dropped for now |
| 10 | Bank validation provider, penny drop vs penny-less, price, data-processing agreement | Team choosing |
| 11 | Source of the IFSC lookup data (public dataset bundled and updated, or an API) | To decide |
| 12 | Restart 60 days after `no_response` | Tentative, to confirm |
| 13 | Target time for reviewing answer sets | To decide |
| 14 | Backup policy (period; S3 versioning needs a lifecycle rule, or deleted replies outlive 180 days) | To decide |
| 15 | Database and user names in §10 | Proposal, to decide |
| 16 | **Erasure (DPDP Act) vs permanent history:** plaintext old/new values hold airport staff names, emails and phones. **Insurance in place:** staff personal details are stored as sensitive (encrypted, overwritable) history values, so erasure stays possible. | Needs compliance review |
| 17 | **Go-live blocker:** Node's `POST /admin/create` has no role check; the Node team must fix it (`core_superadmins` is our backstop) | Reported |
| 18 | Office 365 mailbox on SimplyFly's domain instead of Gmail (Node already moved) | Later; Gmail for now |
| 19 | Confirm with the Node team that no admin lives in `UserAccounts` | To check |
