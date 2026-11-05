# How the deployment fits together

The files in `deploy/` tell the company VM how to run PyServices. [`../README.md`](../README.md) is the
installation guide; the files in this folder explain each piece.

| File | What it is | Explained in |
|---|---|---|
| `apache/simplyfly-py.conf` | Apache site for `simplyfly-py.tychons.com` | [apache-site.md](apache-site.md) |
| `systemd/pyservices-api.service` | Keeps the API running | [api-service.md](api-service.md) |
| `systemd/pyservices-worker.service` | Keeps the worker running | [worker-service.md](worker-service.md) |
| `pyservices.env.example` | Template for the settings file (secrets left blank) | [settings.md](settings.md) |
| `README.md` | The installation guide | this page, "The installation steps" |

## The pieces

```
Browser / Zoho / airport
        │  https://simplyfly-py.tychons.com/...
        ▼
Apache (ports 80, 443)            ← apache/simplyfly-py.conf
        │  forwards to http://127.0.0.1:8080
        ▼
uvicorn: the API                  ← systemd/pyservices-api.service
        │
        ▼
MySQL (127.0.0.1:3306)            both read /etc/pyservices/pyservices.env  ← pyservices.env.example
        ▲
        │
the worker: email, replies, reminders  ← systemd/pyservices-worker.service
```

- **Apache** is the only part the internet reaches. It holds the HTTPS certificate and passes each request on to the
  API. It already serves SimplyFly's other sites on this VM; ours is one more site beside them (P14, P15).
- **The API** (uvicorn running `pyservices.main:create_app`) answers the requests: the admin screens, the airport
  forms, the Zoho webhook. It listens on `127.0.0.1` only, so nothing reaches it except through Apache.
- **The worker** (`pyservices-worker`) has no web address. It runs the jobs: sending emails, reading replies from
  Gmail, reminders, matching and parsing replies, bank validation, re-encryption and retention clean-up. Only this
  one process runs jobs (P9).
- **The settings file** `/etc/pyservices/pyservices.env` holds what both read at start: the database password, the
  Gmail password, the encryption keys.
- **systemd**, Ubuntu's service manager, starts the API and the worker at boot, restarts them if they crash, and is
  what `systemctl start / stop / restart / status` talks to.
- **MySQL** is the VM's own MySQL 8.0, shared with Node; PyServices has its own database `pyservices` on it (P16).

## Where everything lives on the VM

| Path | Contents | Who may write |
|---|---|---|
| `/opt/pyservices` | The code (a clone of the GitHub repository) and its virtualenv `.venv` | `pyservices`, when updating; the running services may not |
| `/etc/pyservices/pyservices.env` | Settings and secrets | root only (`pyservices` may read) |
| `/var/lib/pyservices/storage` | Stored files, encrypted | the services |
| `/var/log/pyservices` | The app's weekly log files | the services |
| `/etc/apache2/sites-available/simplyfly-py.conf` | The Apache site (a copy of `deploy/apache/`) | root |
| `/etc/systemd/system/pyservices-*.service` | The two services (copies of `deploy/systemd/`) | root |
| `/var/log/apache2/simplyfly-py-*.log` | Apache's access and error logs for this site | Apache |

## The installation steps

What each step of [`../README.md`](../README.md) does, and why.

| Step | What happens | Why |
|---|---|---|
| 0. DNS | A record `simplyfly-py.tychons.com` → the VM's IP address | Nothing reaches the VM by that name without it, and the certificate (step 7) cannot be issued. |
| 1. User and folders | The `pyservices` system user and the folders above | The services run as that user (no password, no login), and these are the only folders it may write. |
| 2. uv | uv in `/usr/local/bin` | The same tool as on the development machines; it installs Python 3.13 and the exact package versions of `uv.lock`. |
| 3. Code | A read-only GitHub deploy key for `pyservices`, `git clone`, `uv sync --frozen --no-dev`, an import test | The VM can read the repository but never push, and no person's GitHub login lives on it. `--frozen` installs exactly `uv.lock`; `--no-dev` leaves out pytest and ruff. The import test proves the compiled packages (css-inline, cryptography) installed on this ARM (aarch64) processor. |
| 4. Database | The stored name of Node's admins table, the `pyservices` database, the `pyservices_app` user and its grants, a login test over `127.0.0.1` | On Linux, MySQL table names are case-sensitive, so the grant must use the stored name. The app user may only read and write rows, never change tables. The test uses the same connection path as the app (TCP, not the socket). |
| 5. Settings | The template copied to `/etc/pyservices/` with mode 640, the values filled in, the two keys generated | Secrets exist only on the VM; the keys are generated there, never sent anywhere. See [settings.md](settings.md). |
| 6. Migrations | A test trigger as MySQL root, then `alembic upgrade head` as root, the password read with `read -rsp` | Creates the tables and the history triggers, which MySQL allows only an administrator to create while binary logging is on. `read -rsp` keeps the password off the screen and out of the shell history. |
| 7. Certificate | `certbot certonly --webroot` | Gets the certificate before our site is enabled: Apache refuses a site whose certificate files do not exist, and a failed reload could affect the other sites. `--deploy-hook` reloads Apache after each renewal. |
| 8. Apache | `a2enmod headers`, the site copied and enabled, `configtest`, then `reload` | `configtest` catches a mistake before it affects anything; `reload` keeps the other sites' connections open (a `restart` would drop them). |
| 9. Services | Both service files copied, `daemon-reload`, `enable --now` | `enable` starts them at every boot, `--now` also starts them at once. |
| 10. Checks | Health over HTTPS, the redirect from HTTP, the HSTS header, `/docs` answering 404, the worker's log | Each proves one rule of the PRD (§28). The health answer reports the database, Node's admins table and the worker separately, so a failure names its cause. |
| 11. First superadmin | `pyservices superadmins confirm <userId>` | Someone has to be the first PyServices superadmin, to manage the others and the settings. |
| 12. Frontend | `VITE_PYSERVICES_URL=https://simplyfly-py.tychons.com/api/v1` in the frontend's production build | The admin portal has to know where the API is. Whoever builds `simplyfly.tychons.com` sets it; no code change. |

**Updating** is `git pull --ff-only` and `uv sync --frozen --no-dev` as `pyservices`, the migrations of step 6 when the
release has new ones, then `systemctl restart pyservices-api pyservices-worker`.

**Mailing stays off** (`mailing.enabled`) until the go-live checklist in `docs/prd-api.md` §28 is done, so no airport
receives anything just because the server came up.
