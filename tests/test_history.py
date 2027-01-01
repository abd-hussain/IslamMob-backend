"""The history of the changes saved through the admin panel. Dates of Hijri months are made up."""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app_settings, backup, clock, history
from app.db import connect, migrate
from app.main import app
from tests import test_mushafs
from tests.conftest import EMAIL, PASSWORD
from tests.test_backup import answer_with, delete_everything, phrase
from tests.test_mushafs import ADMIN, body, copy_of, hide, publish, published, review, save, withdraw
from tests.test_start_pages import two_page_copy

HISTORY = "/v1/admin/history"
IOS = "/v1/admin/app-settings/ios"
JORDAN = "/v1/admin/hijri/JO/awqaf"
NAMES = {"name_ar": "جهة للمثال", "name_en": "Example authority"}
NOW = datetime(2027, 2, 7, 18, 0, tzinfo=UTC)
NOW_TEXT = "2027-02-07T18:00:00Z"


@pytest.fixture(autouse=True)
def today(monkeypatch: pytest.MonkeyPatch) -> None:
    """Autouse, so it is set before the admin signs in. The day of a review is pinned to the same clock."""
    monkeypatch.setattr(clock, "utc_now", lambda: NOW)
    monkeypatch.setattr(test_mushafs, "TODAY", NOW_TEXT[:10])


def seen(admin: TestClient, **query: int) -> dict:
    answer = admin.get(HISTORY, params=query)
    assert answer.status_code == 200, answer.text
    return answer.json()


def entries(admin: TestClient) -> list[dict]:
    """Oldest first, which is easier to follow."""
    return seen(admin, limit=100)["entries"][::-1]


def changed(entry: dict) -> dict[str, tuple]:
    return {change["field"]: (change["old"], change["new"]) for change in entry["changes"]}


def set_versions(admin: TestClient, latest: str, minimum: str = "2.1.0", platform: str = "ios", **more):
    body_ = {"latest_version": latest, "min_supported_version": minimum, **more}
    return admin.put(f"/v1/admin/app-settings/{platform}", json=body_)


def first_versions(admin: TestClient) -> None:
    assert set_versions(admin, "3.0.0", confirm_min_supported_version="2.1.0").status_code == 200


# App settings


def test_a_new_history_is_empty_and_says_when_it_started(admin: TestClient) -> None:
    with connect() as db:
        started = db.one("SELECT started_at FROM history_state")["started_at"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", started)
    assert seen(admin) == {"started_at": started, "older": None, "entries": []}


def test_a_database_from_before_the_history_starts_it_when_updated(admin: TestClient) -> None:
    with connect() as db:
        db.execute("DROP TABLE history")
        db.execute("DROP TABLE history_state")
        db.execute("DELETE FROM schema_migrations WHERE name = '009_history.sql'")
    assert migrate() == ["009_history.sql"]
    assert seen(admin) == {"started_at": NOW_TEXT, "older": None, "entries": []}


def test_app_settings_keep_only_what_changed(admin: TestClient) -> None:
    first_versions(admin)
    assert set_versions(admin, "3.1.0").status_code == 200
    assert set_versions(admin, "3.1.0").status_code == 200  # the same again
    assert set_versions(admin, "3.1.0", "3.0.0").status_code == 409  # not confirmed
    assert set_versions(admin, "3.1.0", corrects_prayer_times=True).status_code == 200

    first, latest, switch = entries(admin)
    assert (first["kind"], first["action"], first["platform"], first["at"]) == (
        "app_settings", "saved", "ios", NOW_TEXT,
    )
    assert changed(first) == {
        "latest_version": (None, "3.0.0"),
        "min_supported_version": (None, "2.1.0"),
        "corrects_prayer_times": (None, False),
    }
    assert changed(latest) == {"latest_version": ("3.0.0", "3.1.0")}
    assert changed(switch) == {"corrects_prayer_times": (False, True)}
    assert switch["changes"][0]["new"] is True  # a boolean, not 1
    # Every entry says what is saved now, which is what an old value is put into.
    assert first["current"] == latest["current"] == {
        "latest_version": "3.1.0", "min_supported_version": "2.1.0", "corrects_prayer_times": True,
    }


def test_a_change_that_cannot_be_recorded_is_not_saved(admin: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    first_versions(admin)

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("no history")

    monkeypatch.setattr(history, "write", broken)
    with pytest.raises(RuntimeError):
        set_versions(admin, "4.0.0")
    assert admin.get("/v1/admin/app-settings").json()["ios"]["latest_version"] == "3.0.0"


def test_two_saves_at_the_same_moment_each_record_what_they_replaced(admin: TestClient) -> None:
    first_versions(admin)
    with ThreadPoolExecutor(1) as pool:
        with connect() as db:  # one save that is not written yet
            history.hold(db)
            db.execute("UPDATE app_settings SET latest_version = '3.1.0' WHERE platform = 'ios'")
            second = pool.submit(set_versions, admin, "3.2.0")
            time.sleep(0.5)  # the second save now waits for the first
        assert second.result().status_code == 200
    assert changed(entries(admin)[-1]) == {"latest_version": ("3.1.0", "3.2.0")}


# Quran copies


def test_every_kind_of_change_to_a_copy_is_kept(admin: TestClient) -> None:
    content = body(admin, riwayah="رواية حفص عن عاصم")
    assert save(admin, "abc", content).status_code == 201
    assert save(admin, "abc", content).status_code == 200  # the same again: nothing
    content["sorah_to_page_numbers"]["quranSorahName2"] = 11
    assert save(admin, "abc", content).status_code == 200
    content["position"] = 4
    assert save(admin, "abc", content).status_code == 200
    assert review(admin, "abc", note="ملاحظة", no_page_missing_or_repeated=True).status_code == 200
    assert publish(admin, "abc").status_code == 200
    assert publish(admin, "abc").status_code == 200  # published already: nothing
    assert hide(admin, "abc").status_code == 200
    assert hide(admin, "abc").status_code == 200
    content["riwayah"] = "رواية ورش عن نافع"
    assert save(admin, "abc", content).status_code == 200
    assert withdraw(admin, "abc").status_code == 200
    assert withdraw(admin, "abc").status_code == 200  # the same again
    assert withdraw(admin, "abc", coming=False).status_code == 200

    found = entries(admin)
    assert [entry["action"] for entry in found] == [
        "added", "edited", "moved", "reviewed", "published", "hidden", "edited", "withdrawn", "replacement_changed",
    ]
    assert {entry["kind"] for entry in found} == {"mushaf"} and all(entry["current"] is None for entry in found)
    added, pages, moved, checked, shown, hidden, riwayah, gone, no_more = found

    assert changed(added)["state"] == (None, "draft")
    assert changed(added)["sorah_to_page_numbers.quranSorahName2"] == (None, 10)
    assert changed(added)["juz_to_page_numbers.30"] == (None, 600)
    assert "review_result" not in changed(added)
    assert changed(pages) == {"sorah_to_page_numbers.quranSorahName2": (10, 11)}
    assert changed(moved) == {"position": (1, 4)}
    assert changed(checked) == {
        "state": ("draft", "checked"),
        "review_result": (None, "passed"),
        "review_date": (None, "2027-02-07"),
        "review_note": (None, "ملاحظة"),
    }
    assert checked["review"] == {
        "result": "passed",
        "date": "2027-02-07",
        "note": "ملاحظة",
        "warnings": ["page_count_unknown"],  # only a PDF header
        "no_page_missing_or_repeated": True,
    }
    assert changed(shown) == {"state": ("checked", "published")}
    assert changed(hidden) == {"state": ("published", "hidden")}
    assert changed(riwayah)["riwayah"] == ("رواية حفص عن عاصم", "رواية ورش عن نافع")
    assert changed(riwayah)["review_result"] == ("passed", None)
    assert changed(gone) == {"state": ("hidden", "withdrawn"), "replacement_coming": (None, True)}
    assert changed(no_more) == {"replacement_coming": (True, False)}

    # The name, id and riwayah are those of that moment.
    then = {"id": "abc", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم"}
    assert added["mushaf"] == shown["mushaf"] == then
    assert riwayah["mushaf"] == {**then, "riwayah": "رواية ورش عن نافع"}


def test_a_replacement_is_kept_as_it_was_then(admin: TestClient) -> None:
    published(admin, "old")
    published(admin, "first", riwayah="رواية حفص عن عاصم")
    published(admin, "second")
    assert withdraw(admin, "old", "first").status_code == 200
    assert withdraw(admin, "old", "second").status_code == 200
    assert withdraw(admin, "old").status_code == 200  # no copy named, the fix is coming
    assert withdraw(admin, "old", coming=False).status_code == 200

    def replaced() -> list[dict]:
        return [entry for entry in entries(admin) if entry["action"] in ("withdrawn", "replacement_changed")]

    kept = replaced()
    first = {"id": "first", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم"}
    second = {"id": "second", "name": "Example Mushaf", "riwayah": None}
    assert [entry["replacement"] for entry in kept] == [
        {"old": None, "new": first},
        {"old": first, "new": second},
        {"old": second, "new": None},
        {"old": None, "new": None},
    ]
    assert all(entry["replacement"] is None for entry in entries(admin) if entry not in kept)

    # A replacement's riwayah can still change while it is hidden. What was recorded stays.
    assert hide(admin, "first").status_code == 200
    relabelled = {**body(admin, "first"), "riwayah": "رواية ورش عن نافع"}
    assert save(admin, "first", relabelled).status_code == 200
    assert replaced() == kept


def test_a_deleted_draft_keeps_what_it_was(admin: TestClient) -> None:
    assert save(admin, "abc", body(admin)).status_code == 201
    assert admin.delete(f"{ADMIN}/abc").status_code == 204
    added, deleted = entries(admin)
    assert deleted["action"] == "deleted" and deleted["mushaf"]["name"] == "Example Mushaf"
    assert changed(deleted) == {field: (new, None) for field, (_, new) in changed(added).items()}


def test_every_review_is_kept_with_its_warnings_and_tick(admin: TestClient) -> None:
    assert save(admin, "abc", two_page_copy(admin, sorah=3)).status_code == 201
    assert review(admin, "abc").status_code == 409  # refused: nothing to keep
    assert review(admin, "abc", "failed").status_code == 200
    assert review(admin, "abc", "failed", no_page_missing_or_repeated=False).status_code == 200  # the same again
    assert save(admin, "abc", two_page_copy(admin)).status_code == 200
    assert review(admin, "abc").status_code == 200

    reviews = [entry for entry in entries(admin) if entry["action"] == "reviewed"]
    assert [entry["review"]["warnings"] for entry in reviews] == [["start_page_past_end"]] * 2 + [[]]
    assert [entry["review"]["no_page_missing_or_repeated"] for entry in reviews] == [None, False, None]
    assert reviews[1]["changes"] == []


@pytest.mark.parametrize("tick", ["yes", 1])
def test_the_tick_is_true_or_false(admin: TestClient, tick: object) -> None:
    assert save(admin, "abc", body(admin)).status_code == 201
    assert review(admin, "abc", no_page_missing_or_repeated=tick).status_code == 422
    assert [entry["action"] for entry in entries(admin)] == ["added"]


def test_a_refused_change_to_a_copy_adds_nothing(admin: TestClient) -> None:
    published(admin, "abc")
    before = entries(admin)
    assert save(admin, "abc", body(admin, "other")).status_code == 409
    assert review(admin, "abc").status_code == 409
    assert admin.delete(f"{ADMIN}/abc").status_code == 409
    assert withdraw(admin, "abc", revision=1).status_code == 409
    assert entries(admin) == before


def test_a_failed_review_that_hides_says_so(admin: TestClient) -> None:
    published(admin, "abc")
    with connect() as db:  # as an imported copy: published, with no review
        db.execute("UPDATE mushafs SET review_result = NULL, review_date = NULL, review_note = NULL")
    assert review(admin, "abc", "failed").status_code == 200
    assert changed(entries(admin)[-1])["state"] == ("published", "hidden")
    assert copy_of(admin, "abc")["state"] == "hidden"


# Hijri months and authorities


def test_hijri_months_and_authorities_are_kept(admin: TestClient) -> None:
    assert admin.put(JORDAN, json=NAMES).status_code == 201
    assert admin.put(JORDAN, json=NAMES).status_code == 200  # the same again
    assert admin.put(JORDAN, json={**NAMES, "name_en": "Renamed"}).status_code == 200
    month = f"{JORDAN}/months/1448-09"
    assert admin.put(month, json={"starts_on": "2027-02-09"}).status_code == 201
    assert admin.put(month, json={"starts_on": "2027-02-09"}).status_code == 200  # the same again
    assert admin.put(month, json={"starts_on": "2027-02-08"}).status_code == 200
    assert admin.put(month, json={"starts_on": "2027-03-08"}).status_code == 422
    assert admin.delete(JORDAN).status_code == 409  # it still has a month

    entered = entries(admin)[-2]
    assert entered["current"] == {"authority_exists": True, "starts_on": "2027-02-08"}

    assert admin.delete(month).status_code == 204
    assert admin.delete(month).status_code == 404
    assert entries(admin)[-1]["current"] == {"authority_exists": True, "starts_on": None}
    assert admin.delete(JORDAN).status_code == 204

    found = entries(admin)
    assert [(entry["kind"], entry["action"]) for entry in found] == [
        ("hijri_authority", "added"),
        ("hijri_authority", "renamed"),
        ("hijri_month", "entered"),
        ("hijri_month", "corrected"),
        ("hijri_month", "removed"),
        ("hijri_authority", "removed"),
    ]
    assert {(entry["country"], entry["authority"]) for entry in found} == {("JO", "awqaf")}
    added, renamed, entered, corrected, removed, gone = found
    assert changed(added) == {"name_ar": (None, NAMES["name_ar"]), "name_en": (None, NAMES["name_en"])}
    assert changed(renamed) == {"name_en": ("Example authority", "Renamed")}
    assert changed(entered) == {"starts_on": (None, "2027-02-09")}
    assert changed(corrected) == {"starts_on": ("2027-02-09", "2027-02-08")}
    assert changed(removed) == {"starts_on": ("2027-02-08", None)}
    assert changed(gone) == {"name_ar": (NAMES["name_ar"], None), "name_en": ("Renamed", None)}
    # The names are those of that moment, also after the authority has gone.
    assert (entered["month"], entered["name_en"], gone["name_en"]) == ("1448-09", "Renamed", "Renamed")
    assert entered["current"] == {"authority_exists": False, "starts_on": None}
    assert gone["current"] is None


# Reading


def test_newest_first_in_pages(admin: TestClient) -> None:
    first_versions(admin)
    for latest in ("3.0.1", "3.0.2", "3.0.3", "3.0.4"):
        assert set_versions(admin, latest).status_code == 200

    page, latest = seen(admin, limit=2), []
    while True:
        latest += [changed(entry)["latest_version"][1] for entry in page["entries"]]
        if page["older"] is None:
            break
        page = seen(admin, limit=2, before=page["older"])
    assert latest == ["3.0.4", "3.0.3", "3.0.2", "3.0.1", "3.0.0"]
    assert seen(admin, limit=5)["older"] is None  # exactly one page: nothing older
    assert seen(admin, before=1)["entries"] == []


def test_fifty_entries_without_a_limit(admin: TestClient) -> None:
    with connect() as db:
        history.hold(db)
        for _ in range(51):
            history.write(db, "app_settings", "saved", platform="ios", changes=[])
    page = seen(admin)
    assert len(page["entries"]) == 50 and page["older"] == 2


@pytest.mark.parametrize("query", ["limit=0", "limit=101", "limit=x", "before=0", "before=99999999999999999999"])
def test_a_wrong_query_is_422(admin: TestClient, query: str) -> None:
    assert admin.get(f"{HISTORY}?{query}").status_code == 422


def test_history_is_read_only_and_only_for_the_founder(client: TestClient, admin: TestClient) -> None:
    assert client.get(HISTORY).status_code == 401
    assert client.get(HISTORY, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert admin.get(HISTORY).headers["Cache-Control"] == "no-store"
    for method in ("post", "put", "patch", "delete"):
        assert getattr(admin, method)(HISTORY).status_code == 405
        assert getattr(admin, method)(f"{HISTORY}/1").status_code == 404
    assert {path: set(found) for path, found in app.openapi()["paths"].items() if "history" in path} == {
        HISTORY: {"get"}
    }


def test_nothing_about_who_made_a_change_is_kept(admin: TestClient) -> None:
    first_versions(admin)
    published(admin, "abc")
    with connect() as db:
        stored = [dict(row) for row in db.execute("SELECT * FROM history").fetchall()]
    assert all(set(row) == {"id", "uid", "happened_at", "entry"} for row in stored)
    text = json.dumps(stored)
    token = admin.headers["Authorization"].split()[1]
    for private in (EMAIL, PASSWORD, token, "testclient"):  # "testclient" is the caller's address in tests
        assert private not in text


# Restore


def restore(monkeypatch: pytest.MonkeyPatch, saved: Path) -> None:
    answer_with(monkeypatch, phrase())
    assert backup.restore(str(saved)) == 0


def signed_in(client: TestClient) -> TestClient:
    token = client.post("/v1/admin/login", json={"email": EMAIL, "password": PASSWORD}).json()["token"]
    return TestClient(app, headers={"Authorization": f"Bearer {token}"})


def test_a_restore_keeps_the_history_and_says_what_it_changed(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published(admin, "abc", riwayah="رواية حفص عن عاصم")
    assert admin.put(JORDAN, json=NAMES).status_code == 201
    assert admin.put(f"{JORDAN}/months/1448-09", json={"starts_on": "2027-02-09"}).status_code == 201
    saved = backup.backup(str(tmp_path / "backups"))
    assert hide(admin, "abc").status_code == 200
    assert save(admin, "later", body(admin, "later")).status_code == 201
    assert admin.put(f"{JORDAN}/months/1448-09", json={"starts_on": "2027-02-08"}).status_code == 200
    held = entries(admin)

    restore(monkeypatch, saved)
    found = entries(signed_in(client))

    assert [(entry["id"], entry["action"], entry["changes"]) for entry in found[:-1]] == [
        (entry["id"], entry["action"], entry["changes"]) for entry in held
    ]
    assert (found[-1]["kind"], found[-1]["action"], found[-1]["changes"]) == ("restore", "restored", [])
    assert found[-1]["restore"] == {
        "backup_made_at": NOW_TEXT,
        "mushafs": [
            {"id": "abc", "name": "Example Mushaf", "riwayah": "رواية حفص عن عاصم",
             "changes": [{"field": "state", "old": "hidden", "new": "published"}], "replacement": None},
            {"id": "later", "name": "Example Mushaf", "riwayah": None,
             "changes": [{"field": "state", "old": "draft", "new": None}], "replacement": None},
        ],
        "hijri_months": [
            {"country": "JO", "authority": "awqaf", "month": "1448-09", **NAMES, "old": "2027-02-08",
             "new": "2027-02-09"}
        ],
    }
    # The corrected date can be judged against what the restore put back.
    corrected = [entry for entry in found if entry["action"] == "corrected"]
    assert corrected[0]["current"] == {"authority_exists": True, "starts_on": "2027-02-09"}

    restore(monkeypatch, saved)  # the same backup again: no entry twice
    again = entries(signed_in(client))
    assert [entry["id"] for entry in again] == list(range(1, len(found) + 2))
    assert again[:-1] == found
    assert again[-1]["restore"]["mushafs"] == again[-1]["restore"]["hijri_months"] == []


def test_the_command_says_what_the_restore_changed(
    admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    published(admin, "abc")
    assert admin.put(JORDAN, json=NAMES).status_code == 201
    saved = backup.backup(str(tmp_path / "backups"))
    assert hide(admin, "abc").status_code == 200
    assert admin.put(f"{JORDAN}/months/1448-09", json={"starts_on": "2027-02-08"}).status_code == 201
    capsys.readouterr()

    restore(monkeypatch, saved)
    assert (
        "Changed by this restore:\n"
        "  Quran copy abc: state hidden -> published\n"
        "  Hijri JO/awqaf 1448-09: 2027-02-08 -> not there\n"
    ) in capsys.readouterr().out
    restore(monkeypatch, saved)
    assert "No Quran copy (state, review, riwayah, replacement) or Hijri date changed.\n" in capsys.readouterr().out


def test_a_restore_lists_what_changed_while_the_state_did_not(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    for copy in ("failed", "label", "gone", "first", "second"):
        published(admin, copy)
    assert hide(admin, "failed").status_code == 200
    assert hide(admin, "label").status_code == 200
    assert withdraw(admin, "gone", "first").status_code == 200
    saved = backup.backup(str(tmp_path / "backups"))

    assert review(admin, "failed", "failed").status_code == 200
    relabelled = {**body(admin, "label"), "riwayah": "رواية ورش عن نافع"}
    assert save(admin, "label", relabelled).status_code == 200
    assert review(admin, "label").status_code == 200  # "passed" again, so only the riwayah differs
    assert withdraw(admin, "gone", "second").status_code == 200
    capsys.readouterr()

    restore(monkeypatch, saved)
    listed = {copy["id"]: copy for copy in entries(signed_in(client))[-1]["restore"]["mushafs"]}

    assert set(listed) == {"failed", "label", "gone"}
    assert listed["failed"]["changes"] == [{"field": "review_result", "old": "failed", "new": "passed"}]
    assert listed["label"]["changes"] == [{"field": "riwayah", "old": "رواية ورش عن نافع", "new": None}]
    assert listed["gone"]["changes"] == [{"field": "replaced_by", "old": "second", "new": "first"}]
    assert listed["gone"]["replacement"] == {
        "old": {"id": "second", "name": "Example Mushaf", "riwayah": None},
        "new": {"id": "first", "name": "Example Mushaf", "riwayah": None},
    }
    assert listed["failed"]["replacement"] is listed["label"]["replacement"] is None
    out = capsys.readouterr().out
    assert "  Quran copy failed: review_result failed -> passed\n" in out
    assert "  Quran copy label: riwayah رواية ورش عن نافع -> none\n" in out


def test_a_restore_lists_a_changed_replacement_coming(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published(admin, "abc")
    assert withdraw(admin, "abc").status_code == 200
    saved = backup.backup(str(tmp_path / "backups"))
    assert withdraw(admin, "abc", coming=False).status_code == 200

    restore(monkeypatch, saved)
    [copy] = entries(signed_in(client))[-1]["restore"]["mushafs"]
    assert copy["changes"] == [{"field": "replacement_coming", "old": False, "new": True}]
    assert copy["changes"][0]["new"] is True  # a boolean, not 1
    assert copy["replacement"] == {"old": None, "new": None}


def test_a_restored_month_names_an_authority_the_restore_removed(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    assert admin.put(JORDAN, json=NAMES).status_code == 201
    assert admin.put(f"{JORDAN}/months/1448-09", json={"starts_on": "2027-02-09"}).status_code == 201

    restore(monkeypatch, saved)
    assert entries(signed_in(client))[-1]["restore"]["hijri_months"] == [
        {"country": "JO", "authority": "awqaf", "month": "1448-09", **NAMES, "old": "2027-02-09", "new": None}
    ]


def test_a_save_that_arrives_during_a_restore_waits_and_is_kept(
    admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_versions(admin)
    saved = backup.backup(str(tmp_path / "backups"))
    keep, waiting = history.keep_after_restore, []
    # Past the sign-in already, as a request is that arrived just before the restore.
    later = app_settings.NewSettings(latest_version="3.3.0", min_supported_version="2.1.0")

    with ThreadPoolExecutor(1) as pool:

        def meanwhile(*arguments) -> None:
            waiting.append(pool.submit(app_settings.save_app_settings, "ios", later))
            time.sleep(0.5)
            assert not waiting[0].done()  # it waits for the restore
            keep(*arguments)

        monkeypatch.setattr(history, "keep_after_restore", meanwhile)
        restore(monkeypatch, saved)
        assert waiting[0].result().latest_version == "3.3.0"

    with connect() as db:
        rows = db.execute("SELECT entry FROM history ORDER BY id").fetchall()
    assert [json.loads(row["entry"])["action"] for row in rows] == ["saved", "restored", "saved"]


def test_a_restore_into_an_empty_database_brings_the_history_of_the_backup(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_versions(admin)
    published(admin, "abc")
    held, started = entries(admin), seen(admin)["started_at"]
    saved = backup.backup(str(tmp_path / "backups"))

    delete_everything()
    monkeypatch.setattr(clock, "utc_now", lambda: NOW.replace(day=8))
    migrate()  # a new server, whose own history starts later and has one change
    restore(monkeypatch, saved)

    after = signed_in(client)
    found = entries(after)
    assert found[:-1] == held
    assert found[-1]["restore"]["mushafs"] == [
        {"id": "abc", "name": "Example Mushaf", "riwayah": None, "replacement": None, "changes": [
            {"field": "state", "old": None, "new": "published"},
            {"field": "review_result", "old": None, "new": "passed"},
        ]}
    ]
    assert seen(after)["started_at"] == started


def test_a_server_that_went_its_own_way_keeps_both_histories(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first_versions(admin)
    saved = backup.backup(str(tmp_path / "backups"))
    delete_everything()
    migrate()
    monkeypatch.setattr(clock, "utc_now", lambda: NOW.replace(day=8))
    with connect() as db:  # a change of its own, under the same number as the backup's
        history.hold(db)
        history.write(db, "app_settings", "saved", platform="android", changes=[])

    restore(monkeypatch, saved)
    found = entries(signed_in(client))
    assert [(entry["id"], entry["kind"], entry["platform"]) for entry in found] == [
        (1, "app_settings", "ios"), (2, "app_settings", "android"), (3, "restore", None),
    ]


def test_restoring_a_backup_from_before_the_history_keeps_it(
    client: TestClient, admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connect() as db:  # the server as it was before this update
        db.execute("DROP TABLE history")
        db.execute("DROP TABLE history_state")
        db.execute("DELETE FROM schema_migrations WHERE name = '009_history.sql'")
    saved = backup.backup(str(tmp_path / "backups"))
    migrate()
    first_versions(admin)
    held = entries(admin)

    restore(monkeypatch, saved)
    after = signed_in(client)
    found = entries(after)
    assert [entry["action"] for entry in found] == ["saved", "restored"]
    assert found[0] == {**held[0], "current": None}  # the settings were saved after that backup
    assert seen(after)["started_at"] == NOW_TEXT


def test_a_refused_restore_adds_nothing(
    admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    published(admin, "abc")
    saved = backup.backup(str(tmp_path / "backups"))
    before = entries(admin)
    answer_with(monkeypatch, "no")
    assert backup.restore(str(saved)) == 1
    assert entries(admin) == before

    assert withdraw(admin, "abc").status_code == 200
    before = entries(admin)
    with pytest.raises(backup.Refused):  # it would bring back a withdrawn copy
        backup.restore(str(saved))
    assert entries(admin) == before
