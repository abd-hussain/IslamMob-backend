"""The files in Cloudflare R2 (docs/r2.md), against a stand-in on this computer: no account is used."""

import hashlib
import os
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app import backup, files, manage, storage
from app.auth import create_admin
from app.db import connect
from app.mushafs import all_rows
from app.settings import Settings, settings
from tests import r2_stand_in
from tests.conftest import EMAIL, PASSWORD, TEST_DATABASE
from tests.listening import server
from tests.test_backup import answer_with, delete_everything, phrase, publish, rows
from tests.test_files import PDF, name_of, upload
from tests.test_mushafs import ADMIN, TODAY, copy_of, review, save
from tests.test_mushafs import publish as publish_now
from tests.test_pdf_pages import two_pages
from tests.test_start_pages import PAST_THE_END, two_page_copy

PNG = b"\x89PNG\r\n\x1a\npng"


def switch_to(monkeypatch: pytest.MonkeyPatch, stand_in: r2_stand_in.StandIn, kept: str = "r2") -> None:
    for setting, value in {
        "storage": kept,
        "r2_endpoint": stand_in.endpoint,
        "r2_bucket": r2_stand_in.BUCKET,
        "r2_access_key_id": SecretStr(r2_stand_in.KEY_ID),
        "r2_secret_access_key": SecretStr(r2_stand_in.SECRET),
    }.items():
        monkeypatch.setattr(settings, setting, value)


@pytest.fixture
def bucket() -> Iterator[r2_stand_in.StandIn]:
    with r2_stand_in.running() as stand_in:
        yield stand_in


@pytest.fixture
def r2(bucket: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch) -> r2_stand_in.StandIn:
    switch_to(monkeypatch, bucket)
    return bucket


def kept_in_the_folder() -> list[str]:
    folder = settings.files_path
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


# The signature, against the examples Amazon publishes for it (with its published example keys, which open nothing).


@pytest.mark.parametrize(
    "method, path, query, headers, body, signature",
    [
        ("GET", "/test.txt", {}, {"Range": "bytes=0-9"}, b"",
         "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"),
        ("PUT", "/test$file.text", {},
         {"Date": "Fri, 24 May 2013 00:00:00 GMT", "x-amz-storage-class": "REDUCED_REDUNDANCY"},
         b"Welcome to Amazon S3.", "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"),
        ("GET", "/", {"lifecycle": ""}, {}, b"", "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
        ("GET", "/", {"prefix": "J", "max-keys": "2"}, {}, b"",
         "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"),
    ],
)
def test_the_signature_is_the_one_of_the_published_examples(method, path, query, headers, body, signature) -> None:
    signed = storage.signed_headers(
        method, path, query, {**headers, "Host": "examplebucket.s3.amazonaws.com"}, hashlib.sha256(body).hexdigest(),
        "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "us-east-1",
        datetime(2013, 5, 24, tzinfo=UTC),
    )
    assert signed["Authorization"].endswith(f"Signature={signature}")


# The same routes and answers as with the folder


def test_an_upload_goes_to_r2_and_phones_read_it_from_this_server(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    answer = upload(admin, PDF)
    assert answer.status_code == 201, answer.text
    name = name_of(PDF)
    assert answer.json()["url"] == f"http://localhost:8000/v1/files/{name}"  # never an address of Cloudflare
    assert r2.objects == {name: PDF} and r2.types == {name: "application/pdf"}
    assert kept_in_the_folder() == [f".pages-{name}"]  # only its page note: the file itself is not kept here

    got = client.get(f"/v1/files/{name}")
    assert got.status_code == 200 and got.content == PDF
    assert got.headers["content-type"] == "application/pdf"
    assert got.headers["content-length"] == str(len(PDF))
    assert got.headers["etag"] == f'"{name.split(".")[0]}"'
    assert got.headers["cache-control"] == files.FOREVER and got.headers["accept-ranges"] == "bytes"
    assert upload(admin, PDF).status_code == 200  # the same file again


@pytest.mark.parametrize(
    "asked, status, start, end",
    [
        ("bytes=0-", 206, 0, len(PDF) - 1),
        ("bytes=100-199", 206, 100, 199),
        ("bytes=-10", 206, len(PDF) - 10, len(PDF) - 1),
        ("bytes=0-1,5-9", 200, 0, len(PDF) - 1),
    ],
)
def test_a_part_of_a_file(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn, asked: str, status: int, start: int, end: int
) -> None:
    upload(admin, PDF)
    got = client.get(f"/v1/files/{name_of(PDF)}", headers={"Range": asked})
    assert got.status_code == status and got.content == PDF[start : end + 1]
    assert got.headers["content-length"] == str(end - start + 1)
    assert got.headers.get("content-range") == (f"bytes {start}-{end}/{len(PDF)}" if status == 206 else None)


def test_a_part_that_does_not_exist_is_416_and_of_a_missing_file_404(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    upload(admin, PDF)
    url, past = f"/v1/files/{name_of(PDF)}", {"Range": f"bytes={len(PDF)}-"}
    assert client.get(url, headers=past).status_code == 416
    r2.objects.clear()
    assert client.get(url, headers=past).status_code == 404


def test_a_file_missing_or_cut_short_in_r2_is_never_sent(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    upload(admin, PDF)
    url = f"/v1/files/{name_of(PDF)}"
    for content in (PDF[:100], PDF + b"more", None):
        r2.objects.clear()
        if content is not None:
            r2.objects[name_of(PDF)] = content
        for asked in ({}, {"Range": "bytes=10-20"}, {"Range": "bytes=200-"}):
            assert client.get(url, headers=asked).status_code == 404, (content and len(content), asked)
    assert upload(admin, PDF).status_code == 200  # sending it again repairs it
    assert client.get(url).content == PDF


def test_a_file_only_a_withdrawn_copy_uses_is_not_even_asked_of_r2(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    publish(admin, "a_wrong_copy", 1)
    copy = admin.get("/v1/admin/mushafs").json()["mushafs"][0]
    body = {"revision": copy["revision"], "confirm_id": "a_wrong_copy", "replaced_by": None, "replacement_coming": True}
    assert admin.post("/v1/admin/mushafs/a_wrong_copy/withdraw", json=body).status_code == 200
    r2.requests.clear()
    assert client.get(f"/v1/files/{copy['pdf_file']}").status_code == 404
    assert r2.requests == []


# R2 does not answer: 502, never 404, so a phone keeps its half-done download


@pytest.mark.parametrize(
    "status, code", [(500, "InternalError"), (503, "SlowDown"), (403, "AccessDenied"), (404, "NoSuchBucket")]
)
def test_when_r2_refuses_the_answer_is_502_and_says_nothing_of_the_settings(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn, caplog, status: int, code: str
) -> None:
    upload(admin, PDF)
    r2.break_with = (status, code)
    for asked in ({}, {"Range": "bytes=10-"}, {"Range": "bytes=999999-"}):
        got = client.get(f"/v1/files/{name_of(PDF)}", headers={**asked, "Origin": "http://localhost:5000"})
        if asked.get("Range") == "bytes=999999-" and status == 404:
            continue  # HEAD carries no code, so a missing bucket looks like a missing file there
        assert got.status_code == 502, (asked, got.text)
        assert got.headers["access-control-allow-origin"] == "http://localhost:5000"  # the panel can read it
        assert got.headers.get("cache-control") != files.FOREVER
    assert upload(admin, PNG, "image/png").status_code == 502
    with pytest.raises(storage.Unavailable):
        storage.current().intact(name_of(PDF))
    said = caplog.text + got.text
    for secret in (r2_stand_in.SECRET, r2_stand_in.KEY_ID, r2.endpoint, "secret detail"):
        assert secret not in said


@pytest.mark.parametrize("endpoint", ["https://example.invalid:port", "https://exämple.invalid"])
def test_an_unusable_address_is_502_and_no_error_quotes_the_request(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch, endpoint: str
) -> None:
    upload(admin, PDF)
    monkeypatch.setattr(settings, "r2_endpoint", endpoint)
    assert client.get(f"/v1/files/{name_of(PDF)}").status_code == 502


def test_a_failed_upload_records_nothing_and_leaves_nothing(admin: TestClient, r2: r2_stand_in.StandIn) -> None:
    r2.break_with = (500, "InternalError")
    answer = upload(admin, PDF)
    assert answer.status_code == 502
    assert answer.json() == {"detail": "The file could not be stored at the moment. Send it again later"}
    assert rows()["files"] == [] and kept_in_the_folder() == [] and r2.objects == {}


def test_when_r2_cannot_be_reached_the_rest_of_the_server_works(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    publish(admin, "a_good_copy", 1)
    name = admin.get("/v1/admin/mushafs").json()["mushafs"][0]["pdf_file"]
    monkeypatch.setattr(settings, "r2_endpoint", "http://127.0.0.1:1")  # nobody listens there
    assert client.get(f"/v1/files/{name}").status_code == 502
    assert client.get("/v1/mushafs").status_code == 200 and client.get("/health/ready").status_code == 200
    [copy] = admin.get("/v1/admin/mushafs").json()["mushafs"]
    assert copy["pdf"]["page_count"] is None
    assert admin.post("/v1/admin/mushafs/a_good_copy/hide").status_code == 200  # a wrong copy can still be hidden


def test_a_download_that_stops_half_way_is_not_taken_for_a_whole_one(
    client: TestClient, admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    upload(admin, PDF)
    r2.cut_after = 100
    with pytest.raises(storage.Unavailable, match="half way"):  # a real server closes the connection then
        client.get(f"/v1/files/{name_of(PDF)}")
    assert not storage.R2().fetch("0" * 64 + ".pdf", settings.files_path / "never")
    with pytest.raises(storage.Unavailable):
        storage.R2().intact(name_of(PDF))


# A real server and real connections


@pytest.mark.skipif(not TEST_DATABASE, reason="R2 storage needs PostgreSQL: the check on GitHub runs it")
def test_a_running_server_serves_from_r2_also_when_phones_break_off(
    bucket: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name, value in {
        "STORAGE": "r2",
        "R2_ENDPOINT": bucket.endpoint,
        "R2_BUCKET": r2_stand_in.BUCKET,
        "R2_ACCESS_KEY_ID": r2_stand_in.KEY_ID,
        "R2_SECRET_ACCESS_KEY": r2_stand_in.SECRET,
        "MAX_UPLOAD_MB": "16",
    }.items():
        monkeypatch.setenv(f"ISLAMMOB_{name}", value)
    create_admin(EMAIL, PASSWORD)
    content = b"%PDF-" + os.urandom(12 * 1024 * 1024)
    name = name_of(content)
    with server(tmp_path) as running, httpx.Client(base_url=f"http://127.0.0.1:{running.port}", trust_env=False) as app:
        token = app.post("/v1/admin/login", json={"email": EMAIL, "password": PASSWORD}).json()["token"]
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/pdf"}
        assert app.post("/v1/admin/files", content=content, headers=headers, timeout=60).status_code == 201
        url = f"/v1/files/{name}"
        assert app.get(url).content == content
        first = app.get(url, headers={"Range": "bytes=0-4999999"})
        rest = app.get(url, headers={"Range": "bytes=5000000-"})
        assert (first.status_code, rest.status_code) == (206, 206) and first.content + rest.content == content

        for _ in range(30):  # phones that leave after the first piece
            with app.stream("GET", url) as answer:
                next(answer.iter_bytes(1024))
        assert app.get(url).content == content

        bucket.cut_after = 100_000  # R2 stops in the middle: the phone must see a broken download, not a short file
        with pytest.raises(httpx.TransportError), app.stream("GET", url) as answer:
            for _ in answer.iter_bytes():
                pass
        bucket.cut_after = None
        assert app.get(url).content == content
        log = running.log.read_text()
    for secret in (r2_stand_in.SECRET, r2_stand_in.KEY_ID, token):
        assert secret not in log


# Page counts


def test_pages_are_counted_from_the_upload_and_after_a_new_disk_from_r2(
    admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    content = two_pages()
    name = name_of(content)
    r2.requests.clear()
    assert upload(admin, content).json()["page_count"] == 2
    assert ("GET", name) not in r2.requests  # counted before it left this computer

    shutil.rmtree(settings.files_path)  # a new server with an empty disk
    assert files.page_count(name, len(content)) == 2
    assert files.page_count(name, len(content)) == 2
    assert r2.requests.count(("GET", name)) == 1  # fetched once, and not kept
    assert kept_in_the_folder() == [f".pages-{name}"]
    r2.objects.clear()
    assert files.page_count(name, len(content)) is None  # a missing file has no count


def test_the_pdf_reader_gets_an_upload_under_its_real_name(
    admin: TestClient, r2: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On GitHub the Linux reader counted no file still under its temporary name, and "unknown" was saved."""
    content, read = two_pages(), []

    def reader(command: list[str], **options: object) -> bytes:
        read.append(Path(command[-1]).name)
        return b"page 1: 3 0 R\npage 2: 4 0 R\n"

    monkeypatch.setattr(files, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(subprocess, "check_output", reader)
    assert upload(admin, content).json()["page_count"] == 2
    assert read == [name_of(content)]
    assert kept_in_the_folder() == [f".pages-{name_of(content)}"]


def a_new_disk() -> None:
    shutil.rmtree(settings.files_path)


@pytest.mark.parametrize("content", [b"%PDF-1.4\n/Count 500\n%%EOF", b"%PDF-1.4\ncut short"])
def test_a_pdf_that_cannot_be_counted_is_fetched_once(
    admin: TestClient, r2: r2_stand_in.StandIn, content: bytes
) -> None:
    name = name_of(content)
    r2.requests.clear()
    assert upload(admin, content).json()["page_count"] is None
    assert ("GET", name) not in r2.requests  # noted at the upload, as a count is

    a_new_disk()
    for _ in range(3):
        assert files.page_count(name, len(content)) is None
    assert r2.requests.count(("GET", name)) == 1
    assert kept_in_the_folder() == [f".pages-{name}"]


def test_uploading_the_file_again_counts_it_again(
    admin: TestClient, r2: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    def too_slow(*args, **kwargs):
        raise subprocess.TimeoutExpired("reader", 10)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "check_output", too_slow)
        assert upload(admin, two_pages()).json()["page_count"] is None
    assert files.page_count(name_of(two_pages()), len(two_pages())) is None
    assert upload(admin, two_pages()).json()["page_count"] == 2


def test_the_note_is_saved_in_one_step(
    admin: TestClient, r2: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch
) -> None:
    content = two_pages()
    name = name_of(content)
    note = settings.files_path / f".pages-{name}"
    real, renamed = os.replace, []

    def broken(source, target) -> None:
        if Path(target) == note:
            renamed.append(Path(source).read_text())  # the whole number is there before it gets the name
            raise OSError("disk trouble")
        real(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(files.os, "replace", broken)
        assert upload(admin, content).status_code == 201
    assert set(renamed) == {"2"} and kept_in_the_folder() == []  # no note, and nothing left behind

    for half in (b"", b"\xff"):  # what a crash could leave is not taken for "cannot be counted"
        note.write_bytes(half)
        assert files.page_count(name, len(content)) == 2 and note.read_text() == "2"


@pytest.mark.parametrize("disk_is_new", [False, True])
def test_hide_and_withdraw_answer_without_asking_r2(
    admin: TestClient, r2: r2_stand_in.StandIn, disk_is_new: bool
) -> None:
    assert save(admin, "abc", two_page_copy(admin)).status_code == 201
    assert review(admin, "abc").status_code == 200 and publish_now(admin, "abc").status_code == 200
    revision = copy_of(admin, "abc")["revision"]
    if disk_is_new:  # no saved count: the answer says "unknown" and does not fetch the file for it
        a_new_disk()
    pages = None if disk_is_new else 2
    r2.requests.clear()

    hidden = admin.post(f"{ADMIN}/abc/hide")
    assert (hidden.status_code, hidden.json()["pdf"]["page_count"]) == (200, pages)
    body = {"revision": revision + 1, "confirm_id": "abc", "replaced_by": None, "replacement_coming": True}
    gone = admin.post(f"{ADMIN}/abc/withdraw", json=body)
    assert (gone.status_code, gone.json()["pdf"]["page_count"]) == (200, pages)
    assert r2.requests == []


# A "passed" review while R2 does not answer


def passed(admin: TestClient) -> httpx.Response:
    return admin.post(f"{ADMIN}/abc/review", json={"revision": 1, "result": "passed", "date": TODAY})


@pytest.mark.parametrize("trouble", ["refuses", "unreachable", "silent"])
def test_a_start_past_the_end_is_refused_also_when_r2_does_not_answer(
    admin: TestClient, r2: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch, trouble: str
) -> None:
    assert save(admin, "abc", two_page_copy(admin, sorah=3)).status_code == 201
    with socket.create_server(("127.0.0.1", 0)) as silent:  # takes the connection and never says a word
        if trouble == "refuses":
            r2.break_with = (500, "InternalError")
        elif trouble == "unreachable":
            monkeypatch.setattr(settings, "r2_endpoint", "http://127.0.0.1:1")
        else:
            monkeypatch.setattr(settings, "r2_endpoint", f"http://127.0.0.1:{silent.getsockname()[1]}")
            monkeypatch.setattr(storage, "HEAD_TIMEOUT", 0.2)
            monkeypatch.setattr(storage, "TIMEOUT", 60)  # the question must not wait as long as a download
        started = time.monotonic()
        answer = passed(admin)
    assert (answer.status_code, answer.json()["detail"]) == (409, f"{PAST_THE_END}: surah 114 starts on page 3")
    assert time.monotonic() - started < 20
    with connect() as db:
        assert all_rows(db)["abc"]["review_result"] is None


def test_a_good_copy_passes_with_the_saved_count_when_r2_does_not_answer(
    admin: TestClient, r2: r2_stand_in.StandIn
) -> None:
    assert save(admin, "abc", two_page_copy(admin)).status_code == 201
    r2.break_with = (503, "SlowDown")
    r2.requests.clear()
    answer = passed(admin)
    assert (answer.status_code, answer.json()["state"], answer.json()["pdf"]["page_count"]) == (200, "checked", 2)
    assert len(r2.requests) == 1  # asked once: the answer does not wait for R2 a second time


def test_a_file_missing_from_r2_has_no_count_whatever_was_saved(admin: TestClient, r2: r2_stand_in.StandIn) -> None:
    content = two_page_copy(admin, sorah=3)
    assert save(admin, "abc", content).status_code == 201
    del r2.objects[content["pdf_file"]]
    answer = passed(admin)  # the founder's rule: pages that cannot be counted do not block, the panel warns
    assert (answer.status_code, answer.json()["pdf"]["page_count"]) == (200, None)


# Moving the files


def test_copy_files_moves_to_r2_and_back_and_deletes_nothing(
    admin: TestClient, bucket: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    publish(admin, "a_copy", 1)
    upload(admin, PDF)
    before = {name: (settings.files_path / name).read_bytes() for name in kept_in_the_folder()}
    assert len(before) == 3
    switch_to(monkeypatch, bucket)
    assert manage.main(["copy-files"]) == 0
    assert bucket.objects == before and bucket.types[name_of(PDF)] == "application/pdf"
    assert "Copied: 3. Already there: 0. Failed: 0." in capsys.readouterr().out
    assert {name: (settings.files_path / name).read_bytes() for name in kept_in_the_folder()} == before
    assert manage.main(["copy-files"]) == 0
    assert "Copied: 0. Already there: 3." in capsys.readouterr().out

    shutil.rmtree(settings.files_path)
    switch_to(monkeypatch, bucket, kept="local")
    assert manage.main(["copy-files"]) == 0
    assert {name: (settings.files_path / name).read_bytes() for name in kept_in_the_folder()} == before


def test_copy_files_names_what_it_could_not_copy(
    admin: TestClient, bucket: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    upload(admin, PDF)
    upload(admin, PNG, "image/png")
    (settings.files_path / name_of(PDF)).write_bytes(b"damaged")
    switch_to(monkeypatch, bucket)
    assert manage.main(["copy-files"]) == 1
    said = capsys.readouterr().out
    assert f"NOT copied: {name_of(PDF)}" in said and "Copied: 1. Already there: 0. Failed: 1." in said
    assert set(bucket.objects) == {name_of(PNG, "png")}  # the damaged one never got there


def test_copy_files_without_r2_settings_or_access_changes_nothing(
    admin: TestClient, bucket: r2_stand_in.StandIn, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    assert manage.main(["copy-files"]) == 1
    assert "ISLAMMOB_R2_ENDPOINT" in capsys.readouterr().out
    switch_to(monkeypatch, bucket)
    bucket.break_with = (403, "AccessDenied")
    assert manage.main(["copy-files"]) == 1  # also with no file to copy
    assert "R2 answered HTTP 403 AccessDenied" in capsys.readouterr().out


# Backup and restore


def test_backup_and_restore_with_the_files_in_r2(
    client: TestClient,
    admin: TestClient,
    r2: r2_stand_in.StandIn,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    publish(admin, "a_copy", 1)
    upload(admin, PDF)
    r2.page = 1  # the list then comes one name at a time
    saved, before, listed = backup.backup(str(tmp_path)), dict(r2.objects), client.get("/v1/mushafs").json()
    assert {path.name: path.read_bytes() for path in (saved / "files").iterdir()} == before

    delete_everything()
    r2.objects.clear()
    assert backup.restore(str(saved)) == 0
    assert r2.objects == before and client.get("/v1/mushafs").json() == listed
    assert [name for name in kept_in_the_folder() if not name.startswith(".pages-")] == []

    r2.objects["f" * 64 + ".pdf"] = b"%PDF-not in the backup"
    answer_with(monkeypatch, phrase())
    capsys.readouterr()
    assert backup.restore(str(saved)) == 0
    said = capsys.readouterr().out
    assert f"Files in the R2 bucket {r2_stand_in.BUCKET}: 4." in said and "1 files that are not in the backup" in said
    assert "f" * 64 + ".pdf" in r2.objects  # nothing is deleted


def test_no_backup_without_every_file_and_no_restore_without_r2(
    admin: TestClient, r2: r2_stand_in.StandIn, tmp_path
) -> None:
    upload(admin, PDF)
    folder = (tmp_path / "backups").resolve()
    saved = backup.backup(str(folder))
    r2.objects.clear()
    with pytest.raises(backup.Refused, match="missing or damaged in the R2 bucket"):
        backup.backup(str(folder))
    assert list(folder.iterdir()) == [saved]
    r2.break_with = (500, "InternalError")
    with pytest.raises(storage.Unavailable):
        backup.backup(str(folder))
    before = rows()
    with pytest.raises(ValueError, match="R2 answered"):
        backup.restore(str(saved))
    assert rows() == before and list(folder.iterdir()) == [saved]


# Settings


R2_SETTINGS = {
    "storage": "r2",
    "r2_endpoint": "https://example.invalid",
    "r2_bucket": "islammob-files-dev",
    "r2_access_key_id": "made-up-id",
    "r2_secret_access_key": "made-up-secret",
}
DEVELOPMENT = "postgresql://app@db/islammob_dev"


def test_the_folder_is_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ISLAMMOB_STORAGE")
    assert Settings(_env_file=None).storage == "local"


def test_good_r2_settings_are_taken_and_the_keys_never_shown() -> None:
    good = Settings(_env_file=None, database_url=DEVELOPMENT, **R2_SETTINGS)
    assert good.missing_r2_settings() == []
    assert "made-up-secret" not in repr(good) and "made-up-id" not in repr(good)


@pytest.mark.parametrize(
    "change",
    [
        {"r2_endpoint": ""},
        {"r2_bucket": ""},
        {"r2_access_key_id": ""},
        {"r2_secret_access_key": ""},
        {"r2_endpoint": "http://example.invalid"},
        {"r2_endpoint": "http://localhost.example.invalid"},
        {"r2_endpoint": "https://example.invalid/"},
        {"r2_endpoint": "https://example.invalid/bucket"},
        {"r2_endpoint": "https://user@example.invalid"},
        {"r2_bucket": "islammob-files"},  # the production name, in development
        {"r2_bucket": "Islammob-dev"},
        {"r2_bucket": "a/b-dev"},
        {"r2_access_key_id": "made-up-id\n"},  # pasted with its line break
        {"r2_secret_access_key": "made-up-secret "},
        {"database_url": "sqlite:////tmp/trial_dev"},  # the practice server
    ],
)
def test_unsafe_r2_settings_stop_the_start_without_showing_a_key(change: dict) -> None:
    with pytest.raises(ValueError) as error:
        Settings(_env_file=None, **{"database_url": DEVELOPMENT, **R2_SETTINGS, **change})
    assert "made-up-secret" not in str(error.value) and "made-up-id" not in str(error.value)


@pytest.mark.parametrize("bucket_name, starts", [("islammob-files", True), ("islammob-files-dev", False)])
def test_production_has_its_own_bucket(bucket_name: str, starts: bool) -> None:
    values = {
        "environment": "production", "public_url": "https://api.example.org", "admin_origins": "",
        "database_url": "postgresql://app@db/islammob", "files_dir": "/srv/islammob/files",
        **R2_SETTINGS, "r2_bucket": bucket_name,
    }
    if starts:
        assert Settings(_env_file=None, **values).storage == "r2"
        with pytest.raises(ValueError, match="R2_ENDPOINT"):  # http to this computer is for development only
            Settings(_env_file=None, **{**values, "r2_endpoint": "http://127.0.0.1:9000"})
    else:
        with pytest.raises(ValueError, match="R2_BUCKET"):
            Settings(_env_file=None, **values)
