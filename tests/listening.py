"""A real server in its own process, listening on this computer only, and the phones that call it."""

import json
import os
import resource
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg

from app.settings import settings

PROJECT = Path(__file__).parent.parent
# What a program may have open in a Terminal on a Mac, if nobody changed it.
MAC_OPEN_FILES = 256
# Never through a proxy named in the environment.
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Server:
    def __init__(self, port: int, process: subprocess.Popen, log: Path) -> None:
        self.port, self.process, self.log = port, process, log

    def open(
        self, phones: int, expected: dict, *, over_seconds: float = 0, downloads: int = 0, pace: int = 0
    ) -> dict:
        """Runs the phones (tests/phones.py) and gives their result."""
        order = {
            "port": self.port,
            "phones": phones,
            "over_seconds": over_seconds,
            "downloads": downloads,
            "pace": pace,
        } | expected
        done = subprocess.run(
            [sys.executable, "-m", "tests.phones"],
            cwd=PROJECT,
            input=json.dumps(order),
            capture_output=True,
            text=True,
            timeout=600,
        )
        assert done.returncode == 0, done.stderr
        return json.loads(done.stdout)

    def said(self, text: str) -> int:
        return self.log.read_text(errors="replace").count(text)

    def open_pdfs(self) -> int:
        """How many times the server holds a PDF open right now. Needs `lsof`, which a Mac has."""
        shown = subprocess.run(["lsof", "-p", str(self.process.pid)], capture_output=True, text=True).stdout
        return sum(line.endswith(".pdf") for line in shown.splitlines())

    def processor_seconds(self) -> float:
        """The time the server's process has spent working, on all processor cores together."""
        shown = subprocess.run(
            ["ps", "-o", "time=", "-p", str(self.process.pid)], capture_output=True, text=True, check=True
        ).stdout.strip()
        seconds = 0.0
        for part in shown.replace("-", ":").split(":"):  # such as 1:02.50 (Mac) or 00:01:02 (Linux)
            seconds = seconds * 60 + float(part)
        return seconds


@contextmanager
def server(folder: Path, open_files: int = MAC_OPEN_FILES) -> Iterator[Server]:
    """Started as `./scripts.sh start` starts it (without the restart on code changes), on the database and
    files of the running test."""

    def limit() -> None:
        _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (open_files, hard))

    port, log = free_port(), folder / "server.log"
    environment = os.environ | {
        "ISLAMMOB_DATABASE_URL": settings.database_url,
        "ISLAMMOB_FILES_DIR": settings.files_dir,
        "ISLAMMOB_PUBLIC_URL": settings.public_url,
    }
    command = [sys.executable, "-m", "uvicorn", "app.main:app", "--no-server-header", "--port", str(port)]
    with log.open("w") as output:
        # In the test's own process group: stopping a run that hangs stops its server too.
        process = subprocess.Popen(
            command, cwd=PROJECT, env=environment, stdout=output, stderr=subprocess.STDOUT, preexec_fn=limit
        )
        try:
            deadline = time.monotonic() + 30
            while True:
                try:
                    with DIRECT.open(f"http://127.0.0.1:{port}/health", timeout=1):
                        break
                except OSError:
                    assert process.poll() is None and time.monotonic() < deadline, log.read_text()
                    time.sleep(0.05)
            yield Server(port, process, log)
        finally:
            process.terminate()
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


class Peak:
    value = 0


@contextmanager
def database_connections() -> Iterator[Peak]:
    """The most connections the database had at one moment, looked at every few milliseconds. PostgreSQL only."""
    peak, stop = Peak(), threading.Event()

    def look() -> None:
        with psycopg.connect(settings.database_url, autocommit=True) as watcher:
            query = (
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                "AND backend_type = 'client backend' AND pid <> pg_backend_pid()"
            )
            while True:  # at least one look, however late this thread started
                peak.value = max(peak.value, watcher.execute(query).fetchone()[0])
                if stop.wait(0.002):
                    break

    thread = threading.Thread(target=look)
    thread.start()
    try:
        yield peak
    finally:
        stop.set()
        thread.join()
