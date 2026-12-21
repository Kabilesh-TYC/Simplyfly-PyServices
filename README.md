# PyServices

One Python FastAPI app that sits next to `Backend/` and `Frontend/` and holds one module per feature.
Modules live in `pyservices/modules/<name>/` and are mounted at `/api/v1/<name>`. Shared code lives in
`pyservices/core/`.

Current modules:

| Module       | Prefix               | What it does                                                                   |
|--------------|----------------------|--------------------------------------------------------------------------------|
| `onboarding` | `/api/v1/onboarding` | Email templates that ask Indian airport operators for operational data (no routes yet) |

## Install

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). uv manages the virtualenv (`.venv/`) and the
lockfile (`uv.lock`), so do not use `pip`.

```sh
cd PyServices
uv sync                 # creates .venv, installs the app (editable) plus the dev group (pytest, ruff, httpx)
cp .env.example .env    # then fill in the ONBOARDING_* values
```

Dependencies are changed with uv so that `pyproject.toml` and `uv.lock` stay in sync:

```sh
uv add <package>             # runtime dependency
uv add --dev <package>       # dev-only dependency (the [dependency-groups] dev table)
uv lock --upgrade-package <package>
```

## Run

```sh
uv run uvicorn pyservices.main:create_app --factory --reload   # http://localhost:8000/api/v1/health
uv run pyservices-worker                                         # the worker (jobs: sending, inbox, ...)
uv run pyservices dev                                            # development: both, in one terminal (port 8080)
uv run pytest
uv run ruff check . && uv run ruff format --check .
```

**`pyservices dev`** (development only, `ENVIRONMENT=development`; B76) starts the API with reload on
`127.0.0.1:8080` (`--port` to change; set `PUBLIC_BASE_URL` to match) and the worker as a second process, and restarts
the worker when a `.py` or `.j2` file under `pyservices/` changes, so there is no need to restart it by hand after a
code change. A restart lets the worker finish its current job first (killed after 60 s). Ctrl+C stops both. Stop a
worker started separately first (a second one only skips its runs, but its logs are confusing). On a server the API
and the worker run as two services (P9), never with this command.

### Settings

Settings come from real environment variables and from an env file (see `.env.example`). When a
variable is set in both places, the environment variable wins.

The env file is `PyServices/.env`. It is found from the package location, not the working directory,
so `uv run --project PyServices ...` from the repo root reads the same file. To use a file somewhere
else, as in a deployment, set `PYSERVICES_ENV_FILE=/path/to/file.env` as a real environment variable.
It has no effect inside the env file itself. The default location assumes the editable/source install
that `uv sync` creates. With a non-editable install (a built wheel), you must set
`PYSERVICES_ENV_FILE`.

| Variable          | Default                 | Notes                                          |
|-------------------|-------------------------|------------------------------------------------|
| `ENVIRONMENT`     | `development`           |                                                |
| `ENABLED_MODULES` | `onboarding`            | Comma list. An unknown name fails at startup.   |
| `FRONTEND_URL`    | `http://localhost:5174` |                                                |
| `PUBLIC_BASE_URL` | `http://localhost:8000` |                                                |
| `ONBOARDING_*`    | none                    | `CIN`, `GSTIN`, `SENDER_NAME`, `CONTACT_EMAIL`, `CONTACT_PHONE`, `WEBSITE_URL`. Rendering fails if any is missing. |
| `LOG_FORMAT`      | `text`                  | Readable lines on the console and in the files; `json` = JSON lines, for a log collection tool. |
| `LOG_DIR`         | `logs`                  | Files: `<LOG_DIR>/api/<YYYY-MM-Month>/week_<N>.log` and `<LOG_DIR>/worker/...` (every line of the process), plus one folder per job (`<LOG_DIR>/sender/...`, `inbox_reader/`, `scheduler/`, ...) holding what was logged while that job ran. Local date; week 1 ends on the first Sunday. Blank = no files. Relative to `PyServices/`. |
| `LOG_RETENTION_MONTHS` | `3`                | Month folders kept, the current one included; older ones are deleted at start and when the file switches. `0` keeps all. |

Logs (B69) are readable lines in the server's local time. The console is short (colours on a terminal; set
`NO_COLOR=1` to turn them off):
`17:11:57 INFO  access   GET /api/v1/onboarding/airports 200 49ms user=f9235280`.
The files add the date and the whole user and request IDs, so the `requestId` of an error report can be found with
grep: `2026-10-13 17:11:57.302 INFO  access   GET /api/v1/onboarding/airports 200 49ms user=<uuid> req=<id>`.
Tracebacks are indented under their entry. CORS preflights (`OPTIONS`) are logged at DEBUG, so they are not shown.
With `LOG_FORMAT=json` both are JSON lines with UTC times.

## Database (MySQL)

PyServices uses MySQL 8.0.16 or later, its own database `pyservices`, and reads six columns of Node's `Admins` table
for logins (nothing else of Node). The databases and users are created once, by hand, with the SQL below. The tables
are not created by hand: `uv run alembic upgrade head` creates them (28 tables and 6 history triggers) from the
migrations.

| Database | What it is |
|---|---|
| `pyservices` | The real PyServices database (the only one in production). |
| `pyservices_test` | Scratch copy for `uv run pytest`; every test run deletes and recreates its tables. Local only. |
| `pyservices_test_node` | A fake Node `Admins` table for the login tests, so tests never touch Node's real database. Local only. |

### Create the databases and users (once, as root)

Run in MySQL Workbench or `mysql -u root -p` (on Windows, if `mysql` is not on the PATH:
`& "C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe" -u root -p` in PowerShell). Replace `<app password>` and `<test password>` with the passwords you
put in `DATABASE_URL` and `TEST_DATABASE_URL` in `.env` (in the URL, `@ : / ? # %` must be URL-encoded, e.g. `@` →
`%40`; in the SQL they are written as is).

```sql
-- 1. PyServices database and the app user (reads and writes data; cannot create or change tables).
CREATE DATABASE IF NOT EXISTS pyservices CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'pyservices_app'@'localhost' IDENTIFIED BY '<app password>';
GRANT SELECT, INSERT, UPDATE, DELETE ON pyservices.* TO 'pyservices_app'@'localhost';

-- 2. Login lookup: six columns of Node's Admins table, read-only (local Node database: simplyfly).
GRANT SELECT (userId, firstName, lastName, email, role, deletedAt) ON `simplyfly`.`Admins` TO 'pyservices_app'@'localhost';

-- 3. Test databases and the test user (local machines only, never on a server).
--    SUPER: every test run recreates the history triggers, which MySQL allows only to SUPER while binary logging is on.
CREATE DATABASE IF NOT EXISTS pyservices_test      CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS pyservices_test_node CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'pyservices_test'@'localhost' IDENTIFIED BY '<test password>';
GRANT ALL PRIVILEGES ON pyservices_test.*      TO 'pyservices_test'@'localhost';
GRANT ALL PRIVILEGES ON pyservices_test_node.* TO 'pyservices_test'@'localhost';
GRANT SUPER ON *.* TO 'pyservices_test'@'localhost';

-- 4. Check.
SHOW DATABASES LIKE 'pyservices%';
SHOW GRANTS FOR 'pyservices_app'@'localhost';
SHOW GRANTS FOR 'pyservices_test'@'localhost';
```

Notes:

- No server-wide setting is changed (no `log_bin_trust_function_creators`).
- On Windows, MySQL stores Node's table as `admins` and matches names case-insensitively, so `Admins` above works.
  On a Linux server, check the stored name first with ``SHOW TABLES FROM `<Node database>` LIKE 'admins';`` and use
  exactly that name in the grant.
- If a user already exists with another password, `CREATE USER IF NOT EXISTS` keeps the old one; change it with
  `ALTER USER 'pyservices_app'@'localhost' IDENTIFIED BY '<app password>';`.
- Check the logins: `mysql -u pyservices_app -p pyservices -e "SELECT userId, role FROM simplyfly.Admins LIMIT 1"`.

### `.env` keys

```
DATABASE_URL=mysql+pymysql://pyservices_app:<app password>@127.0.0.1:3306/pyservices?charset=utf8mb4
MIGRATION_DATABASE_URL=mysql+pymysql://root:<root password>@127.0.0.1:3306/pyservices?charset=utf8mb4
TEST_DATABASE_URL=mysql+pymysql://pyservices_test:<test password>@127.0.0.1:3306/pyservices_test?charset=utf8mb4
TEST_NODE_DB_NAME=pyservices_test_node
NODE_DB_NAME=simplyfly
```

`MIGRATION_DATABASE_URL` is used only by Alembic. Locally it is your root account, because only an administrator may
create the history triggers while binary logging is on.

### On a server

The company VM's full installation (Apache, systemd, settings, these steps with its names) is in
[`deploy/README.md`](deploy/README.md).

The server's database administrator runs sections 1, 2 and 4 (never 3), with the production Node database name and
the host the app connects from instead of `localhost`, and strong passwords kept outside the repository. The
administrator also creates the tables, once per release, before the new version starts:

```sh
uv run alembic -x url="mysql+pymysql://<admin>:<password>@<host>:3306/pyservices?charset=utf8mb4" upgrade head
```

Before migrating a server for the first time, check that the migrator may create triggers: create and drop a test
trigger as that user.

### If a migration stopped part-way

MySQL commits each `CREATE` / `ALTER` / `DROP` at once, so a migration that fails part-way (lost connection, missing
trigger rights, a table locked for more than 30 s) leaves what it already created, without a version row. After that
`upgrade` fails with "table already exists" and `downgrade` does nothing. As the migrator:

1. Look at what exists: `SHOW TABLES;`, `SHOW TRIGGERS;`, `SELECT * FROM alembic_version_pyservices;`.
2. Fix the cause (rights, connection, the lock).
3. For `0001_initial` on a database **without data**: drop the triggers that exist, `SET FOREIGN_KEY_CHECKS = 0;`,
   drop the `core_*` / `onboarding_*` tables, `SET FOREIGN_KEY_CHECKS = 1;`, empty the version table
   (`DELETE FROM alembic_version_pyservices;`), then `uv run alembic upgrade head`.
   For a later migration: undo only the statements of that migration that ran (compare with its `upgrade()`), then
   `uv run alembic upgrade head`.

Never drop tables that hold data without a backup. The test database cleans itself: when `downgrade` or `upgrade`
fails at the start of a test run, the fixtures drop the `core_*` / `onboarding_*` tables and triggers of
`pyservices_test` and upgrade again.

The server's `.env` holds only `DATABASE_URL` (the app user), never an administrator password.

## Render the onboarding emails

```sh
uv run python -m pyservices.modules.onboarding.cli render --variant all --out ./out
uv run python -m pyservices.modules.onboarding.cli render --variant link --out ./out \
    --recipient-name "Airport Director" --airport-name "Chennai International Airport" --icao VOMM
```

This writes `out/onboarding_<variant>.html`. Values that are not passed come from `ONBOARDING_*` settings,
and otherwise from obvious sample values (`SAMPLE-CIN-0000`, `simplyfly.example`, ...).

From code:

```python
from pyservices.modules.onboarding.context import OnboardingEmailContext
from pyservices.modules.onboarding.emails import render_onboarding_email
from pyservices.modules.onboarding.settings import get_onboarding_settings

context = OnboardingEmailContext.from_settings(
    get_onboarding_settings(),
    airport_name="Chennai International Airport",
    icao_code="VOMM",
    form_url="https://…/onboarding/form?token=…",
)
subject, html = render_onboarding_email("link", context)
```

There are three variants. All three share the letter, the CIN/GSTIN box, the cards, the closing and the footer:

- **link** (production): the question list with answer-type chips, and "Submit Airport Details" buttons that
  link to `form_url`.
- **form** (experimental): the full questionnaire as `<form method="post" enctype="multipart/form-data">`
  posting to `form_action_url`, with a link to `form_url` above and below it. Apple Mail and iOS Mail
  support it, Gmail warns on submit, and Outlook strips or disables it.
- **reply**: recipients answer every question, including the bank details, by replying to the email. It
  needs `reply_to_address` (see [The reply variant](#the-reply-variant)). "Reply with Your Answers" buttons
  open a pre-filled draft. For people who just press Reply, each question has an answer box with a grey
  placeholder (`answer_hint`), and the bank questions have one box per field. The boxes are plain table
  cells: the variant has no `<form>`, `<input>` or `<textarea>` elements and no `contenteditable`.

### The reply variant

- **Reply address.** Each email gets its own Reply-To, made by plus addressing the sender:
  `core.addressing.plus_address("postsmtp23@gmail.com", "onb-<token>")` gives
  `postsmtp23+onb-<token>@gmail.com`. Gmail delivers `+anything` addresses to the plain inbox and keeps the
  full address in the To line, so a later step can match a reply to its airport by the token. The token is
  20 lowercase hex characters (`secrets.token_hex(10)`), because some mail systems lowercase addresses.
  `From` stays the plain sender address, and the local part may be at most 64 characters.
- **Pre-filled draft.** The buttons are `mailto:` links with the subject `Re: <subject>`. The body has a
  greeting, then each question's `short_label` (from `questions.py`) followed by `: ` and a blank line, then
  a line asking for attachments. Bank questions get one line per field: account holder name, bank name &
  branch, account number, IFSC and billing email ID.
- **2,000-character limit.** Outlook on Windows can truncate longer `mailto:` links, so
  `emails.build_reply_mailto` keeps the whole URL at 2,000 characters or less. If it's too long, it shortens
  the draft step by step (`DRAFT_LEVELS`): it drops the greeting, then the brackets in the labels, then lists
  each bank question's fields on one line, then keeps only the question numbers. The full draft is about
  1,820 characters today, so a much longer subject, airport name or sender address triggers shortening.
- **Bank details come back by email.** The reply variant collects all answers, the bank details included,
  in the reply. They arrive in the sender's mailbox like any other answer.
- **Replies are not read automatically yet.** Check the sender's inbox (`postsmtp23@gmail.com`): replies
  arrive there, and the `+onb-…` part shows in the To line. The token is also in
  `PyServices/out/test-submissions/tokens.json` with the variant, recipients and `reply_to`.

How the templates work:

- The templates are Jinja2 with autoescape on and `StrictUndefined`, so a missing variable raises.
  `OnboardingEmailContext` rejects missing or blank values and leftover `[...]` placeholders.
- CSS is written as classes in `<style>`. `core.templates.render_email` inlines it with css-inline and
  keeps only the `@media` rules in `<style>`. The `:root { color-scheme }` block has
  `data-css-inline="keep"` and is kept as written.
- The questionnaire exists only once, as data, in `modules/onboarding/questions.py`. All variants render
  from it.
- `templates/email/base.html.j2` and `macros.html.j2` are brand-level and contain nothing
  onboarding-specific, so they can move to `pyservices/core/templates/email/` unchanged. `core/templates/`
  is already on the loader path.

### Form field names (form variant)

Email clients run no JavaScript, so "add more" answers get fixed rows. Names are flat snake_case.
`N` is the row number, starting at 1.

| Question key                   | Inputs                                                                   |
|--------------------------------|--------------------------------------------------------------------------|
| `slot_format`                  | `slot_format` (radio `yes`/`no`), `slot_format_file` (file: PDF/PNG/JPEG) |
| `slot_request_emails`          | `slot_request_email_1` … `_3`                                            |
| `slot_followup`                | `slot_followup` (radio), `slot_followup_phone_1`, `_2`                   |
| `ppr_mandatory`                | `ppr_mandatory` (radio)                                                  |
| `aocc_contacts`                | `aocc_N_email`, `aocc_N_phone` (N = 1–2)                                 |
| `landing_parking_restrictions` | `landing_parking_restrictions` (textarea, max 500)                       |
| `atc_satco_contacts`           | `atc_email`, `atc_phone`, `satco_email`, `satco_phone`                   |
| `security_team_required`       | `security_team_required` (radio), `security_N_name`, `_email`, `_phone` (N = 1–2) |
| `gha_contacts`                 | `gha_N_name`, `gha_N_email`, `gha_N_phone` (N = 1–2)                     |
| `catering_contacts`            | `catering_N_name`, `_email`, `_phone` (N = 1–2)                          |
| `mro_contacts`                 | `mro_N_name`, `_email`, `_phone` (N = 1–2)                               |
| `bank_aai_ans`                 | `bank_aai_ans_account_name`, `_bank_name`, `_account_number`, `_ifsc`, `_billing_email` |
| `bank_landing_parking_housing` | `bank_landing_parking_housing_` + the same five suffixes                 |
| `other_agency_fees`            | `other_agency_fees_N_` + the same five suffixes (N = 1–2)                |

`questions.QUESTIONNAIRE.form_field_names` is the authoritative list, and a test checks that the form
renders exactly these names.

## Sending test emails (development only)

`POST /api/v1/onboarding/test-email` renders one variant and sends it as a `[TEST]` email. It is
**temporary** and exists only for testing the templates in real inboxes. It will be replaced by an
admin-authenticated send endpoint once the data model exists. Two locks protect it:

1. **The route is registered only when `ENVIRONMENT=development` and `DEV_API_KEY` is set.** Otherwise it
   doesn't exist: it returns 404 and is absent from the OpenAPI schema. Swagger UI (`/api/v1/docs`) and
   `/api/v1/openapi.json` are also served only in development. The start-up log says whether dev routes are
   mounted.
2. **Every request needs the header `X-Dev-Key: <DEV_API_KEY>`.** A missing or wrong key returns 403
   `{"error": "invalid dev key"}`. It is 403 rather than 401 so the frontend's token-refresh logic never
   reacts to it.

### What to set

In `PyServices/.env` (never commit it), or as environment variables for one run:

```sh
ENVIRONMENT=development
DEV_API_KEY=...        # python -c "import secrets; print(secrets.token_urlsafe(32))"
MAIL_BACKEND=file      # default: writes .eml files to PyServices/out/mail/, nothing is sent
# MAIL_BACKEND=smtp    # send for real through Gmail (smtp.gmail.com:587, STARTTLS)
SMTP_USERNAME=the-gmail-address@gmail.com
SMTP_PASSWORD=the 16-char app password
# MAIL_FROM_ADDRESS=   # optional; defaults to SMTP_USERNAME. The sender name is MAIL_FROM_NAME (SIMPLYFLY.AERO)
```

Gmail needs an **app password**, not the normal account password. Create one under Google Account →
Security → 2-Step Verification → App passwords (2-Step Verification must be on). The app starts without
SMTP credentials; with `MAIL_BACKEND=smtp`, a missing username or password returns 503 when you send.

### Microsoft 365 through Microsoft Graph (`MAIL_BACKEND=graph`)

The same emails can go out from, and replies be read in, a Microsoft 365 work mailbox
([`docs/prd-microsoft-graph-mail.md`](docs/prd-microsoft-graph-mail.md), B108–B110). Microsoft no longer accepts
passwords for IMAP and is switching them off for SMTP, so PyServices signs in as an **app** (an Entra ID app
registration) and calls the Graph API over HTTPS for both jobs.

```sh
MAIL_BACKEND=graph
AZURE_TENANT_ID=...        # Entra ID → Overview → Tenant ID
AZURE_CLIENT_ID=...        # the app registration's Application (client) ID
AZURE_CLIENT_SECRET=...    # Certificates & secrets → the secret's Value (or AZURE_CERTIFICATE_PATH, not both)
AZURE_MAILBOX=avex@simplyfly.aero   # sends from it and reads it
```

- The app needs the Microsoft Graph **Application** permissions `Mail.Send` and `Mail.Read` for that mailbox (PRD
  §3 says how IT limits them to one mailbox). Plus-addressing must stay on in Exchange: replies go to
  `mailbox+onb-<token>@…`.
- Today the app is the one the Node backend uses and the mailbox is the one Node sends from (B109). Bounces of
  Node's emails land there too; the reader stores only bounces of ours (B110).
- The secret expires (at most 24 months). When it does, sign-in fails: emails stay queued and the Dashboard shows
  inbox failures until the new secret is in `.env`. Nothing is lost.
- The Gmail keys stay in `.env` beside these, so switching either way is `MAIL_BACKEND` plus "Folders to read".

**Switching from Gmail to Microsoft 365** (on a server where migration `0011` has run):

1. Stop `pyservices-worker` first (otherwise it reads the new folder names through Gmail).
2. In `.env`: `MAIL_BACKEND=graph` and the `AZURE_*` keys. Leave `SMTP_*` / `MAIL_FROM_ADDRESS` as they are.
3. Settings → "Folders to read" → `inbox`, `junkemail`.
4. Restart `pyservices-api`, start `pyservices-worker`.
5. Dashboard → the Inbox card shows a check within a minute; Replies → Inbox shows the two folders without failures.
6. Send a reminder to the TEST airport and reply to it; the reply is matched to TEST.

Replies may still arrive at the old Gmail `+onb-` addresses for a while: keep the Gmail account forwarding to the
new mailbox for one request cycle (the token in the address still matches). **Switching back** is the same in
reverse: stop the worker, `MAIL_BACKEND=smtp`, "Folders to read" back to `[Gmail]/All Mail`, `[Gmail]/Spam`, start.

### Start the app

```sh
uv run uvicorn pyservices.main:create_app --factory --port 8080
```

### Call it

**Swagger UI:**
1. Open `http://127.0.0.1:8080/api/v1/docs`.
2. Click **Authorize**, paste the `DEV_API_KEY` value into `DevKey`, then click Authorize.
3. Open **POST /api/v1/onboarding/test-email**, click **Try it out**, edit the body, and click **Execute**.

**PowerShell:**

```powershell
$body = @{ variant = "link"; to = @("you@example.com"); airport_name = "Chennai International Airport"; icao_code = "VOMM" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8080/api/v1/onboarding/test-email `
  -Headers @{ "X-Dev-Key" = $env:DEV_API_KEY } -ContentType "application/json" -Body $body
```

**curl:**

```sh
curl -sS -X POST http://127.0.0.1:8080/api/v1/onboarding/test-email \
  -H "X-Dev-Key: $DEV_API_KEY" -H "Content-Type: application/json" \
  -d '{"variant": "form", "to": ["a@example.com", "b@example.org"]}'
```

To test the reply variant, send `"variant": "reply"` over SMTP to your own address, press Reply (or the
button), and check the sender's inbox.

**The request body:**
- `variant` is `"link"`, `"form"` or `"reply"`.
- `to` takes 1–5 unique addresses.
- `airport_name`, `icao_code` (4 letters) and `recipient_name` are optional; any extra field is rejected.

Company details come from `ONBOARDING_*`, falling back to sample values. The form links always point to
sample URLs, because the hosted form doesn't exist yet. The CLI's `render` command uses the same values
(`modules/onboarding/samples.py`).

**Responses:**

| Status | Body |
|--------|------|
| 200 | `message_id`, `backend`, `variant`, `recipients`, `subject`, `size_bytes`, `eml_path` (file backend only, otherwise `null`), `token` (form and reply), `form_action_url` (form), `reply_to` (reply) |
| 403 | `{"error": "invalid dev key"}` |
| 422 | validation errors (FastAPI default) |
| 502 | `{"error": "..."}`: sending failed (e.g. wrong app password) |
| 503 | `{"error": "mail backend not configured: ..."}`, also for the reply variant when there is no sender address |

Responses and logs never contain the password or the HTML body.

**Notes:**
- **Daily limit:** Gmail allows about 500 messages a day per account; a Microsoft 365 mailbox about 30 a minute and
  10,000 recipients a day, shared with everything else that sends from it (Node, with avex). Keep test sends small.
- **Test-send only this way.** Never paste the rendered HTML into an Outlook or Gmail compose window.
  Their editors rewrite the HTML (they drop `<style>`, change tables and strip forms), so what arrives
  is not what the templates produce.

## Testing the in-email form (development only)

When `test-email` sends the **form** variant, it issues a random test token (valid for 7 days). The email's
`<form>` then posts to:

```
{PUBLIC_BASE_URL}/api/v1/onboarding/test-email/submissions/{token}
```

The response includes the `token` and `form_action_url`; both are `null` for the link variant (the reply
variant returns its own `token` and `reply_to` instead). When the form
is submitted, PyServices records exactly what the email client sent:
- every field as sent, with repeated names kept as a list;
- the expected field names that were missing, and any unexpected ones;
- the `Content-Type`, the `User-Agent` and the time received.

It then shows a confirmation page. Uploaded files are recorded only as name, type and size, and are not
stored. Bodies over 5 MB get 413.

- **Same computer:** set `PUBLIC_BASE_URL=http://localhost:8080` (the port uvicorn listens on), send the form
  variant, and open the email in webmail on the PC that runs PyServices. The browser can reach `localhost`.
- **Phone or another device:** `localhost` would point at that device, so expose the server with a temporary
  tunnel. For example, `cloudflared tunnel --url http://localhost:8080` (Cloudflare Tunnel) or
  `ngrok http 8080`. Set `PUBLIC_BASE_URL` to the tunnel's `https://…` URL, **restart the server**, and send a
  new test email: the URL is baked into each email when it is sent. Stop the tunnel when you're done.
- **Where results go:** `PyServices/out/test-submissions/tokens.json` holds the issued tokens, and
  `PyServices/out/test-submissions/<token>/<timestamp>.json` holds one file per submission. `out/` is
  git-ignored. The files survive `--reload` restarts.
- **Checking results:**
  - `GET /api/v1/onboarding/test-email/submissions/{token}` (no key needed, e.g. in the browser) shows every
    submission for that token, newest first. If a client turns the form into a GET, the query-string fields
    are recorded as a submission.
  - `GET /api/v1/onboarding/test-email/submissions` (with `X-Dev-Key`, e.g. from Swagger) lists all tokens
    with their submission counts and latest time.

The token is the only credential for the capture URL, because an email form can't send headers. These routes
exist only when dev routes are mounted (`ENVIRONMENT=development` and `DEV_API_KEY` set). Otherwise they
return 404, and there is no database behind them. The real submission endpoint comes later, with the data
model.

## Zoho Forms (B73)

Airports can also answer on a Zoho Forms questionnaire (India data centre). Zoho posts each new entry to
`POST /api/v1/onboarding/webhooks/zoho-forms`; PyServices stores it, matches it to the email by its reference and
creates an answer set (channel `zoho_form`) for review. Entries that match nothing are listed at
`GET /api/v1/onboarding/zoho-submissions` and assigned with `POST .../zoho-submissions/{id}/assign`. Full rules:
`docs/prd-api.md` §21a.

Set-up:

1. `.env`: `ZOHO_FORMS_WEBHOOK_SECRET=` a random value of at least 32 characters
   (`python -c "import secrets; print(secrets.token_urlsafe(32))"`). Without it the webhook answers 404.
2. In the Zoho form: a hidden field with the field alias `ref`; every other field's webhook parameter name is the
   hosted form's field name (the table in "Form field names" below, extra numbered slots such as `gha_3_email`
   allowed); file uploads `<question key>_file[_<n>]` (`slot_format_file`, `bank_aai_ans_file`,
   `bank_landing_parking_housing_file`, `other_agency_fees_file`, `other_agency_fees_file_2`; for a bank question `<n>`
   is the account the cheque belongs to, 1 without it); the respondent's email `submitted_by_email`;
   Zoho's "Added Time" `zoho_added_time` (optional). Leave out IP address and similar system fields.
3. Zoho → Integrations → Webhooks: URL `https://<host>/api/v1/onboarding/webhooks/zoho-forms`, content type
   `multipart/form-data` (the only type that carries the files), header `X-Zoho-Secret` = the secret.
4. Settings: `zoho_forms.form_url` = the form's public link (`https://forms.zohopublic.in/…`), and "How airports
   answer" (`template.active`) = `zoho`. New requests and reminders then use the Zoho Forms email, whose buttons
   open the form with `?ref=<the email's reference>`. The other two choices (`reply`, `link`) never link to Zoho.
5. nginx: allow bodies up to 26 MB on this path. Zoho does not sign deliveries and its sending addresses are not
   always the published ones, so the secret is the check.

Local test: run the API on the forwarded port (for example a VS Code public port forward of 8090, with the extra
header `X-Tunnel-Skip-AntiPhishing-Page: true` in Zoho) and submit a test entry with invented data only.

## Follow-ups on answers (B75)

After confirming an airport's answers, a reviewer (`answers.review`) can ask the airport about questions that were
wrong, unclear or missing: `POST /api/v1/onboarding/answer-sets/{id}/followups` with the questions, a problem for each
(`not_answered`, `invalid_format`, `unclear`, `file_missing`) and an optional note. It works only on the airport's
current confirmed answers. The follow-up (email kind `answers_followup`) waits for approval like a bank notice:
`POST .../followups/{emailId}/approve` queues it, `.../discard` drops it with a reason. The sender emails the person
who answered (the set's submitter address, only when it is one of the airport's recipients) with the airport's To
recipients in CC; otherwise the airport's own addresses, as a request. The email names the questions and
the problems, never a value, and ends with the way to answer of "How airports answer" at drafting (reply, our form or
the Zoho link). The answer comes back as a new answer set for review. Full rules: `docs/prd-api.md` §11.10-§11.13,
wording §24.5 (draft: client approval needed before go-live).

## Add a module

1. Create `pyservices/modules/<name>/__init__.py` that exports
   `module = Module(name="<name>", router=router, template_dir=...)`. See `core/module.py`.
2. Put routes on the module's `APIRouter`. They are served under `/api/v1/<name>`. Put
   development-only tools on a separate `dev_router`, protected with
   `Depends(core.dev.require_dev_api_key)` and passed as `Module(dev_router=...)`. It is mounted only
   when `ENVIRONMENT=development` and `DEV_API_KEY` is set.
3. For module settings, add a `BaseSettings` subclass with `env_prefix="<NAME>_"` that reuses
   `core.config.BASE_SETTINGS_CONFIG`, and document its variables in `.env.example`.
4. For emails, call `core.templates.render_email(template, context, template_dirs=[module.template_dir])`.
   Core templates are always on the path.
5. Add `<name>` to `ENABLED_MODULES`, and add tests under `tests/modules/<name>/`.

`table_prefix` on `Module` is reserved for when persistence is added. There is no database yet.
