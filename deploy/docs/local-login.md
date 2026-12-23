# The standalone onboarding site, beside the first copy

A second copy of PyServices on the same VM, with its own login (`AUTH_SOURCE=local`, B104) and the standalone UI
(`Frontend-onboarding`). Everything is served from one host name, which the IT team chooses. The copy that is already
running is not touched.

| | First copy (running, unchanged) | This copy |
|---|---|---|
| Folder | `/var/www/SimplyFly/PyServices` | `/var/www/Simplyfly-onboarding/PyServices` |
| UI | the SimplyFly frontend | `/var/www/Simplyfly-onboarding/Frontend-onboarding/dist` (built on the server, static files, no port) |
| API port | 8080 | **8081** |
| Services | `pyservices-api`, `pyservices-worker` | `pyservices-onboarding-api`, `pyservices-onboarding-worker` |
| Database, user | `pyservices`, `pyservices_app` | `pyservices_onboarding`, `pyservices_onb_app` |
| Address | `simplyfly-py.tychons.com` | the new host name |
| Login | Node | its own accounts |

The folder is `Simplyfly-onboarding`, with a small `f` and `o`: Linux treats another spelling as another folder.

**Keep them apart:**

- Never point both at one database: a newer version's migrations remove columns an older version still uses.
- Never let both read the same mailbox: each would also store replies meant for the other.
- **Never run the `pkill` line of `../README.md`, step 7:** it stops the processes of both copies.

Commands run over SSH as `edukondalud`; `sudo` only where shown. Secrets are typed on the server only. In every new
SSH session, first set the host name IT chose; later commands use it:

```sh
H=<host name>
```

## 1. Host name (IT)

An `A` record for the host name → this VM's public IP address. Check that it shows the VM's address:

```sh
getent hosts $H
```

If the domain has `CAA` records, they must allow `letsencrypt.org` (step 7).

## 2. Port and code

No output means 8081 is free. If something uses it, choose another port and change it in
`pyservices-onboarding-api.service` and `simplyfly-onboarding-le-ssl.conf`:

```sh
sudo ss -ltnp | grep ':8081'
```

The UI is already cloned to `/var/www/Simplyfly-onboarding/Frontend-onboarding`; PyServices goes beside it. The commands
run as `edukondalud`, who must be able to write in the folder and in both clones. If this shows another owner:

```sh
ls -ld /var/www/Simplyfly-onboarding /var/www/Simplyfly-onboarding/*
```

then first:

```sh
sudo chown -R edukondalud:edukondalud /var/www/Simplyfly-onboarding
```

The PyServices clone uses the deploy key already on the VM (`../README.md`, step 1):

```sh
git clone git@github-pyservices:Kabilesh-TYC/Simplyfly-PyServices.git /var/www/Simplyfly-onboarding/PyServices
cd /var/www/Simplyfly-onboarding/PyServices
uv sync --frozen --no-dev
.venv/bin/python -c "import pyservices.main, css_inline, cryptography; print('ok')"
mkdir -p logs out/storage
```

## 3. Database

As MySQL root (`mysql -u root -p`), with a new strong password in ASCII only. There is no grant on Node's database:
this copy never reads it.

```sql
CREATE DATABASE pyservices_onboarding CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE USER 'pyservices_onb_app'@'localhost' IDENTIFIED BY '<app password>';
GRANT SELECT, INSERT, UPDATE, DELETE ON pyservices_onboarding.* TO 'pyservices_onb_app'@'localhost';
```

Check the login the way the app connects:

```sh
mysql -h 127.0.0.1 -u pyservices_onb_app -p pyservices_onboarding -e "SELECT 1"
```

If MySQL answers `Access denied for user 'pyservices_onb_app'@'127.0.0.1'`, repeat the `CREATE USER` and the grant
with `'127.0.0.1'` in place of `'localhost'`.

## 4. Settings

```sh
cd /var/www/Simplyfly-onboarding/PyServices
install -m 600 deploy/pyservices.local-auth.env.example .env
sed -i "s/ONBOARDING_HOST/$H/g" .env
```

Generate the secrets. The first command runs three times: `LOCAL_ACCESS_TOKEN_SECRET`, `LOCAL_REFRESH_TOKEN_SECRET`
and `API_SECRET_KEY`, all different. The other two are `ENCRYPTION_KEYS` and `HMAC_KEYS`:

```sh
.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(48))"
.venv/bin/python -c "from cryptography.fernet import Fernet; print('k1:' + Fernet.generate_key().decode())"
.venv/bin/python -c "import os,base64; print('h1:' + base64.b64encode(os.urandom(32)).decode())"
```

Fill in every empty value except the optional ones, and the password in `DATABASE_URL`:

```sh
nano .env
```

Keep a copy of `ENCRYPTION_KEYS` and `HMAC_KEYS` in two safe places outside the VM: without them the bank details and
stored files cannot be read.

## 5. Tables and the first superadmin

The migrations run as MySQL root, because only an administrator may create the history triggers (P16). In the
password, `@ : / ? # %` must be URL-encoded (`@` → `%40`):

```sh
cd /var/www/Simplyfly-onboarding/PyServices
read -rsp "MySQL root password (URL-encoded): " P; echo
env TZ=UTC MIGRATION_DATABASE_URL="mysql+pymysql://root:$P@127.0.0.1:3306/pyservices_onboarding?charset=utf8mb4" \
  .venv/bin/alembic upgrade head; unset P
```

Then the first account. The password (12 characters or more) is asked at a hidden prompt:

```sh
env TZ=UTC .venv/bin/python scripts/create_superadmin.py <email> --first-name <name> --last-name <name>
```

It prints the database it writes to: check that it is `pyservices_onboarding`.

## 6. The UI

Built on the server, in its clone; Apache serves the `dist` folder the build writes. Node.js must be version 20 (20.9 or newer) or 22 and later:

```sh
node -v
```

```sh
cd /var/www/Simplyfly-onboarding/Frontend-onboarding
install -m 600 ../PyServices/deploy/airport-onboarding-ui.env.production.example .env.production
sed -i "s/ONBOARDING_HOST/$H/g" .env.production
nano .env.production
```

Set `VITE_API_SECRET_KEY` to the `API_SECRET_KEY` of step 4. Then:

```sh
npm ci
npm run build
ls dist/index.html
```

The type check runs before `dist` is rewritten, so a build that fails it leaves the running site as it was.

## 7. Certificate (sudo)

Before the site exists, Apache's default site answers port 80 for the new name, so certbot can prove the domain:

```sh
sudo certbot certonly --webroot -w /var/www/html -d $H --deploy-hook "systemctl reload apache2"
```

## 8. Services and Apache (sudo)

```sh
cd /var/www/Simplyfly-onboarding/PyServices/deploy
sudo cp systemd/pyservices-onboarding-api.service systemd/pyservices-onboarding-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now pyservices-onboarding-api pyservices-onboarding-worker
systemctl status pyservices-onboarding-api pyservices-onboarding-worker --no-pager
```

```sh
sed "s/ONBOARDING_HOST/$H/g" apache/simplyfly-onboarding.conf | sudo tee /etc/apache2/sites-available/simplyfly-onboarding.conf > /dev/null
sed "s/ONBOARDING_HOST/$H/g" apache/simplyfly-onboarding-le-ssl.conf | sudo tee /etc/apache2/sites-available/simplyfly-onboarding-le-ssl.conf > /dev/null
sudo a2enmod headers
sudo a2ensite simplyfly-onboarding simplyfly-onboarding-le-ssl
sudo apache2ctl configtest
```

Only when it prints `Syntax OK`:

```sh
sudo systemctl reload apache2
```

If `configtest` fails, run `sudo a2dissite simplyfly-onboarding simplyfly-onboarding-le-ssl` and do not reload.

## 9. Checks

| Command | Expected |
|---|---|
| `curl -s http://127.0.0.1:8081/api/v1/health` | `"status":"ok"`; `worker` turns `ok` after the worker's first scheduler run. `nodeAdmins` here means this copy's own accounts |
| `curl -s https://$H/api/v1/health` | the same |
| `curl -sI http://$H/ \| head -3` | `301` to `https://` |
| `curl -s -o /dev/null -w "%{http_code}\n" https://$H/onboarding/airports` | `200` (the UI) |
| `curl -s -o /dev/null -w "%{http_code}\n" -X POST -H "Content-Type: application/json" -d '{}' https://$H/api/v1/accounts/user/login` | `422`; a `404` means `AUTH_SOURCE` is not `local` |
| `curl -s https://$H/f/test \| grep -o "Form not found" \| head -1` | `Form not found` (PyServices answers `/f/`, not the UI) |
| `sudo tail -5 /var/log/apache2/simplyfly-onboarding-access.log` | the `/f/` line reads `[token path masked]` |
| `curl -s https://simplyfly-py.tychons.com/api/v1/health` | the first copy still answers as before |

## 10. In the app

1. Open `https://<host name>` and sign in with the account of step 5.
2. **Access page:** add and confirm a second superadmin now. There is no password reset yet: "Forgot Password?" on the
   login page does not work with this login, and the script cannot reset an existing account.
3. Import the airports.
4. **Settings → Mail provider:** enter the mailbox and use Test connection. Until then nothing is sent or read. Use a
   mailbox the first copy does not read.
5. Mailing stays off (`mailing.enabled`) until the go-live checklist (`docs/prd-api.md` §28) is done.

## Updating

```sh
cd /var/www/Simplyfly-onboarding/PyServices
git pull --ff-only
uv sync --frozen --no-dev
```

If the release has new migrations, run the `alembic upgrade head` part of step 5. Then:

```sh
sudo systemctl restart pyservices-onboarding-api pyservices-onboarding-worker
```

A new UI (no restart needed; the site is incomplete for a moment while `dist` is rewritten):

```sh
cd /var/www/Simplyfly-onboarding/Frontend-onboarding
git pull --ff-only
npm ci
npm run build
```

**Before the first copy is updated** to a version with the short `/f/` links, add `/f/` to the `SetEnvIf` line of both
`simplyfly-py` Apache files, as in this site's files. Without it, that site's access log would hold form tokens.

## Limiting login attempts

The app locks an email for 15 minutes after 10 failed logins in 15 minutes. Apache has no built-in limit per address
and path, so none is set here. If one is wanted, IT can use fail2ban on this site's access log (a `403` on
`/api/v1/accounts/user/login`), which needs no extra Apache module.

## Taking it down, or going back to Node's login

**Take this copy down** (the first copy is not affected; the database and files stay):

```sh
sudo a2dissite simplyfly-onboarding simplyfly-onboarding-le-ssl
sudo systemctl reload apache2
sudo systemctl disable --now pyservices-onboarding-api pyservices-onboarding-worker
```

Form links already sent from this copy stop opening while it is down.

**Use Node's login in this copy** (`AUTH_SOURCE=node`):

1. In `.env`: `AUTH_SOURCE=node`, `NODE_DB_NAME`, and `ACCESS_TOKEN_SECRET` equal to that Node backend's.
2. The column grant on Node's `Admins` for `pyservices_onb_app` (`../README.md`, step 2).
3. A Node superadmin confirmed with `.venv/bin/pyservices superadmins confirm <userId> --reason "..."`: accounts have
   other user IDs in Node, so permissions set per admin do not carry over.
4. The UI built again with `VITE_API_URL` = Node's address and `VITE_API_SECRET_KEY` = Node's `API_SECRET_KEY`.
5. The Node backend must accept this host name (CORS), and its login cookie only works when both are on the same
   domain. That is a change for the Node team.
6. Restart both services. Everyone signs in again.
