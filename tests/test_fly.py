"""Check the tester template against the actual server, without Fly credentials or a deployment."""

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import psycopg
import pytest

from app import db, serve
from app.settings import Settings, settings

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
    assert FLY["build"] == {"dockerfile": "Dockerfile"}
    assert set(FLY["env"]) == {"ISLAMMOB_HOSTED", "ISLAMMOB_ENVIRONMENT", "ISLAMMOB_FILES_DIR", "PORT"}
    configured = Settings(_env_file=None)
    assert configured.environment == "development" and configured.on_host
    [mount] = FLY["mounts"]
    assert mount["source"] == "files_dev"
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
from app.main import app
from app.settings import settings
settings.database_url = os.environ["PROBE_DB"]
settings.files_dir = os.environ["PROBE_FILES"]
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
