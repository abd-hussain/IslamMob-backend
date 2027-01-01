"""Check the tester template against the actual server, without Fly credentials or a deployment."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import db, manage, ready, serve, volume
from app.auth import create_admin
from app.main import app
from app.settings import Settings, settings
from tests.conftest import EMAIL, PASSWORD, TEST_DATABASE

ROOT = Path(__file__).parent.parent
FLY = tomllib.loads((ROOT / "fly.dev.toml").read_text())
DATABASE = "postgresql://app@db.invalid/islammob_dev?sslmode=require"


@pytest.fixture
def hosted(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in FLY["env"].items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ISLAMMOB_PUBLIC_URL", "https://tester.example.org")
    monkeypatch.setenv("ISLAMMOB_DATABASE_URL", DATABASE)
    monkeypatch.setenv("ISLAMMOB_ADMIN_ORIGINS", "https://panel.example.org")


def test_template_uses_the_checked_image_and_development_volume(hosted) -> None:
    assert FLY["build"] == {"dockerfile": "Dockerfile", "args": {"RUNTIME": "fly"}}
    assert set(FLY["env"]) == {"ISLAMMOB_HOSTED", "ISLAMMOB_ENVIRONMENT", "ISLAMMOB_FILES_DIR", "PORT"}
    configured = Settings(_env_file=None)
    assert configured.environment == "development" and configured.on_host
    [mount] = FLY["mounts"]
    assert mount["source"] == "files_dev" and mount["initial_size"] == "3gb"
    assert configured.files_path == Path(mount["destination"]) / "files_dev"
    service = FLY["http_service"]
    assert service["internal_port"] == serve.port() == 8000
    assert service["force_https"] is True
    assert service["auto_stop_machines"] == "stop" and service["auto_start_machines"] is True
    assert service["min_machines_running"] == 0


def test_tester_health_and_documentation_on_a_fresh_start(hosted) -> None:
    [check] = FLY["http_service"]["checks"]
    assert (check["method"], check["path"]) == ("GET", "/health/ready")
    # A separate process picks up the template before FastAPI registers its routes.
    # Use the isolated database already migrated by conftest for the readiness request.
    probe = """
import json, os
from fastapi.testclient import TestClient
from app import db
from app.main import app
from app.settings import settings
settings.files_dir = os.environ["PROBE_FILES"]
# The tests' own PostgreSQL has no TLS. The TLS rule has its own tests.
db.settings = settings.model_copy(update={"database_url": os.environ["PROBE_DB"], "hosted": False})
client = TestClient(app)
answer = client.get(os.environ["PROBE_PATH"])
assert answer.status_code == 200
assert answer.headers["strict-transport-security"]
for path in ("/docs", "/redoc", "/openapi.json"):
    assert client.get(path).status_code == 404
print(json.dumps(answer.json()))
"""
    env = {
        **os.environ,
        "PROBE_DB": settings.database_url,
        "PROBE_FILES": settings.files_dir,
        "PROBE_PATH": check["path"],
    }
    output = subprocess.check_output([sys.executable, "-c", probe], cwd=ROOT, env=env, text=True, timeout=60)
    assert json.loads(output) == {"status": "ok", "environment": "development"}


def test_missing_tester_database_never_opens_the_maintenance_database(hosted, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = []

    def unavailable(url, **kwargs):
        attempts.append(url)
        raise psycopg.OperationalError("offline")

    monkeypatch.setattr(db, "settings", Settings(_env_file=None))
    monkeypatch.setattr(psycopg, "connect", unavailable)
    with pytest.raises(psycopg.OperationalError):
        db.create_database_if_missing()
    assert attempts == [DATABASE]


@pytest.mark.parametrize("change", [
    {"public_url": "http://tester.example.org"},
    {"public_url": "https://"},
    {"public_url": "https://user@tester.example.org"},
    {"public_url": "https://tester.example.org/api"},
    {"admin_origins": "http://panel.example.org"},
    {"invite_url": "http://invite.example.org"},
    {"database_url": "sqlite:///example.db"},
    {"database_url": DATABASE.replace("_dev", "")},
    {"database_url": DATABASE.replace("require", "prefer")},
    {"database_url": DATABASE.split("?")[0]},
    {"database_url": DATABASE.replace("app@", "app:dummy@")},
    {"files_dir": "/data/files"},
])
def test_tester_refuses_unsafe_settings(hosted, change: dict) -> None:
    with pytest.raises(ValueError) as error:
        Settings(_env_file=None, **change)
    assert "dummy" not in str(error.value)


class Connection:
    """What psycopg gives back, as far as `_take` looks at it."""

    def __init__(self, tls: bool) -> None:
        self.pgconn = SimpleNamespace(ssl_in_use=tls)
        self.closed = False

    def close(self) -> None:
        self.closed = True


@pytest.mark.parametrize("tls", [True, False])
def test_a_hosted_server_uses_only_a_connection_that_really_has_tls(
    hosted, monkeypatch: pytest.MonkeyPatch, tls: bool
) -> None:
    opened = Connection(tls)
    monkeypatch.setattr(db, "settings", Settings(_env_file=None))
    monkeypatch.setattr(psycopg, "connect", lambda url, **kwargs: opened)
    monkeypatch.setattr(db, "_idle", {})
    if tls:
        assert db._take(DATABASE) is opened and not opened.closed
        return
    with pytest.raises(psycopg.OperationalError) as refused:
        db._take(DATABASE)
    assert opened.closed
    assert "TLS" in manage.why_the_database_failed(refused.value)


@pytest.mark.skipif(not TEST_DATABASE, reason="needs PostgreSQL: the check on GitHub runs it")
def test_postgresql_without_tls_is_refused_on_a_host(monkeypatch: pytest.MonkeyPatch) -> None:
    db.close_idle()  # an open connection was checked when it was made
    monkeypatch.setattr(settings, "hosted", True)
    with pytest.raises(psycopg.OperationalError, match="no TLS"), db.connect():
        pass


@pytest.mark.parametrize("sources, starts", [
    (None, False),
    ("", False),
    ("*", False),
    ("0.0.0.0/0", False),
    ("172.16.0.0/12,::/0", False),
    ("172.16.0.0/12, 203.0.113.10", True),
])
def test_a_hosted_server_starts_only_with_named_proxy_addresses(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture, sources: str | None, starts: bool
) -> None:
    monkeypatch.setattr(settings, "hosted", True)
    if sources is None:
        monkeypatch.delenv("FORWARDED_ALLOW_IPS", raising=False)
    else:
        monkeypatch.setenv("FORWARDED_ALLOW_IPS", sources)
    monkeypatch.setattr(ready, "files_folder_writable", lambda: False)  # stops at the next check
    assert serve.main([]) == 1
    said = capsys.readouterr().out
    assert ("Cannot write to the files folder" in said) == starts
    assert ("FORWARDED_ALLOW_IPS" in said) != starts


# Addresses kept for documentation: they are nobody's.
PROXY = "172.16.3.4"  # where the proxy's connection comes from
OWN = "203.0.113.10"  # the server's public address, which a proxy may add after the visitor's


def sign_in(client: TestClient, visitor: str, password: str, made_up: str = "") -> int:
    chain = ", ".join(filter(None, [made_up, visitor, OWN]))
    body = {"email": EMAIL, "password": password}
    return client.post("/v1/admin/login", json=body, headers={"X-Forwarded-For": chain}).status_code


@pytest.mark.parametrize("trusted, other_visitor", [
    (f"172.16.0.0/12, {OWN}", 200),
    ("172.16.0.0/12", 429),  # its own address is not named: everybody looks like that one address
])
def test_wrong_sign_ins_block_the_visitor_and_not_everybody(trusted: str, other_visitor: int) -> None:
    create_admin(EMAIL, PASSWORD)
    client = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=trusted), client=(PROXY, 40000))
    first, second = "198.51.100.7", "192.0.2.44"
    assert [sign_in(client, first, "wrong-password-here") for _ in range(6)] == [401] * 5 + [429]
    assert sign_in(client, first, PASSWORD, made_up="192.0.2.99") == 429  # a made-up address changes nothing
    assert sign_in(client, second, PASSWORD) == other_visitor


@pytest.mark.parametrize("arguments, runs, prepares", [
    ([], ["app.serve"], True),
    (["--check"], ["app.serve", "--check"], False),
    (["manage", "backup"], ["app.manage", "backup"], False),
])
def test_the_fly_start_gives_up_administrator_rights_before_any_server_code(
    monkeypatch: pytest.MonkeyPatch, arguments: list[str], runs: list[str], prepares: bool
) -> None:
    done: list[tuple] = []

    def record(name: str):
        return lambda *values: done.append((name, *values))

    names = ("fchown", "fchmod", "close", "setgroups", "setgid", "setuid", "chdir")
    system = SimpleNamespace(
        O_RDONLY=0,
        O_DIRECTORY=1,
        O_NOFOLLOW=2,
        environ={"HOME": "/root"},
        open=lambda *values: done.append(("open", *values)) or 7,
        execv=lambda program, words: done.append(("execv", words[1:], system.environ["HOME"])),
        **{name: record(name) for name in names},
    )
    account = SimpleNamespace(pw_uid=10001, pw_gid=999, pw_dir="/home/islammob")
    monkeypatch.setattr(volume, "os", system)
    monkeypatch.setattr(volume, "pwd", SimpleNamespace(getpwnam=lambda name: account))
    volume.main(arguments)
    disk = [("open", "/data", 3), ("fchown", 7, 10001, 999), ("fchmod", 7, 0o700), ("close", 7)]
    assert done == (disk if prepares else []) + [
        ("setgroups", []),
        ("setgid", 999),
        ("setuid", 10001),
        ("chdir", ROOT),
        ("execv", ["-m", *runs], "/home/islammob"),
    ]
