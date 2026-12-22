# PRD: Mail provider and its credentials on the Settings page

| | |
|---|---|
| Version | 1.1 · 2026-12-22 (v1.1: `MAIL_PROVIDERS`, §16; B112) |
| Status | Backend built (§13.1 step 1, not committed yet). Frontend and the live check not built. |
| Scope | A superadmin chooses the mail provider (Gmail or Microsoft 365, plus File in development) and enters its credentials on the Settings page. The credentials are stored encrypted in the database; the worker picks up a change without a restart. One migration (`0012`). |
| Decision | **B111** (`decisions.md`). |
| Builds on | [`prd-microsoft-graph-mail.md`](prd-microsoft-graph-mail.md) (B108, B109, B110). Its mailers, inbox sources, error mapping, bookmarks and bounce rule are unchanged; only **where the choice and the credentials come from** changes. |
| Supersedes | The parts listed in §14. Older documents are not edited; where they disagree with this one, this one wins. |

---

## 1. Goal

Today the provider and its credentials live in PyServices' `.env` (`MAIL_BACKEND`, `SMTP_*`, `IMAP_*`, `AZURE_*`).
Changing a secret or switching provider means editing `.env` on a server that IT runs, then restarting the worker.
The expired Microsoft secret of 2026-12-21 showed the cost.

After this change:

- A **Mail provider** section on the Settings page (confirmed superadmins only) holds one account per provider:

  | | Gmail | Microsoft 365 |
  |---|---|---|
  | Address | Gmail address (sends from it, reads it) | Mailbox (sends from it, reads it) |
  | IDs | none | Tenant ID, Client ID |
  | Secret | App password | Client secret |
  | Folders to read | default `[Gmail]/All Mail`, `[Gmail]/Spam` | default `inbox`, `junkemail` |

- One of them is **in use**; switching is one click with a confirmation. In development (`ENVIRONMENT=development`)
  a third choice, **File**, writes emails as `.eml` files and reads nothing; it is the default there.
- A **Test connection** button checks an account without sending anything (§8).
- The worker reads the choice at the start of every sender and inbox-reader run (§6), so a switch or a new secret
  takes effect within a minute, with no restart and no need to stop the worker first.
- `.env` holds no mail keys any more (§10). Secrets are encrypted with the existing `ENCRYPTION_KEYS`, which stay in
  `.env`.

### 1.1 Not in scope

- Certificate sign-in for Microsoft 365: removed (§10). Client secret only, as IT provided.
- More than one account per provider, or a different provider for sending and for reading.
- Telling the Node team when the shared secret changes (B109: Node keeps its own `.env`).
- A dashboard card for the mail provider. The existing signs stay: queued emails show `mailer not configured`, and
  the Inbox card shows the reader's failures.

---

## 2. Where each value lives

| Value | Before | After |
|---|---|---|
| Provider in use | `MAIL_BACKEND` (`.env`) | `core_mail_accounts.active` (§3); development with no account in use → File |
| Gmail address | `SMTP_USERNAME`, `MAIL_FROM_ADDRESS`, `IMAP_USERNAME` | `core_mail_accounts.address` (`gmail` row). One address sends and is read. |
| Gmail app password | `SMTP_PASSWORD`, `IMAP_PASSWORD` | `core_mail_accounts.secret_enc` (`gmail` row), encrypted |
| Microsoft tenant, client, mailbox | `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_MAILBOX` | `core_mail_accounts` (`microsoft` row) |
| Microsoft client secret | `AZURE_CLIENT_SECRET` | `core_mail_accounts.secret_enc` (`microsoft` row), encrypted |
| Folders to read | `inbox.folders` setting (one list for whichever provider) | `core_mail_accounts.folders`, one list per provider (§3.2 moves the current value) |
| Hosts, ports, timeouts | `SMTP_HOST`, `SMTP_PORT`, `SMTP_TIMEOUT_SECONDS`, `IMAP_HOST`, `IMAP_PORT`, `AZURE_TIMEOUT_SECONDS` | Constants in code: `smtp.gmail.com:587` / 20 s, `imap.gmail.com:993`, Graph 30 s |
| Certificate | `AZURE_CERTIFICATE_PATH` | Removed |
| From name, `.eml` folder | `MAIL_FROM_NAME`, `MAIL_FILE_DIR` | Unchanged (`.env`) |
| Encryption keys | `ENCRYPTION_KEYS` | Unchanged (`.env`) |

---

## 3. Database: migration `0012_mail_accounts`

### 3.1 `core_mail_accounts`

One row per provider, created when its details are first saved. No row = not set up.

```sql
CREATE TABLE core_mail_accounts (
  id             CHAR(36)     CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  provider       VARCHAR(20)  CHARACTER SET ascii COLLATE ascii_bin NOT NULL,
  address        VARCHAR(254) NULL,
  tenant_id      CHAR(36)     CHARACTER SET ascii COLLATE ascii_bin NULL,
  client_id      CHAR(36)     CHARACTER SET ascii COLLATE ascii_bin NULL,
  secret_enc     VARBINARY(1024) NULL,
  enc_key_id     VARCHAR(20)  CHARACTER SET ascii COLLATE ascii_bin NULL,
  secret_set_at  DATETIME(6)  NULL,
  secret_set_by  VARCHAR(255) NULL,
  folders        JSON         NOT NULL,
  active         TINYINT(1)   NOT NULL DEFAULT 0,
  active_marker  TINYINT      AS (IF(active = 1, 1, NULL)) STORED,
  check_requested_at DATETIME(6) NULL,
  check_requested_by VARCHAR(255) NULL,
  last_check_at  DATETIME(6)  NULL,
  last_check_ok  TINYINT(1)   NULL,
  last_check_error VARCHAR(200) NULL,
  created_at, created_by, updated_at, updated_by, lock_version   -- [std]
  PRIMARY KEY (id),
  UNIQUE KEY uq_core_mail_accounts_provider (provider),
  UNIQUE KEY uq_core_mail_accounts_one_active (active_marker),
  CONSTRAINT ck_cma_provider CHECK (provider IN ('gmail','microsoft')),
  CONSTRAINT ck_cma_secret_key CHECK ((secret_enc IS NULL) = (enc_key_id IS NULL)),
  CONSTRAINT ck_cma_secret_set CHECK ((secret_enc IS NULL) = (secret_set_at IS NULL)),
  CONSTRAINT ck_cma_ids CHECK (provider = 'microsoft' OR (tenant_id IS NULL AND client_id IS NULL)),
  CONSTRAINT ck_cma_check_ok CHECK ((last_check_at IS NULL) = (last_check_ok IS NULL))
);
```

- `active_marker` follows the `queued_manual_marker` pattern of `core_job_runs`: at most one row is in use. No row in
  use → File in development, **not set up** elsewhere (§5).
- `folders`: a JSON array of 1–10 strings, each 1–100 characters (validated in code, as `string_list` settings). It
  is not secret. The secret is never in a JSON column.
- `secret_enc`: `Crypto.encrypt_text(secret, 500)` with the current key; `enc_key_id` = its key id (as
  `core_field_change_secrets`). The plaintext is at most 500 bytes.
- `last_check_error`: a short fixed text from §8.2, never a server's message.
- `lock_version` moves on a person's save and on a switch, never on the check job's writes (data-model rule).
- `tenant_id` / `client_id` are GUIDs, lower-cased on save.

### 3.2 Data moved by the migration

- If `core_settings` has a row for `inbox.folders` (module `onboarding`), its value becomes the `folders` of a new
  `gmail` row (address and secret empty, not in use), and the setting row is deleted. That is the only setting that
  moves; no `.env` value is read by the migration.
- `ck_cjr_job` on `core_job_runs` gains `'mail_check'` (§8).

### 3.3 Downgrade

Drops `core_mail_accounts`, restores `ck_cjr_job` without `mail_check`, and deletes `core_job_runs` rows of
`mail_check` first. The moved `inbox.folders` value is not put back (a setting back at its default is harmless and
the Settings page shows it).

### 3.4 Models and registries

- `CoreMailAccount` in `core/models/core.py`.
- `CORE_SENSITIVE_FIELDS["core_mail_accounts"] = frozenset()` (history, §11).
- `reencryption` job: rows whose `enc_key_id` is not the current key are re-encrypted, like the other tables it
  already covers.

---

## 4. Secrets: rules

- **Write-only.** No endpoint ever returns a secret, a part of it, its length or its ciphertext. The API returns
  `secretSet`, `secretSetAt`, `secretSetBy` and `secretReadable` only.
- **Replace, never edit.** The form has an empty "Replace secret" field; leaving it empty keeps the saved secret.
- **Never** in logs, exceptions, job summaries, `last_error`, `last_check_error`, history, or the browser's storage.
  The request body that carries a new secret is not logged (the access log never logs bodies already).
- **Decrypted only where used:** inside the worker run that sends or reads (§5), and in the check job. The API
  encrypts on save and never decrypts.
- **Unreadable secret.** If `decrypt_text` fails (`DecryptionFailed`: a database copied to a machine with other
  `ENCRYPTION_KEYS`, or a key removed too early), the account counts as **not set up** (§5) and the page shows
  "The saved secret can't be read on this server. Enter it again." (`secretReadable: false`, computed by the
  `GET` with the same `Crypto`, which decrypts in memory and discards the value). This is also the guard against a
  laptop holding a copy of the production database: without production's keys it cannot send as production.
- Gmail app password: spaces are removed (Google shows it in groups of four); it must then be 16 letters `a–z`
  (any case). Microsoft client secret: 1–500 characters, taken as typed. Like every request string (API §3.1),
  both are trimmed at either end before these checks.

---

## 5. Which mail account is in use (`core/mail_accounts.py`, new)

```python
@dataclass(frozen=True)
class MailAccount:            # decrypted; lives only inside one worker run or check
    provider: Literal["gmail", "microsoft"]
    address: str              # From, reply addresses, the mailbox read
    folders: tuple[str, ...]
    secret: SecretStr
    tenant_id: str | None
    client_id: str | None

@dataclass(frozen=True)
class MailChoice:
    kind: Literal["file", "account", "not_set_up"]
    account: MailAccount | None     # kind == "account" only
    address: str | None             # the in-use row's address, also when not_set_up because of the secret
    folders: tuple[str, ...]        # () for file / no row
    reason: str | None              # not_set_up only: "no provider in use", "details incomplete", "secret unreadable",
                                    # "file is for development only"

def current_choice(session: Session, settings: Settings, *, decrypt: bool) -> MailChoice
```

- Reads the row with `active = 1`.
  - None: `file` when `settings.is_development`, else `not_set_up` / "no provider in use".
  - Found, but address, secret, or (Microsoft) tenant or client missing: `not_set_up` / "details incomplete".
  - Found and complete: with `decrypt=True` the secret is decrypted (`DecryptionFailed` → `not_set_up` /
    "secret unreadable"); with `decrypt=False` (API reads) `account` is None and `kind` is `account`.
- `file` never comes from a row, so a production database cannot make a server write files instead of sending.
- `get_mailer(choice, settings) -> Mailer` replaces `get_mailer(settings)`: `FileMailer` for `file`, `SmtpMailer`
  for a Gmail account (`smtp.gmail.com:587`, STARTTLS, address + app password), `GraphMailer` for a Microsoft
  account. `not_set_up` → a `Mailer` whose `send` raises `MailerNotConfiguredError` (the sender already handles it,
  B31: the email waits, no attempt used).
- `get_inbox_source(choice) -> InboxSource | None`: `ImapSource` (`imap.gmail.com:993`, the same address and app
  password) or `GraphSource`; None for `file` and `not_set_up` (nothing is read).
- `GraphAuth` keeps its process-wide cache keyed on tenant, client and secret (`core/graph.py: get_graph_auth`),
  so a new secret gets a new token at once and an unchanged one keeps its token across runs.

---

## 6. Who reads it

The `Settings` properties `sender_address`, `sender_address_keys`, `mailbox_address` and `mailbox_address_keys` are
removed. Each user reads `current_choice` instead:

| Where | Change |
|---|---|
| `worker.py: build_registry` | No mailer argument. The `sender` and `inbox_reader` jobs get `settings` only. `inbox_reader_has_work` reads the choice itself (address and folders, `decrypt=False`). |
| `jobs/sender.py` | At the start of each run: `choice = current_choice(session, settings, decrypt=True)`, `mailer = get_mailer(choice, settings)`, kept for the run. The reply address (`services/emails.py: reply_address`) takes the choice's address (File: `FILE_BACKEND_FROM`, as today). `not_set_up` → `mailer not configured` (unchanged text and handling). Tests inject a mailer factory, as today they inject the mailer. |
| `jobs/inbox_reader.py` | At the start of each run: the choice gives the mailbox (state rows), the folders (replacing `self.settings["inbox.folders"]`) and the source. `file` / `not_set_up` → log `inbox_not_configured` with the reason (no address, no key name) and read nothing; processing of stored replies still runs, as today when no mailbox is set. The forward exclusion uses the choice's address. Tests keep their `connect` injection. |
| `services/dashboard.py: _inbox`, `services/replies.py: inbox_folders` (`GET /inbox`) | The current mailbox and folders come from the choice (`decrypt=False`) instead of `Settings.mailbox_address` and `inbox.folders`. |
| `dev_router.py` (`POST /test-email`) | Builds its mailer from the choice (a `mail_choice` dependency, so its tests need no database); `backend` becomes `Literal["file", "gmail", "microsoft"]`; `not_set_up` → 503 with the reason, as a missing Gmail key answered before. |
| `settings_defs.py` | `inbox.folders` is removed from the catalogue (§3.2 moved its value). |

A run that started before a switch finishes on the account it started with. The next run uses the new one. The
inbox bookmarks are per mailbox and folder (B108), so switching back resumes each provider where it stopped.

---

## 7. API (module `onboarding`, confirmed superadmins only)

All four use the existing `Superadmin` dependency (`require_superadmin()`, as `/jobs`): anyone else gets 403.
Errors follow API §1 (`{"error","message","code"?,"details"?}`). Changes are recorded in module `core`, source
`settings`, one change set per request (§11).

### 7.1 `GET /mail-accounts`

```json
{
  "inUse": "microsoft",                // "file" | "gmail" | "microsoft" | null (not set up)
  "notSetUpReason": null,              // §5 reason when the provider in use cannot send, else null
  "fileAvailable": true,               // ENVIRONMENT=development
  "accounts": [
    {
      "provider": "gmail",             // both providers always listed; a missing row shows empty values
      "address": "…",                  // null when not saved
      "tenantId": null, "clientId": null,
      "folders": ["[Gmail]/All Mail", "[Gmail]/Spam"],   // the default when no row
      "secretSet": true, "secretSetAt": "2026-12-22T09:00:00Z", "secretSetBy": {user ref},
      "secretReadable": true,          // null when no secret
      "complete": true,
      "inUse": false,
      "check": {"requestedAt": null, "at": "…Z", "ok": true, "error": null},
      "lockVersion": 3,                // null when no row
      "updatedAt": "…Z", "updatedBy": {user ref}
    },
    { "provider": "microsoft", … }
  ]
}
```

### 7.2 `PATCH /mail-accounts/{provider}`

(PATCH, not PUT: the API's CORS rule allows GET, POST and PATCH only, as `PATCH /settings`, which also creates or
updates.)

`provider` ∈ `gmail`, `microsoft` (else 404). Creates the row or updates it.

```json
{ "address": "avex@simplyfly.aero",
  "tenantId": "…", "clientId": "…",       // microsoft only; sent for gmail → 422
  "secret": "…",                          // optional: absent or null keeps the saved one
  "folders": ["inbox", "junkemail"],
  "lockVersion": 3,                       // required when the row exists (null when creating); stale → 409 `stale`
  "reason": "New secret from IT" }        // optional, as PATCH /settings
```

Validation (422 `validation_failed`, every error with its field; messages name the field, never the value):
address a valid email (lower-cased); tenant and client GUIDs; secret per §4; folders 1–10 distinct strings of 1–100
characters. A partial save is allowed (an account can be saved without its secret and finished later), except that
the account **in use** must stay complete: a save that would leave it incomplete → 422 `mail_account_in_use`.

Saving the account in use takes effect on the worker's next run. A new secret clears the last check result
(`last_check_*` set to NULL), because it described the old secret.

Answer: the `GET` body.

### 7.3 `POST /mail-accounts/in-use`

```json
{ "provider": "microsoft", "reason": "…" }   // "gmail" | "microsoft" | "file"
```

- `gmail` / `microsoft`: its row must exist and be complete with a readable secret, else 422
  `mail_account_incomplete` (details name what is missing: `address`, `secret`, `tenantId`, `clientId`,
  `secretUnreadable`). One transaction clears `active` on the other row and sets it on this one (each `lock_version`
  + 1).
- `file`: only when `fileAvailable`, else 422 `file_not_available`. Clears `active` on every row.
- Choosing the provider already in use → 200, nothing written.
- No `lockVersion`: the switch does not depend on the account's details beyond the completeness check, which runs in
  the same transaction with the rows locked (`SELECT … FOR UPDATE`).

Answer: the `GET` body.

### 7.4 `POST /mail-accounts/{provider}/check`

Sets `check_requested_at` / `check_requested_by` on the row (404 `not_found` when there is no row; 422
`mail_account_incomplete` when it is not complete). Answers **202** with the `GET` body; the result appears in
`check` within about 15 seconds (§8). Requesting again while a check is pending restarts its time (the page
waits a minute for the worker, then says it has not run; a new request waits again). Not recorded in
history (it changes no business data), and `lock_version` does not move.

---

## 8. The `mail_check` job

### 8.1 Running

- Registered in `build_registry` as `mail_check`, `has_work` = a row with `check_requested_at IS NOT NULL`, checked
  every tick (15 s; `CADENCE_SECONDS["mail_check"] = 15`). Added to `REGISTERED_JOBS` and to the job list of
  `GET /jobs` (manual runs from the Jobs page also work and check every pending row).
- For each pending row: decrypt, check (§8.2), then write `last_check_at`, `last_check_ok`, `last_check_error` and
  clear `check_requested_*`, in one commit per row. A failure of one row does not stop the next.
- Summary: `{"checked": n, "ok": n, "failed": n}`.
- **Never sends an email and never changes the mailbox.**

### 8.2 What it checks

| Provider | Steps | `last_check_error` on failure |
|---|---|---|
| Gmail | SMTP: connect `smtp.gmail.com:587`, STARTTLS, log in, `QUIT`. IMAP: connect `imap.gmail.com:993`, log in, `SELECT` each folder read-only, log out. | `smtp connect`, `smtp tls`, `smtp login`, `imap connect`, `imap login`, `folder not found: <name>`, `secret unreadable`, `timeout` |
| Microsoft | Token (client credentials). `GET /users/{address}/mailFolders/{folder}?$select=id` for each folder. | `sign-in refused` (400/401 from the token endpoint), `mailbox not found` (404 on the first folder of a well-known name, or `ErrorInvalidUser`), `no access to mailbox` (403), `folder not found: <name>`, `graph unavailable` (5xx, 429, transport), `secret unreadable`, `timeout` |

The folder name in the error comes from our own `folders` list, never from a server answer. The Microsoft check
cannot prove `Mail.Send` without sending; the page says so under the result ("Sending is proved by the first email
sent"). For the current app `Mail.Send` is confirmed by the live check of 2026-12-21 (B109 → B111).

---

## 9. Settings page (Frontend-onboarding)

A new **Mail provider** card on `Settings.tsx`, shown only to superadmins (the page already knows the user's role),
above the existing cards. Its own query (`GET /mail-accounts`) and mutations; it does not go through the page's
pending-changes bar, because secrets must not sit in shared page state.

- **Top line:** "In use: Microsoft 365 (avex@simplyfly.aero)" with a green tag, or a red Alert "Mail is not set up:
  <reason>. Emails wait in the queue until a provider is in use." In development, "In use: File (emails are saved
  to out/mail)".
- **One panel per provider** (antd `Card` or `Collapse` panels; File has no panel, only the switch):
  - Fields as in §1. Secret: a password `Input` labelled "Replace secret", empty, with the hint "Saved on
    22 Dec 2026 by Kabilesh" or "Not saved yet"; when `secretReadable` is false, a warning Alert with §4's text.
  - Folders: the same tag-list input as other list settings, with the provider's names as help text (B108).
  - Buttons: **Save** (opens the existing `ActionModal` with an optional reason, as the page's Save), **Test
    connection** (disabled until complete; shows "Checking…" and polls the `GET` every 3 s until `check.at` is newer
    than the request, at most 60 s), **Use this provider** (disabled when incomplete or already in use; a
    confirmation modal: "Switch mail to Microsoft 365? New emails are sent from avex@simplyfly.aero and replies are
    read from it from the worker's next run (within a minute).").
  - Check result line: "Connection OK · 22 Dec 2026, 14:05" or "Failed: sign-in refused · …".
- In development a small **Use File** button beside the top line.
- After any save or switch the query is refetched; a 409 shows the standard "changed by someone else, reload"
  message used by the other cards.
- The "Folders to read" row and its help text leave the Mailing card (the key is gone, §6); its label in
  `settingLabels.ts` moves to the new card.

---

## 10. Configuration and code removed

- `core/config.py`: remove `mail_backend`, `smtp_host`, `smtp_port`, `smtp_username`, `smtp_password`,
  `smtp_timeout_seconds`, `mail_from_address`, `imap_host`, `imap_port`, `imap_username`, `imap_password`, all
  `azure_*` fields, the `_imap_defaults_to_smtp` validator, the four address properties (§6), and the
  `check_settings` rule about a secret and a certificate. `Settings` ignores unknown keys (`extra="ignore"`), so an
  old `.env` that still has them starts normally; they are simply not read.
- `core/graph.py`: remove certificate sign-in (`Certificate`, `load_certificate`, `ASSERTION_TYPE` and the
  client-assertion branch of `GraphAuth`); `GraphAuth` takes tenant, client and secret, and `get_graph_auth` takes
  the `MailAccount`. Remove `open_graph_source(settings)`'s reading of `Settings`
  (it takes the `MailAccount`). `NOT_CONFIGURED` / `KEYS` go.
- `core/mailer.py`: `SmtpMailer` takes host, port, timeout, username, password and from address as arguments (no
  `Settings`); `get_mailer` per §5.
- `core/imap.py`: `open_imap(account)` takes the address and app password from the `MailAccount`.
- `.env.example` and `README.md`: the mail keys go; a short "Mail provider" section points to the Settings page.
  `MAIL_FROM_NAME` and `MAIL_FILE_DIR` stay.
- Tests that build `Settings(mail_backend=…, smtp_…=…, azure_…=…)` (34 places in 13 files) move to a `MailChoice`
  / `MailAccount` built in `tests/fakes.py`.

---

## 11. History

- Entity type `core_mail_accounts`, entity id = the row id, label "Mail provider: Gmail" / "Mail provider:
  Microsoft 365", module `core`, source `settings`.
- Recorded fields: `address`, `tenantId`, `clientId`, `folders`, `inUse` (old → new), all non-sensitive.
- **The secret:** recorded as field `secret` with old/new values `"not set"` / `"set"` on the first save and
  `"set"` / `"replaced"` on a replacement. The secret itself is never recorded, not even in
  `core_field_change_secrets`: that table is never deleted from, so a secret recorded there would outlive every
  rotation.
- A switch is one change set holding `inUse` on both rows.
- The check job's writes and `check_requested_*` are not recorded.

---

## 12. Switching (runbook, replaces Graph PRD §8)

On a server where migration `0012` has run:

1. Settings → Mail provider → **Microsoft 365**: tenant ID, client ID, client secret, mailbox, folders `inbox`,
   `junkemail` → **Save**.
2. **Test connection** → "Connection OK".
3. **Use this provider** → confirm. The worker's next sender and inbox runs use it; no restart, no need to stop the
   worker.
4. Dashboard → the Inbox card shows a check within a minute; send a reminder to the TEST airport and reply; the reply
   appears matched on TEST.

Back to Gmail: the same with the Gmail panel. Both accounts stay saved, so switching back and forth is step 3 alone.

**First deployment:** the migration moves only `inbox.folders`. Until a superadmin completes step 1–3, a production
server sends nothing and reads nothing (emails wait in the queue, §5). Deploy with mailing paused, or do steps 1–3
right after the deploy. The old mail keys in `.env` can then be deleted at any time.

**Replies to the previous address** (Graph PRD R5) still apply: keep Gmail forwarding to the new mailbox for one
request cycle after a switch.

---

## 13. Build order

### 13.1 Commits

1. **Backend.** Migration `0012`, `CoreMailAccount`, `core/mail_accounts.py`, the config and certificate removal
   (§10), the jobs and services of §6, the re-encryption job, the four endpoints (§7), history (§11), the
   `mail_check` job (§8), `.env.example` and `README.md`. (Planned as two commits; one, because migration `0012`
   adds `mail_check` to `ck_cjr_job`, and the job lists, the registry and that CHECK must agree, a test holds.)
2. **Frontend:** the Mail provider card (§9), the Mailing card without "Folders to read", labels.
3. **Live check** (dummy airports only): save the avex account from the page, test, use it, send to the TEST
   airport, reply, see it matched; switch to Gmail and back and see both resume.

### 13.2 Tests (all offline)

- Migration: up and down on the test database; the `inbox.folders` move (row present / absent).
- `current_choice`: each kind and reason; development vs production; an unreadable secret (a `Crypto` with another
  key) → `not_set_up`; `file` never from a row.
- Secrets: never in any API answer (assert on the raw JSON of every endpoint), never in history rows, never in log
  records (caplog over a save, a switch, a send and a check); Gmail app password normalisation; the 500-byte limit.
- API: permissions (admin with every permission → 403, unconfirmed superadmin → 403); `PATCH` create / update /
  stale / keep-secret / clear-check-on-new-secret / in-use must stay complete; `in-use` incomplete, file outside
  development, same provider, the one-active constraint.
- Sender and inbox reader: a switch between two runs changes the mailer and the mailbox; `not_set_up` keeps emails
  queued without an attempt; the folders come from the row.
- `mail_check`: each error text of §8.2 with fakes (`FakeGraph` and `FakeImap` in `tests/fakes.py`, and a fake `smtplib.SMTP` like the one
  `tests/conftest.py` installs); nothing
  sent; one failing row does not stop the next.
- Re-encryption covers `core_mail_accounts`.

---

## 14. What this supersedes

| Document | Section | Now |
|---|---|---|
| `prd-microsoft-graph-mail.md` | §1 (switch by `.env` key), §4 (settings), §8 (runbook), certificate parts of §3 and §5.1 | §1, §2, §10, §12 |
| `prd-api.md` | §2 Configuration (`SMTP_*`, `IMAP_*`, `MAIL_BACKEND` in `.env`) | §2, §10 |
| `prd-database.md` | §11 `inbox.folders` | §3.2, `core_mail_accounts.folders` |
| `decisions.md` | B108 (`MAIL_BACKEND=graph`, certificate recommended), B109 ("switching is `MAIL_BACKEND` alone", `AZURE_*` keys, Mail.Send unknown) | **B111** |

---

## 15. Risks

| # | Risk | Handling |
|---|---|---|
| M1 | A superadmin account is taken over and mail is pointed elsewhere. | Superadmins only (confirmed), every change in History with its author, secrets write-only. Same exposure as the other superadmin settings. |
| M2 | Database backups now hold the mail secrets. | Encrypted with `ENCRYPTION_KEYS`, which are not in the database; re-encrypted on key rotation. |
| M3 | A production database copy on a laptop sends as production. | The laptop's own keys cannot decrypt the secret → not set up (§4). Holds only while laptops never get production's `ENCRYPTION_KEYS`. |
| M4 | First deployment leaves production without mail until the details are entered. | §12 "First deployment"; emails wait, nothing is lost. |
| M5 | The shared Microsoft secret (B109) expires or is renewed by IT. | Enter the new secret on the page (§12 step 1–2), no server access; Node's `.env` still needs its own update. |
| M6 | The check passes but sending fails (`Mail.Send` missing on a future app). | §8.2 says so on the page; the first send fails with `send login`-type errors and the email waits (B31). |

---

## 16. Changes in v1.1: the providers a server offers (B112)

The client needs Microsoft 365; Gmail is for local testing. A server shows Gmail only when told to.

- **`MAIL_PROVIDERS`** (`.env`, `Settings.mail_providers`): the providers offered, comma-separated, in the order the
  page shows them; default `microsoft`. `check_settings` refuses an empty list or a name other than `gmail` /
  `microsoft` ("MAIL_PROVIDERS is malformed"). It is a deployment choice, not a credential, so §1's "no mail keys in
  `.env`" still holds for everything else.
- **API (§7):** `GET /mail-accounts` lists only the offered providers, in that order. `PATCH`, `POST in-use` and
  `POST check` for a provider not offered → 422 `provider_not_offered`.
- **Choice (§5):** a row in use whose provider is not offered → `not_set_up`, reason "provider not offered". Nothing
  is sent or read; queued emails wait. When an offered provider is put in use, the queue goes out through it: the
  sender reads the provider at the start of every run and builds each email's From and reply address at send time
  (user, 2026-12-22: "if we select the provider, all the queued mails also must be sent via the selected provider").
- **Page (§9):** the Gmail | Microsoft 365 switch shows only when more than one provider is offered; with one, the
  card is that provider's form. The not-set-up alert names the reason in plain words.
- **One Save (user, 2026-12-22):** the panel's Save saves the details and puts the provider in use (one confirmation:
  "Save and use Microsoft 365?" with the address mail will come from, the queue included); the separate "Use this
  provider" button of §9 is gone. Save is also enabled with nothing changed while a complete account is not in use,
  and then only puts it in use. An account still incomplete after the save is kept but not put in use. `PATCH
  /mail-accounts/{provider}` takes `use: true` (default false): after the save, in the same transaction, the account
  is put in use when it is ready (`not_ready` empty: complete and its secret readable), else it is just saved. One
  request, so a save and its switch never split. `POST in-use` stays for API callers. Test connection stays its own
  button.
- Rejected: hiding Gmail in the frontend only (`VITE_` key): the API would still accept it; keeping a dropped
  provider sending until switched (user: mail follows the selected provider).
