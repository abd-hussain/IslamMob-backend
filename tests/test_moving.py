"""The import and the comparison, against a stand-in for Firebase. No test reaches the internet.

The stand-in takes the place of the internet only: addresses, redirects, pages and Firestore's way of writing
values all go through the server's real code.
"""

import email.message
import hashlib
import http.client
import io
import json
import os
import ssl
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import urllib.response
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clock, firebase, moving
from app.db import connect
from app.manage import main
from app.settings import Settings, settings

ROOT = Path(__file__).parent.parent
FIRESTORE = "https://firestore.googleapis.com/v1/projects/stand-in/databases/(default)/documents"
STORAGE = "https://firebasestorage.googleapis.com/v0/b/stand-in/o"
TOKEN = "token=not-a-real-download-token"
PNG = b"\x89PNG\r\n\x1a\nfirst picture"
ADMIN = "/v1/admin/mushafs"


def typed(value: object) -> dict:
    """A value as Firestore's web address writes it."""
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int):
        return {"integerValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    return {"mapValue": {"fields": {key: typed(item) for key, item in value.items()}}}


class Internet(urllib.request.HTTPSHandler, urllib.request.HTTPHandler):
    def __init__(self) -> None:
        super().__init__()
        self.prints: dict[str, dict] = {}
        self.versions: dict[str, dict] = {}
        self.files: dict[str, bytes] = {}
        self.asked: list[urllib.request.Request] = []
        self.faults: dict[str, list] = {}  # address -> what happens the next times it is asked
        self.page_size = 300

    def http_open(self, request):
        raise AssertionError(f"plain http was asked for: {request.full_url}")

    def https_open(self, request):
        address = request.full_url
        self.asked.append(request)
        for start, faults in self.faults.items():
            if address.startswith(start) and faults:
                fault = faults.pop(0)
                if fault == "down":
                    raise urllib.error.URLError("the network is down")
                if fault == "cut off":  # Python's own reader, which says nothing about the missing bytes
                    return self.real_answer(address, b"Content-Length: 999\r\n\r\n%PDF-")
                if fault == "cut off in pieces":
                    return self.real_answer(address, b"Transfer-Encoding: chunked\r\n\r\n3e7\r\n%PDF-")
                if fault == "bad certificate":
                    raise urllib.error.URLError(ssl.SSLCertVerificationError("not trusted"))
                if isinstance(fault, int):
                    return self.answer(address, fault, b"refused")
                return self.answer(address, 302, b"", {"Location": fault})
        if address.startswith(f"{FIRESTORE}/quran_prints?"):
            return self.page(address)
        if address.startswith(f"{FIRESTORE}/version/"):
            fields = self.versions.get(address.rsplit("/", 1)[1])
            if fields is None:
                return self.answer(address, 404, b"{}")
            return self.answer(address, 200, json.dumps({"fields": typed(fields)["mapValue"]["fields"]}).encode())
        if address in self.files:
            return self.answer(address, 200, self.files[address])
        return self.answer(address, 404, b"no such file")

    def page(self, address):
        asked = urllib.parse.parse_qs(urllib.parse.urlsplit(address).query)
        first = int(asked.get("pageToken", ["0"])[0])
        names = sorted(self.prints, reverse=True)  # the server must put them in order itself
        documents = [
            {
                "name": f"projects/stand-in/databases/(default)/documents/quran_prints/{name}",
                "fields": typed(self.prints[name])["mapValue"]["fields"],
            }
            for name in names[first : first + self.page_size]
        ]
        answer = {"documents": documents} if documents else {}
        if first + self.page_size < len(names):
            answer["nextPageToken"] = str(first + self.page_size)
        return self.answer(address, 200, json.dumps(answer).encode())

    @staticmethod
    def real_answer(address, rest):
        """What urllib itself hands on when a server sends these bytes and then closes the connection."""

        class Connection:
            def makefile(self, mode):
                return io.BytesIO(b"HTTP/1.1 200 OK\r\n" + rest)

        response = http.client.HTTPResponse(Connection())
        response.begin()
        response.url, response.msg = address, response.reason
        return response

    @staticmethod
    def answer(address, status, body, headers=None):
        message = email.message.Message()
        for name, value in {"Content-Length": str(len(body)), **(headers or {})}.items():
            message[name] = value
        response = urllib.response.addinfourl(io.BytesIO(body), message, address, status)
        response.msg = "from the stand-in"
        return response

    # What Firebase holds

    def file(self, name: str, content: bytes) -> str:
        address = f"{STORAGE}/{name}?alt=media&{TOKEN}"
        self.files[address] = content
        return address

    def mushaf(self, document: str, **changes) -> dict:
        fields = {
            "fieldName": f"mushaf_{document}",
            "name_referance": f"مصحف {document}",
            "description": "وصف",
            "language": "ar",
            "previewImage": self.file(f"{document}.png", PNG),
            "attachmentLocation": self.file(f"{document}.pdf", b"%PDF-" + document.encode()),
            "sorahToPageNumbers": {f"quranSorahName{number}": number * 5 for number in range(1, 115)},
            "juz2ToPageNumbers": {str(number): number * 20 for number in range(1, 31)},
            "addedPagesAttachmentLocation": "",
            **changes,
        }
        self.prints[document] = {key: value for key, value in fields.items() if value != "absent"}
        return self.prints[document]


@pytest.fixture
def internet(monkeypatch: pytest.MonkeyPatch) -> Internet:
    stand_in = Internet()
    stand_in.versions = {
        platform: {"latestVersion": "2.1.0", "minSupportedVersion": "2.0.0"} for platform in ("ios", "android")
    }
    monkeypatch.setattr(firebase, "handlers", lambda: [firebase.OnlyHttps(), stand_in])
    monkeypatch.setattr(firebase, "PAUSE", 0)
    monkeypatch.setattr(settings, "firebase_project", "stand-in")
    return stand_in


@pytest.fixture
def run(capsys: pytest.CaptureFixture):
    def command(name: str) -> tuple[int, list[str]]:
        capsys.readouterr()
        code = main([name])
        output = capsys.readouterr().out
        assert TOKEN not in output and "firebasestorage" not in output  # an address can hold a key to the file
        return code, output.splitlines()

    return command


def copies(admin: TestClient) -> dict[str, dict]:
    return {copy["id"]: copy for copy in admin.get(ADMIN).json()["mushafs"]}


def everything() -> tuple:
    """All that the server holds: what a command that changes nothing leaves as it was."""
    tables = ("mushafs", "files", "app_settings")
    with connect() as db:
        rows = [sorted(str(dict(row)) for row in db.execute(f"SELECT * FROM {table}").fetchall()) for table in tables]
    folder = settings.files_path
    on_disk = {file.name: file.read_bytes() for file in folder.glob("*")} if folder.is_dir() else {}
    return rows, on_disk


def two_and_a_hidden_one(internet: Internet) -> None:
    internet.mushaf("b")
    internet.mushaf("a")
    internet.mushaf("c", hidden=True)


# The import


def test_the_first_import_takes_over_what_2_1_0_shows(
    internet: Internet, run, client: TestClient, admin: TestClient
) -> None:
    two_and_a_hidden_one(internet)
    code, output = run("import")
    assert code == 0, output
    assert output[0] == "Environment: development"
    assert "version/ios: imported (latest 2.1.0, minimum 2.0.0)" in output
    assert {"mushaf_a: imported, published", "mushaf_c: imported, hidden"} <= set(output)
    assert output[-1] == "Import finished. Copies added: 3."

    android = client.get("/v1/app-settings/android").json()
    assert android["min_supported_version"] == "2.0.0"
    assert android["corrects_prayer_times"] is False
    public = client.get("/v1/mushafs").json()
    assert [mushaf["id"] for mushaf in public["mushafs"]] == ["mushaf_a", "mushaf_b"]
    assert public["withdrawn"] == []
    first = public["mushafs"][0]
    assert (first["name"], first["description"], first["language"]) == ("مصحف a", "وصف", "ar")
    assert first["sorah_to_page_numbers"] == internet.prints["a"]["sorahToPageNumbers"]
    assert first["juz_to_page_numbers"] == internet.prints["a"]["juz2ToPageNumbers"]
    assert client.get(first["pdf"]["url"]).content == b"%PDF-a"
    assert client.get(first["preview_url"]).content == PNG
    assert first["pdf"]["sha256"] == hashlib.sha256(b"%PDF-a").hexdigest()

    saved = copies(admin)
    assert [(copy["position"], copy["state"]) for copy in saved.values()] == [
        (1, "published"),
        (2, "published"),
        (3, "hidden"),
    ]
    for copy in saved.values():
        assert (copy["revision"], copy["review"]) == (1, None)
        assert copy["published_at"] is not None


def test_only_the_two_collections_are_read_and_without_a_key(internet: Internet, run) -> None:
    two_and_a_hidden_one(internet)
    run("import")
    for request in internet.asked:
        assert request.full_url.startswith((f"{FIRESTORE}/quran_prints?", f"{FIRESTORE}/version/", STORAGE))
        assert not request.has_header("Authorization") and "key=" not in request.full_url
        assert request.get_method() == "GET"


def test_every_page_of_the_list_is_read(internet: Internet, run, admin: TestClient) -> None:
    internet.page_size = 2
    for document in "abcde":
        internet.mushaf(document)
    assert run("import")[0] == 0
    assert [copy["position"] for copy in copies(admin).values()] == [1, 2, 3, 4, 5]


@pytest.mark.parametrize(
    "changes, description, has_preview",
    [
        ({"description": "absent"}, "", True),
        ({"description": "   "}, "", True),
        ({"description": None}, "", True),
        ({"previewImage": "absent"}, "وصف", False),
        ({"previewImage": ""}, "وصف", False),
    ],
)
def test_what_may_be_missing(internet: Internet, run, admin: TestClient, changes, description, has_preview) -> None:
    internet.mushaf("a", **changes)
    assert run("import")[0] == 0
    copy = copies(admin)["mushaf_a"]
    assert copy["description"] == description
    assert (copy["preview_url"] is not None) == has_preview


def test_running_it_again_adds_only_what_is_new_and_hidden(
    internet: Internet, run, client: TestClient, admin: TestClient
) -> None:
    two_and_a_hidden_one(internet)
    run("import")
    before = copies(admin)
    internet.prints["a"]["name_referance"] = "another name"
    internet.versions["ios"]["latestVersion"] = "2.2.0"
    internet.mushaf("d")
    internet.asked.clear()

    code, output = run("import")
    assert code == 0, output
    assert "mushaf_a: already on the server, left as it is" in output
    assert "version/ios: already filled in on the server, left as it is" in output
    assert "mushaf_d: imported, hidden" in output
    after = copies(admin)
    assert {name: after[name] for name in before} == before
    assert after["mushaf_d"]["state"] == "hidden" and after["mushaf_d"]["position"] == 4
    assert client.get("/v1/app-settings/ios").json()["latest_version"] == "2.1.0"
    downloaded = [request.full_url for request in internet.asked if request.full_url.startswith(STORAGE)]
    assert len(downloaded) == 2 and all("/d." in address for address in downloaded)


def test_a_server_that_already_has_a_copy_shows_nothing_new(
    internet: Internet, run, client: TestClient, admin: TestClient
) -> None:
    internet.mushaf("a")
    run("import")
    internet.mushaf("b")
    run("import")
    assert [mushaf["id"] for mushaf in client.get("/v1/mushafs").json()["mushafs"]] == ["mushaf_a"]


def test_the_document_tells_the_message_for_a_wrong_hidden(internet: Internet, run) -> None:
    internet.mushaf("a", hidden="true")
    _, output = run("import")
    documented = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    assert output[-1].replace("quran_prints/a", "quran_prints/<document>") in documented


@pytest.mark.parametrize(
    "hidden, found",
    [("true", 'text "true"'), (1, "number 1"), (None, "an empty value"), ({"a": 1}, "another kind of value")],
)
def test_a_hidden_that_is_not_true_or_false_saves_nothing(internet: Internet, run, hidden, found: str) -> None:
    internet.mushaf("a")
    internet.mushaf("b", hidden=hidden)
    before = everything()
    code, output = run("import")
    assert code == 1
    assert output[1:] == [
        f'Import failed: quran_prints/b: "hidden" must be true or false, found {found}. Nothing was saved.'
    ]
    assert everything() == before


def test_one_fieldname_twice_saves_nothing(internet: Internet, run) -> None:
    internet.mushaf("a")
    internet.mushaf("b", fieldName="mushaf_a")
    before = everything()
    code, output = run("import")
    assert code == 1
    assert output[1:] == [
        'Import failed: quran_prints/a and quran_prints/b: the same "fieldName" "mushaf_a". Nothing was saved.'
    ]
    assert everything() == before


PAGES = {f"quranSorahName{number}": number for number in range(1, 115)}
JUZ = {str(number): number for number in range(1, 31)}
BROKEN = {
    "no fieldName": ({"fieldName": "absent"}, '"fieldName" is missing'),
    "a path as id": ({"fieldName": "../x"}, "does not fit the rule for ids"),
    "a space in the id": ({"fieldName": "my mushaf"}, "does not fit the rule for ids"),
    "no name": ({"name_referance": ""}, '"name_referance" is missing'),
    "a number as name": ({"name_referance": 5}, '"name_referance" is missing'),
    "only spaces": ({"name_referance": "  "}, '"name_referance": Text'),
    "a long name": ({"name_referance": "x" * 101}, '"name_referance" is longer than 100'),
    "a long description": ({"description": "x" * 501}, '"description" is longer than 500'),
    "a number as description": ({"description": 5}, '"description" is not text'),
    "a zero character": ({"name_referance": "a\x00b"}, '"name_referance": Text'),
    "another language": ({"language": "fr"}, '"language": ar or en'),
    "no language": ({"language": "absent"}, '"language" is missing'),
    "no pages": ({"sorahToPageNumbers": "absent"}, '"sorahToPageNumbers" is missing'),
    "a page as text": ({"juz2ToPageNumbers": {**JUZ, "1": "1"}}, "not a whole number"),
    "a page as 1.0": ({"juz2ToPageNumbers": {**JUZ, "1": 1.0}}, "not a whole number"),
    "page zero": ({"juz2ToPageNumbers": {**JUZ, "1": 0}}, '"juz2ToPageNumbers": Pages from 1 up'),
    "pages go back": ({"sorahToPageNumbers": {**PAGES, "quranSorahName114": 2}}, "never going backwards"),
    "a sorah missing": ({"sorahToPageNumbers": JUZ}, '"sorahToPageNumbers": Exactly the keys'),
    "no PDF address": ({"attachmentLocation": "absent"}, '"attachmentLocation" is missing'),
    "a PDF over http": ({"attachmentLocation": "http://example.org/a.pdf"}, "the PDF: the address is not https"),
    "a local file": ({"attachmentLocation": "file:///etc/hosts"}, "the PDF: the address is not https"),
    "no address at all": ({"attachmentLocation": "https://"}, "the PDF: "),
    "a PDF that is gone": ({"attachmentLocation": f"{STORAGE}/gone.pdf"}, "the PDF: the web server answered 404"),
    "a preview over http": ({"previewImage": "http://example.org/a.png"}, "the preview: the address is not https"),
    "a preview that is gone": ({"previewImage": f"{STORAGE}/gone.png"}, "the preview: the web server answered 404"),
    "a number as preview": ({"previewImage": 5}, '"previewImage" is not text'),
}


@pytest.mark.parametrize("hidden", [False, True], ids=["visible", "hidden"])
@pytest.mark.parametrize("changes, why", BROKEN.values(), ids=list(BROKEN))
def test_a_broken_document_is_named_and_the_others_are_saved(
    internet: Internet, run, admin: TestClient, changes: dict, why: str, hidden: bool
) -> None:
    internet.mushaf("a")
    internet.mushaf("b", hidden=hidden, **changes)
    code, output = run("import")
    [line] = [line for line in output if line.startswith("quran_prints/b: ")]
    assert why in line, line
    assert line.endswith("It is hidden: skipped." if hidden else "Not imported.")
    assert code == (0 if hidden else 1)
    assert list(copies(admin)) == ["mushaf_a"]


@pytest.mark.parametrize(
    "content, preview, why",
    [
        (b"<html>not found</html>", PNG, "the PDF: the content is not application/pdf"),
        (b"", PNG, "the PDF: the content is not application/pdf"),
        (b"%PDF-a", b"%PDF-a pdf as picture", "the preview: the content is not image/jpeg"),
        (b"%PDF-" + b"x" * 1024 * 1024, PNG, "the PDF: The file is larger than 1 MB (ISLAMMOB_MAX_UPLOAD_MB)"),
    ],
)
def test_a_wrong_or_large_file_is_not_saved(
    internet: Internet, run, admin: TestClient, content: bytes, preview: bytes, why: str
) -> None:
    internet.mushaf(
        "a", attachmentLocation=internet.file("x.pdf", content), previewImage=internet.file("x.png", preview)
    )
    code, output = run("import")
    assert code == 1
    assert any(why in line for line in output), output
    assert copies(admin) == {}
    assert not [file for file in settings.files_path.glob(".upload-*")]


@pytest.mark.parametrize("fault", ["down", "cut off", "cut off in pieces", 503, 429])
def test_a_passing_fault_is_tried_again(internet: Internet, run, client: TestClient, fault) -> None:
    fields = internet.mushaf("a")
    internet.faults[fields["attachmentLocation"]] = [fault, fault]
    internet.faults[FIRESTORE] = [fault]
    code, output = run("import")
    assert code == 0, output
    [mushaf] = client.get("/v1/mushafs").json()["mushafs"]
    assert client.get(mushaf["pdf"]["url"]).content == b"%PDF-a"


def test_a_certificate_that_cannot_be_checked_is_said_plainly(internet: Internet, run) -> None:
    internet.mushaf("a")
    internet.faults[FIRESTORE] = ["bad certificate"]
    code, output = run("import")
    assert code == 1 and "cannot check the web server's certificate" in output[-1]
    assert len(internet.asked) == 1  # trying again would not help


@pytest.mark.parametrize("fault", ["down", "cut off", "cut off in pieces"])
def test_a_file_that_never_arrives_whole_is_not_saved(internet: Internet, run, admin: TestClient, fault: str) -> None:
    fields = internet.mushaf("a")
    internet.faults[fields["attachmentLocation"]] = [fault] * 5
    code, output = run("import")
    assert code == 1
    assert any("the PDF: " in line for line in output)
    assert copies(admin) == {}
    assert len([r for r in internet.asked if r.full_url == fields["attachmentLocation"]]) == firebase.TRIES
    assert not [file for file in settings.files_path.glob(".upload-*")]


def test_a_redirect_is_followed_only_within_https(internet: Internet, run, admin: TestClient) -> None:
    fields = internet.mushaf("a")
    other = internet.file("moved.pdf", b"%PDF-moved")
    internet.faults[fields["attachmentLocation"]] = [other]
    assert run("import")[0] == 0
    assert copies(admin)["mushaf_a"]["pdf"]["sha256"] == hashlib.sha256(b"%PDF-moved").hexdigest()

    fields = internet.mushaf("b")
    internet.faults[fields["attachmentLocation"]] = ["http://example.org/b.pdf"]  # http_open would fail the test
    code, output = run("import")
    assert code == 1 and any("the address is not https" in line for line in output)


@pytest.mark.parametrize("fault", [403, 404, "down"])
def test_when_firebase_cannot_be_read_nothing_is_saved(internet: Internet, run, fault) -> None:
    two_and_a_hidden_one(internet)
    internet.faults[FIRESTORE] = [fault] * 5
    before = everything()
    code, output = run("import")
    assert code == 1
    assert output[-1].startswith("Import failed: cannot read Firebase: ") and output[-1].endswith("Nothing was saved.")
    assert everything() == before


def test_a_version_that_cannot_be_read_saves_nothing(internet: Internet, run) -> None:
    internet.mushaf("a")
    internet.faults[f"{FIRESTORE}/version/"] = [403]
    before = everything()
    assert run("import")[0] == 1
    assert everything() == before


def test_an_empty_list_saves_nothing(internet: Internet, run) -> None:
    before = everything()
    code, output = run("import")
    assert code == 1 and "quran_prints is empty" in output[-1]
    assert everything() == before


@pytest.mark.parametrize(
    "fields",
    [
        None,
        {"latestVersion": "2.1.0"},
        {"latestVersion": "3.0", "minSupportedVersion": "2.1.0"},
        {"latestVersion": "2.0.0", "minSupportedVersion": "2.1.0"},
        {"latestVersion": 210, "minSupportedVersion": "2.0.0"},
    ],
)
def test_a_version_that_is_not_valid_is_named_and_left_out(
    internet: Internet, run, client: TestClient, fields
) -> None:
    internet.mushaf("a")
    if fields is None:
        del internet.versions["ios"]
    else:
        internet.versions["ios"] = fields
    code, output = run("import")
    assert code == 0, output
    assert any(line.startswith("version/ios: ") and line.endswith("Not imported.") for line in output)
    assert client.get("/v1/app-settings/ios").status_code == 404
    assert client.get("/v1/app-settings/android").status_code == 200
    assert run("compare") == (0, ["Environment: development", "Compare passed: 1 copies."])


# The comparison


def imported(internet: Internet, run) -> None:
    two_and_a_hidden_one(internet)
    assert run("import")[0] == 0


def test_after_an_import_the_comparison_passes_and_changes_nothing(internet: Internet, run) -> None:
    imported(internet, run)
    before = everything()
    assert run("compare") == (0, ["Environment: development", "Compare passed: 3 copies."])
    assert everything() == before


def fails(run, *lines: str) -> None:
    code, output = run("compare")
    assert code == 1
    assert output == ["Environment: development", *lines, "Compare failed."]


def test_every_difference_in_the_texts_and_pages(internet: Internet, run) -> None:
    imported(internet, run)
    fields = internet.prints["a"]
    fields.update(name_referance="اسم آخر", description="x", language="en")
    fields["sorahToPageNumbers"]["quranSorahName2"] = 11
    fields["juz2ToPageNumbers"]["30"] = 601
    fails(
        run,
        'mushaf_a: name differs (Firebase "اسم آخر", server "مصحف a")',
        'mushaf_a: description differs (Firebase "x", server "وصف")',
        'mushaf_a: language differs (Firebase "en", server "ar")',
        "mushaf_a: sorah_to_page_numbers quranSorahName2 differs (Firebase 11, server 10)",
        "mushaf_a: juz_to_page_numbers 30 differs (Firebase 601, server 600)",
    )


@pytest.mark.parametrize("what, content", [("PDF", b"%PDF-changed"), ("preview", b"\x89PNG\r\n\x1a\nother")])
def test_a_changed_file_in_firebase_is_found(internet: Internet, run, what: str, content: bytes) -> None:
    imported(internet, run)
    key = "attachmentLocation" if what == "PDF" else "previewImage"
    internet.files[internet.prints["a"][key]] = content
    before = everything()
    code, output = run("compare")
    assert code == 1
    assert f"mushaf_a: the {what} differs (another SHA-256)" in output
    assert everything() == before  # the new file is not kept


@pytest.mark.parametrize("damage", ["changed", "removed"])
def test_a_damaged_file_on_the_server_is_found(internet: Internet, run, damage: str) -> None:
    imported(internet, run)
    saved = settings.files_path / f"{hashlib.sha256(b'%PDF-a').hexdigest()}.pdf"
    if damage == "changed":
        saved.write_bytes(b"%PDF-z")  # the same size
    else:
        saved.unlink()
    fails(run, "mushaf_a: the PDF is missing or damaged on the server")


def test_a_preview_on_one_side_only(internet: Internet, run) -> None:
    internet.mushaf("a")
    internet.mushaf("b", previewImage="")
    assert run("import")[0] == 0
    internet.prints["b"]["previewImage"] = internet.prints["a"]["previewImage"]
    internet.prints["a"]["previewImage"] = ""
    fails(
        run,
        "mushaf_a: the server has a preview, Firebase has none",
        "mushaf_b: Firebase has a preview, the server has none",
    )


def test_hidden_on_one_side_only(internet: Internet, run) -> None:
    imported(internet, run)
    internet.prints["a"]["hidden"] = True
    internet.prints["c"]["hidden"] = False
    fails(
        run,
        "mushaf_a: hidden in Firebase, but published on the server",
        "mushaf_c: shown in Firebase, but hidden on the server",
    )


def test_copies_on_one_side_only(internet: Internet, run) -> None:
    imported(internet, run)
    del internet.prints["a"], internet.prints["c"]
    internet.mushaf("d")
    internet.mushaf("e", hidden=True)
    # c is hidden on the server: that it is not in Firebase is no difference.
    fails(
        run,
        "mushaf_d: not on the server",
        "mushaf_e: not on the server",
        "mushaf_a: published on the server, not in Firebase",
    )


def test_a_hidden_document_the_import_skipped_is_left_out(internet: Internet, run) -> None:
    internet.mushaf("a")
    internet.mushaf("b", hidden=True, language="fr")
    internet.mushaf("c", hidden=True, attachmentLocation=f"{STORAGE}/gone.pdf")
    assert run("import")[0] == 0
    assert run("compare") == (0, ["Environment: development", "Compare passed: 1 copies."])

    internet.prints["b"]["hidden"] = False  # shown now: the server lacks it
    fails(run, "mushaf_b: not on the server")


def test_a_withdrawn_copy_only_has_to_be_hidden_in_firebase(internet: Internet, run, admin: TestClient) -> None:
    imported(internet, run)
    request = {"revision": 1, "confirm_id": "mushaf_a", "replaced_by": None, "replacement_coming": True}
    assert admin.post(f"{ADMIN}/mushaf_a/withdraw", json=request).status_code == 200

    fails(run, "mushaf_a: withdrawn on the server, but not hidden in Firebase")
    internet.prints["a"].update(hidden=True, language="fr", attachmentLocation="")
    assert run("compare")[0] == 0


def test_a_later_import_differs_until_it_is_published(internet: Internet, run, admin: TestClient) -> None:
    imported(internet, run)
    internet.mushaf("d")
    run("import")
    fails(run, "mushaf_d: shown in Firebase, but hidden on the server")
    review = {"revision": 1, "result": "passed", "date": clock.utc_now().date().isoformat()}
    assert admin.post(f"{ADMIN}/mushaf_d/review", json=review).status_code == 200
    assert admin.post(f"{ADMIN}/mushaf_d/publish", json={"revision": 2}).status_code == 200
    assert run("compare") == (0, ["Environment: development", "Compare passed: 4 copies."])


def test_the_versions_are_compared(internet: Internet, run) -> None:
    imported(internet, run)
    internet.versions["ios"]["minSupportedVersion"] = "2.1.0"
    del internet.versions["android"]
    fails(
        run,
        "version/ios: min_supported_version differs (Firebase 2.1.0, server 2.0.0)",
        "version/android: filled in on the server, but missing or not valid in Firebase",
    )


def test_a_document_or_file_that_cannot_be_read_fails(internet: Internet, run) -> None:
    imported(internet, run)
    internet.prints["a"]["language"] = 5
    del internet.files[internet.prints["b"]["attachmentLocation"]]
    fails(
        run,
        'mushaf_a: cannot be read in Firebase: "language" is missing, empty or not text',
        "mushaf_b: cannot be read in Firebase: the PDF: the web server answered 404",
    )


def test_a_wrong_hidden_or_a_fieldname_twice_fails(internet: Internet, run) -> None:
    imported(internet, run)
    internet.prints["c"]["hidden"] = "true"
    internet.mushaf("d", fieldName="mushaf_a", hidden=True, previewImage=internet.prints["a"]["previewImage"])
    code, output = run("compare")
    assert code == 1
    assert 'quran_prints/c: "hidden" must be true or false, found text "true"' in output
    assert 'quran_prints/a and quran_prints/d: the same "fieldName" "mushaf_a"' in output


def test_an_empty_list_or_no_answer_fails(internet: Internet, run) -> None:
    imported(internet, run)
    internet.prints.clear()
    code, output = run("compare")
    assert code == 1 and "quran_prints: the Firebase list is empty" in output

    internet.faults[FIRESTORE] = ["down"] * 5
    fails(run, "Firebase: cannot be read: no connection, or it broke (URLError)")


def test_the_comparison_makes_no_tables(
    internet: Internet, run, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    internet.mushaf("a")
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path}/new.db")
    code, output = run("compare")
    assert code == 1 and output[-1].startswith("Cannot use the database.")
    with connect() as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []


# The commands


@pytest.mark.parametrize("command", ["import", "compare"])
def test_without_a_project_name_nothing_is_asked(command: str, run, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(moving, "_read_firebase", lambda: pytest.fail("Firebase was asked"))
    code, output = run(command)
    assert code == 1 and "ISLAMMOB_FIREBASE_PROJECT" in output[0]


@pytest.mark.parametrize("command", ["import", "compare"])
def test_the_script_knows_the_command(command: str, database: str) -> None:
    environment = {**os.environ, "ISLAMMOB_DATABASE_URL": database, "ISLAMMOB_FIREBASE_PROJECT": ""}
    done = subprocess.run(
        ["./scripts.sh", command], cwd=ROOT, env=environment, timeout=60, capture_output=True, text=True
    )
    assert done.returncode == 1
    assert done.stdout.startswith("Set ISLAMMOB_FIREBASE_PROJECT")


@pytest.mark.parametrize("project", ["a/b", "a?key=1", "../x", "A project"])
def test_a_project_name_cannot_change_the_address(project: str) -> None:
    with pytest.raises(ValueError):
        Settings(_env_file=None, firebase_project=project)
