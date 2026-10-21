"""``pyservices dev`` (pyservices/dev.py): the API and the worker as two processes, the worker restarted on a change
of code and stopped gracefully (its stdin pipe closed), refused outside development. Fake processes only, except one
child process that is not the worker."""

import subprocess
import sys
from typing import Any

import pytest

from pyservices import dev
from pyservices.core import cli
from pyservices.core.config import Settings


class FakeStdin:
    def __init__(self, process: "FakeProcess") -> None:
        self.process, self.closed = process, False

    def close(self) -> None:
        self.closed = True
        if self.process.stops_when_asked:
            self.process.returncode = 0


class FakeProcess:
    def __init__(self, command: list[str], *, stops_when_asked: bool = True, **kwargs: Any) -> None:
        self.command, self.kwargs = command, kwargs
        self.returncode: int | None = None
        self.stops_when_asked = stops_when_asked
        self.stdin = FakeStdin(self) if kwargs.get("stdin") == subprocess.PIPE else None
        self.killed = self.terminated = False

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            if timeout is not None:
                raise subprocess.TimeoutExpired(self.command, timeout)
            self.returncode = -9
        return self.returncode

    def kill(self) -> None:
        self.killed, self.returncode = True, -9

    def terminate(self) -> None:
        self.terminated, self.returncode = True, -15


class Launcher:
    def __init__(self, **options: Any) -> None:
        self.options = options
        self.started: list[FakeProcess] = []

    def __call__(self, command: list[str], **kwargs: Any) -> FakeProcess:
        process = FakeProcess(command, **self.options, **kwargs)
        self.started.append(process)
        return process

    def workers(self) -> list[FakeProcess]:
        return [p for p in self.started if p.command == dev.worker_command()]


@pytest.fixture(autouse=True)
def _development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dev, "get_settings", lambda: Settings(_env_file=None, environment="development"))


def test_two_processes_and_a_graceful_restart_on_a_change() -> None:
    launch = Launcher()
    assert dev.run(8081, popen=launch, changes=[set(), {("modified", "x.py")}, set()]) == 0
    api = launch.started[0]
    assert api.command[1:] == [
        "-m",
        "uvicorn",
        "pyservices.main:create_app",
        "--factory",
        "--reload",
        "--host",
        "127.0.0.1",
        "--port",
        "8081",
    ]
    assert api.stdin is None
    first, second = launch.workers()
    assert first.command[1:] == ["-m", "pyservices.dev", "worker"]
    assert first.stdin.closed and not first.killed  # SIGINT in the worker: it finishes its job
    assert second.stdin.closed  # stopped at the end
    assert api.terminated  # not interrupted: terminated
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if dev.WINDOWS else 0
    assert first.kwargs == {"stdin": subprocess.PIPE, "creationflags": flags}


def test_a_worker_that_does_not_stop_is_killed() -> None:
    launch = Launcher(stops_when_asked=False)
    dev.run(popen=launch, changes=[{("modified", "x.py")}])
    first, second = launch.workers()
    assert first.stdin.closed and first.killed
    assert second.killed


def test_ctrl_c_stops_both() -> None:
    launch = Launcher()

    def interrupted():
        yield set()
        raise KeyboardInterrupt

    assert dev.run(popen=launch, changes=interrupted()) == 0
    api, worker = launch.started
    assert worker.stdin.closed
    assert api.terminated  # the fake API ignores Ctrl+C: terminated after the wait


def test_the_api_stopping_ends_the_command() -> None:
    launch = Launcher()

    def api_crashes():
        yield set()
        launch.started[0].returncode = 3
        yield set()
        pytest.fail("not stopped")

    assert dev.run(popen=launch, changes=api_crashes()) == 3
    [worker] = launch.workers()
    assert worker.stdin.closed


def test_a_stopped_worker_waits_for_the_next_change() -> None:
    launch = Launcher()

    def worker_exits():
        launch.workers()[0].returncode = 1
        yield set()
        yield set()
        yield {("modified", "x.py")}

    dev.run(popen=launch, changes=worker_exits())
    assert len(launch.workers()) == 2


@pytest.mark.parametrize("environment", ["production", "staging"])
def test_refused_outside_development(monkeypatch: pytest.MonkeyPatch, environment: str) -> None:
    monkeypatch.setattr(dev, "get_settings", lambda: Settings(_env_file=None, environment=environment))
    launch = Launcher()
    with pytest.raises(dev.Refused):
        dev.run(popen=launch, changes=[])
    assert launch.started == []


CHILD = """
import signal, sys, threading
from pyservices import dev, worker

stopped = threading.Event()

def main():
    signal.signal(signal.SIGINT, lambda *_: stopped.set())  # as worker.main() does
    print("ready", flush=True)
    while not stopped.wait(0.1):
        pass
    print("stopped gracefully", flush=True)
    return 0

worker.main = main
sys.exit(dev.worker_child())
"""


def test_closing_the_pipe_stops_the_child_gracefully() -> None:
    """A real child process with a stand-in for ``worker.main`` (no database, no mail): closing its stdin raises
    SIGINT, which runs the handler the worker installs."""
    process = subprocess.Popen([sys.executable, "-c", CHILD], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert process.stdout.readline().strip() == "ready"
        dev.stop_worker(process, timeout=20)
        assert process.returncode == 0
        assert process.stdout.read().strip() == "stopped gracefully"
    finally:
        if process.poll() is None:
            process.kill()


def test_cli(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(cli, "setup_logging", lambda: None)
    calls: list[int] = []
    monkeypatch.setattr(dev, "run", lambda port: calls.append(port) or 0)
    assert cli.main(["dev"]) == 0 and cli.main(["dev", "--port", "9000"]) == 0
    assert calls == [8080, 9000]

    def refused(port: int) -> int:
        raise dev.Refused("pyservices dev runs only with ENVIRONMENT=development")

    monkeypatch.setattr(dev, "run", refused)
    assert cli.main(["dev"]) == 1
    assert "refused: pyservices dev runs only" in capsys.readouterr().err
