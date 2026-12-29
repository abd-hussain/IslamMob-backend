"""Starting the server: settings, database and the real commands of scripts.sh."""

import os
import signal
import socket
import subprocess
import time
import traceback
from pathlib import Path

import httpx
import psycopg
import pytest

from app import clock
from app.db import Database, connect, migrate
from app.manage import why_the_database_failed
from app.settings import Settings
from tests.conftest import TABLES, TEST_DATABASE, empty_test_database

ROOT = Path(__file__).parent.parent
SECRET = "not-a-real-db-password"


def production(**values: str) -> Settings:
    defaults = {"admin_origins": "", "files_dir": "/srv/islammob/files"}
    return Settings(_env_file=None, environment="production", database_password=SECRET, **{**defaults, **values})


def development(**values: str) -> Settings:
    return Settings(_env_file=None, environment="development", **values)


API = "https://api.example.org"
LIVE = "postgresql://app@db/islammob"


@pytest.mark.parametrize(
    "values",
    [
        {"public_url": "http://api.example.org", "database_url": LIVE},
        {"public_url": API, "database_url": "sqlite:///x.db"},
        {"public_url": API, "database_url": "postgresql://app@db/islammob_dev"},
        {"public_url": API, "database_url": "postgresql://app@db/islammob_test"},
        {"public_url": API, "database_url": f"{LIVE}?dbname=islammob_dev"},  # the later name wins
        {"public_url": API, "database_url": "postgresql://app@db"},  # no name: the server would choose one
        {"public_url": API, "database_url": LIVE, "admin_origins": "http://localhost:8100"},
        {"public_url": API, "database_url": LIVE, "admin_origins": "*"},
        {"public_url": API, "database_url": LIVE, "files_dir": "/srv/islammob/files_dev"},
        {"public_url": API, "database_url": LIVE, "files_dir": "~/IslamMob-data/files_dev"},  # the default
        {"public_url": API, "database_url": LIVE, "files_dir": "files"},
    ],
)
def test_production_refuses_unsafe_settings_without_printing_the_password(values: dict) -> None:
    with pytest.raises(ValueError) as refused:
        production(**values)
    assert SECRET not in str(refused.value)


@pytest.mark.parametrize(
    "values",
    [
        {"database_url": LIVE},
        {"database_url": "postgresql://app@db/islammob_dev?dbname=islammob"},
        {"database_url": "postgresql://app@db"},
        {"admin_origins": "*"},
        {"admin_origins": "http://localhost:8100/"},  # a browser never sends the last slash
        {"admin_origins": "localhost:8100"},
        {"files_dir": "/srv/islammob/files"},  # the folder of production
        {"files_dir": "files_dev"},  # not a full path
        {"files_dir": ""},
        {"max_upload_mb": 0},
    ],
)
def test_development_refuses_the_production_database_and_wrong_origins(values: dict) -> None:
    with pytest.raises(ValueError):
        development(**values)


def test_development_accepts_its_own_databases() -> None:
    for url in ("postgresql://app@db/islammob_dev", "postgresql://app@db/x_test", "sqlite:///trial.db"):
        assert development(database_url=url).database_url == url
    two = development(admin_origins="http://localhost:8100, http://192.168.1.5:8100,")
    assert two.admin_origin_list == ["http://localhost:8100", "http://192.168.1.5:8100"]


@pytest.mark.parametrize("with_file", [False, True])
def test_practice_exports_select_both_locations(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, with_file: bool) -> None:
    dotenv = tmp_path / ".env"
    if with_file:
        dotenv.write_text(
            "ISLAMMOB_DATABASE_URL=postgresql://postgres@localhost/other_dev\n"
            f"ISLAMMOB_FILES_DIR={tmp_path}/other_dev\n"
            "ISLAMMOB_ADMIN_ORIGINS=http://localhost:8111\n"
            "ISLAMMOB_MAX_UPLOAD_MB=7\n"
        )
    monkeypatch.delenv("ISLAMMOB_MAX_UPLOAD_MB")
    trial = tmp_path / "IslamMob-trial"
    monkeypatch.setenv("ISLAMMOB_DATABASE_URL", f"sqlite:///{trial}/trial_dev")
    monkeypatch.setenv("ISLAMMOB_FILES_DIR", str(trial / "files_dev"))
    monkeypatch.setenv("ISLAMMOB_ADMIN_ORIGINS", "http://localhost:8100")
    practice = Settings(_env_file=dotenv)
    assert practice.max_upload_mb == (7 if with_file else 500)  # The file was read when present.
    assert practice.database_url == f"sqlite:///{trial}/trial_dev"
    assert practice.files_path == trial / "files_dev"
    assert practice.admin_origin_list == ["http://localhost:8100"]


def test_the_example_file_lists_the_panel_of_development(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ISLAMMOB_ADMIN_ORIGINS")  # the environment would win over the file
    assert Settings(_env_file=ROOT / ".env.example").admin_origin_list == ["http://localhost:8100"]


def test_a_mistyped_database_address_never_prints_its_password() -> None:
    with pytest.raises(ValueError) as refused:
        development(database_url=f"postgresql://app:{SECRET}%zz@db/islammob_dev")
    assert SECRET not in "".join(traceback.format_exception(refused.value))


@pytest.mark.parametrize("name", ["islammob_dev", "islammob", "postgres", "islammob_test_old"])
def test_only_a_database_that_says_it_is_a_test_database_is_emptied(name: str) -> None:
    class Opened:
        """A connection to the database `name`, whatever its address looked like."""

        changes: list[str] = []

        def one(self, query: str) -> dict:
            assert query == "SELECT current_database() AS name"
            return {"name": name}

        def execute(self, query: str) -> None:
            self.changes.append(query)

    with pytest.raises(RuntimeError, match=name):
        empty_test_database(Opened())
    assert Opened.changes == []


def test_a_test_database_is_emptied_of_every_table() -> None:
    changes = []

    class Opened:
        def one(self, query: str) -> dict:
            return {"name": "islammob_test"}

        def execute(self, query: str) -> None:
            changes.append(query)

    empty_test_database(Opened())
    assert changes == [f"DROP TABLE IF EXISTS {table}" for table in TABLES]
    with connect() as db:  # the list names every table the migrations make
        made = "SELECT name FROM sqlite_master WHERE type = 'table'"
        if TEST_DATABASE:
            made = "SELECT tablename AS name FROM pg_tables WHERE schemaname = current_schema()"
        assert {row["name"] for row in db.execute(made).fetchall()} == set(TABLES)


@pytest.mark.skipif(not TEST_DATABASE, reason="needs PostgreSQL: the check on GitHub runs it")
def test_postgresql_names_the_database_that_really_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.settings import settings

    monkeypatch.setattr(settings, "database_url", f"{TEST_DATABASE}?dbname=postgres")  # still ends like a test one?
    with pytest.raises(RuntimeError, match="postgres"), connect() as db:
        empty_test_database(db)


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


def serve_a_mushaf(client: httpx.Client, signed_in: dict) -> None:
    """A large file over a real connection: upload, save, review, publish, then download in two parts."""
    quran = b"%PDF-" + os.urandom(3 * 1024 * 1024)
    pdf = {**signed_in, "Content-Type": "application/pdf"}
    assert client.post("/v1/admin/files", content=quran, headers={"Content-Type": "application/pdf"}).status_code == 401
    uploaded = client.post("/v1/admin/files", content=quran, headers=pdf)
    assert uploaded.status_code == 201, uploaded.text
    png = {**signed_in, "Content-Type": "image/png"}
    preview = client.post("/v1/admin/files", content=b"\x89PNG\r\n\x1a\n", headers=png).json()
    copy = {
        "name": "Example Mushaf", "description": "Short description", "language": "ar", "position": 1,
        "pdf_file": uploaded.json()["name"], "preview_file": preview["name"],
        "sorah_to_page_numbers": {f"quranSorahName{number}": number for number in range(1, 115)},
        "juz_to_page_numbers": {str(number): number for number in range(1, 31)},
    }
    mushaf = "/v1/admin/mushafs/example_mushaf"
    assert client.put(mushaf, json=copy, headers=signed_in).status_code == 201
    review = {"revision": 1, "result": "passed", "date": clock.utc_now().date().isoformat()}
    assert client.post(f"{mushaf}/review", json=review, headers=signed_in).status_code == 200
    assert client.post(f"{mushaf}/publish", json={"revision": 2}, headers=signed_in).status_code == 200

    [listed] = client.get("/v1/mushafs").json()["mushafs"]
    path = f"/v1/files/{listed['pdf']['sha256']}.pdf"
    first = client.get(path, headers={"Range": "bytes=0-1048575"})
    rest = client.get(path, headers={"Range": "bytes=1048576-"})
    assert (first.status_code, rest.status_code) == (206, 206)
    assert first.content + rest.content == quran
    assert listed["pdf"]["size_bytes"] == len(quran)


def test_the_real_commands_from_account_to_answer(database: str, tmp_path: Path) -> None:
    """./scripts.sh create-admin, then ./scripts.sh start, then real requests. No IP address is logged."""
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    panel = "http://localhost:8100"
    environment = {
        **os.environ, "ISLAMMOB_DATABASE_URL": database, "ISLAMMOB_ADMIN_ORIGINS": panel, "PORT": str(port),
        "ISLAMMOB_FILES_DIR": str(tmp_path / "served_test"), "ISLAMMOB_MAX_UPLOAD_MB": "5",
    }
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
                read = client.get("/health", headers={"Origin": panel})
                assert read.headers["access-control-allow-origin"] == panel
                assert "server" not in read.headers  # it does not say what it runs on
                refused = client.get("/health", headers={"Origin": "https://evil.example"})
                assert "access-control-allow-origin" not in refused.headers
                token = client.post(
                    "/v1/admin/login", json={"email": "admin@example.org", "password": password}
                ).json()["token"]
                body = {"latest_version": "3.0.0", "min_supported_version": "2.1.0",
                        "confirm_min_supported_version": "2.1.0"}
                headers = {"Authorization": f"Bearer {token}"}
                assert client.put("/v1/admin/app-settings/android", json=body, headers=headers).status_code == 200
                answer = client.get("/v1/app-settings/android")
                assert answer.json()["latest_version"] == "3.0.0"
                assert answer.headers["Cache-Control"] == "no-store"
                assert client.post("/v1/admin/login", content=b" " * 100_000).status_code == 413
                serve_a_mushaf(client, headers)

                # As a proxy on the same computer does, with nothing set: each visitor is counted alone.
                def try_from(address: str, word: str) -> int:
                    body = {"email": "admin@example.org", "password": word}
                    return client.post("/v1/admin/login", json=body, headers={"X-Forwarded-For": address}).status_code

                assert [try_from("203.0.113.9", "a-wrong-password") for _ in range(6)] == [401] * 5 + [429]
                assert try_from("198.51.100.7", password) == 200
        finally:
            os.killpg(server.pid, signal.SIGTERM)
            server.wait(timeout=30)

    written = log.read_text()
    assert "Application startup complete" in written
    assert "/v1/app-settings" not in written and "/health" not in written  # no request log, so no IP addresses
    assert password not in written and token not in written
    assert "203.0.113.9" not in written and "198.51.100.7" not in written
