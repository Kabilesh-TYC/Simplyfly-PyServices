# PyServices on the company VM: what has to run

For the IT team. PyServices is installed on the VM (`simplify-oci`, 140.245.246.216) and needs two services kept
running, one Apache site and one DNS record. Nothing here changes the existing SimplyFly sites. Ready-made files
and the exact commands are in the repository's `deploy/` folder (`deploy/README.md`, steps 5–8).

## What is already done

| Item | Where |
|---|---|
| Code | `/home/edukondalud/SimplyFly/PyServices` (Git clone, read-only deploy key) |
| Python 3.13 and packages | `.venv` in that folder (installed with uv, `~/.local/bin/uv`) |
| Settings and secrets | `.env` in that folder (mode 600, owner `edukondalud`) |
| Database | `pyservices` on the VM's MySQL, login `pyservices_app` (rows only, no table changes), tables created (migration `0008`) |
| Stored files (encrypted) | `out/storage/` in that folder |
| Application logs | `logs/` in that folder (weekly files) |

## Services to keep running

Both run as `edukondalud`, from `/home/edukondalud/SimplyFly/PyServices`, with `TZ=UTC` in their environment. They
read `.env` from that folder by themselves. Restart either on failure; start both at boot after MySQL. Unit files:
`deploy/systemd/pyservices-api.service` and `pyservices-worker.service`. Before starting them, stop any copy started
by hand (it holds port 8080).

| Service | Command | Listens on | Copies |
|---|---|---|---|
| API | `/home/edukondalud/SimplyFly/PyServices/.venv/bin/uvicorn pyservices.main:create_app --factory --host 127.0.0.1 --port 8080 --workers 2 --proxy-headers --forwarded-allow-ips=127.0.0.1` | `127.0.0.1:8080` only | One service (two uvicorn processes inside it) |
| Worker (email, replies, reminders) | `/home/edukondalud/SimplyFly/PyServices/.venv/bin/pyservices-worker` | **No port** | **Exactly one** — it sends the emails; a second copy only logs skipped runs |

- The worker stops cleanly on SIGTERM: it finishes the job in progress first. Allow it up to 90 seconds before
  killing it.
- Health: `curl -s http://127.0.0.1:8080/api/v1/health` → `"status":"ok"` when the database, Node's admins table and
  the worker are all fine (the worker check turns `ok` within a few minutes of its start). A `503` names the check that
  failed.
- Mail stays off until a PyServices superadmin switches it on in the app, so starting the worker sends nothing by
  itself.

## Network

### Inbound

| Port | From | To | Purpose |
|---|---|---|---|
| 443 (and 80 → redirect) | Internet | Apache, site `simplyfly-py.tychons.com` | Admin portal calls, airport web forms, the Zoho Forms webhook |
| 8080 | Apache on the same VM only | the API | Apache forwards everything for `simplyfly-py.tychons.com` here; never open 8080 to the internet |

### Outbound (from the VM)

| Destination | Port | Used by | Purpose |
|---|---|---|---|
| `smtp.gmail.com` | 587 (STARTTLS) | Worker | Sending emails (checked open: `nc -zv smtp.gmail.com 587`) |
| `imap.gmail.com` | 993 (TLS) | Worker | Reading replies every hour |
| `127.0.0.1` (MySQL) | 3306 | API and worker | Database; at most 60 connections in total (2 × 20 API + 20 worker) |
| `api.openai.com` | 443 | Worker | Only if the AI fallback for unreadable replies is set up (`OPENAI_API_KEY`) |

Zoho Forms is inbound only: Zoho calls our webhook; PyServices never calls Zoho.

## Apache site and DNS

- DNS: an A record `simplyfly-py.tychons.com → 140.245.246.216`. Today the name falls under the `*.tychons.com`
  wildcard, which points to another server (150.136.183.28), so the record has to be added explicitly.
- Certificate: Let's Encrypt for `simplyfly-py.tychons.com`, with `certbot certonly` (no Apache file rewritten).
  Either a certificate of its own (preferred: a problem with the new name can never block the renewal of the
  certificate the live dev sites use) or the name added to the shared `simplyfly.tychons.com` certificate, as you
  prefer.
- A new site for that name only, in two files like the other sites (`deploy/apache/simplyfly-py.conf` for port 80,
  `simplyfly-py-le-ssl.conf` for port 443), which:
  - redirects HTTP to HTTPS and sends `Strict-Transport-Security: max-age=31536000` (no `includeSubDomains`);
  - forwards everything to `http://127.0.0.1:8080/` with `ProxyPreserveHost On` and `X-Forwarded-Proto: https`;
  - allows request bodies up to 6 MB, and up to 26 MB on `/api/v1/onboarding/webhooks/zoho-forms` (Zoho sends a whole
    entry with its files in one request);
  - logs the path without the query string and masks `/api/v1/onboarding/public/forms/…` and
    `/api/v1/onboarding/public/manual-entries/…` (those paths contain access tokens).
- It needs `mod_headers` (currently off; enabling it changes nothing for the existing sites — no enabled config
  uses `Header`). `mod_proxy`, `mod_proxy_http`, `mod_rewrite` and `mod_ssl` are already on.

## After a code update

```sh
cd /home/edukondalud/SimplyFly/PyServices
git pull
uv sync --frozen --no-dev
```

Then, if the release has new migrations, the database migration (run by `edukondalud` with the MySQL root password,
typed at the prompt), and a restart of both services.

## Also requested: the Node backend on 3100

The Node backend behind `simplyfly-backend.tychons.com` (`/home/edukondalud/SimplyFly/Backend`, `node server.js`)
runs from a terminal and stops with the session. `deploy/systemd/simplyfly-backend.service` runs it as a service
(restart on failure, start at boot); check the Node path with `command -v node` first. The dev backend on port 3200
(`/var/www/dev.simplyfly`) is a different process and must not be stopped. Details:
`deploy/docs/node-backend-service.md`.
