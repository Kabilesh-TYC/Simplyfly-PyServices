# `pyservices.env.example`: the settings file

On a development machine the settings are in `.env`. On the server they are in `/etc/pyservices/pyservices.env`, and
this file is its template: the values that are known for the VM are filled in, and every secret is left blank. In
step 5 of [`../README.md`](../README.md) you copy it there and fill in the blanks **on the server**, so no secret is
ever in Git, a chat or a ticket.

The copy is owned by root, group `pyservices`, mode 640: root can change it, the services (user `pyservices`) can
only read it, and nobody else can open it. Every key is described in the repository's `.env.example`.

## General

| Setting | Value | Why |
|---|---|---|
| `ENVIRONMENT` | `production` | Turns off Swagger (`/api/v1/docs`) and every development-only route (P6). |
| `ENABLED_MODULES` | `onboarding` | The modules the app loads. |
| `FRONTEND_URL` | `https://simplyfly.tychons.com` | The admin portal. CORS lets only this address call the API from a browser (A1, P15). |
| `PUBLIC_BASE_URL` | `https://simplyfly-py.tychons.com` | Our own address. The links in the emails are built from it, so it must be right before the first email is sent. |

## Logs

| Setting | Value | Why |
|---|---|---|
| `LOG_FORMAT` | `text` | Readable lines (`json` is for a log-collection tool). |
| `LOG_DIR` | `/var/log/pyservices` | The weekly log files; one of the two folders the services may write. |

## Mail

| Setting | Value | Why |
|---|---|---|
| `MAIL_BACKEND` | `smtp` | Send for real through Gmail. The default, `file`, only writes `.eml` files. |
| `SMTP_USERNAME`, `SMTP_PASSWORD` | You fill in | The Gmail account and its app password (E1). Reading replies over IMAP uses the same login unless `IMAP_*` is set. |

## Company details

`ONBOARDING_CIN`, `ONBOARDING_GSTIN`, `ONBOARDING_SENDER_NAME`, `ONBOARDING_CONTACT_EMAIL`, `ONBOARDING_CONTACT_PHONE`,
`ONBOARDING_WEBSITE_URL`: the real company details printed in the letter and the email footer. On development
machines the sample values were used; production needs the real ones.

## Database and login

| Setting | Value | Why |
|---|---|---|
| `DATABASE_URL` | `mysql+pymysql://pyservices_app:<app password>@127.0.0.1:3306/pyservices?charset=utf8mb4` | How the app reaches its database. Replace `<app password>` with the password created in step 4; `@ : / ? # %` in it must be URL-encoded (e.g. `@` → `%40`). |
| `NODE_DB_NAME` | `simplyfly` | Node's database. PyServices reads only six columns of its admins table, to check who is logging in (N2). |
| `ACCESS_TOKEN_SECRET` | You fill in | The same value as Node's `ACCESS_TOKEN_SECRET` on this VM, so PyServices can verify the login tokens Node issues. |

## Encryption

| Setting | Why |
|---|---|
| `ENCRYPTION_KEYS` | Encrypts the bank details and the stored files. |
| `HMAC_KEYS` | Signs the tokens in the email links and reply addresses, and makes the bank-account fingerprints that find a repeated account without decrypting it. The worker refuses to start without it. |

Both are generated on the server in step 5. **If they are lost, every stored bank detail and file is unreadable for
good**, so keep a copy, with the settings file, in two safe places outside the VM.

## Files

`STORAGE_BACKEND=local`, `STORAGE_LOCAL_DIR=/var/lib/pyservices/storage`: attachments such as cheque scans are
encrypted and stored in this folder, the other folder the services may write. S3 can replace it later.

## Optional

| Setting | Why |
|---|---|
| `IFSC_DATA_FILE` | The bank branch list for IFSC checks. Without it every IFSC check ends "lookup unavailable". |
| `OPENAI_API_KEY` | The AI fallback for replies the parser cannot read. |
| `ZOHO_FORMS_WEBHOOK_SECRET` | Only if airports answer through Zoho Forms. Without it the Zoho webhook answers 404. |

## Left out on purpose

| Setting | Why |
|---|---|
| `MIGRATION_DATABASE_URL` | The MySQL root password is never kept in a file; step 6 gives it to the migration command for that one run. |
| `TEST_DATABASE_URL`, `TEST_NODE_DB_NAME` | Tests never run on the server. |
| `DEV_API_KEY` | No development routes in production. |
