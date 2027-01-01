"""A `passed` review is refused when a sorah or a juz starts after the last page of the PDF."""

import pytest
from fastapi.testclient import TestClient

from app import mushafs
from tests.test_files import upload
from tests.test_mushafs import ADMIN, body, copy_of, imported, phone, publish, review, save
from tests.test_pdf_pages import two_pages

PAST_THE_END = "A start page is past the end of the PDF, which has 2 pages"


def two_page_copy(admin: TestClient, **last_start: int) -> dict:
    """A copy of the two-page PDF, every sorah and juz on page 2. `sorah=` and `juz=` move the last one."""
    content = body(admin, pdf_file=upload(admin, two_pages()).json()["name"])
    for field in mushafs.PAGE_LISTS:
        content[field] = dict.fromkeys(content[field], 2)
    content["sorah_to_page_numbers"]["quranSorahName114"] = last_start.get("sorah", 2)
    content["juz_to_page_numbers"]["30"] = last_start.get("juz", 2)
    return content


def test_a_start_on_the_last_page_passes(admin: TestClient) -> None:
    assert save(admin, "abc", two_page_copy(admin)).status_code == 201
    assert review(admin, "abc").json()["state"] == "checked"


@pytest.mark.parametrize(("last_start", "named"), [({"sorah": 3}, "surah 114"), ({"juz": 3}, "juz 30")])
def test_a_start_past_the_end_cannot_pass(admin: TestClient, last_start: dict, named: str) -> None:
    assert save(admin, "abc", two_page_copy(admin, **last_start)).status_code == 201
    before = copy_of(admin, "abc")

    refused = review(admin, "abc")
    assert (refused.status_code, refused.json()["detail"]) == (409, f"{PAST_THE_END}: {named} starts on page 3")
    assert copy_of(admin, "abc") == before  # nothing was saved: still a draft with the same revision
    assert publish(admin, "abc").status_code == 409

    assert review(admin, "abc", "failed").json()["state"] == "draft"  # the mistake can still be recorded
    # Corrected, it passes.
    assert save(admin, "abc", two_page_copy(admin)).status_code == 200
    assert review(admin, "abc").json()["state"] == "checked"


@pytest.mark.parametrize(
    ("surahs", "juz", "wrong"),
    [
        (1, 1, "surah 114 starts on page 3; juz 30 starts on page 3"),
        (2, 2, "surah 113 starts on page 3 (and 1 more surah); juz 29 starts on page 3 (and 1 more juz)"),
        (5, 3, "surah 110 starts on page 3 (and 4 more surahs); juz 28 starts on page 3 (and 2 more juz)"),
    ],
)
def test_the_refusal_names_the_first_wrong_surah_and_juz(admin: TestClient, surahs: int, juz: int, wrong: str) -> None:
    content = two_page_copy(admin)
    for number in range(115 - surahs, 115):
        content["sorah_to_page_numbers"][f"quranSorahName{number}"] = 3
    for number in range(31 - juz, 31):
        content["juz_to_page_numbers"][str(number)] = 3
    assert save(admin, "abc", content).status_code == 201
    assert review(admin, "abc").json()["detail"] == f"{PAST_THE_END}: {wrong}"


def test_an_imported_copy_with_a_bad_start_page_can_only_fail(admin: TestClient, client: TestClient) -> None:
    content = two_page_copy(admin, juz=3)
    imported(admin, "abc", **{key: content[key] for key in ("pdf_file", *mushafs.PAGE_LISTS)})
    assert review(admin, "abc").status_code == 409
    assert copy_of(admin, "abc")["review"] is None and len(phone(client)["mushafs"]) == 1
    assert review(admin, "abc", "failed").json()["state"] == "hidden"
    assert review(admin, "abc").status_code == 409  # hidden: it cannot be passed and shown again


def test_an_old_revision_is_answered_first(admin: TestClient) -> None:
    assert save(admin, "abc", two_page_copy(admin, sorah=3)).status_code == 201
    answer = review(admin, "abc", revision=7)
    assert answer.status_code == 409 and "has changed" in answer.json()["detail"]


def test_a_copy_replaced_while_its_pdf_is_read_is_not_passed(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Deleted and saved again under the same id, a copy starts at the same revision with another file."""
    assert save(admin, "abc", two_page_copy(admin)).status_code == 201
    read = mushafs._pdf_pages

    def replaced_meanwhile(mushaf_id: str):
        counted = read(mushaf_id)
        assert admin.delete(f"{ADMIN}/abc").status_code == 204
        assert save(admin, "abc", body(admin, "other")).status_code == 201
        return counted

    monkeypatch.setattr(mushafs, "_pdf_pages", replaced_meanwhile)
    answer = admin.post(f"{ADMIN}/abc/review", json={"revision": 1, "result": "passed", "date": "2026-12-28"})
    assert answer.status_code == 409, answer.text
    assert copy_of(admin, "abc")["review"] is None


def test_a_pdf_that_cannot_be_counted_may_still_pass(admin: TestClient) -> None:
    """The founder's rule of 1 January 2027: the panel warns, and the reviewer's result stands."""
    assert save(admin, "abc", body(admin)).status_code == 201  # only a PDF header, pages up to 600
    assert copy_of(admin, "abc")["pdf"]["page_count"] is None
    assert review(admin, "abc").json()["state"] == "checked"
