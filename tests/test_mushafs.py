"""The Quran copies: nothing unreviewed reaches phones, a published copy never changes, a withdrawal stays."""

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import clock, mushafs
from app.db import connect, migrate

DOC = (Path(__file__).parent.parent / "docs" / "api.md").read_text(encoding="utf-8")
ADMIN = "/v1/admin/mushafs"
TODAY = clock.utc_now().date().isoformat()


def upload(admin: TestClient, content: bytes, content_type: str = "application/pdf") -> str:
    answer = admin.post("/v1/admin/files", content=content, headers={"Content-Type": content_type})
    assert answer.status_code in (200, 201), answer.text
    return answer.json()["name"]


def pdf(admin: TestClient, text: str = "one") -> str:
    return upload(admin, b"%PDF-" + text.encode())


def png(admin: TestClient) -> str:
    return upload(admin, b"\x89PNG\r\n\x1a\npicture", "image/png")


def body(admin: TestClient, text: str = "one", **changes) -> dict:
    return {
        "name": "Example Mushaf",
        "description": "Short description",
        "language": "ar",
        "preview_file": png(admin),
        "pdf_file": pdf(admin, text),
        "sorah_to_page_numbers": {f"quranSorahName{number}": number * 5 for number in range(1, 115)},
        "juz_to_page_numbers": {str(number): number * 20 for number in range(1, 31)},
        "position": 1,
        **changes,
    }


def save(admin: TestClient, id: str, content: dict):
    return admin.put(f"{ADMIN}/{id}", json=content)


def copy_of(admin: TestClient, id: str) -> dict:
    return {copy["id"]: copy for copy in admin.get(ADMIN).json()["mushafs"]}[id]


def review(admin: TestClient, id: str, result: str = "passed", **changes):
    request = {"revision": copy_of(admin, id)["revision"], "result": result, "date": TODAY, **changes}
    return admin.post(f"{ADMIN}/{id}/review", json=request)


def publish(admin: TestClient, id: str, **more):
    return admin.post(f"{ADMIN}/{id}/publish", json={"revision": copy_of(admin, id)["revision"], **more})


def hide(admin: TestClient, id: str):
    return admin.post(f"{ADMIN}/{id}/hide")


def withdraw(admin: TestClient, id: str, replaced_by: str | None = None, coming: bool = True, **changes):
    request = {
        "revision": copy_of(admin, id)["revision"],
        "confirm_id": id,
        "replaced_by": replaced_by,
        "replacement_coming": coming,
        **changes,
    }
    return admin.post(f"{ADMIN}/{id}/withdraw", json=request)


def published(admin: TestClient, id: str, text: str | None = None, **changes) -> dict:
    assert save(admin, id, body(admin, text or id, **changes)).status_code == 201
    assert review(admin, id).status_code == 200
    answer = publish(admin, id)
    assert answer.status_code == 200, answer.text
    return answer.json()


def phone(client: TestClient) -> dict:
    answer = client.get("/v1/mushafs")
    assert answer.status_code == 200 and answer.headers["Cache-Control"] == "no-store"
    return answer.json()


def listed(client: TestClient) -> list[str]:
    return [mushaf["id"] for mushaf in phone(client)["mushafs"]]


def instead_of(client: TestClient) -> dict:
    return {gone["id"]: (gone["replaced_by"], gone["replacement_coming"]) for gone in phone(client)["withdrawn"]}


def imported(admin: TestClient, id: str, hidden: bool = False, **changes) -> None:
    """A copy as the import leaves it: published or hidden, never reviewed, perhaps without texts."""
    content = body(admin, id, **changes)
    for field in mushafs.PAGE_LISTS:
        content[field] = json.dumps(content[field])
    content.update(id=id, hidden=hidden, revision=1, published_at=clock.stamp(clock.utc_now()))
    content["updated_at"] = content["published_at"]
    with connect() as db:
        columns, places = ", ".join(content), ", ".join(f":{column}" for column in content)
        db.execute(f"INSERT INTO mushafs ({columns}) VALUES ({places})", **content)


def test_nothing_to_show(client: TestClient, admin: TestClient) -> None:
    assert phone(client) == {"mushafs": [], "withdrawn": []}
    assert admin.get(ADMIN).json() == {"mushafs": []}


def test_from_upload_to_the_phone(client: TestClient, admin: TestClient) -> None:
    content = body(admin)
    created = save(admin, "example_mushaf", content)
    assert created.status_code == 201, created.text
    draft = created.json()
    assert (draft["state"], draft["hidden"], draft["revision"], draft["review"]) == ("draft", True, 1, None)
    assert draft["published_at"] is None and listed(client) == []

    checked = review(admin, "example_mushaf", note="all pages").json()
    assert (checked["state"], checked["revision"]) == ("checked", 2)
    assert checked["review"] == {"result": "passed", "date": TODAY, "note": "all pages"}
    assert listed(client) == []

    shown = publish(admin, "example_mushaf").json()
    assert (shown["state"], shown["hidden"], shown["revision"]) == ("published", False, 3)
    assert shown["published_at"].endswith("Z")

    [mushaf] = phone(client)["mushafs"]
    sha256 = content["pdf_file"].removesuffix(".pdf")
    assert mushaf == {
        "id": "example_mushaf",
        "name": "Example Mushaf",
        "description": "Short description",
        "language": "ar",
        "riwayah": None,
        "preview_url": f"http://localhost:8000/v1/files/{content['preview_file']}",
        "pdf": {
            "url": f"http://localhost:8000/v1/files/{content['pdf_file']}",
            "size_bytes": 8,
            "sha256": sha256,
        },
        "sorah_to_page_numbers": content["sorah_to_page_numbers"],
        "juz_to_page_numbers": content["juz_to_page_numbers"],
    }
    assert list(mushaf["juz_to_page_numbers"]) == [str(number) for number in range(1, 31)]
    assert client.get(mushaf["pdf"]["url"]).content == b"%PDF-one"


def test_the_answers_have_the_fields_of_the_document(client: TestClient, admin: TestClient) -> None:
    published(admin, "example_mushaf")
    published(admin, "old_mushaf")
    withdraw(admin, "old_mushaf", "example_mushaf")
    examples = [json.loads(text) for text in re.findall(r"^```json\n(.*?)^```", DOC, re.MULTILINE | re.DOTALL)]
    [public] = [example for example in examples if "withdrawn" in example]
    copy = next(example for example in examples if example.get("state") == "checked")

    answer = phone(client)
    assert answer.keys() == public.keys()
    assert answer["mushafs"][0].keys() == public["mushafs"][0].keys()
    assert answer["mushafs"][0]["pdf"].keys() == public["mushafs"][0]["pdf"].keys()
    assert answer["withdrawn"][0].keys() == public["withdrawn"][0].keys()
    saved = copy_of(admin, "example_mushaf")
    assert saved.keys() == copy.keys() and saved["review"].keys() == copy["review"].keys()


def test_every_listed_copy_passes_the_phones_rule(client: TestClient, admin: TestClient) -> None:
    """docs/api.md, "What counts as a list": one bad entry and the phone refuses the whole list."""
    published(admin, "example_mushaf")
    imported(admin, "Madinah.v2", description="", preview_file=None)  # the barest copy there can be
    copies = phone(client)["mushafs"]
    assert len(copies) == 2
    for copy in copies:
        assert all(isinstance(copy[field], str) for field in ("name", "description", "language")), copy["id"]
        assert copy["preview_url"] is None or isinstance(copy["preview_url"], str), copy["id"]
        for field, keys in mushafs.PAGE_LISTS.items():
            assert list(copy[field]) == keys, copy["id"]
            assert all(type(page) is int and page >= 1 for page in copy[field].values()), copy["id"]


def test_mushafs_come_in_the_order_of_position_then_id(client: TestClient, admin: TestClient) -> None:
    for id, position in (("ccc", 1), ("bbb", 2), ("aaa", 2)):
        published(admin, id, position=position)
    assert listed(client) == ["ccc", "aaa", "bbb"]
    assert [copy["id"] for copy in admin.get(ADMIN).json()["mushafs"]] == ["ccc", "aaa", "bbb"]


@pytest.mark.parametrize("result", [None, "failed"])
def test_nothing_is_published_without_a_passed_review(client: TestClient, admin: TestClient, result) -> None:
    save(admin, "abc", body(admin))
    if result:
        assert review(admin, "abc", result).json()["state"] == "draft"
    assert publish(admin, "abc").status_code == 409
    assert listed(client) == [] and copy_of(admin, "abc")["published_at"] is None


def test_a_failed_review_takes_back_a_passed_one(admin: TestClient) -> None:
    save(admin, "abc", body(admin))
    review(admin, "abc")
    assert review(admin, "abc", "failed").json()["state"] == "draft"
    assert publish(admin, "abc").status_code == 409


@pytest.mark.parametrize(
    "field, value",
    [
        ("name", "Another"),
        ("description", "Another"),
        ("language", "en"),
        ("pdf_file", "another"),
        ("juz_to_page_numbers", {str(number): number for number in range(1, 31)}),
    ],
)
def test_a_change_to_a_checked_copy_needs_a_new_review(admin: TestClient, field: str, value) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    content[field] = pdf(admin, "two") if field == "pdf_file" else value
    changed = save(admin, "abc", content)
    assert changed.status_code == 200
    assert (changed.json()["state"], changed.json()["review"], changed.json()["revision"]) == ("draft", None, 3)
    assert publish(admin, "abc").status_code == 409


def test_the_position_alone_keeps_the_review_and_saving_the_same_changes_nothing(admin: TestClient) -> None:
    content = body(admin)
    save(admin, "abc", content)
    before = review(admin, "abc").json()
    same = save(admin, "abc", content)
    assert same.status_code == 200 and same.json() == before

    moved = save(admin, "abc", {**content, "position": 7}).json()
    assert (moved["state"], moved["position"], moved["revision"]) == ("checked", 7, 3)


@pytest.mark.parametrize("state", ["published", "hidden", "withdrawn"])
def test_a_published_copy_is_never_changed_or_deleted(client: TestClient, admin: TestClient, state: str) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    publish(admin, "abc")
    if state == "hidden":
        hide(admin, "abc")
    if state == "withdrawn":
        withdraw(admin, "abc")
    before = copy_of(admin, "abc")

    for change in ({"name": "Another"}, {"pdf_file": pdf(admin, "two")}, {"preview_file": None}):
        assert save(admin, "abc", {**content, **change}).status_code in (409, 422), change
    assert save(admin, "abc", {**content, "name": "Another", "position": 9}).status_code == 409
    assert copy_of(admin, "abc") == before
    assert admin.delete(f"{ADMIN}/abc").status_code == 409

    moved = save(admin, "abc", {**content, "position": 9})
    assert moved.status_code == 200
    assert moved.json() == {**before, "position": 9, "revision": before["revision"] + 1,
                            "updated_at": moved.json()["updated_at"]}


HAFS, WARSH = "رواية حفص عن عاصم", "رواية ورش عن نافع"


def test_the_riwayah_reaches_the_phone_as_entered_and_is_never_guessed(client: TestClient, admin: TestClient) -> None:
    published(admin, "without", name=HAFS)  # a name that says it is not taken for the field
    published(admin, "with_it", riwayah=WARSH, position=2)
    assert [mushaf["riwayah"] for mushaf in phone(client)["mushafs"]] == [None, WARSH]
    assert [copy_of(admin, id)["riwayah"] for id in ("without", "with_it")] == [None, WARSH]


def test_a_save_without_the_riwayah_keeps_it_and_null_clears_it(admin: TestClient) -> None:
    content = body(admin)  # as the panel sends it today: no riwayah
    save(admin, "abc", {**content, "riwayah": HAFS})
    before = review(admin, "abc").json()
    assert save(admin, "abc", content).json() == before
    moved = save(admin, "abc", {**content, "position": 7}).json()
    assert (moved["riwayah"], moved["state"]) == (HAFS, "checked")

    cleared = save(admin, "abc", {**content, "position": 7, "riwayah": None}).json()
    assert (cleared["riwayah"], cleared["state"], cleared["review"]) == (None, "draft", None)


def test_a_change_of_riwayah_needs_a_new_review(admin: TestClient) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    changed = save(admin, "abc", {**content, "riwayah": HAFS}).json()
    assert (changed["riwayah"], changed["state"], changed["review"]) == (HAFS, "draft", None)
    assert publish(admin, "abc").status_code == 409


def test_the_riwayah_of_a_published_copy_is_entered_hidden_and_reviewed(
    client: TestClient, admin: TestClient
) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    first = publish(admin, "abc").json()

    refused = save(admin, "abc", {**content, "riwayah": HAFS})
    assert refused.status_code == 409 and refused.json() == {"detail": "Hide the copy before changing its riwayah"}
    assert copy_of(admin, "abc") == first

    hide(admin, "abc")
    for riwayah in (WARSH, HAFS):  # a typing mistake can be corrected too
        entered = save(admin, "abc", {**content, "riwayah": riwayah})
        assert entered.status_code == 200, entered.text
        assert (entered.json()["state"], entered.json()["review"], entered.json()["riwayah"]) == (
            "hidden",
            None,
            riwayah,
        )
    assert listed(client) == [] and publish(admin, "abc").status_code == 409

    review(admin, "abc")
    again = publish(admin, "abc").json()
    assert (again["state"], again["published_at"], again["pdf"]) == ("published", first["published_at"], first["pdf"])
    assert [mushaf["riwayah"] for mushaf in phone(client)["mushafs"]] == [HAFS]
    assert save(admin, "abc", content).status_code == 200  # left out: nothing changes
    assert save(admin, "abc", {**content, "riwayah": None}).status_code == 409
    assert copy_of(admin, "abc") == again


def test_a_riwayah_does_not_unlock_the_rest_of_a_hidden_copy(admin: TestClient) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    publish(admin, "abc")
    hide(admin, "abc")
    before = copy_of(admin, "abc")
    for change in ({"name": "Another"}, {"pdf_file": pdf(admin, "two")}):
        assert save(admin, "abc", {**content, **change, "riwayah": HAFS}).status_code == 409, change
    assert copy_of(admin, "abc") == before


def test_the_riwayah_of_a_withdrawn_copy_never_changes(admin: TestClient) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    publish(admin, "abc")
    withdraw(admin, "abc")
    before = copy_of(admin, "abc")
    assert save(admin, "abc", {**content, "riwayah": HAFS}).status_code == 409
    assert copy_of(admin, "abc") == before


def test_an_imported_copy_can_be_given_its_riwayah(client: TestClient, admin: TestClient) -> None:
    imported(admin, "Madinah.v2", description="", preview_file=None)
    hide(admin, "Madinah.v2")
    saved = copy_of(admin, "Madinah.v2")
    assert saved["riwayah"] is None
    content = {field: saved[field] for field in mushafs.CopyContent.model_fields}
    assert save(admin, "Madinah.v2", {**content, "riwayah": HAFS}).status_code == 200
    review(admin, "Madinah.v2")
    assert publish(admin, "Madinah.v2").status_code == 200
    assert [mushaf["riwayah"] for mushaf in phone(client)["mushafs"]] == [HAFS]


def test_copies_saved_before_the_riwayah_get_an_empty_one(client: TestClient, admin: TestClient) -> None:
    file = "003_mushaf_riwayah.sql"
    with connect() as db:  # the database as it was before that file
        db.execute("ALTER TABLE mushafs DROP COLUMN riwayah")
        db.execute("DELETE FROM schema_migrations WHERE name = :name", name=file)
    imported(admin, "Madinah.v2")
    assert migrate() == [file]
    assert [(mushaf["id"], mushaf["riwayah"]) for mushaf in phone(client)["mushafs"]] == [("Madinah.v2", None)]


def test_a_draft_can_be_deleted_and_its_files_stay(client: TestClient, admin: TestClient) -> None:
    content = body(admin)
    save(admin, "abc", content)
    answer = admin.delete(f"{ADMIN}/abc")
    assert answer.status_code == 204 and answer.content == b""
    assert admin.get(ADMIN).json() == {"mushafs": []}
    assert client.get(f"/v1/files/{content['pdf_file']}").status_code == 200
    assert admin.delete(f"{ADMIN}/abc").status_code == 404


@pytest.mark.parametrize("action", ["review", "publish", "withdraw"])
def test_an_old_revision_is_409_and_changes_nothing(admin: TestClient, action: str) -> None:
    if action == "withdraw":
        published(admin, "abc")
    else:
        save(admin, "abc", body(admin))
        review(admin, "abc")
    before = copy_of(admin, "abc")
    old = before["revision"] - 1
    requests = {
        "review": {"revision": old, "result": "failed", "date": TODAY},
        "publish": {"revision": old},
        "withdraw": {"revision": old, "confirm_id": "abc", "replaced_by": None, "replacement_coming": True},
    }
    assert admin.post(f"{ADMIN}/abc/{action}", json=requests[action]).status_code == 409
    assert copy_of(admin, "abc") == before


def test_a_change_made_between_reading_and_writing_is_not_overwritten(admin: TestClient) -> None:
    save(admin, "abc", body(admin))
    with connect() as db:
        read_before = db.one("SELECT * FROM mushafs")
    review(admin, "abc")  # another save arrives in between
    with pytest.raises(Exception) as refused, connect() as db:
        mushafs._change(db, read_before, name="Another")
    assert refused.value.status_code == 409
    assert copy_of(admin, "abc")["name"] == "Example Mushaf"


def test_hide_and_publish_again(client: TestClient, admin: TestClient) -> None:
    first = published(admin, "abc")
    hidden = hide(admin, "abc")
    assert hidden.status_code == 200
    assert (hidden.json()["state"], hidden.json()["revision"]) == ("hidden", first["revision"] + 1)
    assert listed(client) == [] and instead_of(client) == {}
    assert hide(admin, "abc").json() == hidden.json()  # stays as it is
    assert client.get(first["pdf"]["url"]).status_code == 200  # hiding removes no file

    again = publish(admin, "abc").json()
    assert (again["state"], again["published_at"]) == ("published", first["published_at"])
    assert listed(client) == ["abc"]
    assert publish(admin, "abc").json() == again  # already published: nothing changes


def test_only_a_published_copy_can_be_hidden(admin: TestClient) -> None:
    save(admin, "abc", body(admin))
    assert hide(admin, "abc").status_code == 409
    assert hide(admin, "nothing").status_code == 404


def test_a_published_copy_is_not_reviewed_twice_and_a_hidden_one_can_fail(admin: TestClient) -> None:
    published(admin, "abc")
    assert review(admin, "abc", "failed").status_code == 409
    hide(admin, "abc")
    failed = review(admin, "abc", "failed").json()
    assert (failed["state"], failed["review"]["result"]) == ("hidden", "failed")
    assert publish(admin, "abc").status_code == 409


def test_an_imported_copy_takes_its_first_review_while_phones_see_it(client: TestClient, admin: TestClient) -> None:
    imported(admin, "Madinah.v2", description="", preview_file=None)
    [mushaf] = phone(client)["mushafs"]
    assert (mushaf["description"], mushaf["preview_url"]) == ("", None)

    reviewed = review(admin, "Madinah.v2").json()
    assert (reviewed["state"], reviewed["revision"]) == ("published", 2)
    assert listed(client) == ["Madinah.v2"]
    assert review(admin, "Madinah.v2").status_code == 409


def test_a_failed_first_review_hides_an_imported_copy(client: TestClient, admin: TestClient) -> None:
    imported(admin, "Madinah.v2")
    failed = review(admin, "Madinah.v2", "failed").json()
    assert (failed["state"], failed["hidden"]) == ("hidden", True)
    assert listed(client) == []
    assert publish(admin, "Madinah.v2").status_code == 409


def test_an_imported_hidden_copy_needs_a_review_before_it_is_shown(client: TestClient, admin: TestClient) -> None:
    imported(admin, "Madinah.v2", hidden=True)
    assert publish(admin, "Madinah.v2").status_code == 409
    review(admin, "Madinah.v2")
    assert publish(admin, "Madinah.v2").status_code == 200
    assert listed(client) == ["Madinah.v2"]


def test_the_position_of_an_imported_copy_without_texts_can_change(admin: TestClient) -> None:
    imported(admin, "Madinah.v2", description="", preview_file=None, name="x" * 300)
    saved = copy_of(admin, "Madinah.v2")
    content = {field: saved[field] for field in mushafs.CopyContent.model_fields}
    moved = save(admin, "Madinah.v2", {**content, "position": 3})
    assert moved.status_code == 200 and moved.json()["position"] == 3


def test_a_withdrawn_copy_leaves_the_list_for_good(client: TestClient, admin: TestClient) -> None:
    old = published(admin, "old_mushaf")
    new = published(admin, "new_mushaf")
    answer = withdraw(admin, "old_mushaf", "new_mushaf")
    assert answer.status_code == 200, answer.text
    gone = answer.json()
    assert (gone["state"], gone["hidden"], gone["revision"]) == ("withdrawn", True, old["revision"] + 1)
    assert (gone["replaced_by"], gone["replacement_coming"]) == ("new_mushaf", True)
    assert listed(client) == ["new_mushaf"]
    assert instead_of(client) == {"old_mushaf": ("new_mushaf", True)}
    assert client.get(old["pdf"]["url"]).status_code == 404  # only the withdrawn copy used it
    assert client.get(old["preview_url"]).status_code == 200  # the other copy uses it too
    assert client.get(new["pdf"]["url"]).status_code == 200

    assert review(admin, "old_mushaf").status_code == 409
    assert publish(admin, "old_mushaf").status_code == 409
    assert hide(admin, "old_mushaf").json() == gone
    assert instead_of(client) == {"old_mushaf": ("new_mushaf", True)}


def test_what_comes_instead_can_change_later(client: TestClient, admin: TestClient) -> None:
    published(admin, "old_mushaf")
    first = withdraw(admin, "old_mushaf").json()
    assert instead_of(client) == {"old_mushaf": (None, True)}  # the fix is coming
    assert withdraw(admin, "old_mushaf").json() == first  # nothing new, nothing changes

    published(admin, "new_mushaf")
    for replaced_by, coming in (("new_mushaf", True), (None, False), (None, True)):
        changed = withdraw(admin, "old_mushaf", replaced_by, coming).json()
        assert (changed["replaced_by"], changed["replacement_coming"]) == (replaced_by, coming)
        assert changed["withdrawn_at"] == first["withdrawn_at"]
        assert instead_of(client) == {"old_mushaf": (replaced_by, coming)}


def test_a_replacement_that_was_withdrawn_too_is_followed(client: TestClient, admin: TestClient) -> None:
    for id in ("first", "second", "third"):
        published(admin, id)
    withdraw(admin, "first", "second")
    withdraw(admin, "second", "third")
    assert instead_of(client) == {"first": ("third", True), "second": ("third", True)}

    withdraw(admin, "third", None, False)
    assert set(instead_of(client).values()) == {(None, False)}  # gone, also for those it replaced
    assert copy_of(admin, "first")["replaced_by"] == "second"  # the copy keeps what was saved


def test_a_hidden_replacement_means_the_fix_is_coming(client: TestClient, admin: TestClient) -> None:
    published(admin, "old_mushaf")
    published(admin, "new_mushaf")
    withdraw(admin, "old_mushaf", "new_mushaf")
    hide(admin, "new_mushaf")
    assert instead_of(client) == {"old_mushaf": (None, True)}
    publish(admin, "new_mushaf")
    assert instead_of(client) == {"old_mushaf": ("new_mushaf", True)}


@pytest.mark.parametrize(
    "replaced_by, coming, changes, status",
    [
        (None, True, {"confirm_id": "another"}, 409),
        ("draft_copy", True, {}, 409),
        ("hidden_copy", True, {}, 409),
        ("unreviewed", True, {}, 409),
        ("nothing", True, {}, 422),
        ("old_mushaf", True, {}, 422),
        ("new_mushaf", False, {}, 422),
        (None, "yes", {}, 422),
        (None, True, {"revision": "3"}, 422),
        (None, True, {"reason": "x"}, 422),
    ],
)
def test_a_withdrawal_that_is_refused_changes_nothing(
    client: TestClient, admin: TestClient, replaced_by, coming, changes, status
) -> None:
    published(admin, "old_mushaf")
    published(admin, "new_mushaf")
    published(admin, "hidden_copy")
    hide(admin, "hidden_copy")
    save(admin, "draft_copy", body(admin, "draft"))
    imported(admin, "unreviewed")
    before = admin.get(ADMIN).json()
    assert withdraw(admin, "old_mushaf", replaced_by, coming, **changes).status_code == status
    assert admin.get(ADMIN).json() == before
    assert instead_of(client) == {}


def test_every_field_of_a_withdrawal_is_required(admin: TestClient) -> None:
    published(admin, "abc")
    full = {"revision": 3, "confirm_id": "abc", "replaced_by": None, "replacement_coming": True}
    for field in full:
        part = {key: value for key, value in full.items() if key != field}
        assert admin.post(f"{ADMIN}/abc/withdraw", json=part).status_code == 422, field
    assert copy_of(admin, "abc")["state"] == "published"


def test_a_copy_never_published_cannot_be_withdrawn(client: TestClient, admin: TestClient) -> None:
    save(admin, "abc", body(admin))
    assert withdraw(admin, "abc").status_code == 409
    assert instead_of(client) == {}


def test_the_pdf_of_a_withdrawn_copy_is_published_again_only_on_purpose(
    client: TestClient, admin: TestClient
) -> None:
    old = published(admin, "old_mushaf", text="same")
    withdraw(admin, "old_mushaf")
    save(admin, "new_mushaf", body(admin, "same"))  # only the page numbers were wrong
    review(admin, "new_mushaf")

    sha256 = old["pdf"]["sha256"]
    assert publish(admin, "new_mushaf").status_code == 409
    assert publish(admin, "new_mushaf", confirm_pdf_sha256="0" * 64).status_code == 409
    assert listed(client) == []
    assert publish(admin, "new_mushaf", confirm_pdf_sha256=sha256).status_code == 200
    assert client.get(old["pdf"]["url"]).status_code == 200  # a copy phones see uses it now
    assert publish(admin, "new_mushaf").status_code == 200  # already published: no confirmation
    assert publish(admin, "new_mushaf", confirm_pdf_sha256=sha256).status_code == 409


def test_a_confirmation_that_is_not_needed_is_refused(client: TestClient, admin: TestClient) -> None:
    content = body(admin)
    save(admin, "abc", content)
    review(admin, "abc")
    assert publish(admin, "abc", confirm_pdf_sha256=content["pdf_file"][:-4]).status_code == 409
    assert listed(client) == []
    assert publish(admin, "abc", confirm_pdf_sha256=None).status_code == 200  # null counts as left out


PAGES = {f"quranSorahName{number}": number for number in range(1, 115)}
JUZ = {str(number): number for number in range(1, 31)}


@pytest.mark.parametrize(
    "change",
    [
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 101},
        {"name": 5},
        {"name": None},
        {"name": "a\x00b"},
        {"name": "a\ud800b"},
        {"description": ""},
        {"description": "x" * 501},
        {"language": "fr"},
        {"preview_file": None},
        {"preview_file": "0" * 64 + ".png"},
        {"pdf_file": "0" * 64 + ".pdf"},
        {"pdf_file": None},
        {"position": 0},
        {"position": 1001},
        {"position": "1"},
        {"position": 1.0},
        {"position": True},
        {"juz_to_page_numbers": {**JUZ, "1": "1"}},
        {"juz_to_page_numbers": {**JUZ, "1": 1.0}},
        {"juz_to_page_numbers": {**JUZ, "1": 0}},
        {"juz_to_page_numbers": {**JUZ, "30": 1}},  # goes backwards
        {"juz_to_page_numbers": {**JUZ, "31": 31}},
        {"juz_to_page_numbers": {key: page for key, page in JUZ.items() if key != "7"}},
        {"sorah_to_page_numbers": JUZ},
        {"sorah_to_page_numbers": {**PAGES, "quranSorahName114": 2}},
        {"hidden": False},
        {"state": "published"},
        {"riwayah": ""},
        {"riwayah": "   "},
        {"riwayah": "x" * 101},
        {"riwayah": 5},
        {"riwayah": "a\x00b"},
        {"size_bytes": 8},  # counted from the stored file, never typed
    ],
)
def test_wrong_fields_are_422_and_save_nothing(admin: TestClient, change: dict) -> None:
    content = json.dumps({**body(admin), **change})  # keeps the half character as \ud800
    answer = admin.put(f"{ADMIN}/abc", content=content, headers={"Content-Type": "application/json"})
    assert answer.status_code == 422, answer.text
    assert all(set(wrong) == {"type", "loc", "msg"} for wrong in answer.json()["detail"])
    assert admin.get(ADMIN).json() == {"mushafs": []}


def test_wrong_file_types_are_422(admin: TestClient) -> None:
    content = body(admin)
    for change in ({"pdf_file": content["preview_file"]}, {"preview_file": content["pdf_file"]}):
        assert save(admin, "abc", {**content, **change}).status_code == 422


def test_every_field_of_a_copy_is_required(admin: TestClient) -> None:
    content = body(admin)
    for field in content:
        part = {key: value for key, value in content.items() if key != field}
        assert save(admin, "abc", part).status_code == 422, field


@pytest.mark.parametrize("id", ["ab", "Abc", "_abc", "-abc", "a.bc", "a bc", "a" * 41, "abc%00", "abc%0A"])
def test_a_new_id_follows_the_rule(admin: TestClient, id: str) -> None:
    assert save(admin, id, body(admin)).status_code == 422
    assert admin.get(ADMIN).json() == {"mushafs": []}


@pytest.mark.parametrize(
    "change",
    [
        {"date": "2026-02-30"},
        {"date": "20261228"},
        {"date": "2026-12-28T00:00:00Z"},
        {"date": (clock.utc_now().date() + timedelta(days=2)).isoformat()},
        {"result": "ok"},
        {"note": "x" * 501},
        {"note": None},
        {"revision": "1"},
        {"reviewer": "x"},
    ],
)
def test_a_wrong_review_is_422_and_not_recorded(admin: TestClient, change: dict) -> None:
    save(admin, "abc", body(admin))
    request = {"revision": 1, "result": "passed", "date": TODAY, **change}
    assert admin.post(f"{ADMIN}/abc/review", json=request).status_code == 422
    assert copy_of(admin, "abc")["review"] is None


def test_every_admin_route_needs_a_token(client: TestClient, admin: TestClient) -> None:
    published(admin, "abc")
    before = admin.get(ADMIN).json()
    for method, path in [
        ("GET", ADMIN),
        ("PUT", f"{ADMIN}/abc"),
        ("POST", f"{ADMIN}/abc/review"),
        ("POST", f"{ADMIN}/abc/publish"),
        ("POST", f"{ADMIN}/abc/hide"),
        ("POST", f"{ADMIN}/abc/withdraw"),
        ("DELETE", f"{ADMIN}/abc"),
    ]:
        assert client.request(method, path, json={}).status_code == 401, path
    assert admin.get(ADMIN).json() == before


def test_an_unknown_copy_is_404(admin: TestClient) -> None:
    requests = {
        "review": {"revision": 1, "result": "passed", "date": TODAY},
        "publish": {"revision": 1},
        "withdraw": {"revision": 1, "confirm_id": "nothing", "replaced_by": None, "replacement_coming": True},
        "hide": None,
    }
    for action, request in requests.items():
        assert admin.post(f"{ADMIN}/nothing/{action}", json=request).status_code == 404, action
