"""The page count comes from the file, independently of the two lists being reviewed."""

import subprocess
from threading import Event
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app import files
from app.db import connect
from app.mushafs import all_rows
from app.settings import settings
from tests.test_files import upload
from tests.test_mushafs import ADMIN, body, copy_of, hide, imported, phone, publish, review, save, withdraw


def two_pages() -> bytes:
    """A small real PDF. The text in the comment is deliberately misleading."""
    data = b"%PDF-1.4\n% /Type /Page /Count 999\n"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 /MediaBox [0 0 300 400] /Resources << >> >>",
        b"<< /Type /Page /Parent 2 0 R >>",
        b"<< /Type /Page /Parent 2 0 R >>",
    ]
    xref = b"xref\n0 5\n0000000000 65535 f \n"
    for number, obj in enumerate(objects, 1):
        xref += f"{len(data):010} 00000 n \n".encode()
        data += f"{number} 0 obj\n".encode() + obj + b"\nendobj\n"
    return data + xref + b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n" + str(len(data)).encode() + b"\n%%EOF\n"


def test_upload_repeat_and_admin_copy_only(admin: TestClient, client: TestClient) -> None:
    for status in (201, 200):
        response = upload(admin, two_pages())
        assert response.status_code == status
        assert response.json()["page_count"] == 2
    content = body(admin, pdf_file=response.json()["name"])
    for field in ("sorah_to_page_numbers", "juz_to_page_numbers"):
        content[field] = dict.fromkeys(content[field], 2)
    assert save(admin, "abc", {**content, "page_count": 42}).status_code == 422
    assert save(admin, "abc", content).json()["pdf"]["page_count"] == 2
    assert review(admin, "abc").json()["pdf"]["page_count"] == 2
    assert publish(admin, "abc").json()["pdf"]["page_count"] == 2
    assert "page_count" not in phone(client)["mushafs"][0]["pdf"]
    assert hide(admin, "abc").json()["pdf"]["page_count"] == 2
    assert withdraw(admin, "abc").json()["pdf"]["page_count"] == 2


@pytest.mark.parametrize("claimed", [b"9", b"1"])
def test_the_number_a_file_claims_is_not_enough(admin: TestClient, claimed: bytes) -> None:
    """More pages claimed than there are would hide a start page past the end."""
    lying = two_pages().replace(b"/Count 2", b"/Count " + claimed)
    counted = upload(admin, lying).json()["page_count"]
    assert counted is None or counted <= 2


@pytest.mark.parametrize(
    ("listed", "counted"),
    [(b"page 1: 3 0 R\n  content:\n    5 0 R\npage 2: 4 0 R\n  content:\n", 2), (b"", None)],
)
def test_linux_counts_the_pages_it_is_shown(
    admin: TestClient, monkeypatch: pytest.MonkeyPatch, listed: bytes, counted: int | None
) -> None:
    """The real qpdf runs in the checks on GitHub; this also covers the counting on a Mac."""
    monkeypatch.setattr(files, "sys", SimpleNamespace(platform="linux"))
    monkeypatch.setattr(subprocess, "check_output", lambda command, **options: listed)
    assert upload(admin, two_pages()).json()["page_count"] == counted


def test_a_change_is_saved_before_the_pdf_is_read(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hiding a wrong Quran copy must not wait for a slow file."""
    imported(admin, "abc", pdf_file=upload(admin, two_pages()).json()["name"])
    hidden_while_reading = []

    def look(name: str, size: int) -> None:
        with connect() as db:  # what every other request, such as a phone's, sees now
            hidden_while_reading.append(bool(all_rows(db)["abc"]["hidden"]))

    monkeypatch.setattr(files, "page_count", look)
    assert hide(admin, "abc").status_code == 200
    assert hidden_while_reading == [True]


def test_old_files_are_counted_and_damage_does_not_break_the_list(admin: TestClient) -> None:
    # No upload endpoint or count metadata, as with files saved before the change.
    with files.NewFile("application/pdf") as new:
        new.write(two_pages())
        stored, _ = new.save()
    imported(admin, "old", pdf_file=stored.name)
    imported(admin, "bad", pdf_file=upload(admin, b"%PDF-1.4\n/Count 500\n%%EOF").json()["name"])
    copies = admin.get(ADMIN).json()["mushafs"]
    assert {copy["id"]: copy["pdf"]["page_count"] for copy in copies} == {"old": 2, "bad": None}
    path = settings.files_path / stored.name
    path.write_bytes(two_pages().replace(b"/Count 2", b"/Count 9"))
    assert copy_of(admin, "old")["pdf"]["page_count"] is None
    path.unlink()
    assert copy_of(admin, "old")["pdf"]["page_count"] is None
    assert upload(admin, two_pages()).json()["page_count"] == 2
    assert copy_of(admin, "old")["pdf"]["page_count"] == 2


def test_reader_timeout_reports_null_and_retries(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired("reader", 10)

    with monkeypatch.context() as patch:
        patch.setattr(subprocess, "check_output", timeout)
        response = upload(admin, two_pages())
        assert response.status_code == 201 and response.json()["page_count"] is None
    assert save(admin, "abc", body(admin, pdf_file=response.json()["name"])).json()["pdf"]["page_count"] == 2


def test_slow_file_cannot_hold_up_the_list(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    slow = upload(admin, b"%PDF-slow").json()["name"]
    fast = upload(admin, two_pages()).json()["name"]
    imported(admin, "slow", pdf_file=slow)
    imported(admin, "fast", pdf_file=fast)
    release = Event()
    read = files.page_count

    def delayed(name, size):
        if name == slow:
            release.wait(5)
            return 99
        return read(name, size)

    monkeypatch.setattr(files, "page_count", delayed)
    monkeypatch.setattr(files, "_LIST_TIMEOUT", 0.5)
    try:
        copies = admin.get(ADMIN).json()["mushafs"]
        assert {copy["id"]: copy["pdf"]["page_count"] for copy in copies} == {"fast": 2, "slow": None}
    finally:
        release.set()
