# Server commands (cheat sheet)

The everyday commands for PyServices on the company VM (`simplify-oci`), as IT actually installed it on 2026-11-13:
the code is at `/var/www/SimplyFly/PyServices` (not `~/SimplyFly`, as the installation guide still says), the
services `pyservices-api` and `pyservices-worker` run as `edukondalud`, and the Node backend on 3100 is the service
`simplyfly-backend`.

Run them over SSH as `edukondalud`; `sudo` only where shown. Never paste the `.env`, a password, a key or a token
(a form link holds one) into chat, a ticket or the repository.

```sh
cd /var/www/SimplyFly/PyServices
```

## Restart

After any change to `.env` or the code. Restart **both**: the worker sends the emails and reads the same settings.

```sh
sudo systemctl restart pyservices-api pyservices-worker
systemctl status pyservices-api pyservices-worker --no-pager
curl -s http://127.0.0.1:8080/api/v1/health
```

Health answers `"status": "ok"` with `database`, `nodeAdmins` and `worker` each `ok`; a failure names its cause.

The Node backend (port 3100), after its code or its `.env` changes:

```sh
sudo systemctl restart simplyfly-backend
systemctl status simplyfly-backend --no-pager
```

## Is it running the code I think?

```sh
git -C /var/www/SimplyFly/PyServices log --oneline -1                   # the code on disk
git -C /var/www/SimplyFly/PyServices reflog -1 --date=iso               # when it was last pulled
systemctl show pyservices-api pyservices-worker -p ActiveEnterTimestamp  # when the services last started
```

A service started **before** the last pull still runs the old code: restart it.

## Update to a new release

```sh
cd /var/www/SimplyFly/PyServices
git pull --ff-only
uv sync --frozen --no-dev
git log --oneline -1
```

If the release has new migrations (a new file in `migrations/versions/`), run them as MySQL root before restarting,
as in step 4 of [`../README.md`](../README.md) (with this folder in place of `~/SimplyFly/PyServices`). Then
[restart](#restart).

## Settings (`.env`)

Read one setting without showing the others (never `cat .env`):

```sh
grep '^PUBLIC_BASE_URL' .env
```

Change it with `nano .env`, then [restart](#restart). What each setting means: [settings.md](settings.md).

**`PUBLIC_BASE_URL` is the bare address, with no path:** `https://simplyfly-py.tychons.com`. The email links are
built as `PUBLIC_BASE_URL` + `/api/v1/onboarding/public/forms/<token>`, so a value ending in `/api/v1` (as the
frontend's `VITE_PYSERVICES_URL` does) gives `/api/v1/api/v1/...` links that answer "Not found.". Emails already
sent keep the link they were sent with.

## Logs

```sh
journalctl -u pyservices-api -n 100 --no-pager      # the last 100 lines
journalctl -u pyservices-api -f                     # follow live (Ctrl+C to stop)
journalctl -u pyservices-worker -n 100 --no-pager
journalctl -u simplyfly-backend -n 100 --no-pager
ls logs/api logs/worker                             # the app's own files: logs/<api|worker|job>/<month>/week_<N>.log
```

Reading the access lines:

- `GET /api/v1/onboarding/... 200 14ms user=admin001 req=...`: a request that reached a route.
- `GET - 404`: the address matched **no** route. The path is never logged (it can hold a token), so find the URL
  in the browser (the address bar, or DevTools → Network). Opening the bare site
  `https://simplyfly-py.tychons.com/` gives this too, and is not an error.
- `req=` is the request id; the same id is in the error the browser shows, so the two can be matched.

## Checks over HTTPS

```sh
curl -s https://simplyfly-py.tychons.com/api/v1/health
curl -s -o /dev/null -w "%{http_code}\n" https://simplyfly-py.tychons.com/api/v1/docs   # 404: Swagger is off
```
