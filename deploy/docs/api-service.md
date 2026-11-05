# `systemd/pyservices-api.service`: the API service

A systemd service file. systemd starts the API at boot, restarts it if it crashes, and lets you control it with
`systemctl start | stop | restart | status pyservices-api`. Its output goes to `journalctl -u pyservices-api`. It is
installed in step 9 of [`../README.md`](../README.md).

## `[Unit]`: what it is and when it starts

```ini
[Unit]
Description=PyServices API (uvicorn)
After=network-online.target mysql.service
Wants=network-online.target mysql.service
```

- `Description` is the name shown by `systemctl status`.
- `After` and `Wants`: start only once the network and MySQL are up. Otherwise, after a reboot, the API could start
  before MySQL and fail its first connections.

## `[Service]`: how it runs

### Who it runs as

```ini
User=pyservices
Group=pyservices
WorkingDirectory=/opt/pyservices
```

The API runs as the system user `pyservices` (created in step 1), which has no password and cannot log in. If the
app were ever exploited, the attacker would have only that user's rights: not root's, not those of any person's
account. `WorkingDirectory` is the folder the code is cloned into.

### Environment variables

```ini
Environment=TZ=UTC
Environment=PYSERVICES_ENV_FILE=/etc/pyservices/pyservices.env
```

- `TZ=UTC`: the process runs in UTC (P10). The database stores UTC; Indian time is applied only where the code says
  so (the 10:00–17:00 IST sending window, daily limits).
- `PYSERVICES_ENV_FILE`: where the settings file is. On a development machine the app reads `.env` in the project
  folder; on the server the settings and secrets live outside the code folder, in `/etc/pyservices/`
  ([settings.md](settings.md)).

### The start command

```ini
ExecStart=/opt/pyservices/.venv/bin/uvicorn pyservices.main:create_app --factory \
    --host 127.0.0.1 --port 8080 --workers 2 \
    --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-server-header
```

| Part | Meaning |
|---|---|
| `/opt/pyservices/.venv/bin/uvicorn` | The web server, from the project's virtualenv (made by `uv sync`). |
| `pyservices.main:create_app --factory` | Build the app by calling `create_app()` in `pyservices/main.py`, as on a development machine. |
| `--host 127.0.0.1` | Listen on the machine itself only. Nobody on the internet can reach port 8080; every request has to come through Apache over HTTPS (PRD §3.7). |
| `--port 8080` | The port Apache forwards to ([apache-site.md](apache-site.md)). |
| `--workers 2` | Two processes, so a slow request or a crash in one leaves the other answering. Each may hold up to 20 database connections (pool 10 + 10), so the API uses at most 40 (P16). |
| `--proxy-headers --forwarded-allow-ips=127.0.0.1` | Believe `X-Forwarded-For` (the visitor's IP) and `X-Forwarded-Proto` (`https`), but only from `127.0.0.1`, that is Apache. From anywhere else they could be forged, so they are ignored. |
| `--no-server-header` | Do not announce "uvicorn" in every response. |

### Restarts

```ini
Restart=on-failure
RestartSec=5
```

If the API crashes, systemd starts it again after 5 seconds. A deliberate `systemctl stop` is not restarted.

### Restrictions

```ini
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/pyservices /var/log/pyservices
```

Limits on what the process may do, even if someone found a bug to exploit:

| Directive | Effect |
|---|---|
| `NoNewPrivileges` | The process can never gain more rights (no `sudo`, no set-uid programs). |
| `PrivateTmp` | It gets its own empty `/tmp`, shared with no other program. |
| `ProtectSystem=strict` | The whole filesystem is read-only to it, its own code in `/opt/pyservices` included: it cannot change itself or anything else on the VM. |
| `ProtectHome` | It cannot see `/home` or `/root`, so people's files are invisible to it. |
| `ReadWritePaths` | The only two places it may write: `/var/lib/pyservices` (encrypted stored files) and `/var/log/pyservices` (its logs). |

## `[Install]`: start at boot

```ini
[Install]
WantedBy=multi-user.target
```

"Start at boot", once `systemctl enable` has been run (step 9).
