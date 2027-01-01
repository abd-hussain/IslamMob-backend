"""The container image and the production start: docs/hosting.md.

Docker builds and runs the image in the pipeline (.github/workflows/check.yml). Here its files and its start
command are checked, without Docker.
"""

import json
import os
import re
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import requires, version
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from psycopg import sql

from app import db as db_module
from app import ready
from app.db import connect, migrate
from app.settings import settings
from tests.conftest import TEST_DATABASE

ROOT = Path(__file__).parent.parent
DOCKERFILE = (ROOT / "Dockerfile").read_text()
SECRET = "not-a-real-db-password"
needs_postgresql = pytest.mark.skipif(not TEST_DATABASE, reason="needs PostgreSQL: the check on GitHub runs it")


# What goes into the image


def requirements() -> list[Requirement]:
    lines = (ROOT / "requirements.txt").read_text().splitlines()
    return [Requirement(line) for line in lines if line.strip() and not line.startswith("#")]


def server_packages() -> dict[str, str]:
    """Every package that requirements.txt brings, with the installed version."""
    wanted = requirements()
    found: dict[str, str] = {}
    seen: set[tuple[str, frozenset[str]]] = set()
    while wanted:
        package = wanted.pop()
        name = canonicalize_name(package.name)
        if (name, frozenset(package.extras)) in seen:
            continue
        seen.add((name, frozenset(package.extras)))
        found[name] = version(name)
        for line in requires(name) or []:
            needed = Requirement(line)
            extras = package.extras or {""}
            if not needed.marker or any(needed.marker.evaluate({"extra": extra}) for extra in extras):
                wanted.append(needed)
    return found


def test_every_package_of_the_server_has_its_exact_version() -> None:
    """The image installs what was tested, not what is newest on the day it is built."""
    pinned = {canonicalize_name(package.name): str(package.specifier) for package in requirements()}
    assert pinned == {name: f"=={number}" for name, number in server_packages().items()}


def test_only_the_named_files_can_get_into_the_image() -> None:
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules == ["*", "!requirements.txt", "!app", "!migrations", "**/__pycache__", "**/.env*"]
    copied = re.findall(r"^COPY (.+)$", DOCKERFILE, re.MULTILINE)
    assert copied == ["requirements.txt .", "app app", "migrations migrations"]


def test_the_image_starts_production_and_holds_no_setting_of_a_server() -> None:
    instructions = "\n".join(line for line in DOCKERFILE.splitlines() if not line.startswith("#"))
    assert "ISLAMMOB_ENVIRONMENT=production" in instructions
    assert "\nUSER islammob\n" in instructions  # not as administrator
    for name in ("DATABASE", "PASSWORD", "PUBLIC_URL", "ORIGINS", "FIREBASE", "FORWARDED"):
        assert name not in instructions, name


# The command the image runs, in production


def image_command(*more: str) -> list[str]:
    """What the image starts, with the Python of the tests."""
    [command] = re.findall(r"^CMD (\[.*\])$", DOCKERFILE, re.MULTILINE)
    return [sys.executable, *json.loads(command)[1:], *more]


def production_environment(database_url: str, files_dir: Path, port: int) -> dict[str, str]:
    return {
        **os.environ,
        "ISLAMMOB_ENVIRONMENT": "production",
        "ISLAMMOB_DATABASE_URL": database_url,
        "ISLAMMOB_DATABASE_PASSWORD": "",
        "ISLAMMOB_PUBLIC_URL": "https://api.example.org",
        "ISLAMMOB_ADMIN_ORIGINS": "",
        "ISLAMMOB_FILES_DIR": str(files_dir),
        "PORT": str(port),
        "PYTHONUNBUFFERED": "1",  # as in the image: every line reaches the log at once
    }


def free_port() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        return free.getsockname()[1]


@pytest.fixture
def live_database() -> Iterator[str]:
    """An empty database named as a production one, on the PostgreSQL of the tests. Removed afterwards."""
    name = f"islammob_image_{secrets.token_hex(6)}"
    server = urlsplit(TEST_DATABASE)
    query = f"?{server.query}" if server.query else ""
    with psycopg.connect(TEST_DATABASE, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    try:
        yield f"postgresql://{server.netloc}/{name}{query}"
    finally:
        with psycopg.connect(TEST_DATABASE, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@needs_postgresql
def test_the_images_command_starts_a_production_server(live_database: str, tmp_path: Path) -> None:
    port = free_port()
    environment = production_environment(live_database, tmp_path / "files", port)
    log = tmp_path / "server.log"

    def check() -> int:
        """The image's health check."""
        return subprocess.run(image_command("--check"), cwd=ROOT, env=environment, timeout=60).returncode

    for start in (1, 2):  # the second time the database is already up to date
        with log.open("w") as out:
            server = subprocess.Popen(image_command(), cwd=ROOT, env=environment, stdout=out, stderr=out)
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                    for _ in range(300):
                        try:
                            answer = client.get("/health/ready")
                            break
                        except httpx.TransportError:
                            assert server.poll() is None, log.read_text()
                            time.sleep(0.1)
                    assert answer.json() == {"status": "ok", "environment": "production"}
                    assert answer.headers["strict-transport-security"]
                    assert "server" not in answer.headers
                    assert client.get("/docs").status_code == 404
                    assert client.get("/v1/mushafs").json() == {"mushafs": [], "withdrawn": []}
                assert check() == 0
            finally:
                server.terminate()  # as a host does before it replaces the container
                server.wait(timeout=30)
        written = log.read_text()
        assert "Application shutdown complete" in written, written
        assert ("Database updated: 001_app_settings_and_admin.sql" in written) == (start == 1)
        assert "/health" not in written and "/v1/mushafs" not in written  # no request log
    assert check() == 1  # nobody answers any more


def test_the_health_check_of_the_image_asks_the_server() -> None:
    command, fly_check = re.findall(r"^HEALTHCHECK .* CMD (\[.*\])$", DOCKERFILE, re.MULTILINE)
    assert json.loads(command) == ["python", "-m", "app.serve", "--check"]
    assert json.loads(fly_check) == ["python", "-I", "-S", "/srv/islammob/app/volume.py", "--check"]


@pytest.mark.parametrize(
    "change, says",
    [
        ({"ISLAMMOB_PUBLIC_URL": "http://api.example.org"}, "ISLAMMOB_PUBLIC_URL"),
        ({"ISLAMMOB_DATABASE_URL": "postgresql://app@127.0.0.1:1/islammob"}, "Cannot use the database"),
        ({"ISLAMMOB_FILES_DIR": str(ROOT / "README.md" / "files")}, "Cannot write to the files folder"),
    ],
    ids=["unsafe setting", "no database", "no files folder"],
)
def test_a_start_that_cannot_work_stops_and_prints_no_password(tmp_path: Path, change: dict, says: str) -> None:
    environment = production_environment("postgresql://app@127.0.0.1:1/islammob", tmp_path / "files", free_port())
    environment.update({"ISLAMMOB_DATABASE_PASSWORD": SECRET, **change})
    start = subprocess.run(image_command(), cwd=ROOT, env=environment, capture_output=True, text=True, timeout=60)
    written = start.stdout + start.stderr
    assert start.returncode != 0 and says in written, written
    assert SECRET not in written


# /health/ready


def test_ready_when_database_tables_and_files_folder_are_there(client: TestClient) -> None:
    answer = client.get("/health/ready")
    assert (answer.status_code, answer.json()) == (200, {"status": "ok", "environment": "development"})


@pytest.mark.parametrize(
    "broken, reason",
    [
        ("database", "the database does not answer"),
        ("tables", "database changes are missing"),
        ("files folder", "the files folder cannot be written to"),
    ],
)
def test_not_ready_says_why_only_in_the_log(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    broken: str,
    reason: str,
) -> None:
    if broken == "database":
        monkeypatch.setattr(settings, "database_url", "postgresql://app@127.0.0.1:1/islammob_test")
    elif broken == "tables":
        (tmp_path / "999_not_run_yet.sql").write_text("SELECT 1")
        monkeypatch.setattr(ready, "MIGRATIONS", tmp_path)
    else:
        (tmp_path / "a-file").write_text("")
        monkeypatch.setattr(settings, "files_dir", str(tmp_path / "a-file" / "files_test"))
    answer = client.get("/health/ready")
    assert (answer.status_code, answer.json()) == (503, {"detail": "Not ready"})
    assert reason in caplog.text
    assert client.get("/health").status_code == 200  # still up


# Database changes at the start


def recorded() -> set[str]:
    with connect() as db:
        return {row["name"] for row in db.execute("SELECT name FROM schema_migrations").fetchall()}


@needs_postgresql
def test_a_database_change_that_fails_leaves_nothing_behind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    (tmp_path / "900_works.sql").write_text("CREATE TABLE half_done (x INTEGER)")
    (tmp_path / "901_fails.sql").write_text("CREATE TABLE half_done (x INTEGER)")  # it is there already
    monkeypatch.setattr(db_module, "MIGRATIONS", tmp_path)
    before = recorded()
    with pytest.raises(psycopg.Error):
        migrate()
    assert "901_fails.sql failed" in capsys.readouterr().out
    assert recorded() == before
    with connect() as db:
        assert db.one("SELECT to_regclass('half_done') AS name")["name"] is None


@needs_postgresql
def test_servers_that_start_together_change_the_database_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "900_slow.sql").write_text("SELECT pg_sleep(0.5)")
    monkeypatch.setattr(db_module, "MIGRATIONS", tmp_path)
    with ThreadPoolExecutor(3) as pool:
        ran = list(pool.map(lambda _: migrate(), range(3)))
    assert sorted(ran) == [[], [], ["900_slow.sql"]]
