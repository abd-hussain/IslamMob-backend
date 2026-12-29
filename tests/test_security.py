"""What protects the server once strangers can reach it. What is left is in docs/security.md."""

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app import auth, clock
from app.auth import create_admin
from app.db import connect
from app.main import app
from app.settings import settings
from tests.conftest import EMAIL, PASSWORD

ROOT = Path(__file__).parent.parent
PROXY = "127.0.0.1"  # the one uvicorn trusts when nothing else is set


def visitor(address: str) -> TestClient:
    return TestClient(app, client=(address, 50000))


def login(client: TestClient, password: str = PASSWORD, **headers: str) -> int:
    body = {"email": EMAIL, "password": password}
    return client.post("/v1/admin/login", json=body, headers=headers).status_code


def guess(client: TestClient, times: int = 1, **headers: str) -> list[int]:
    return [login(client, "a-wrong-password", **headers) for _ in range(times)]


@pytest.fixture
def account() -> None:
    create_admin(EMAIL, PASSWORD)


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """For tests with many tries: the slow password check has its own tests."""
    monkeypatch.setattr(auth, "password_matches", lambda password, saved: password == PASSWORD)


def test_a_strangers_wrong_tries_do_not_lock_the_founder_out(account) -> None:
    stranger = visitor("203.0.113.9")
    assert guess(stranger, 6) == [401] * 5 + [429]
    assert login(stranger) == 429  # also with the right password
    assert login(visitor("198.51.100.7")) == 200


def test_many_addresses_together_are_stopped_too(account, quick, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in range(10):
        assert guess(visitor(f"203.0.113.{number}"), 5) == [401] * 5
    newcomer = visitor("198.51.100.7")
    assert guess(newcomer) == [429] and login(newcomer) == 429
    later = clock.utc_now() + timedelta(minutes=15)
    monkeypatch.setattr(clock, "utc_now", lambda: later)
    assert login(newcomer) == 200


def test_making_the_account_again_ends_both_waits(account, quick) -> None:
    stranger = visitor("203.0.113.9")
    assert guess(stranger, 6)[-1] == 429
    create_admin(EMAIL, PASSWORD)
    assert guess(stranger, 6) == [401] * 5 + [429]


@pytest.mark.parametrize(
    "first, second, same",
    [
        ("2001:db8:1:2::1", "2001:db8:1:2:ffff:ffff:ffff:ffff", True),  # one /64: one home or server
        ("2001:db8:1:2::1", "2001:db8:1:3::1", False),
        ("::ffff:203.0.113.9", "203.0.113.9", True),  # the same IPv4 address, written as IPv6
        ("203.0.113.9", "203.0.113.10", False),
    ],
)
def test_which_addresses_count_as_one(account, quick, first: str, second: str, same: bool) -> None:
    assert guess(visitor(first), 5) == [401] * 5
    assert guess(visitor(second)) == [429 if same else 401]


def test_behind_a_trusted_proxy_each_visitor_is_counted(account, quick) -> None:
    behind = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=PROXY), client=(PROXY, 50000))
    assert guess(behind, 6, **{"X-Forwarded-For": "203.0.113.9"}) == [401] * 5 + [429]
    assert login(behind, **{"X-Forwarded-For": "198.51.100.7"}) == 200
    # A visitor can write anything before what the proxy adds: only the proxy's own entry counts.
    assert login(behind, **{"X-Forwarded-For": "198.51.100.7, 203.0.113.9"}) == 429


def test_a_visitor_cannot_pretend_to_be_somebody_else(account, quick) -> None:
    direct = TestClient(ProxyHeadersMiddleware(app, trusted_hosts=PROXY), client=("203.0.113.9", 50000))
    codes = [guess(direct, **{"X-Forwarded-For": f"198.51.100.{number}"})[0] for number in range(6)]
    assert codes == [401] * 5 + [429]


def test_no_address_is_written_down(account, quick) -> None:
    guess(visitor("203.0.113.9"), 2)
    with connect() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM login_failures").fetchall()]
    assert len(rows) == 2 and all(row.keys() == {"id", "tried_at"} for row in rows)
    assert "203.0.113.9" not in str(rows)


def test_at_most_two_passwords_are_checked_at_once(account, monkeypatch: pytest.MonkeyPatch) -> None:
    """Each check takes 16 MB: fifty at once would take 800."""
    real, lock, running, most = auth._scrypt, threading.Lock(), [0], [0]

    def counted(*arguments):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.05)
        try:
            return real(*arguments)
        finally:
            with lock:
                running[0] -= 1

    monkeypatch.setattr(auth, "_scrypt", counted)
    with ThreadPoolExecutor(10) as pool:
        codes = list(pool.map(lambda number: guess(visitor(f"203.0.113.{number}"))[0], range(10)))
    assert codes == [401] * 10 and most[0] == 2


@pytest.mark.parametrize("path", ["/health/", "/v1/mushafs/", "/v1/app-settings/ios/", "/v1/admin/mushafs/"])
def test_no_redirect_to_an_address_the_caller_chose(client: TestClient, path: str) -> None:
    answer = client.get(path, headers={"Host": "evil.example"}, follow_redirects=False)
    assert answer.status_code == 404 and "location" not in answer.headers


def test_every_answer_says_not_to_guess_its_type(client: TestClient, admin: TestClient) -> None:
    answers = [
        client.get("/health"),
        client.get("/v1/mushafs"),
        client.get("/nothing"),
        client.get("/v1/admin/mushafs"),  # 401
        client.post("/v1/admin/login", content=b" " * 100_000),  # 413
        client.post("/v1/admin/login", json={}),  # 422
        admin.post("/v1/admin/files", content=b"x", headers={"Content-Type": "text/html"}),  # 415
    ]
    for answer in answers:
        assert answer.headers["x-content-type-options"] == "nosniff", answer.status_code
        assert "strict-transport-security" not in answer.headers  # development is plain http


@pytest.mark.parametrize(
    "body",
    [
        b'{"\\ud800": 1}',
        b'{"email": "\\ud800", "password": "\\ud800"}',
        b'{"email": "a@b", "password": "\\u0000"}',
        b"[" * 60_000,
        b'{"email": ' + b"9" * 6000 + b"}",
        b"\xff\xfe\xfa",
        b"null",
    ],
    ids=["half a character as a key", "half a character", "zero character", "deep", "huge number", "not utf-8", "null"],
)
def test_a_strange_sign_in_is_refused_and_never_breaks_the_server(account, body: bytes) -> None:
    client = TestClient(app, raise_server_exceptions=False)
    answer = client.post("/v1/admin/login", content=body, headers={"Content-Type": "application/json"})
    assert answer.status_code in (400, 401, 422), answer.text


def test_when_the_database_is_gone_the_error_says_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "database_url", "postgresql://app@127.0.0.1:1/islammob_test")
    answer = TestClient(app, raise_server_exceptions=False).get("/v1/mushafs")
    assert (answer.status_code, answer.text) == (500, "Internal Server Error")


ASK = """
import json
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)
pages = ("/docs", "/redoc", "/openapi.json", "/health")
print(json.dumps({path: [client.get(path).status_code, dict(client.get(path).headers)] for path in pages}))
"""


@pytest.mark.parametrize("environment", ["development", "production"])
def test_the_docs_pages_are_only_for_development(environment: str) -> None:
    """A server of its own, because the pages are chosen when it starts. It opens no database."""
    values = {"ISLAMMOB_ENVIRONMENT": environment}
    if environment == "production":
        values.update(
            ISLAMMOB_PUBLIC_URL="https://api.example.org",
            ISLAMMOB_DATABASE_URL="postgresql://app@db.invalid/islammob",
            ISLAMMOB_ADMIN_ORIGINS="https://panel.example.org",
            ISLAMMOB_FILES_DIR="/nonexistent/files",
        )
    else:
        values["ISLAMMOB_DATABASE_URL"] = "sqlite:///not-opened.db"
    asked = subprocess.run(
        [sys.executable, "-c", ASK], cwd=ROOT, env={**os.environ, **values}, capture_output=True, text=True, timeout=60
    )
    assert asked.returncode == 0, asked.stderr
    answers = json.loads(asked.stdout)

    shown = 200 if environment == "development" else 404
    assert {path: status for path, (status, _) in answers.items()} == {
        "/docs": shown, "/redoc": shown, "/openapi.json": shown, "/health": 200,
    }
    https_only = "max-age=31536000" if environment == "production" else None
    assert all(headers.get("strict-transport-security") == https_only for _, headers in answers.values())
