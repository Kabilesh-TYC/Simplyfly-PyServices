"""``uv run pyservices dev [--port 8080]``: the API and the worker in one terminal, for development only.

They stay two processes (P9): the API under ``uvicorn --reload`` (127.0.0.1) and the worker, which this command
restarts when a ``.py`` or ``.j2`` file under ``pyservices/`` changes. The worker is stopped the way SIGINT stops it
(it finishes the current job first, killed after ``STOP_SECONDS``): its stdin is a pipe from this command, and
closing it raises SIGINT in the worker (console signals such as CTRL_BREAK do not reach a process without a
console, e.g. in an IDE terminal). Ctrl+C stops both; so does this command ending in any way (the pipe closes).
Refused unless ``ENVIRONMENT=development``: on a server the API and the worker run as two services, never this.
"""

import logging
import signal
import subprocess
import sys
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from pyservices.core.config import get_settings

logger = logging.getLogger("pyservices.dev")

PACKAGE_DIR = Path(__file__).resolve().parent
DEFAULT_PORT = 8080
STOP_SECONDS = 60  # the worker finishes its current job
API_STOP_SECONDS = 10
WINDOWS = sys.platform == "win32"

Popen = Callable[..., Any]


class Refused(Exception):
    """Not a development environment."""


def api_command(port: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "uvicorn",
        "pyservices.main:create_app",
        "--factory",
        "--reload",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
    ]


def worker_command() -> list[str]:
    return [sys.executable, "-m", "pyservices.dev", "worker"]


def worker_child() -> int:
    """The worker as started by this command: ``pyservices.worker.main()`` plus a thread that raises SIGINT (the
    worker's own graceful stop) when stdin reaches its end, i.e. when ``pyservices dev`` closes the pipe or ends."""
    from pyservices import worker

    def stop_at_end_of_stdin() -> None:
        sys.stdin.read()
        signal.raise_signal(signal.SIGINT)

    threading.Thread(target=stop_at_end_of_stdin, name="dev-stop", daemon=True).start()
    return worker.main()


def start_worker(popen: Popen) -> Any:
    # Windows: its own process group, so a Ctrl+C in the terminal does not reach it and stop_worker() decides when it
    # stops (on other systems Ctrl+C reaches it too: it stops the same way).
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0
    return popen(worker_command(), stdin=subprocess.PIPE, creationflags=flags)


def stop_worker(process: Any, timeout: float = STOP_SECONDS) -> None:
    if process.poll() is not None:
        return
    process.stdin.close()
    try:
        process.wait(timeout)
    except subprocess.TimeoutExpired:
        logger.warning("dev_worker_killed", extra={"after_seconds": timeout})
        process.kill()
        process.wait()


def stop_api(process: Any, *, interrupted: bool) -> None:
    """After Ctrl+C uvicorn stops by itself (it got the same Ctrl+C); otherwise it is terminated."""
    if process.poll() is not None:
        return
    if interrupted:
        try:
            process.wait(API_STOP_SECONDS)
            return
        except subprocess.TimeoutExpired:
            pass
    process.terminate()
    process.wait()


def _changes() -> Iterable[set[Any]]:
    from watchfiles import PythonFilter, watch  # installed with uvicorn[standard]

    # Yields an empty set every second too, so a stopped API is noticed.
    return watch(
        PACKAGE_DIR,
        watch_filter=PythonFilter(extra_extensions=(".j2",)),
        rust_timeout=1000,
        yield_on_timeout=True,
    )


def run(port: int = DEFAULT_PORT, *, popen: Popen = subprocess.Popen, changes: Iterable[set[Any]] | None = None) -> int:
    """Returns the exit code: 0 after Ctrl+C, the API's code when it stopped by itself."""
    if get_settings().environment != "development":
        raise Refused("pyservices dev runs only with ENVIRONMENT=development")
    api = popen(api_command(port))
    worker = start_worker(popen)
    logger.info("dev_started", extra={"port": port})
    exit_reported = False
    interrupted = False
    code = 0
    try:
        for changed in _changes() if changes is None else changes:
            if api.poll() is not None:
                logger.error("dev_api_stopped", extra={"exit_code": api.returncode})
                code = api.returncode or 1
                break
            if changed:
                logger.info("dev_worker_restarting", extra={"files": len(changed)})
                stop_worker(worker)
                worker = start_worker(popen)
                exit_reported = False
            elif worker.poll() is not None and not exit_reported:
                logger.error("dev_worker_stopped", extra={"exit_code": worker.returncode, "restart": "on next change"})
                exit_reported = True
    except KeyboardInterrupt:
        interrupted = True
    finally:
        stop_worker(worker)
        stop_api(api, interrupted=interrupted)
    logger.info("dev_stopped")
    return code


if __name__ == "__main__":
    if sys.argv[1:] != ["worker"]:
        sys.exit("usage: python -m pyservices.dev worker  (started by `pyservices dev`)")
    sys.exit(worker_child())
