# `systemd/pyservices-worker.service`: the worker service

The worker is the program that does the work nobody waits for in a browser. It sends queued emails, reads replies
from Gmail, sends reminders, matches and parses replies, validates bank details, re-encrypts data after a key
change and clears out old data. It runs continuously and starts each job when it is due. It is installed in step 7
of [`../README.md`](../README.md); you control it with `systemctl start | stop | restart | status
pyservices-worker` and read its output with `journalctl -u pyservices-worker`.

It is the same kind of file as the API's, with the same user, `TZ=UTC`, settings file and restrictions. Those are
explained in [api-service.md](api-service.md). This page covers only the differences.

## The start command

```ini
ExecStart=/home/edukondalud/SimplyFly/PyServices/.venv/bin/pyservices-worker
```

This runs `pyservices/worker.py`. The worker serves no web pages and listens on no port, so Apache never talks to it.

**One worker only.** Decision P9 says exactly one process runs the jobs, so the same email is never sent twice. As a
second safeguard, every job run takes a MySQL lock (`GET_LOCK('pyservices:<job>', 0)`). A second worker started by
mistake would find the lock held and record its run as `skipped`. That is also why step 7 stops any worker started
by hand before the service starts.

## Stopping without cutting a job short

```ini
KillSignal=SIGTERM
TimeoutStopSec=90
```

On `stop` or `restart`, systemd sends SIGTERM, a polite request to stop. The worker is written to finish the job it
is running first, then exit. Without this, a restart could cut the sender off in the middle of a batch of emails. If
the worker has not stopped after 90 seconds, systemd kills it.

## Restarts

```ini
Restart=on-failure
RestartSec=10
```

After a crash, the worker waits 10 seconds before starting again, slightly longer than the API's 5. A failure that
repeats, for example while Gmail cannot be reached, does not make it restart over and over.

## How you can tell it is working

The API's `/api/v1/health` reports `worker: ok` only when the worker's scheduler job succeeded in the last 15 minutes.
Just after the first start, health answers `503` with `worker` as the failing check until that first run.
