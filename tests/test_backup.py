"""Saving and restoring: the database and the files folder together."""

import hashlib
import json
import os
import shutil
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from app import backup, clock, db, manage
from app.db import connect, migrate
from app.settings import settings
from tests.conftest import EMAIL, PASSWORD, TABLES, TEST_DATABASE, empty_test_database

ROOT = Path(__file__).parent.parent
PNG = b"\x89PNG\r\n\x1a\n"


def upload(admin: TestClient, content: bytes, kind: str = "application/pdf") -> str:
    return admin.post("/v1/admin/files", content=content, headers={"Content-Type": kind}).json()["name"]


def save(admin: TestClient, mushaf_id: str, position: int) -> None:
    """A new copy, not yet reviewed."""
    copy = {
        "name": f"مصحف {position}", "description": "وصف قصير", "language": "ar", "position": position,
        "pdf_file": upload(admin, b"%PDF-" + mushaf_id.encode()),
        "preview_file": upload(admin, PNG + mushaf_id.encode(), "image/png"),
        "sorah_to_page_numbers": {f"quranSorahName{number}": number for number in range(1, 115)},
        "juz_to_page_numbers": {str(number): number for number in range(1, 31)},
    }
    assert admin.put(f"/v1/admin/mushafs/{mushaf_id}", json=copy).status_code == 201


def saved_copy(admin: TestClient, mushaf_id: str) -> dict:
    [copy] = [copy for copy in admin.get("/v1/admin/mushafs").json()["mushafs"] if copy["id"] == mushaf_id]
    return copy


def review(admin: TestClient, mushaf_id: str, result: str = "passed") -> None:
    body = {"revision": saved_copy(admin, mushaf_id)["revision"], "result": result,
            "date": clock.utc_now().date().isoformat()}
    assert admin.post(f"/v1/admin/mushafs/{mushaf_id}/review", json=body).status_code == 200


def show(admin: TestClient, mushaf_id: str) -> None:
    body = {"revision": saved_copy(admin, mushaf_id)["revision"]}
    assert admin.post(f"/v1/admin/mushafs/{mushaf_id}/publish", json=body).status_code == 200


def publish(admin: TestClient, mushaf_id: str, position: int) -> None:
    save(admin, mushaf_id, position)
    review(admin, mushaf_id)
    show(admin, mushaf_id)


def hide(admin: TestClient, mushaf_id: str) -> None:
    assert admin.post(f"/v1/admin/mushafs/{mushaf_id}/hide").status_code == 200


def withdraw(admin: TestClient, mushaf_id: str, replaced_by: str | None) -> None:
    body = {"revision": saved_copy(admin, mushaf_id)["revision"], "confirm_id": mushaf_id, "replaced_by": replaced_by,
            "replacement_coming": True}
    assert admin.post(f"/v1/admin/mushafs/{mushaf_id}/withdraw", json=body).status_code == 200


def set_latest(admin: TestClient, version: str) -> None:
    body = {"latest_version": version, "min_supported_version": "2.1.0", "confirm_min_supported_version": "2.1.0"}
    assert admin.put("/v1/admin/app-settings/ios", json=body).status_code == 200


@pytest.fixture
def filled(admin: TestClient) -> TestClient:
    """Settings, a published copy, and a withdrawn one that names a replacement listed after it."""
    set_latest(admin, "3.0.0")
    publish(admin, "a_wrong_copy", 1)
    publish(admin, "b_good_copy", 2)
    withdraw(admin, "a_wrong_copy", "b_good_copy")
    return admin


def rows() -> dict[str, list]:
    with connect() as open_db:
        return {
            table: sorted((dict(row) for row in open_db.execute(f"SELECT * FROM {table}").fetchall()), key=repr)
            for table in (*backup.SAVED, "schema_migrations")
        }


def assert_restored(expected: dict[str, list], held: dict[str, list] | None = None) -> None:
    """The data is `expected`. The history is the one of `held` (or of `expected`), whole, and one entry more."""
    found, held = rows(), held or expected
    data = [table for table in found if table not in backup.HISTORY]
    assert {table: found[table] for table in data} == {table: expected[table] for table in data}
    assert all(row in found["history"] for row in held["history"])
    [added] = [row for row in found["history"] if row not in held["history"]]
    assert json.loads(added["entry"])["action"] == "restored"
    [then], [now] = held["history_state"], found["history_state"]
    assert now == {**then, "last_id": then["last_id"] + 1}


def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()} if folder.is_dir() else {}


def state() -> tuple:
    return rows(), contents(settings.files_path)


def answers(client: TestClient) -> list:
    return [client.get(path).json() for path in ("/v1/mushafs", "/v1/app-settings/ios")]


def delete_everything() -> None:
    with connect() as open_db:
        if TEST_DATABASE:
            empty_test_database(open_db)
        else:
            for table in TABLES:
                open_db.execute(f"DROP TABLE IF EXISTS {table}")
    shutil.rmtree(settings.files_path, ignore_errors=True)


def phrase() -> str:
    with connect() as open_db:
        return f"replace {backup._database_name(open_db)}"


def answer_with(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    monkeypatch.setattr("builtins.input", lambda _: text)


def nobody_is_asked(monkeypatch: pytest.MonkeyPatch) -> None:
    def asked(_: str) -> str:
        raise AssertionError("a refused restore must not get as far as the question")

    monkeypatch.setattr("builtins.input", asked)


def test_every_table_is_saved_or_left_out_on_purpose() -> None:
    """A new migration with a new table fails here until backup.py knows it."""
    assert {*backup.SAVED, *backup.NOT_SAVED, "schema_migrations"} == set(TABLES)


def test_save_delete_restore_compare(
    filled: TestClient, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, told = state(), answers(client)
    saved = backup.backup(str(tmp_path / "backups"))
    assert saved.name.endswith("-development")
    assert saved.stat().st_mode & 0o077 == 0  # it holds the admin's password hash: nobody else reads it
    assert [path.name for path in saved.parent.iterdir()] == [saved.name]  # nothing half-made is left
    assert sorted(path.name for path in saved.iterdir()) == ["data.json", "files", "manifest.json"]
    everything = (saved / "data.json").read_text(encoding="utf-8") + (saved / "manifest.json").read_text()
    token = filled.headers["Authorization"].split()[1]
    assert hashlib.sha256(token.encode()).hexdigest() not in everything  # sign-ins are not saved
    assert PASSWORD not in everything

    delete_everything()
    nobody_is_asked(monkeypatch)  # there is nothing to overwrite
    assert backup.restore(str(saved)) == 0

    assert_restored(before[0])
    assert contents(settings.files_path) == before[1]
    assert answers(client) == told
    assert filled.get("/v1/admin/mushafs").status_code == 401  # signed out
    assert client.post("/v1/admin/login", json={"email": EMAIL, "password": PASSWORD}).status_code == 200
    assert migrate() == []


def test_restore_preserves_edits_and_removals_of_initial_authorities(
    admin: TestClient, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jordan = "/v1/admin/hijri/JO/general-iftaa-department"
    names = {"name_ar": "جهة للاختبار", "name_en": "Edited authority"}
    assert admin.put(jordan, json=names).status_code == 200
    assert admin.put(f"{jordan}/months/1447-09", json={"starts_on": "2026-02-18"}).status_code == 201
    assert admin.delete("/v1/admin/hijri/LB/dar-al-fatwa").status_code == 204
    before = client.get("/v1/hijri").json()
    saved = backup.backup(str(tmp_path / "backups"))
    assert admin.delete("/v1/admin/hijri/SA/supreme-court").status_code == 204

    answer_with(monkeypatch, phrase())
    assert backup.restore(str(saved)) == 0
    assert migrate() == []
    assert client.get("/v1/hijri").json() == before


def test_restore_before_007_adds_only_missing_countries(
    admin: TestClient, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with connect() as open_db:
        open_db.execute("DELETE FROM hijri_authorities")
        open_db.execute(
            "DELETE FROM schema_migrations "
            "WHERE name IN ('007_hijri_authorities.sql', '008_hijri_authorities_bh_sd_mr.sql')"
        )
    path = "/v1/admin/hijri/IQ/earlier"
    names = {"name_ar": "جهة للاختبار", "name_en": "Earlier authority"}
    assert admin.put(path, json=names).status_code == 201
    assert admin.put(f"{path}/months/1447-09", json={"starts_on": "2026-02-18"}).status_code == 201
    [iraq] = client.get("/v1/hijri").json()["countries"]
    saved = backup.backup(str(tmp_path / "backups"))

    answer_with(monkeypatch, phrase())
    assert backup.restore(str(saved)) == 0
    countries = client.get("/v1/hijri").json()["countries"]
    assert len(countries) == 18
    assert [row for row in countries if row["country"] == "IQ"] == [iraq]
    [lebanon] = [row for row in countries if row["country"] == "LB"]
    assert len(lebanon["authorities"]) == 2


def test_008_adds_only_where_there_is_no_authority(client: TestClient, admin: TestClient) -> None:
    """A database that has run 007: a Bahrain typed by hand stays, and a removed authority stays removed."""
    with connect() as open_db:
        open_db.execute("DELETE FROM hijri_authorities WHERE country IN ('BH', 'SD', 'MR')")
        open_db.execute("DELETE FROM schema_migrations WHERE name = '008_hijri_authorities_bh_sd_mr.sql'")
    names = {"name_ar": "جهة للاختبار", "name_en": "Typed by hand"}
    assert admin.put("/v1/admin/hijri/BH/typed", json=names).status_code == 201
    assert admin.put("/v1/admin/hijri/BH/typed/months/1447-09", json={"starts_on": "2026-02-18"}).status_code == 201
    assert admin.delete("/v1/admin/hijri/SA/supreme-court").status_code == 204
    before = {row["country"]: row["authorities"] for row in client.get("/v1/hijri").json()["countries"]}

    assert migrate() == ["008_hijri_authorities_bh_sd_mr.sql"]

    after = {row["country"]: row["authorities"] for row in client.get("/v1/hijri").json()["countries"]}
    assert after.keys() - before.keys() == {"SD", "MR"}
    assert {country: after[country] for country in before} == before


def test_restore_names_the_authorities_it_would_undo(
    admin: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    names = {"name_ar": "جهة للاختبار", "name_en": "Changed since"}
    assert admin.put("/v1/admin/hijri/JO/general-iftaa-department", json=names).status_code == 200
    assert admin.put("/v1/admin/hijri/YE/added", json=names).status_code == 201
    assert admin.delete("/v1/admin/hijri/SA/supreme-court").status_code == 204

    answer_with(monkeypatch, "no")
    assert backup.restore(str(saved)) == 1
    assert (
        "WARNING: these Hijri authorities are not as they were in this backup, and the restore would undo that: "
        "JO/general-iftaa-department, SA/supreme-court, YE/added\n"
    ) in capsys.readouterr().out


def test_the_real_commands(database: str, filled: TestClient, tmp_path: Path) -> None:
    """./scripts.sh backup and restore, typed from another folder, with a relative name."""
    environment = {
        **os.environ, "ISLAMMOB_DATABASE_URL": database, "ISLAMMOB_FILES_DIR": str(settings.files_path),
    }

    def run(*arguments: str, typed: str = "") -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(ROOT / "scripts.sh"), *arguments], cwd=tmp_path, env=environment, input=typed,
            capture_output=True, text=True, timeout=120,
        )

    before = state()
    made = run("backup", "my backups")  # a space in the name
    assert made.returncode == 0, made.stdout + made.stderr
    [saved] = (tmp_path / "my backups").iterdir()
    assert str(saved.resolve()) in made.stdout

    delete_everything()
    restored = run("restore", f"my backups/{saved.name}")
    assert restored.returncode == 0, restored.stdout + restored.stderr
    assert_restored(before[0])
    assert contents(settings.files_path) == before[1]

    # Now there is data: without the words, nothing happens.
    once = state()
    for typed in ("", "yes\n"):
        refused = run("restore", str(saved), typed=typed)
        assert refused.returncode == 1 and "Nothing was restored." in refused.stdout
        assert "Traceback" not in refused.stderr
    assert state() == once
    confirmed = run("restore", str(saved), typed=f"{phrase()}\n")
    assert confirmed.returncode == 0, confirmed.stdout + confirmed.stderr
    assert_restored(before[0], held=once[0])
    assert contents(settings.files_path) == before[1]

    default = run("backup")
    assert default.returncode == 0, default.stdout + default.stderr
    assert len(list(backup.default_folder().iterdir())) == 1
    assert run("restore").returncode == 1
    assert run("restore", str(tmp_path / "nothing")).returncode == 1


@pytest.fixture
def new_database(tmp_path: Path) -> Iterator[str]:
    """The address of a database that does not exist yet. It is removed afterwards."""
    if not TEST_DATABASE:
        yield f"sqlite:///{tmp_path}/restored_dev.db"
        return
    name = "restored_from_nothing_test"

    def drop() -> None:
        db.close_idle()  # a database with an open connection cannot be removed
        with psycopg.connect(make_conninfo(TEST_DATABASE, dbname="postgres"), autocommit=True) as server:
            server.execute(f"DROP DATABASE IF EXISTS {name}")

    drop()
    yield make_conninfo(TEST_DATABASE, dbname=name)
    drop()


def test_restore_after_the_whole_database_is_gone(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new_database: str
) -> None:
    before = state()
    saved = backup.backup(str(tmp_path / "backups"))
    shutil.rmtree(settings.files_path)
    monkeypatch.setattr(settings, "database_url", new_database)
    nobody_is_asked(monkeypatch)
    assert backup.restore(str(saved)) == 0  # development makes the database itself
    assert_restored(before[0])
    assert contents(settings.files_path) == before[1]


def test_the_readme_steps_for_a_backup_older_than_a_withdrawal(
    filled: TestClient, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, new_database: str
) -> None:
    save(filled, "c_draft_then", 3)
    saved = backup.backup(str(tmp_path / "backups"))
    review(filled, "c_draft_then")
    show(filled, "c_draft_then")
    publish(filled, "d_later_copy", 4)
    lost = ["b_good_copy", "c_draft_then", "d_later_copy"]
    for mushaf_id in lost:
        withdraw(filled, mushaf_id, None)
    kept = {mushaf_id: saved_copy(filled, mushaf_id) for mushaf_id in lost}  # step 2: the file to keep
    with pytest.raises(backup.Refused, match=", ".join(lost)):
        backup.restore(str(saved))

    monkeypatch.setattr(settings, "database_url", new_database)
    monkeypatch.setattr("builtins.input", lambda _: phrase())  # asked: the files folder is not empty
    assert backup.restore(str(saved)) == 0
    token = client.post("/v1/admin/login", json={"email": EMAIL, "password": PASSWORD}).json()["token"]
    again = TestClient(filled.app, headers={"Authorization": f"Bearer {token}"})

    withdraw(again, "b_good_copy", None)  # published in the backup
    fields = ("name", "description", "language", "position", "sorah_to_page_numbers", "juz_to_page_numbers")
    for mushaf_id, created in (("c_draft_then", 200), ("d_later_copy", 201)):
        content = {field: kept[mushaf_id][field] for field in fields}
        for field, kind in (("pdf_file", "application/pdf"), ("preview_file", "image/png")):
            name = kept[mushaf_id][field]
            content[field] = upload(again, (settings.files_path / name).read_bytes(), kind)
            assert content[field] == name
        assert again.put(f"/v1/admin/mushafs/{mushaf_id}", json=content).status_code == created
        review(again, mushaf_id)
        show(again, mushaf_id)
        withdraw(again, mushaf_id, None)

    told = client.get("/v1/mushafs").json()
    assert told["mushafs"] == []
    assert [gone["id"] for gone in told["withdrawn"]] == ["a_wrong_copy", *lost]


def test_existing_data_is_replaced_only_after_the_words(
    filled: TestClient, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = state()
    saved = backup.backup(str(tmp_path / "backups"))
    set_latest(filled, "4.0.0")
    later = upload(filled, b"%PDF-uploaded after the backup")
    changed = state()

    for words in ("", "y", "replace", "replace islammob"):
        answer_with(monkeypatch, words)
        assert backup.restore(str(saved)) == 1
        assert state() == changed

    answer_with(monkeypatch, phrase())
    assert backup.restore(str(saved)) == 0
    assert_restored(before[0], held=changed[0])  # the change made since is still in the history
    assert contents(settings.files_path) == changed[1]  # no file is deleted
    assert client.get(f"/v1/files/{later}").status_code == 404  # and the later one is not served


def test_a_damaged_file_on_the_server_is_repaired(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = state()
    saved = backup.backup(str(tmp_path / "backups"))
    damaged, lost = sorted(before[1])[:2]
    (settings.files_path / damaged).write_bytes(b"damaged")
    (settings.files_path / lost).unlink()

    answer_with(monkeypatch, phrase())
    assert backup.restore(str(saved)) == 0
    assert_restored(before[0])
    assert contents(settings.files_path) == before[1]


def edit_data(saved: Path, change: Callable[[dict], None]) -> None:
    """Changes data.json and makes the manifest agree with it, as a careful forger would."""
    data = json.loads((saved / "data.json").read_text(encoding="utf-8"))
    change(data)
    content = json.dumps(data).encode()
    (saved / "data.json").write_bytes(content)
    manifest = json.loads((saved / "manifest.json").read_text())
    manifest["rows"] = {table: len(found) for table, found in data.items()}
    manifest["data_sha256"] = hashlib.sha256(content).hexdigest()
    (saved / "manifest.json").write_text(json.dumps(manifest))


def edit_manifest(saved: Path, **values: object) -> None:
    manifest = json.loads((saved / "manifest.json").read_text())
    (saved / "manifest.json").write_text(json.dumps({**manifest, **values}))


def a_pdf(saved: Path) -> Path:
    return next((saved / "files").glob("*.pdf"))


def flip_one_byte(path: Path) -> None:
    content = path.read_bytes()
    path.write_bytes(content[:-1] + bytes([content[-1] ^ 1]))  # the size stays the same


BREAKS: dict[str, Callable[[Path], object]] = {
    "a file with one byte changed": lambda saved: flip_one_byte(a_pdf(saved)),
    "a file cut short": lambda saved: a_pdf(saved).write_bytes(b"%PDF-"),
    "a file missing": lambda saved: a_pdf(saved).unlink(),
    "no manifest": lambda saved: (saved / "manifest.json").unlink(),
    "no data": lambda saved: (saved / "data.json").unlink(),
    "a manifest cut short": lambda saved: (saved / "manifest.json").write_text('{"format": 1,'),
    "a manifest that is a list": lambda saved: (saved / "manifest.json").write_text("[]"),
    "another format": lambda saved: edit_manifest(saved, format=2),
    "no environment": lambda saved: edit_manifest(saved, environment="staging"),
    "no date": lambda saved: edit_manifest(saved, created_at=None),
    "changed rows": lambda saved: flip_one_byte(saved / "data.json"),
    "a row taken away": lambda saved: edit_manifest(saved, rows={"app_settings": 0}),
    "a newer server's backup": lambda saved: edit_manifest(saved, migrations=["999_later.sql"]),
    "a path as a file name": lambda saved: edit_data(
        saved, lambda data: data["files"][0].update(name="../../outside.pdf")
    ),
    "a query as a column": lambda saved: edit_data(
        saved, lambda data: data["app_settings"][0].update({"platform) VALUES (1); --": "x"})
    ),
    "a copy without its file": lambda saved: edit_data(saved, lambda data: data["files"].clear()),
    "a table it may not fill": lambda saved: edit_data(saved, lambda data: data.update(admin_tokens=[])),
}


@pytest.mark.parametrize("break_it", BREAKS.values(), ids=BREAKS.keys())
def test_a_broken_backup_is_refused_and_nothing_is_touched(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, break_it: Callable[[Path], object]
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    break_it(saved)
    before = state()
    nobody_is_asked(monkeypatch)
    with pytest.raises(backup.Refused):
        backup.restore(str(saved))
    assert state() == before


def test_a_restore_that_fails_half_way_changes_nothing(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    # The same platform twice: the database refuses the second row, after the old tables are already dropped.
    edit_data(saved, lambda data: data["app_settings"].append(dict(data["app_settings"][0])))
    set_latest(filled, "4.0.0")
    before = state()
    answer_with(monkeypatch, phrase())
    assert backup.restore(str(saved)) == 1
    assert state() == before
    assert "left as it was" in capsys.readouterr().out


@pytest.mark.parametrize(("made_in", "restored_in"), [("development", "production"), ("production", "development")])
def test_development_and_production_are_never_mixed(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, made_in: str, restored_in: str
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    edit_manifest(saved, environment=made_in)
    before = state()
    nobody_is_asked(monkeypatch)
    monkeypatch.setattr(settings, "environment", restored_in)
    with pytest.raises(backup.Refused, match="never mixed"):
        backup.restore(str(saved))
    assert state() == before


@pytest.mark.parametrize(
    ("environment", "name"),
    [("development", "islammob"), ("development", "postgres"), ("production", "islammob_dev"),
     ("production", "islammob_test")],
)
def test_the_database_that_opened_must_belong_to_the_environment(
    monkeypatch: pytest.MonkeyPatch, environment: str, name: str
) -> None:
    class Opened:
        postgres = True

        def one(self, query: str) -> dict:
            return {"name": name}

    monkeypatch.setattr(settings, "environment", environment)
    with pytest.raises(backup.Refused, match=name):
        backup._database_name(Opened())


@pytest.mark.parametrize("gone_from_the_backup", [False, True])
def test_a_restore_never_brings_back_a_withdrawn_copy(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, gone_from_the_backup: bool
) -> None:
    if gone_from_the_backup:  # added and withdrawn after the backup: phones must still be told to remove it
        saved = backup.backup(str(tmp_path / "backups"))
        publish(filled, "c_later_copy", 3)
        withdraw(filled, "c_later_copy", None)
        lost = "c_later_copy"
    else:  # published in the backup, withdrawn since
        saved = backup.backup(str(tmp_path / "backups"))
        withdraw(filled, "b_good_copy", None)
        lost = "b_good_copy"
    before = state()
    nobody_is_asked(monkeypatch)
    with pytest.raises(backup.Refused, match=lost):
        backup.restore(str(saved))
    assert state() == before


def test_a_copy_hidden_since_is_named_before_the_question(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    hide(filled, "b_good_copy")
    assert warnings(saved, monkeypatch, capsys) == [
        "WARNING: phones would see these Quran copies again: b_good_copy"
    ]


def warnings(saved: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> list[str]:
    """What is warned about before the question. The answer is no, so nothing may change."""
    before = state()
    capsys.readouterr()

    def no(question: str) -> str:
        print("THE QUESTION")
        return "no"

    monkeypatch.setattr("builtins.input", no)
    assert backup.restore(str(saved)) == 1
    assert state() == before
    said = capsys.readouterr().out.split("THE QUESTION")[0]
    return [line for line in said.splitlines() if line.startswith("WARNING")]


def test_published_copies_that_would_vanish_are_named_before_the_question(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    save(filled, "c_draft_then", 3)
    publish(filled, "d_hidden_then", 4)
    hide(filled, "d_hidden_then")
    saved = backup.backup(str(tmp_path / "backups"))
    review(filled, "c_draft_then")
    show(filled, "c_draft_then")  # a draft in the backup
    show(filled, "d_hidden_then")  # hidden in the backup
    publish(filled, "e_new_copy", 5)  # not in the backup
    publish(filled, "f_new_then_hidden", 6)  # phones may have it already
    hide(filled, "f_new_then_hidden")
    save(filled, "g_never_published", 7)  # phones never saw it

    assert warnings(saved, monkeypatch, capsys) == [
        "WARNING: published since this backup, these Quran copies would vanish from the server: "
        "c_draft_then, d_hidden_then, e_new_copy, f_new_then_hidden"
    ]


def test_a_later_failed_review_that_would_be_undone_is_named_before_the_question(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    save(filled, "c_checked_then", 3)
    review(filled, "c_checked_then")
    save(filled, "d_failed_before", 4)
    review(filled, "d_failed_before", "failed")
    saved = backup.backup(str(tmp_path / "backups"))
    hide(filled, "b_good_copy")
    review(filled, "b_good_copy", "failed")
    review(filled, "c_checked_then", "failed")

    assert warnings(saved, monkeypatch, capsys) == [
        "WARNING: phones would see these Quran copies again: b_good_copy",
        "WARNING: these Quran copies failed a review since this backup, and the restore would undo that: "
        "b_good_copy, c_checked_then",
    ]


def test_a_riwayah_that_would_go_back_is_named_before_the_question(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    saved = backup.backup(str(tmp_path / "backups"))
    copy = saved_copy(filled, "b_good_copy")
    fields = (
        "name", "description", "language", "preview_file", "pdf_file", "position",
        "sorah_to_page_numbers", "juz_to_page_numbers",
    )
    content = {field: copy[field] for field in fields}
    hide(filled, "b_good_copy")
    answer = filled.put("/v1/admin/mushafs/b_good_copy", json={**content, "riwayah": "رواية حفص عن عاصم"})
    assert answer.status_code == 200
    review(filled, "b_good_copy")
    show(filled, "b_good_copy")

    assert warnings(saved, monkeypatch, capsys) == [
        "WARNING: the riwayah of these Quran copies changed since this backup, and the restore would undo that: "
        "b_good_copy"
    ]


def test_an_older_backup_is_brought_up_to_date(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = state()
    saved = backup.backup(str(tmp_path / "backups"))

    newer = tmp_path / "migrations"  # the code after an update: one more file
    shutil.copytree(db.MIGRATIONS, newer)
    (newer / "999_note.sql").write_text("ALTER TABLE mushafs ADD COLUMN note TEXT NOT NULL DEFAULT 'new';")
    monkeypatch.setattr(db, "MIGRATIONS", newer)
    monkeypatch.setattr(backup, "MIGRATIONS", newer)

    delete_everything()
    assert backup.restore(str(saved)) == 0
    after = rows()
    assert {"name": "999_note.sql"} in after["schema_migrations"]
    assert [copy.pop("note") for copy in after["mushafs"]] == ["new", "new"]
    assert after["mushafs"] == before[0]["mushafs"]


def test_no_backup_is_made_when_a_file_is_missing_or_damaged(filled: TestClient, tmp_path: Path) -> None:
    into = tmp_path / "backups"
    name = sorted(contents(settings.files_path))[0]
    path = settings.files_path / name
    for spoil in (lambda: path.write_bytes(b"damaged"), path.unlink):
        spoil()
        with pytest.raises(backup.Refused) as refused:
            backup.backup(str(into))
        assert str(refused.value) == (
            f"No backup was made: the file {name} is missing or damaged in the files folder "
            f"{settings.files_path}. Upload that file again, or copy it into that folder from the folder "
            '"files" of an older backup. Then make the backup.'
        )
    assert list(into.iterdir()) == []


def test_a_backup_never_goes_into_the_project_or_the_files_folder(filled: TestClient) -> None:
    for folder in (ROOT, ROOT / "backups", settings.files_path, settings.files_path / "backups"):
        with pytest.raises(backup.Refused, match="outside"):
            backup.backup(str(folder))
    assert not (ROOT / "backups").exists()
    assert not (settings.files_path / "backups").exists()


def test_two_backups_at_the_same_moment_are_both_kept(
    filled: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = clock.utc_now()
    monkeypatch.setattr(clock, "utc_now", lambda: now)
    first, second = (backup.backup(str(tmp_path / "backups")) for _ in range(2))
    assert first != second and second.name == f"{first.name}-2"


def test_an_empty_database_without_tables_has_nothing_to_back_up(tmp_path: Path) -> None:
    delete_everything()
    with pytest.raises(backup.Refused, match="nothing to back up"):
        backup.backup(str(tmp_path / "backups"))


@pytest.mark.parametrize(
    "arguments", [["restore"], ["restore", "a", "b"], ["backup", "a", "b"], ["create-admin", "x"], []]
)
def test_wrong_words_after_a_command_do_nothing(arguments: list[str], capsys: pytest.CaptureFixture) -> None:
    assert manage.main(arguments) == 1
    assert "restore <folder of one backup>" in capsys.readouterr().out
