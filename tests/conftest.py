"""Every test gets an empty database of its own, never the development one.

It is a SQLite file, or the PostgreSQL database named by ISLAMMOB_TEST_DATABASE_URL (the check on GitHub does
that). That database is emptied before every test, so the name of the database that opens must end in _test.
"""

import os
from pathlib import Path

# Set before the app is imported: these win over a developer's .env file.
TEST_DATABASE = os.environ.get("ISLAMMOB_TEST_DATABASE_URL", "")
os.environ.update(
    ISLAMMOB_ENVIRONMENT="development",
    ISLAMMOB_HOSTED="false",
    ISLAMMOB_DATABASE_URL=TEST_DATABASE or "sqlite:////nonexistent/not-used.db",
    ISLAMMOB_DATABASE_PASSWORD="",
    ISLAMMOB_PUBLIC_URL="http://localhost:8000",
    ISLAMMOB_ADMIN_ORIGINS="http://localhost:5000, https://panel.example.org",  # two, to test a list
    ISLAMMOB_FILES_DIR="/nonexistent/files_test",
    ISLAMMOB_MAX_UPLOAD_MB="1",
    ISLAMMOB_FIREBASE_PROJECT="",  # no test may reach a real project
    ISLAMMOB_INVITE_URL="",
    ISLAMMOB_STORAGE="local",  # no test may reach a real bucket, whatever .env says
    ISLAMMOB_R2_ENDPOINT="",
    ISLAMMOB_R2_BUCKET="",
    ISLAMMOB_R2_ACCESS_KEY_ID="",
    ISLAMMOB_R2_SECRET_ACCESS_KEY="",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import create_admin  # noqa: E402
from app.db import Database, connect, migrate  # noqa: E402
from app.main import app  # noqa: E402
from app.settings import settings  # noqa: E402

EMAIL = "admin@example.org"
PASSWORD = "only-for-the-tests"  # not a real password
TABLES = (  # a table comes after the tables that point to it
    "schema_migrations",
    "app_settings",
    "admin",
    "admin_tokens",
    "login_failures",
    "mushafs",
    "files",
    "hijri_months",
    "hijri_authorities",
    "referral_codes",
    "referred_installs",
    "history",
    "history_state",
)


def empty_test_database(db: Database) -> None:
    """Drops the tables, but only after the database itself has said that it is a test database.

    The address can mislead: `.../islammob_dev?application_name=x_test` ends in _test and opens islammob_dev.
    """
    name = db.one("SELECT current_database() AS name")["name"]
    if not name.endswith("_test"):
        raise RuntimeError(f'Refusing to empty the database "{name}": a test database is named ..._test')
    for table in TABLES:
        db.execute(f"DROP TABLE IF EXISTS {table}")


@pytest.fixture(autouse=True)
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = TEST_DATABASE or f"sqlite:///{tmp_path}/test.db"
    monkeypatch.setattr(settings, "database_url", url)
    monkeypatch.setattr(settings, "files_dir", str(tmp_path / "files_test"))
    if TEST_DATABASE:
        with connect() as db:
            empty_test_database(db)  # the same connection that was asked for its name
    migrate()
    return url


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def admin(client: TestClient) -> TestClient:
    """A client that is signed in."""
    create_admin(EMAIL, PASSWORD)
    token = client.post("/v1/admin/login", json={"email": EMAIL, "password": PASSWORD}).json()["token"]
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})
