"""Uploading and downloading the files that replace Firebase Storage."""

import hashlib
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.db import connect
from app.main import app
from app.settings import settings

UPLOAD = "/v1/admin/files"
MB = 1024 * 1024
PDF = b"%PDF-1.7\n" + bytes(range(256)) * 40
SAMPLES = {
    "application/pdf": (PDF, "pdf"),
    "image/jpeg": (b"\xff\xd8\xff\xe0jpeg", "jpg"),
    "image/png": (b"\x89PNG\r\n\x1a\npng", "png"),
    "image/webp": (b"RIFF\x0a\x00\x00\x00WEBPvp8", "webp"),
}


def upload(admin: TestClient, content, content_type: str = "application/pdf", **more: str):
    return admin.post(UPLOAD, content=content, headers={"Content-Type": content_type, **more})


def name_of(content: bytes, ending: str = "pdf") -> str:
    return f"{hashlib.sha256(content).hexdigest()}.{ending}"


def on_disk() -> list[str]:
    return sorted(file.name for file in settings.files_path.glob("*")) if settings.files_path.is_dir() else []


def records() -> int:
    with connect() as db:
        return db.one("SELECT COUNT(*) AS files FROM files")["files"]


@pytest.mark.parametrize("content_type", SAMPLES)
def test_each_allowed_type_is_stored_and_served(client: TestClient, admin: TestClient, content_type: str) -> None:
    content, ending = SAMPLES[content_type]
    answer = upload(admin, content, content_type)
    assert answer.status_code == 201, answer.text
    name = name_of(content, ending)
    assert answer.json() == {
        "name": name,
        "url": f"http://localhost:8000/v1/files/{name}",
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        **({"page_count": None} if ending == "pdf" else {}),  # only a PDF header in this sample
    }
    assert answer.headers["Cache-Control"] == "no-store"

    got = client.get(f"/v1/files/{name}")  # no sign-in
    assert got.status_code == 200 and got.content == content
    assert got.headers["content-type"] == content_type
    assert got.headers["content-length"] == str(len(content))
    assert got.headers["accept-ranges"] == "bytes"
    assert got.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert got.headers["x-content-type-options"] == "nosniff"
    assert on_disk() == [name]


def test_a_file_far_larger_than_a_json_body_arrives_in_pieces(client: TestClient, admin: TestClient) -> None:
    content = b"%PDF-" + b"q" * (MB - 5)  # exactly the limit of the tests, 1 MB

    def pieces() -> Iterator[bytes]:  # sent without saying how long it is
        for start in range(0, len(content), 70_000):
            yield content[start : start + 70_000]

    answer = upload(admin, pieces())
    assert answer.status_code == 201 and answer.json()["size_bytes"] == MB
    assert client.get(f"/v1/files/{name_of(content)}").content == content


def test_the_same_file_again_is_200_and_kept_once(admin: TestClient) -> None:
    assert upload(admin, PDF).status_code == 201
    again = upload(admin, PDF)
    assert again.status_code == 200 and again.json()["name"] == name_of(PDF)
    assert on_disk() == [name_of(PDF)] and records() == 1


def test_uploading_again_repairs_a_lost_or_cut_file(client: TestClient, admin: TestClient) -> None:
    upload(admin, PDF)
    saved = settings.files_path / name_of(PDF)
    for damage in (lambda: saved.write_bytes(PDF[:100]), saved.unlink):
        damage()
        assert client.get(f"/v1/files/{name_of(PDF)}").status_code == 404  # never a broken file
        assert upload(admin, PDF).status_code == 200
        assert client.get(f"/v1/files/{name_of(PDF)}").content == PDF


@pytest.mark.parametrize(
    "content, content_type",
    [
        (PDF, "text/html"),
        (PDF, ""),
        (PDF, "multipart/form-data; boundary=x"),
        (PDF, "image/png"),  # not what it says
        (b"<html>", "application/pdf"),
        (b"", "application/pdf"),
        (b"%PD", "application/pdf"),
        (b"RIFF\x0a\x00\x00\x00WAVE", "image/webp"),
    ],
)
def test_a_wrong_type_or_content_is_415_and_leaves_nothing(admin: TestClient, content: bytes, content_type) -> None:
    assert upload(admin, content, content_type).status_code == 415
    assert on_disk() == [] and records() == 0


def test_the_type_may_carry_parameters_and_capitals(admin: TestClient) -> None:
    assert upload(admin, PDF, "Application/PDF; charset=binary").status_code == 201


@pytest.mark.parametrize("in_pieces", [False, True], ids=["with a length", "in pieces"])
def test_a_file_above_the_limit_is_413_and_leaves_nothing(admin: TestClient, in_pieces: bool) -> None:
    content = b"%PDF-" + b"q" * MB
    body = iter([content[:MB], content[MB:]]) if in_pieces else content
    answer = upload(admin, body)
    assert answer.status_code == 413
    assert answer.json() == {"detail": "The file is larger than 1 MB"}
    assert on_disk() == [] and records() == 0


def test_without_a_sign_in_nothing_is_read_or_written(client: TestClient) -> None:
    read = []

    def body() -> Iterator[bytes]:
        read.append(True)
        yield PDF

    for headers in ({}, {"Authorization": "Bearer wrong"}):
        answer = client.post(UPLOAD, content=body(), headers={"Content-Type": "application/pdf", **headers})
        assert answer.status_code == 401
    assert on_disk() == [] and records() == 0


def test_only_the_upload_takes_a_large_body(admin: TestClient) -> None:
    large = b" " * (64 * 1024 + 1)
    for path in ("/v1/admin/files/", "/v1/admin/mushafs/x/hide", "/v1/admin/login"):
        assert admin.post(path, content=large).status_code == 413, path
    assert admin.put("/v1/admin/mushafs/abc", content=large).status_code == 413


def test_an_upload_that_is_cut_off_leaves_nothing(admin: TestClient) -> None:
    """The connection drops after the first piece."""
    import asyncio

    token = admin.headers["Authorization"]
    messages = iter([{"type": "http.request", "body": PDF, "more_body": True}, {"type": "http.disconnect"}])
    sent = []

    async def receive():
        return next(messages)

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": UPLOAD, "raw_path": UPLOAD.encode(), "root_path": "", "query_string": b"", "client": None,
        "server": ("testserver", 80),
        "headers": [(b"authorization", token.encode()), (b"content-type", b"application/pdf")],
    }
    asyncio.run(app(scope, receive, send))
    assert sent[0]["status"] == 400
    assert on_disk() == [] and records() == 0


@pytest.mark.parametrize(
    "asked, status, start, end",
    [
        ("bytes=0-", 206, 0, len(PDF) - 1),
        ("bytes=100-199", 206, 100, 199),
        ("bytes=100-", 206, 100, len(PDF) - 1),
        ("bytes=-10", 206, len(PDF) - 10, len(PDF) - 1),
        ("bytes=-999999", 206, 0, len(PDF) - 1),
        ("bytes=100-999999", 206, 100, len(PDF) - 1),
        (f"bytes={len(PDF) - 1}-", 206, len(PDF) - 1, len(PDF) - 1),
        # What the server does not understand gets the whole file.
        ("bytes=0-1,5-9", 200, 0, len(PDF) - 1),
        ("bytes=9-1", 200, 0, len(PDF) - 1),
        ("bytes=-", 200, 0, len(PDF) - 1),
        ("items=0-1", 200, 0, len(PDF) - 1),
        ("bytes=" + "9" * 5000 + "-", 200, 0, len(PDF) - 1),
    ],
)
def test_a_part_of_a_file_so_a_download_can_continue(
    client: TestClient, admin: TestClient, asked: str, status: int, start: int, end: int
) -> None:
    upload(admin, PDF)
    got = client.get(f"/v1/files/{name_of(PDF)}", headers={"Range": asked})
    assert got.status_code == status
    assert got.content == PDF[start : end + 1]
    assert got.headers["content-length"] == str(end - start + 1)
    expected = f"bytes {start}-{end}/{len(PDF)}" if status == 206 else None
    assert got.headers.get("content-range") == expected


@pytest.mark.parametrize("asked", [f"bytes={len(PDF)}-", "bytes=999999-", "bytes=-0"])
def test_a_part_that_does_not_exist_is_416(client: TestClient, admin: TestClient, asked: str) -> None:
    upload(admin, PDF)
    got = client.get(f"/v1/files/{name_of(PDF)}", headers={"Range": asked})
    assert got.status_code == 416
    assert got.headers["content-range"] == f"bytes */{len(PDF)}"
    assert got.json() == {"detail": "That part of the file does not exist"}


def test_a_part_is_sent_only_if_the_file_is_still_the_same(client: TestClient, admin: TestClient) -> None:
    upload(admin, PDF)
    url = f"/v1/files/{name_of(PDF)}"
    etag = client.get(url).headers["etag"]
    assert client.get(url, headers={"Range": "bytes=5-", "If-Range": etag}).status_code == 206
    other = client.get(url, headers={"Range": "bytes=5-", "If-Range": '"another"'})
    assert other.status_code == 200 and other.content == PDF


@pytest.mark.parametrize(
    "name",
    [
        "0" * 64 + ".pdf",  # never uploaded
        name_of(PDF, "png"),  # another ending
        name_of(PDF)[:-4],
        name_of(PDF).upper(),
        "..%2F..%2Fetc%2Fpasswd",
        "%2e%2e",
        "%00.pdf",
        ".env",
    ],
)
def test_an_unknown_name_is_404_and_never_leaves_the_folder(client: TestClient, admin: TestClient, name) -> None:
    upload(admin, PDF)
    assert client.get(f"/v1/files/{name}").status_code == 404


def test_a_file_that_was_not_recorded_is_not_served(client: TestClient) -> None:
    settings.files_path.mkdir()
    (settings.files_path / name_of(PDF)).write_bytes(PDF)
    answer = client.get(f"/v1/files/{name_of(PDF)}")
    assert answer.status_code == 404 and answer.json() == {"detail": "Not found"}


def test_the_addresses_come_from_the_setting_not_from_the_request(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "public_url", "https://api.example.org/")
    answer = upload(admin, PDF, **{"Host": "evil.example", "X-Forwarded-Host": "evil.example"})
    assert answer.json()["url"] == f"https://api.example.org/v1/files/{name_of(PDF)}"
