# `systemd/pyservices-api.service`: the API service

A systemd service file. systemd starts the API at boot, restarts it if it crashes, and lets you control it with
`systemctl start | stop | restart | status pyservices-api`. Its output goes to `journalctl -u pyservices-api`. It is
installed in step 7 of [`../README.md`](../README.md).

## `[Unit]`: what it is and when it starts

```ini
[Unit]
Description=PyServices API (uvicorn, 127.0.0.1:8080)
After=network-online.target mysql.service
Wants=network-online.target mysql.service
```

- `Description` is the name shown by `systemctl status`.
- `After` and `Wants`: start only once the network and MySQL are up. Otherwise, after a reboot, the API could start
  before MySQL and fail its first connections.

## `[Service]`: how it runs

### Who it runs as

```ini
User=edukondalud
Group=edukondalud
WorkingDirectory=/home/edukondalud/SimplyFly/PyServices
```

The API runs as `edukondalud`, the login the code was installed and is updated with (P17), never as root.
`WorkingDirectory` is the folder the code is cloned into; the app finds its `.env` and the relative paths in it
(`logs`, `out/storage`) from there. A separate system user with no login would limit an attacker further, to that
user's rights only; it was left out on purpose (P17), and the restrictions below make up for most of it.

### Environment variables

```ini
Environment=TZ=UTC
```

- `TZ=UTC`: the process runs in UTC (P10). The database stores UTC; Indian time is applied only where the code says
  so (the 10:00–17:00 IST sending window, daily limits).
- No `PYSERVICES_ENV_FILE`: the app reads `.env` next to `pyproject.toml`, as on a development machine
  ([settings.md](settings.md)).

### The start command

```ini
ExecStart=/home/edukondalud/SimplyFly/PyServices/.venv/bin/uvicorn pyservices.main:create_app --factory \
    --host 127.0.0.1 --port 8080 --workers 2 \
    --proxy-headers --forwarded-allow-ips=127.0.0.1 --no-server-header
```

| Part | Meaning |
|---|---|
| `…/PyServices/.venv/bin/uvicorn` | The web server, from the project's virtualenv (made by `uv sync`). |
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
ReadWritePaths=/home/edukondalud/SimplyFly/PyServices/logs /home/edukondalud/SimplyFly/PyServices/out
```

Limits on what the process may do, even if someone found a bug to exploit:

| Directive | Effect |
|---|---|
| `NoNewPrivileges` | The process can never gain more rights (no `sudo`, no set-uid programs). |
| `PrivateTmp` | It gets its own empty `/tmp`, shared with no other program. |
| `ProtectSystem=strict` | The whole filesystem is read-only to it, its own code and `.venv` included: it cannot change itself or anything else on the VM. |
| `ReadWritePaths` | The only two places it may write: `logs/` (its log files) and `out/` (the encrypted stored files in `out/storage`). Both must exist before the service starts (step 1 creates them); a missing one stops the start with a "namespace" error. |

`ProtectHome` is not set: the code lives under `/home`, so hiding `/home` would hide the code too.

## `[Install]`: start at boot

```ini
[Install]
WantedBy=multi-user.target
```

"Start at boot", once `systemctl enable` has been run (step 7).
