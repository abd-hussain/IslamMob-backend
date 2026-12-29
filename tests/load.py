"""Manual measurement on PostgreSQL, separate from the small correctness test. How to run it: docs/load.md.

The server is a process of its own, listening on this computer with the Mac's normal limit of open files, and
the phones are another process. Each table grows the load until something fails.
"""

import math
import re
import time
from collections import Counter
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db
from app.settings import settings
from tests.listening import MAC_OPEN_FILES, Server, database_connections, server
from tests.test_load import MIB, answers, prepare

PDF_MIB = 8
TOO_SLOW = 5  # the app's time-out
PACE = MIB  # bytes a second for each download that keeps moving: 8 megabits, a good mobile connection
# How many Mushafs the list holds. Every one adds its page lists, so a longer list is more work to answer.
COPIES = [2, 10]


def p95(times: list[float]) -> float:
    return sorted(times)[math.ceil(0.95 * len(times)) - 1] if times else 0


def causes(running: Server) -> Counter:
    """What the database driver and the system told the server, without the addresses."""
    wanted = ("psycopg.", "OSError", "sqlite3.", "socket.accept")
    lines = running.log.read_text(errors="replace").splitlines()
    return Counter(
        re.sub(r"connection to server at .*?failed: ", "", line)[:120] for line in lines if line.startswith(wanted)
    )


def measure(running: Server, expected: dict, label: str, phones: int, **how) -> bool:
    """One row of a table. True: every phone got every answer, right and in time."""
    before = running.said("Traceback"), running.said("out of system resource")
    worked = running.processor_seconds()
    with database_connections() as peak:
        result = running.open(phones, expected, **how)
    worked = running.processor_seconds() - worked
    times = result["times"]
    waits = times["settings"] + times["list"]
    good = not result["errors"] and max(waits, default=0) < TOO_SLOW
    downloads = how.get("downloads", 0)
    extra = f"processor {worked:5.2f}s"
    if not downloads:
        extra += f" ({1000 * worked / phones:4.1f} ms each)"
    else:
        sent = result["bytes_while_opening"] / MIB / max(result["seconds_to_open"], 0.001)
        time.sleep(1)  # the server closes what a phone left
        extra += f" | {sent:5.0f} MiB/s sent meanwhile | files left open {running.open_pdfs()}"
    print(
        f"{label:>24} | p95 {p95(waits):5.2f}s | slowest {max(waits, default=0):5.2f}s | "
        f"download slowest {max(times['download'], default=0):5.2f}s | database connections {peak.value:3} | "
        f"server errors {running.said('Traceback') - before[0]}, "
        f"out of files {running.said('out of system resource') - before[1]} | {extra} | "
        f"{'all answered' if good else result['errors'] or 'too slow'}",
        flush=True,
    )
    if not good:
        for line, count in causes(running).most_common(3):
            print(f"{'':>24}   in the server's log {count} times: {line}")
    # A closed connection keeps its network port for 30 seconds on a Mac: a large row waits for the ports.
    time.sleep(31 if phones + downloads >= 200 else 1)
    return good


@pytest.fixture
def made_up(admin: TestClient, monkeypatch: pytest.MonkeyPatch, database: str):
    """Fills the database and gives what phones must get, for a list of so many copies."""
    assert not database.startswith("sqlite:"), "The measurement is for PostgreSQL: see docs/load.md"
    monkeypatch.setattr(settings, "max_upload_mb", PDF_MIB)

    def fill(copies: int) -> dict:
        expected = answers(prepare(admin, PDF_MIB, copies))
        db.close_idle()  # this process's own connections: only the server's are counted
        print(f"\nServer started with {MAC_OPEN_FILES} open files. {copies} Mushafs in the list.")
        return expected

    return fill


@pytest.mark.parametrize("copies", COPIES)
def test_same_instant(made_up, tmp_path: Path, copies: int) -> None:
    expected = made_up(copies)
    with server(tmp_path) as running:
        print("Phones that open the app at the same instant")
        for phones in [25, 100, 400, 800, 1600, 3200, 6400]:
            if not measure(running, expected, f"{phones} phones", phones):
                break


@pytest.mark.parametrize("copies", COPIES)
def test_steady(made_up, tmp_path: Path, copies: int) -> None:
    expected = made_up(copies)
    with server(tmp_path) as running:
        print("Phones per second, arriving evenly for 20 seconds")
        for rate in [50, 100, 200, 300, 400, 600, 800, 1000]:
            if not measure(running, expected, f"{rate} phones a second", rate * 20, over_seconds=20):
                break


def test_downloads_that_wait(made_up, tmp_path: Path) -> None:
    expected = made_up(2)
    with server(tmp_path) as running:
        print(f"Downloads of {PDF_MIB} MiB that stand still while 25 phones open, then break off and go on")
        for downloads in [10, 50, 100, 200, 400]:
            if not measure(running, expected, f"{downloads} downloads", 25, downloads=downloads):
                break


def test_downloads_that_keep_moving(made_up, tmp_path: Path) -> None:
    expected = made_up(10)
    with server(tmp_path) as running:
        print(f"Downloads of {PDF_MIB} MiB at 1 MiB/s each, while 100 phones a second open for 10 seconds")
        for downloads in [10, 50, 100, 200, 300, 400]:
            label = f"{downloads} downloads"
            if not measure(running, expected, label, 1000, over_seconds=10, downloads=downloads, pace=PACE):
                break
