"""Every test gets an empty database of its own, never the development one.

It is a SQLite file, or the PostgreSQL database named by ISLAMMOB_TEST_DATABASE_URL (the check on GitHub does
that). That database is emptied before every test, so its name must end in _test.
"""

import os
from pathlib import Path

# Set before the app is imported: these win over a developer's .env file.
TEST_DATABASE = os.environ.get("ISLAMMOB_TEST_DATABASE_URL", "")
os.environ.update(
    ISLAMMOB_ENVIRONMENT="development",
    ISLAMMOB_DATABASE_URL=TEST_DATABASE or "sqlite:////nonexistent/not-used.db",
    ISLAMMOB_DATABASE_PASSWORD="",
    ISLAMMOB_PUBLIC_URL="http://localhost:8000",
    ISLAMMOB_ADMIN_ORIGINS="http://localhost:5000",
)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import create_admin  # noqa: E402
from app.db import connect, migrate  # noqa: E402
from app.main import app  # noqa: E402
from app.settings import settings  # noqa: E402

EMAIL = "admin@example.org"
PASSWORD = "only-for-the-tests"  # not a real password


@pytest.fixture(autouse=True)
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = TEST_DATABASE or f"sqlite:///{tmp_path}/test.db"
    monkeypatch.setattr(settings, "database_url", url)
    if TEST_DATABASE:
        assert TEST_DATABASE.rsplit("/", 1)[-1].endswith("_test"), "the test database is emptied: name it ..._test"
        with connect() as db:
            for table in ("schema_migrations", "app_settings", "admin", "admin_tokens", "login_failures"):
                db.execute(f"DROP TABLE IF EXISTS {table}")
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
