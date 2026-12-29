"""May the admin panel, a page in a browser at another address, read the files? (CORS)

The phone app is not a browser and none of this changes what it gets.
"""

import pytest
from fastapi.testclient import TestClient

from app import files
from app.main import app
from app.settings import settings
from tests.test_files import PDF, name_of, upload

LISTED = settings.admin_origin_list  # every address in ISLAMMOB_ADMIN_ORIGINS, see conftest.py
NOT_LISTED = [
    "https://evil.example",
    "http://localhost:5001",  # another port
    "https://localhost:5000",  # another scheme
    "http://127.0.0.1:5000",  # the same computer under another name
    "http://localhost:5000.evil.example",  # only begins like the panel
    "http://panel.example.org",  # the second address without https
    "null",  # a page opened from a file
]
FILE = f"/v1/files/{name_of(PDF)}"
# Every kind of answer the route gives: the address asked, what is asked besides the Origin, the status.
ANSWERS = {
    "whole file": (FILE, {}, 200),
    "a part": (FILE, {"Range": "bytes=10-19"}, 206),
    "the rest": (FILE, {"Range": "bytes=10-"}, 206),
    "the end": (FILE, {"Range": "bytes=-10"}, 206),
    "a part that does not exist": (FILE, {"Range": "bytes=999999-"}, 416),
    "an unknown file": (f"/v1/files/{'0' * 64}.pdf", {}, 404),
    "not a file name": ("/v1/files/nothing", {}, 404),
}


@pytest.fixture(autouse=True)
def stored(admin: TestClient) -> None:
    assert upload(admin, PDF).status_code == 201


def test_the_tests_list_more_than_one_address() -> None:
    assert LISTED == ["http://localhost:5000", "https://panel.example.org"]


@pytest.mark.parametrize("kind", ANSWERS)
@pytest.mark.parametrize("origin", LISTED)
def test_a_listed_address_may_read_every_answer(client: TestClient, origin: str, kind: str) -> None:
    path, asked, status = ANSWERS[kind]
    answer = client.get(path, headers={"Origin": origin, **asked})
    assert answer.status_code == status
    assert answer.headers["access-control-allow-origin"] == origin  # this one, never "*"
    assert answer.headers.get_list("vary") == ["Origin"]
    assert "access-control-allow-credentials" not in answer.headers  # a page must not send cookies
    # So a script reads Content-Type, Content-Length and Cache-Control, not ETag or Content-Range.
    assert "access-control-expose-headers" not in answer.headers


@pytest.mark.parametrize("kind", ANSWERS)
@pytest.mark.parametrize("origin", NOT_LISTED)
def test_no_other_address_may_read_an_answer(client: TestClient, origin: str, kind: str) -> None:
    path, asked, status = ANSWERS[kind]
    answer = client.get(path, headers={"Origin": origin, **asked})
    assert answer.status_code == status  # the browser is who keeps the answer from the page
    assert "access-control-allow-origin" not in answer.headers


@pytest.mark.parametrize("origin", [None, "https://evil.example"], ids=["no Origin", "not listed"])
@pytest.mark.parametrize("kind", ANSWERS)
def test_a_cache_must_not_hand_the_panel_an_answer_made_for_another(
    client: TestClient, origin: str | None, kind: str
) -> None:
    """A file is kept in caches for a year. Without Vary, an answer saved for somebody who got no permission
    (the file opened in a tab, another page) could be given to the panel, and its preview would fail."""
    path, asked, status = ANSWERS[kind]
    answer = client.get(path, headers={**asked, **({"Origin": origin} if origin else {})})
    assert answer.status_code == status
    assert answer.headers.get_list("vary") == ["Origin"]


def preflight(client: TestClient, origin: str, request_headers: str | None = None):
    headers = {"Origin": origin, "Access-Control-Request-Method": "GET"}
    if request_headers:
        headers["Access-Control-Request-Headers"] = request_headers
    return client.options(FILE, headers=headers)


@pytest.mark.parametrize("request_headers", [None, "authorization", "content-type"])
@pytest.mark.parametrize("origin", LISTED)
def test_a_preflight_from_a_listed_address_is_allowed(
    client: TestClient, origin: str, request_headers: str | None
) -> None:
    """The panel's preview is a plain GET and should cause none. This is for a request that does."""
    answer = preflight(client, origin, request_headers)
    assert answer.status_code == 200
    assert answer.headers["access-control-allow-origin"] == origin
    assert "GET" in answer.headers["access-control-allow-methods"]


@pytest.mark.parametrize("origin", NOT_LISTED)
def test_a_preflight_from_any_other_address_is_refused(client: TestClient, origin: str) -> None:
    answer = preflight(client, origin)
    assert answer.status_code == 400
    assert "access-control-allow-origin" not in answer.headers


@pytest.mark.parametrize("header", ["range", "if-range"])
def test_a_preflight_does_not_allow_other_request_headers(client: TestClient, header: str) -> None:
    """docs/api.md tells the panel so. A browser stops at a refused preflight."""
    assert preflight(client, LISTED[0], header).status_code == 400


def test_a_server_fault_carries_no_permission(monkeypatch: pytest.MonkeyPatch) -> None:
    """docs/api.md tells the panel that it looks like a network error."""

    def broken() -> None:
        raise RuntimeError("the database is down")

    monkeypatch.setattr(files, "connect", broken)
    answer = TestClient(app, raise_server_exceptions=False).get(FILE, headers={"Origin": LISTED[0]})
    assert answer.status_code == 500
    assert "access-control-allow-origin" not in answer.headers
