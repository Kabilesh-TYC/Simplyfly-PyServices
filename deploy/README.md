# Deploying PyServices on the company VM

Production runs on the company's Ubuntu 24.04 VM (`simplify-oci`, aarch64) beside the SimplyFly Node sites, at
`https://simplyfly-py.tychons.com`. Decisions: Apache in front (P14), its own subdomain (P15), the VM's MySQL 8.0
(P16), installed under the existing login `edukondalud` (P17); the rules are in `docs/prd-api.md` §28 (go-live
checklist).

| What | Where |
|---|---|
| Code and virtualenv | `/home/edukondalud/SimplyFly/PyServices` (a clone of this repository; `.venv` inside) |
| Settings, with the secrets | `.env` in that folder (mode 600) — template: `deploy/pyservices.env.example` |
| Stored files (encrypted) | `out/storage/` in that folder |
| App logs | `logs/` in that folder (and `journalctl -u pyservices-api` / `-u pyservices-worker`) |
| Apache sites | `/etc/apache2/sites-available/simplyfly-py.conf` and `simplyfly-py-le-ssl.conf` — from `deploy/apache/` |
| Services | `pyservices-api` (uvicorn on `127.0.0.1:8080`), `pyservices-worker` — from `deploy/systemd/` |
| Node backend service | `simplyfly-backend` (port 3100) — `deploy/systemd/simplyfly-backend.service`, see the last section |

What each file does, line by line, and why each step is there: [`docs/overview.md`](docs/overview.md), and from
there [the Apache site](docs/apache-site.md), [the API service](docs/api-service.md),
[the worker service](docs/worker-service.md), [the settings file](docs/settings.md) and
[the Node backend service](docs/node-backend-service.md).

**Day to day** (restart, update, read a setting, logs, what a `GET - 404` line means), with the server's real
paths: [`docs/server-commands.md`](docs/server-commands.md).

Every command below runs on the VM over SSH as `edukondalud`; `sudo` only where shown. Secrets are typed on the VM
only; never paste them into chat, a ticket or the repository. `~` is `/home/edukondalud`.

## First installation

Steps 1–4 were done on 2026-11-05; they stay here for a reinstall. Steps 0 and 5–8 need `sudo` (the IT team).

### 0. DNS

An `A` record `simplyfly-py.tychons.com` → the VM's public IP address, at whoever manages `tychons.com`. Without it
the name falls under the `*.tychons.com` wildcard, which points to another server. Check:
`getent hosts simplyfly-py.tychons.com` shows the VM's address.

### 1. uv and the code

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh        # installs to ~/.local/bin
uv --version
```

The repository is `Kabilesh-TYC/Simplyfly-PyServices` on GitHub. The VM reads it with a read-only deploy key, under
an SSH alias so the key is used for this repository only:

```sh
ssh-keygen -t ed25519 -N "" -C "pyservices@simplify-oci" -f ~/.ssh/pyservices_deploy
cat ~/.ssh/pyservices_deploy.pub
cat >> ~/.ssh/config <<'EOF'
Host github-pyservices
    HostName github.com
    User git
    IdentityFile ~/.ssh/pyservices_deploy
    IdentitiesOnly yes
EOF
```

On GitHub: the repository → Settings → Deploy keys → Add deploy key, paste the `.pub` line, leave "Allow write
access" off. Then:

```sh
git clone git@github-pyservices:Kabilesh-TYC/Simplyfly-PyServices.git ~/SimplyFly/PyServices
echo "/PyServices/" >> ~/SimplyFly/.git/info/exclude
cd ~/SimplyFly/PyServices
uv sync --frozen --no-dev
.venv/bin/python -c "import pyservices.main, css_inline, cryptography; print('ok')"
mkdir -p logs out/storage
```

The `exclude` line keeps the clone out of the SimplyFly repository it sits in. The import test checks that every
compiled package installed on this ARM machine. `logs/` and `out/` must exist before the services start: they are
the only folders the services may write (step 7). If GitHub's port 22 is blocked, use `HostName ssh.github.com` and
`Port 443` in the SSH alias.

### 2. Database

First the stored name of Node's admins table (Linux MySQL matches table names case-sensitively):

```sh
mysql -u root -p -e "SHOW TABLES FROM simplyfly" | grep -i '^admins$'
```

Then, as root (`mysql -u root -p`), with a new strong app password and the table name exactly as shown above. The
password must be ASCII only (PyMySQL sends it as latin1, so `£` and the like fail):

```sql
CREATE DATABASE IF NOT EXISTS pyservices CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER IF NOT EXISTS 'pyservices_app'@'localhost' IDENTIFIED BY '<app password>';
GRANT SELECT, INSERT, UPDATE, DELETE ON pyservices.* TO 'pyservices_app'@'localhost';
GRANT SELECT (userId, firstName, lastName, email, role, deletedAt) ON `simplyfly`.`Admins` TO 'pyservices_app'@'localhost';
SHOW GRANTS FOR 'pyservices_app'@'localhost';
```

Check the login the way the app connects (TCP to 127.0.0.1):

```sh
mysql -h 127.0.0.1 -u pyservices_app -p pyservices -e "SELECT COUNT(*) FROM simplyfly.Admins WHERE deletedAt IS NULL"
```

If MySQL answers `Access denied for user 'pyservices_app'@'127.0.0.1'`, repeat the `CREATE USER` and both grants
with `'127.0.0.1'` in place of `'localhost'`.

### 3. Settings

```sh
cd ~/SimplyFly/PyServices
install -m 600 deploy/pyservices.env.example .env
nano .env
```

Fill in every empty value. The keys are generated on the VM:

```sh
.venv/bin/python -c "from cryptography.fernet import Fernet; print('k1:' + Fernet.generate_key().decode())"
.venv/bin/python -c "import os,base64; print('h1:' + base64.b64encode(os.urandom(32)).decode())"
```

The first is `ENCRYPTION_KEYS`, the second `HMAC_KEYS`. Store both, with the settings file, in two safe places
outside the VM (a password manager and one more): without them the encrypted bank details and files cannot be read.
`ACCESS_TOKEN_SECRET` is the value of `ACCESS_TOKEN_SECRET` in the `.env` of the Node backend named by
`NODE_DB_NAME`. `ENVIRONMENT=production` keeps Swagger and the development routes off.

### 4. Tables (migrations)

As MySQL root, because only an administrator may create the history triggers while binary logging is on (P16).
First check that it may (a test trigger, created and dropped):

```sh
mysql -u root -p pyservices -e "CREATE TABLE t_check (id INT); CREATE TRIGGER t_check_bu BEFORE UPDATE ON t_check FOR EACH ROW SET NEW.id = NEW.id; DROP TRIGGER t_check_bu; DROP TABLE t_check;"
```

Then the migrations (the password is read without echo; `@ : / ? # %` in it must be URL-encoded, e.g. `@` → `%40`):

```sh
cd ~/SimplyFly/PyServices
read -rsp "MySQL root password (URL-encoded): " P; echo
env TZ=UTC MIGRATION_DATABASE_URL="mysql+pymysql://root:$P@127.0.0.1:3306/pyservices?charset=utf8mb4" \
  .venv/bin/alembic upgrade head; unset P
```

If a migration stops part-way, follow "If a migration stopped part-way" in the main `README.md`.

### 5. Certificate (sudo)

Before our site exists, Apache's default site (`000-default.conf`) answers port 80 for the new name, so certbot can
prove the domain from `/var/www/html`. `certonly` gets the certificate without editing any Apache file. Either a
certificate of its own (preferred: a problem with this name can never block the renewal of the certificate the
other sites use):

```sh
sudo certbot certonly --webroot -w /var/www/html -d simplyfly-py.tychons.com --deploy-hook "systemctl reload apache2"
```

or the name added to the shared `simplyfly.tychons.com` certificate. Every name already on it must be listed again
(`sudo certbot certificates` shows them), or the missing ones are dropped. It keeps the shared certificate's
`apache` method, because the other sites redirect plain-HTTP checks to HTTPS:

```sh
sudo certbot certonly --apache --cert-name simplyfly.tychons.com -d simplyfly.tychons.com -d simplyfly-backend.tychons.com -d simplyfly-dev-backend.tychons.com -d simplyfly-dev-frontend.tychons.com -d simplyfly-py.tychons.com
```

With the shared certificate, change both certificate paths in `simplyfly-py-le-ssl.conf` to
`/etc/letsencrypt/live/simplyfly.tychons.com/` before step 6.

### 6. Apache (sudo)

```sh
sudo a2enmod headers
sudo cp ~/SimplyFly/PyServices/deploy/apache/simplyfly-py.conf ~/SimplyFly/PyServices/deploy/apache/simplyfly-py-le-ssl.conf /etc/apache2/sites-available/
sudo a2ensite simplyfly-py simplyfly-py-le-ssl
sudo apache2ctl configtest
```

Only when it prints `Syntax OK` (the `AH00558 ... ServerName` line is an old warning of this VM and harmless):

```sh
sudo systemctl reload apache2
```

`reload` keeps the other sites running. If `configtest` fails, undo with
`sudo a2dissite simplyfly-py simplyfly-py-le-ssl` and do not reload. No other site's file is touched.

### 7. Services (sudo)

First stop any copy started by hand (from a terminal or with `nohup`): it holds port 8080, and a second worker
would only record skipped runs.

```sh
pkill -f "uvicorn pyservices.main"; pkill -f pyservices-worker
sudo cp ~/SimplyFly/PyServices/deploy/systemd/pyservices-api.service ~/SimplyFly/PyServices/deploy/systemd/pyservices-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pyservices-api pyservices-worker
systemctl status pyservices-api pyservices-worker --no-pager
```

### 8. Checks

```sh
curl -s http://127.0.0.1:8080/api/v1/health
curl -s https://simplyfly-py.tychons.com/api/v1/health
curl -sI http://simplyfly-py.tychons.com/api/v1/health | head -3
curl -sI https://simplyfly-py.tychons.com/api/v1/health | grep -i strict-transport
curl -s -o /dev/null -w "%{http_code}\n" https://simplyfly-py.tychons.com/api/v1/docs
journalctl -u pyservices-worker -n 30 --no-pager
```

Expected: both health answers `"status":"ok"` with `database`, `nodeAdmins` and `worker` all `ok` (`worker` turns
`ok` after the worker's first scheduler run; a `503` names the failing check); `301` to `https://`; the
`Strict-Transport-Security` line; `404` for the docs; worker lines with job runs and no errors.

### 9. First superadmin

With the `userId` of a live Node superadmin from the `NODE_DB_NAME` database's `Admins`:

```sh
cd ~/SimplyFly/PyServices
env TZ=UTC .venv/bin/pyservices superadmins confirm <userId> --reason "First superadmin"
```

### 10. Frontend

The frontend build needs `VITE_PYSERVICES_URL=https://simplyfly-py.tychons.com/api/v1` (whoever builds and deploys
`simplyfly.tychons.com`). Then log in to the admin portal and open the onboarding pages.

Mailing stays off (`mailing.enabled`) until the go-live checklist in `docs/prd-api.md` §28 is done; a superadmin
switches it on in the settings.

## Updating to a new version

```sh
cd ~/SimplyFly/PyServices
git pull --ff-only
uv sync --frozen --no-dev
```

If the release has new migrations, run step 4 (the `alembic upgrade head` part) before restarting. Then:

```sh
sudo systemctl restart pyservices-api pyservices-worker
```

If `deploy/` changed, copy the changed file again (step 6 or 7, with `daemon-reload` for a service file) before the
restart. A change to `.env` also needs the restart.

## The Node backend service

`deploy/systemd/simplyfly-backend.service` keeps the Node backend in `~/SimplyFly/Backend` (port 3100,
`simplyfly-backend.tychons.com`) running, instead of `nohup npm start` in a terminal, which stops with the SSH
session. It is not PyServices code: the Node app belongs to the Node team; this only starts it. First check where
Node is installed, because systemd does not load a login shell:

```sh
command -v node; node -v
```

If the path is not `/usr/bin/node` (for example under `~/.nvm/`), put the full path in `ExecStart` first. Then stop
the hand-started copy and install the service:

```sh
for p in $(pgrep -u edukondalud -f "node server.js"); do [ "$(readlink /proc/$p/cwd)" = "$HOME/SimplyFly/Backend" ] && echo "stopping $p" && kill $p; done
sudo cp ~/SimplyFly/PyServices/deploy/systemd/simplyfly-backend.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now simplyfly-backend
systemctl status simplyfly-backend --no-pager
```

**Only the copy in `~/SimplyFly/Backend`.** The dev backend on port 3200 (`/var/www/dev.simplyfly`) runs from the
same user with the same command; never stop that one. The loop above therefore stops a `node server.js` only when
its working folder is `~/SimplyFly/Backend`. The service's output is in `journalctl -u simplyfly-backend`.
