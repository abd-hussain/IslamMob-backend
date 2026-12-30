"""Many phones at once, against a real server in its own process. The large measurement is tests/load.py."""

import asyncio
import gc
import os
import resource
import socket
import threading
import time
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db, limits
from app.files import NewFile
from app.main import app
from app.settings import settings
from tests.conftest import TEST_DATABASE
from tests.listening import database_connections, server
from tests.test_mushafs import phone, published, withdraw

MIB = 1024 * 1024
VERSIONS = {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "corrects_prayer_times": False}


def prepare(admin: TestClient, size: int, copies: int = 2) -> dict:
    """Made-up settings, `copies` Mushafs and a withdrawn one. Gives the list the phones must get."""
    for platform in ("ios", "android"):
        data = dict(VERSIONS, confirm_min_supported_version="2.1.0")
        assert admin.put(f"/v1/admin/app-settings/{platform}", json=data).status_code == 200
    with NewFile("application/pdf") as new:
        for number in range(size):
            new.write(f"%PDF-{number}".encode().ljust(MIB, bytes([number])))
        pdf, _ = new.save()
    ids = ["first", "second", *(f"more-{number:02}" for number in range(3, copies + 1))]
    published(admin, "first", pdf_file=pdf.name)
    for position, mushaf_id in enumerate(ids[1:], start=2):
        published(admin, mushaf_id, position=position)
    published(admin, "old", position=copies + 1)
    assert withdraw(admin, "old", "first").status_code == 200
    expected = phone(admin)
    assert [row["id"] for row in expected["mushafs"]] == ids
    assert expected["withdrawn"] == [{"id": "old", "replaced_by": "first", "replacement_coming": True}]
    assert expected["mushafs"][0]["pdf"] == {"url": pdf.url, "sha256": pdf.sha256, "size_bytes": size * MIB}
    return expected


def answers(mushaf_list: dict) -> dict:
    """What tests/phones.py compares each answer with."""
    return {"list": mushaf_list} | {name: dict(VERSIONS, platform=name) for name in ("ios", "android")}


def counted(result: dict) -> dict[str, int]:
    return {name: len(times) for name, times in result["times"].items()}


def test_phones_open_while_downloads_break_off_and_go_on(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, database: str
) -> None:
    monkeypatch.setattr(settings, "max_upload_mb", 4)
    expected = answers(prepare(admin, 4))
    with server(tmp_path) as running:
        if database.startswith("sqlite:"):
            phones, result = 12, running.open(12, expected, downloads=4)
        else:
            db.close_idle()  # this test's own connections: only the server's are counted
            with database_connections() as peak:
                phones, result = 40, running.open(40, expected, downloads=4)
            assert 1 <= peak.value <= settings.database_connections  # 0 would mean nothing was counted
    assert result["errors"] == {}
    assert counted(result) == {"settings": phones, "list": phones, "download": 4}


def test_phones_open_while_downloads_are_being_sent(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The downloads do not wait for the phones: they keep receiving, 2 MiB a second each."""
    monkeypatch.setattr(settings, "max_upload_mb", 4)
    expected = answers(prepare(admin, 4))
    with server(tmp_path) as running:
        result = running.open(20, expected, over_seconds=1, downloads=4, pace=2 * MIB)
        assert running.said("Traceback") == 0
    assert result["errors"] == {}
    assert result["bytes_while_opening"] > MIB  # or the test proved nothing
    assert len(result["times"]["settings"]) == len(result["times"]["list"]) == 20
    assert len(result["times"]["download"]) >= 4


def test_a_server_started_with_few_open_files_still_answers_everybody(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """40 downloads and 50 phones need far more than the 64 open files the server is started with."""
    monkeypatch.setattr(settings, "max_upload_mb", 4)
    expected = answers(prepare(admin, 4))
    with server(tmp_path, open_files=64) as running:
        result = running.open(25, expected, downloads=40)
        at_once = running.open(50, expected)
        assert running.said("out of system resource") == 0 and running.said("Traceback") == 0
    assert (result["errors"], at_once["errors"]) == ({}, {})
    assert counted(result) == {"settings": 25, "list": 25, "download": 40}


class SlowDisk:
    """An open file whose second read takes a while, so that the phone can leave in the middle of it."""

    def __init__(self, file, leave) -> None:
        self.file, self.leave, self.reads = file, leave, 0

    def read(self, size: int) -> bytes:
        self.reads += 1
        if self.reads == 2 and self.leave:
            self.leave()
            time.sleep(0.2)
        return self.file.read(size)

    def __enter__(self) -> "SlowDisk":
        return self

    def __exit__(self, *error: object) -> None:
        self.file.close()

    def __getattr__(self, name: str):
        return getattr(self.file, name)


@pytest.mark.parametrize("leaves_while", ["sending", "reading"])
def test_a_download_that_breaks_off_closes_its_file_at_once(
    monkeypatch: pytest.MonkeyPatch, leaves_while: str
) -> None:
    """The file stayed open until Python next tidied its memory: broken downloads piled up open files."""
    with NewFile("application/pdf") as new:
        new.write(b"%PDF-".ljust(MIB, b"x"))
        stored, _ = new.save()
    opened = []
    real_open = Path.open

    async def phone_that_leaves() -> None:
        left, asked, loop = asyncio.Event(), False, asyncio.get_running_loop()

        def watched_open(path: Path, *args, **kwargs):
            file = real_open(path, *args, **kwargs)
            if path.name != stored.name:
                return file
            opened.append(file)
            return SlowDisk(file, (lambda: loop.call_soon_threadsafe(left.set)) if leaves_while == "reading" else None)

        monkeypatch.setattr(Path, "open", watched_open)

        async def receive() -> dict:
            nonlocal asked
            if not asked:
                asked = True
                return {"type": "http.request", "body": b"", "more_body": False}
            await left.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict) -> None:
            if message["type"] == "http.response.body" and leaves_while == "sending":
                left.set()
                await asyncio.sleep(60)  # nobody reads any more

        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},  # as uvicorn says it
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": f"/v1/files/{stored.name}",
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 1),
            "server": ("localhost", 80),
        }
        await asyncio.wait_for(app(scope, receive, send), 10)

    gc.disable()  # or the test would pass whenever memory happened to be tidied in time
    try:
        asyncio.run(phone_that_leaves())
        assert [file.closed for file in opened] == [True]
    finally:
        gc.enable()


@pytest.mark.parametrize(
    ("soft", "hard", "refused_above", "set_to"),
    [
        (256, resource.RLIM_INFINITY, None, limits.OPEN_FILES),
        (256, 1000, None, 1000),
        (256, resource.RLIM_INFINITY, 5000, limits.OPEN_FILES // 2),
        (100_000, resource.RLIM_INFINITY, None, None),  # more already: never lowered
        (resource.RLIM_INFINITY, resource.RLIM_INFINITY, None, None),
    ],
)
def test_the_limit_of_open_files_is_only_ever_raised(
    monkeypatch: pytest.MonkeyPatch, soft: int, hard: int, refused_above: int | None, set_to: int | None
) -> None:
    asked = []

    def set_limit(what: int, values: tuple[int, int]) -> None:
        if refused_above and values[0] > refused_above:
            raise ValueError("the computer's highest number")
        asked.append(values)

    monkeypatch.setattr(resource, "getrlimit", lambda what: (soft, hard))
    monkeypatch.setattr(resource, "setrlimit", set_limit)
    limits.allow_more_open_files()
    assert asked == ([(set_to, hard)] if set_to else [])


def test_no_more_database_connections_than_allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "_free", threading.BoundedSemaphore(3))
    held, most, lock, failed = 0, 0, threading.Lock(), []

    def request() -> None:
        nonlocal held, most
        try:
            with db.connect() as connection:
                with lock:
                    held += 1
                    most = max(most, held)
                connection.one("SELECT 1 AS one")
                time.sleep(0.02)
                with lock:
                    held -= 1
        except Exception as error:  # a thread's error would otherwise be lost
            failed.append(error)

    threads = [threading.Thread(target=request) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert failed == [] and most == 3


needs_postgresql = pytest.mark.skipif(not TEST_DATABASE, reason="needs PostgreSQL: the check on GitHub runs it")


def backend() -> int:
    """Which of PostgreSQL's connections the next request gets."""
    with db.connect() as connection:
        return connection.one("SELECT pg_backend_pid() AS pid")["pid"]


@needs_postgresql
def test_the_next_request_gets_the_same_connection() -> None:
    """A new one for each request used up the computer's network ports."""
    assert backend() == backend()


@needs_postgresql
def test_a_connection_the_database_dropped_is_replaced() -> None:
    """As after a restart of the database: no request fails."""
    first = backend()
    with psycopg.connect(TEST_DATABASE, autocommit=True) as other:
        assert other.execute("SELECT pg_terminate_backend(%s, 5000)", (first,)).fetchone()[0]
    assert backend() != first


@needs_postgresql
def test_after_an_error_nothing_is_kept_not_even_the_connection() -> None:
    first = backend()
    with pytest.raises(RuntimeError), db.connect() as connection:
        connection.execute("CREATE TABLE half_done (x INTEGER)")
        raise RuntimeError("a request that failed")
    assert backend() != first
    with db.connect() as connection:
        assert connection.one("SELECT to_regclass('half_done') AS name")["name"] is None


@needs_postgresql
def test_a_connection_is_watched_for_a_network_that_drops_it_silently() -> None:
    """Asks the computer what it was really told to do with the connection's line to the database."""
    with db.connect() as connection:
        raw = connection._connection
        if raw.info.host.startswith("/"):
            pytest.skip("a database reached without a network has nothing to watch")
        with socket.socket(fileno=os.dup(raw.fileno())) as line:
            quiet = getattr(socket, "TCP_KEEPIDLE", None) or socket.TCP_KEEPALIVE  # the second is a Mac's name
            assert line.getsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE)
            assert line.getsockopt(socket.IPPROTO_TCP, quiet) == 15
            assert line.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPINTVL) == 5
            assert line.getsockopt(socket.IPPROTO_TCP, socket.TCP_KEEPCNT) == 3
            if hasattr(socket, "TCP_USER_TIMEOUT"):  # Linux, as on the host and in the check on GitHub
                assert line.getsockopt(socket.IPPROTO_TCP, socket.TCP_USER_TIMEOUT) == 5000


@needs_postgresql
def test_a_connection_that_waited_long_is_not_used_again(monkeypatch: pytest.MonkeyPatch) -> None:
    first = backend()
    monkeypatch.setattr(db, "IDLE_SECONDS", 0)
    assert backend() != first


def test_a_turn_is_given_back_after_an_error_and_the_wait_ends(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(db, "_free", threading.BoundedSemaphore(1))
    monkeypatch.setattr(db, "LONGEST_WAIT", 0.05)
    with pytest.raises(RuntimeError), db.connect():
        raise RuntimeError("a request that failed")
    with db.connect():
        with pytest.raises(psycopg.OperationalError), db.connect():
            pass
    with db.connect() as connection:
        assert connection.one("SELECT 1 AS one")["one"] == 1
