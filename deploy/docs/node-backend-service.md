# `systemd/simplyfly-backend.service`: the Node backend service

**Not PyServices code.** The Node backend belongs to the Node team. This file only keeps the copy in
`~/SimplyFly/Backend` running: the one behind `simplyfly-backend.tychons.com` (port 3100), which the frontend on
`simplyfly.tychons.com` and PyServices' login lookup (`NODE_DB_NAME`) belong with (P17). It is installed in the last
section of [`../README.md`](../README.md).

## Why

That backend was started with `nohup npm start > backend.log 2>&1 &` in a terminal. `nohup` only ignores the
"terminal closed" signal: nothing restarts the backend if it crashes, nothing starts it after a reboot, and a
process started from a VS Code terminal can still be stopped when the editor's server on the VM shuts down. The
backend died overnight more than once. A systemd service fixes all three.

## The file

```ini
[Unit]
Description=SimplyFly Node backend (3100)
After=network-online.target mysql.service
Wants=network-online.target mysql.service

[Service]
User=edukondalud
Group=edukondalud
WorkingDirectory=/home/edukondalud/SimplyFly/Backend
ExecStart=/usr/bin/node server.js
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

| Line | Meaning |
|---|---|
| `After` / `Wants` | Start once the network and MySQL are up. |
| `User`, `WorkingDirectory` | The same login and folder it was started from by hand; the backend reads `.env` from this folder itself. |
| `ExecStart=/usr/bin/node server.js` | What `npm start` runs, without npm in between, so systemd watches the real process. The path must be absolute and systemd does not load a login shell: if `command -v node` shows another path (for example under `~/.nvm/`), use that. |
| `Restart=on-failure`, `RestartSec=5` | Started again 5 seconds after a crash; a deliberate `systemctl stop` stays stopped. |
| `WantedBy=multi-user.target` | Started at boot once `systemctl enable` has been run. |

Unlike the PyServices services it has no `ProtectSystem` and `ReadWritePaths`: where the Node app writes (uploads,
invoices, signed PDFs) is the Node team's to define, and a wrong list would break those features.

## The dev backend is a different process

The dev site's backend (port 3200, `/var/www/dev.simplyfly/Backend`) also runs `node server.js` as `edukondalud`.
This service is for the `~/SimplyFly/Backend` copy only. Before installing it, stop the hand-started copy by its
folder (`readlink /proc/<pid>/cwd`), never with a plain `pkill node`, which would stop the dev site too.

## Using it

```sh
systemctl status simplyfly-backend --no-pager
sudo systemctl restart simplyfly-backend      # after a code update or a .env change
journalctl -u simplyfly-backend -f            # its output, instead of backend.log
```
