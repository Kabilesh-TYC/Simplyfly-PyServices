# Deploying PyServices on the company VM

Production runs on the company's Ubuntu 24.04 VM (aarch64) beside the SimplyFly Node sites, at
`https://simplyfly-py.tychons.com`. Decisions: Apache in front (P14), its own subdomain (P15), the VM's MySQL 8.0
(P16); the rules are in `docs/prd-api.md` §28 (go-live checklist).

| What | Where |
|---|---|
| Code and virtualenv | `/opt/pyservices` (owner `pyservices`) |
| Settings, with the secrets | `/etc/pyservices/pyservices.env` (root:pyservices, 640) — template: `deploy/pyservices.env.example` |
| Stored files (encrypted) | `/var/lib/pyservices/storage` |
| App logs | `/var/log/pyservices` (and `journalctl -u pyservices-api` / `-u pyservices-worker`) |
| Apache site | `/etc/apache2/sites-available/simplyfly-py.conf` — from `deploy/apache/` |
| Services | `pyservices-api` (uvicorn on `127.0.0.1:8080`), `pyservices-worker` — from `deploy/systemd/` |

What each file does, line by line, and why each step is there: [`docs/overview.md`](docs/overview.md), and from
there [the Apache site](docs/apache-site.md), [the API service](docs/api-service.md),
[the worker service](docs/worker-service.md) and [the settings file](docs/settings.md).

Every command below runs on the VM over SSH. Secrets are typed on the VM only; never paste them into chat, a ticket
or the repository.

## First installation

### 0. DNS

An `A` record `simplyfly-py.tychons.com` → the VM's public IP address (whoever manages `tychons.com`). Check:
`getent hosts simplyfly-py.tychons.com` shows that address.

### 1. User and folders

```sh
sudo adduser --system --group --home /var/lib/pyservices pyservices
sudo mkdir -p /opt/pyservices /var/lib/pyservices/storage /var/log/pyservices /etc/pyservices
sudo chown pyservices:pyservices /opt/pyservices /var/lib/pyservices/storage /var/log/pyservices
sudo chmod 750 /var/lib/pyservices /var/log/pyservices
```

### 2. uv

```sh
curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin sh
uv --version
```

### 3. Code

The repository is `Kabilesh-TYC/Simplyfly-PyServices` on GitHub. The VM reads it with a read-only deploy key:

```sh
sudo -u pyservices mkdir -m 700 /var/lib/pyservices/.ssh
sudo -u pyservices ssh-keygen -t ed25519 -N "" -C "pyservices@simplify-oci" -f /var/lib/pyservices/.ssh/id_ed25519
sudo cat /var/lib/pyservices/.ssh/id_ed25519.pub
```

On GitHub: the repository → Settings → Deploy keys → Add deploy key, paste the line, leave "Allow write access" off.
Then:

```sh
sudo -u pyservices git clone git@github.com:Kabilesh-TYC/Simplyfly-PyServices.git /opt/pyservices
cd /opt/pyservices
sudo -u pyservices uv sync --frozen --no-dev
sudo -u pyservices .venv/bin/python -c "import pyservices.main, css_inline, cryptography; print('ok')"
```

The last line checks that every compiled package installed on this ARM machine. If GitHub's port 22 is blocked,
use `ssh://git@ssh.github.com:443/Kabilesh-TYC/Simplyfly-PyServices.git` instead.

### 4. Database

First the stored name of Node's admins table (Linux MySQL matches table names case-sensitively):

```sh
mysql -u root -p -e "SHOW TABLES FROM simplyfly" | grep -i '^admins$'
```

Then, as root (`mysql -u root -p`), with a new strong app password and the table name exactly as shown above:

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

### 5. Settings

```sh
sudo install -o root -g pyservices -m 640 /opt/pyservices/deploy/pyservices.env.example /etc/pyservices/pyservices.env
sudoedit /etc/pyservices/pyservices.env
```

Fill in every empty value. The keys are generated on the VM:

```sh
cd /opt/pyservices
sudo -u pyservices .venv/bin/python -c "from cryptography.fernet import Fernet; print('k1:' + Fernet.generate_key().decode())"
sudo -u pyservices .venv/bin/python -c "import os,base64; print('h1:' + base64.b64encode(os.urandom(32)).decode())"
```

The first is `ENCRYPTION_KEYS`, the second `HMAC_KEYS`. Store both, with the settings file, in two safe places
outside the VM (a password manager and one more): without them the encrypted bank details and files cannot be read.
`ACCESS_TOKEN_SECRET` is the value of `ACCESS_TOKEN_SECRET` in Node's production `.env` on this VM.
`ENVIRONMENT=production` keeps Swagger and the development routes off.

### 6. Tables (migrations)

As MySQL root, because only an administrator may create the history triggers while binary logging is on (P16).
First check that it may (a test trigger, created and dropped):

```sh
mysql -u root -p pyservices -e "CREATE TABLE t_check (id INT); CREATE TRIGGER t_check_bu BEFORE UPDATE ON t_check FOR EACH ROW SET NEW.id = NEW.id; DROP TRIGGER t_check_bu; DROP TABLE t_check;"
```

Then the migrations (the password is read without echo; `@ : / ? # %` in it must be URL-encoded, e.g. `@` → `%40`):

```sh
cd /opt/pyservices
read -rsp "MySQL root password (URL-encoded): " P; echo
sudo -u pyservices env PYSERVICES_ENV_FILE=/etc/pyservices/pyservices.env TZ=UTC \
  MIGRATION_DATABASE_URL="mysql+pymysql://root:$P@127.0.0.1:3306/pyservices?charset=utf8mb4" \
  .venv/bin/alembic upgrade head; unset P
```

If a migration stops part-way, follow "If a migration stopped part-way" in the main `README.md`.

### 7. Certificate

Before the site exists, Apache's default site answers port 80 for the new name, so certbot can prove the domain from
`/var/www/html`:

```sh
sudo certbot certonly --webroot -w /var/www/html -d simplyfly-py.tychons.com --deploy-hook "systemctl reload apache2"
```

Renewals run by themselves (certbot's timer) through the same path, which the new site keeps open on port 80.

### 8. Apache

```sh
sudo a2enmod headers
sudo cp /opt/pyservices/deploy/apache/simplyfly-py.conf /etc/apache2/sites-available/
sudo a2ensite simplyfly-py
sudo apache2ctl configtest
```

Only when it prints `Syntax OK` (the `AH00558 ... ServerName` line is an old warning of this VM and harmless):

```sh
sudo systemctl reload apache2
```

`reload` keeps the other sites running. If `configtest` fails, undo with `sudo a2dissite simplyfly-py` and do not
reload.

### 9. Services

```sh
sudo cp /opt/pyservices/deploy/systemd/pyservices-api.service /opt/pyservices/deploy/systemd/pyservices-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pyservices-api pyservices-worker
systemctl status pyservices-api pyservices-worker --no-pager
```

### 10. Checks

```sh
curl -s https://simplyfly-py.tychons.com/api/v1/health
curl -sI http://simplyfly-py.tychons.com/api/v1/health | head -3
curl -sI https://simplyfly-py.tychons.com/api/v1/health | grep -i strict-transport
curl -s -o /dev/null -w "%{http_code}\n" https://simplyfly-py.tychons.com/api/v1/docs
sudo journalctl -u pyservices-worker -n 30 --no-pager
```

Expected: health `"status":"ok"` with `database`, `nodeAdmins` and `worker` all `ok` (`worker` turns `ok` after the
worker's first scheduler run; a `503` names the failing check); `301` to `https://`; the `Strict-Transport-Security`
line; `404` for the docs; worker lines with job runs and no errors.

### 11. First superadmin

With the `userId` of a live Node superadmin from `simplyfly.Admins`:

```sh
cd /opt/pyservices
sudo -u pyservices env PYSERVICES_ENV_FILE=/etc/pyservices/pyservices.env TZ=UTC \
  .venv/bin/pyservices superadmins confirm <userId> --reason "First superadmin"
```

### 12. Frontend

The production frontend build needs `VITE_PYSERVICES_URL=https://simplyfly-py.tychons.com/api/v1` (whoever builds
and deploys `simplyfly.tychons.com`). Then log in to the admin portal and open the onboarding pages.

Mailing stays off (`mailing.enabled`) until the go-live checklist in `docs/prd-api.md` §28 is done; a superadmin
switches it on in the settings.

## Updating to a new version

```sh
cd /opt/pyservices
sudo -u pyservices git pull --ff-only
sudo -u pyservices uv sync --frozen --no-dev
```

If the release has new migrations, run step 6 (the `alembic upgrade head` part) before restarting. Then:

```sh
sudo systemctl restart pyservices-api pyservices-worker
```

If `deploy/` changed, copy the changed file again (step 8 or 9) before the restart.
