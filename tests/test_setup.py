"""Starting the server: settings, database and the real commands of scripts.sh."""

import os
import signal
import socket
import subprocess
import time
from pathlib import Path

import httpx
import psycopg
import pytest

from app.db import Database, migrate
from app.manage import why_the_database_failed
from app.settings import Settings

ROOT = Path(__file__).parent.parent
SECRET = "not-a-real-db-password"


def production(**values: str) -> Settings:
    return Settings(_env_file=None, environment="production", database_password=SECRET, **values)


@pytest.mark.parametrize(
    "values",
    [
        {"public_url": "http://api.example.org", "database_url": "postgresql://app@db/islammob"},
        {"public_url": "https://api.example.org", "database_url": "sqlite:///x.db"},
    ],
)
def test_production_refuses_unsafe_settings_without_printing_the_password(values: dict) -> None:
    with pytest.raises(ValueError) as refused:
        production(**values)
    assert SECRET not in str(refused.value)


def test_production_never_uses_the_development_database_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ISLAMMOB_DATABASE_URL")
    with pytest.raises(ValueError, match="DATABASE_URL"):
        production(public_url="https://api.example.org")
    good = production(public_url="https://api.example.org", database_url="postgresql://app@db/islammob")
    assert SECRET not in repr(good)


def test_a_database_error_never_repeats_the_drivers_text() -> None:
    for text in (f'could not translate host name "{SECRET}@localhost"', f"password authentication failed {SECRET}"):
        assert SECRET not in why_the_database_failed(psycopg.OperationalError(text))


def test_values_are_written_the_way_postgresql_wants_them() -> None:
    sent = []

    class Driver:
        def execute(self, query: str, values: dict | None) -> None:
            sent.append((query, values))

    db = Database(Driver(), postgres=True)
    db.execute("SELECT x::text FROM t WHERE a = :a AND b <= :b_2", a="12:00:00", b_2=1)
    db.execute("DELETE FROM t")
    assert sent == [
        ("SELECT x::text FROM t WHERE a = %(a)s AND b <= %(b_2)s", {"a": "12:00:00", "b_2": 1}),
        ("DELETE FROM t", None),
    ]


def test_migrations_run_once() -> None:
    assert migrate() == []  # the fixture ran them


def test_the_real_commands_from_account_to_answer(database: str, tmp_path: Path) -> None:
    """./scripts.sh create-admin, then ./scripts.sh start, then real requests. No IP address is logged."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    environment = {**os.environ, "ISLAMMOB_DATABASE_URL": database, "PORT": str(port)}
    password = "only-for-this-test"

    # A new session has no terminal, so the command reads the answers from its input.
    created = subprocess.run(
        ["./scripts.sh", "create-admin"], cwd=ROOT, env=environment, start_new_session=True, timeout=60,
        input=f"admin@example.org\n{password}\n{password}\n", capture_output=True, text=True,
    )
    assert created.returncode == 0, created.stdout + created.stderr
    assert password not in created.stdout + created.stderr

    log = tmp_path / "server.log"
    with log.open("w") as out:
        server = subprocess.Popen(
            ["./scripts.sh", "start"], cwd=ROOT, env=environment, start_new_session=True, stdout=out, stderr=out
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                for _ in range(300):
                    try:
                        client.get("/health")
                        break
                    except httpx.TransportError:
                        assert server.poll() is None, log.read_text()
                        time.sleep(0.1)
                token = client.post(
                    "/v1/admin/login", json={"email": "admin@example.org", "password": password}
                ).json()["token"]
                body = {"latest_version": "3.0.0", "min_supported_version": "2.1.0",
                        "confirm_min_supported_version": "2.1.0"}
                headers = {"Authorization": f"Bearer {token}"}
                assert client.put("/v1/admin/app-settings/android", json=body, headers=headers).status_code == 200
                assert client.get("/v1/app-settings/android").json()["latest_version"] == "3.0.0"
        finally:
            os.killpg(server.pid, signal.SIGTERM)
            server.wait(timeout=30)

    written = log.read_text()
    assert "Application startup complete" in written
    assert "/v1/app-settings" not in written and "/health" not in written  # no request log, so no IP addresses
    assert password not in written and token not in written
