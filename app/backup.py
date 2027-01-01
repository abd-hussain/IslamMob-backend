"""./scripts.sh backup and restore: the database and the files folder together. The rules are in README.md.

A backup is a folder:  manifest.json   data.json   files/<sha256>.<ending>
data.json holds only the rows. The tables are made again by migrations/, so a backup of an older version of the
server can be restored by a newer one.
"""

import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Any

import psycopg

from app import clock, files, history, mushafs, storage
from app.db import MIGRATIONS, SQLITE, Database, connect, create_database_if_missing, run_migrations
from app.settings import PRACTICE_NAMES, settings

FORMAT = 1
PROJECT = Path(__file__).resolve().parent.parent
# A table comes before the tables that point to it.
SAVED = (
    "app_settings", "admin", "files", "mushafs", "hijri_authorities", "hijri_months",
    "referral_codes", "referred_installs", "history", "history_state",
)
# A restore does not replace these: it keeps what the server holds and what the backup holds together.
HISTORY = ("history", "history_state")
# Sign-ins and wrong tries. A restore ends every sign-in, so a token that was signed out never works again.
NOT_SAVED = ("admin_tokens", "login_failures")
COLUMN = re.compile(r"[a-z_][a-z0-9_]*")  # names from a backup become part of a query

Data = dict[str, list[dict[str, Any]]]


class Refused(ValueError):
    """Why nothing was done. The text is for the founder to read."""


def default_folder() -> Path:
    """Beside the files folder, and named after it: development and production never share one."""
    return settings.files_path.with_name(f"backups_of_{settings.files_path.name}")


def _known_migrations() -> list[str]:
    return sorted(file.name for file in MIGRATIONS.glob("*.sql"))


def _not_newer(migrations: list[str], what: str) -> None:
    if set(migrations) - set(_known_migrations()):
        raise Refused(f"{what} was made by a newer version of the server. Update this code first.")


def _begin(db: Database) -> None:
    """Everything that follows on this connection sees one moment, and is saved or undone as a whole."""
    db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ" if db.postgres else "BEGIN")


def _stop_other_changes(db: Database) -> None:
    """For the restore. Changes from the panel wait until it is done, so that none can be saved between reading
    the history and putting it back."""
    if not db.postgres:
        _begin(db)
    elif "history_state" in _tables(db):
        db.execute("LOCK TABLE history_state IN ACCESS EXCLUSIVE MODE")


def _database_name(db: Database) -> str:
    """The name of the database that really opened, which must belong to this environment."""
    if not db.postgres:  # SQLite: only to try the server, never production
        return Path(settings.database_url.removeprefix(SQLITE)).name
    name = db.one("SELECT current_database() AS name")["name"]
    if name.endswith(PRACTICE_NAMES) == (settings.environment == "production"):
        raise Refused(f'The database "{name}" does not belong to {settings.environment}. Nothing was done.')
    return name


def _tables(db: Database) -> set[str]:
    query = "SELECT name FROM sqlite_master WHERE type = 'table'"
    if db.postgres:
        query = "SELECT tablename AS name FROM pg_tables WHERE schemaname = current_schema()"
    return {row["name"] for row in db.execute(query).fetchall()}


def _read(db: Database) -> tuple[list[str], Data]:
    """The migrations that have run, and the rows of every table that is saved."""
    tables = _tables(db)
    migrations = []
    if "schema_migrations" in tables:
        migrations = sorted(row["name"] for row in db.execute("SELECT name FROM schema_migrations").fetchall())
    data = {
        table: [dict(row) for row in db.execute(f"SELECT * FROM {table}").fetchall()]
        for table in SAVED
        if table in tables
    }
    return migrations, data


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def check(folder: Path) -> tuple[dict[str, Any], Data]:
    """Reads the whole backup from the disk. Refuses it if anything is missing, cut short or changed."""
    broken = f"The backup {folder} is broken"
    try:
        manifest = json.loads((folder / "manifest.json").read_bytes())
        content = (folder / "data.json").read_bytes()
        known = manifest["environment"] in ("development", "production") and isinstance(manifest["created_at"], str)
        if manifest["format"] != FORMAT or not known:
            raise Refused(f"{broken}: manifest.json is not one this server understands.")
        if hashlib.sha256(content).hexdigest() != manifest["data_sha256"]:
            raise Refused(f"{broken}: data.json has changed since the backup was made.")
        data = json.loads(content)
        if not set(data) <= set(SAVED) or {table: len(rows) for table, rows in data.items()} != manifest["rows"]:
            raise Refused(f"{broken}: data.json does not hold what manifest.json says.")
        if not all(COLUMN.fullmatch(column) for rows in data.values() for row in rows for column in row):
            raise Refused(f"{broken}: data.json holds a column that cannot exist.")
        _not_newer(manifest["migrations"], "The backup")

        names = set()
        for row in data.get("files", []):
            name = row["name"]
            if not files.NAME.fullmatch(name):  # so that no path leads out of the folder
                raise Refused(f"{broken}: a file has a name the server never gives.")
            path = folder / "files" / name
            if not path.is_file():
                raise Refused(f"{broken}: the file {name} is missing.")
            if path.stat().st_size != row["size_bytes"] or _sha256(path) != name.split(".")[0]:
                raise Refused(f"{broken}: the file {name} is damaged (another SHA-256 or size).")
            names.add(name)
        for copy in data.get("mushafs", []):
            if not {copy["pdf_file"], copy["preview_file"]} - {None} <= names:
                raise Refused(f"{broken}: a Quran copy points to a file that is not in it.")
    except Refused:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise Refused(f"{broken} or is not a backup: it cannot be read.") from None
    return manifest, data


def _write(work: Path, migrations: list[str], data: Data, created_at: str) -> None:
    (work / "files").mkdir()
    store = storage.current()
    for row in data.get("files", []):
        name = row["name"]
        copy = work / "files" / name
        # The server's own file: said here, so that nobody takes it for a bad backup.
        if not store.fetch(name, copy) or _sha256(copy) != name.split(".")[0]:
            by_hand = ""
            if isinstance(store, storage.Folder):
                by_hand = ', or copy it into that folder from the folder "files" of an older backup'
            raise Refused(
                f"No backup was made: the file {name} is missing or damaged in {store.where}. "
                f"Upload that file again{by_hand}. Then make the backup."
            )
    content = json.dumps(data, ensure_ascii=False, indent=1).encode()
    (work / "data.json").write_bytes(content)
    manifest = {
        "format": FORMAT,
        "environment": settings.environment,
        "created_at": created_at,
        "migrations": migrations,
        "rows": {table: len(rows) for table, rows in data.items()},
        "data_sha256": hashlib.sha256(content).hexdigest(),
    }
    (work / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")


def backup(into: str | None = None) -> Path:
    """Makes a new backup folder and checks it. Changes nothing on the server."""
    parent = (Path(into).expanduser() if into else default_folder()).resolve()
    if parent.is_relative_to(PROJECT) or parent.is_relative_to(settings.files_path.resolve()):
        raise Refused("A backup goes outside the project (git) and outside the files folder. Choose another folder.")
    with connect() as db:
        _begin(db)  # the server may go on running: the rows are all of one moment
        _database_name(db)
        migrations, data = _read(db)
    if not migrations:
        raise Refused("There is nothing to back up: this database has no tables yet.")
    _not_newer(migrations, "The database")

    parent.mkdir(parents=True, exist_ok=True)
    created_at = clock.stamp(clock.utc_now())
    # Readable by this user only: it holds the admin's email and password hash. It gets its real name only
    # after the check, so a half-made backup is never taken for one.
    work = Path(tempfile.mkdtemp(prefix=".unfinished-", dir=parent))
    try:
        _write(work, migrations, data, created_at)
        check(work)
        name = f"{created_at.replace(':', '')}-{settings.environment}"
        final, number = parent / name, 1
        while final.exists():
            number += 1
            final = parent / f"{name}-{number}"
        work.rename(final)
    finally:
        shutil.rmtree(work, ignore_errors=True)  # gone already after the rename
    return final


def _must_not_come_back(now: Data, saved: Data) -> None:
    """A withdrawn Quran copy is never shown again, and phones must keep hearing that it is withdrawn."""
    withdrawn = {copy["id"] for copy in saved.get("mushafs", []) if copy["withdrawn_at"] is not None}
    lost = sorted(
        copy["id"] for copy in now.get("mushafs", []) if copy["withdrawn_at"] is not None and copy["id"] not in withdrawn
    )
    if lost:
        raise Refused(
            f"Nothing was restored. Withdrawn since this backup was made: {', '.join(lost)}. Restoring it would "
            "undo that. Use a backup made after the withdrawal (README.md, Backup and restore)."
        )


def _shown_again(now: Data, saved: Data) -> list[str]:
    """Copies that phones do not see today and would see after the restore."""
    today = {copy["id"]: mushafs.state_of(copy) for copy in now.get("mushafs", [])}
    return sorted(
        copy["id"]
        for copy in saved.get("mushafs", [])
        if mushafs.state_of(copy) == "published" and today.get(copy["id"], "published") != "published"
    )


def _would_vanish(now: Data, saved: Data) -> list[str]:
    """Published since the backup: afterwards the server would not show them, or not know they were published."""
    then = {copy["id"]: copy for copy in saved.get("mushafs", [])}
    gone = []
    for copy in now.get("mushafs", []):
        if copy["published_at"] is None:
            continue
        old = then.get(copy["id"])
        forgotten = old is None or old["published_at"] is None
        hidden_again = not forgotten and mushafs.state_of(copy) == "published" and mushafs.state_of(old) != "published"
        if forgotten or hidden_again:
            gone.append(copy["id"])
    return sorted(gone)


def _failed_reviews_undone(now: Data, saved: Data) -> list[str]:
    """Copies the reviewer has failed since the backup: the backup does not know that."""
    failed_then = {copy["id"] for copy in saved.get("mushafs", []) if copy["review_result"] == "failed"}
    return sorted(
        copy["id"]
        for copy in now.get("mushafs", [])
        if copy["review_result"] == "failed" and copy["id"] not in failed_then
    )


def _riwayah_undone(now: Data, saved: Data) -> list[str]:
    """Published copies whose riwayah was entered or corrected since the backup: the old label would be back."""
    then = {copy["id"]: copy for copy in saved.get("mushafs", [])}
    return sorted(
        copy["id"]
        for copy in now.get("mushafs", [])
        if copy["published_at"] is not None
        and copy["id"] in then
        and copy.get("riwayah") != then[copy["id"]].get("riwayah")  # a backup from before the field has none
    )


def _hijri_undone(now: Data, saved: Data) -> list[str]:
    """Announced months entered, corrected or removed since the backup: the old dates would be back."""
    if "hijri_months" not in now:  # a new database, or one from before the table
        return []

    def starts(data: Data) -> dict[tuple[str, str, str], str]:
        rows = data.get("hijri_months", [])
        return {(row["country"], row["authority"], row["month"]): row["starts_on"] for row in rows}

    today, then = starts(now), starts(saved)
    return [
        f"{country}/{authority} {month}"
        for country, authority, month in sorted(today.keys() | then.keys())
        if today.get((country, authority, month)) != then.get((country, authority, month))
    ]


def _authorities_undone(now: Data, saved: Data) -> list[str]:
    """Hijri authorities added, renamed or removed since the backup."""
    if "hijri_authorities" not in now:  # a new database, or one from before the table
        return []

    def names(data: Data) -> dict[tuple[str, str], tuple[str, str]]:
        rows = data.get("hijri_authorities", [])
        return {(row["country"], row["id"]): (row["name_ar"], row["name_en"]) for row in rows}

    today, then = names(now), names(saved)
    return [
        f"{country}/{authority}"
        for country, authority in sorted(today.keys() | then.keys())
        if today.get((country, authority)) != then.get((country, authority))
    ]


def _safety(copy: dict[str, Any] | None) -> dict[str, Any] | None:
    """What decides whether a Quran copy is shown, removed or replaced, and how it is labelled."""
    if copy is None:
        return None
    coming = copy["replacement_coming"]
    return {
        "state": mushafs.state_of(copy),
        "review_result": copy["review_result"],
        "riwayah": copy.get("riwayah"),
        "replaced_by": copy["replaced_by"],
        "replacement_coming": None if coming is None else bool(coming),  # SQLite keeps 0 and 1
    }


def _restored(now: Data, saved: Data, created_at: str) -> dict[str, Any]:
    """For the history: every Quran copy and every Hijri date that the restore changed."""

    def copies(data: Data) -> dict[str, dict[str, Any]]:
        return {copy["id"]: copy for copy in data.get("mushafs", [])}

    def months(data: Data) -> dict[tuple[str, str, str], str]:
        rows = data.get("hijri_months", [])
        return {(row["country"], row["authority"], row["month"]): row["starts_on"] for row in rows}

    def names(data: Data) -> dict[tuple[str, str], dict[str, str]]:
        rows = data.get("hijri_authorities", [])
        return {(row["country"], row["id"]): {key: row[key] for key in ("name_ar", "name_en")} for row in rows}

    copies_before, copies_after = copies(now), copies(saved)
    changed = []
    for mushaf_id in sorted(copies_before.keys() | copies_after.keys()):
        old, new = copies_before.get(mushaf_id), copies_after.get(mushaf_id)
        changes = history.differences(_safety(old), _safety(new))
        if not changes:
            continue
        replacement = None
        if {"replaced_by", "replacement_coming"} & {change["field"] for change in changes}:
            replacement = {
                "old": history.replacement_of(old, copies_before),
                "new": history.replacement_of(new, copies_after),
            }
        changed.append({**history.copy_then(new or old), "changes": changes, "replacement": replacement})

    months_before, months_after = months(now), months(saved)
    named = {**names(now), **names(saved)}  # as after the restore; as before for an authority it removed
    dates = [
        {
            "country": country,
            "authority": authority,
            "month": month,
            **named[country, authority],
            "old": months_before.get((country, authority, month)),
            "new": months_after.get((country, authority, month)),
        }
        for country, authority, month in sorted(months_before.keys() | months_after.keys())
        if months_before.get((country, authority, month)) != months_after.get((country, authority, month))
    ]
    return {"backup_made_at": created_at, "mushafs": changed, "hijri_months": dates}


def _said(field: str, value: Any) -> Any:
    if value is not None:
        return value
    return "not there" if field in ("state", "starts_on") else "none"


def _say_what_changed(restored: dict[str, Any]) -> None:
    """The same lists as the history's entry, for whoever ran the command."""
    lines = []
    for copy in restored["mushafs"]:
        changes = ", ".join(
            f"{change['field']} {_said(change['field'], change['old'])} -> {_said(change['field'], change['new'])}"
            for change in copy["changes"]
        )
        lines.append(f"  Quran copy {copy['id']}: {changes}")
    lines += [
        f"  Hijri {month['country']}/{month['authority']} {month['month']}: "
        f"{_said('starts_on', month['old'])} -> {_said('starts_on', month['new'])}"
        for month in restored["hijri_months"]
    ]
    unchanged = "No Quran copy (state, review, riwayah, replacement) or Hijri date changed."
    print("\n".join(["Changed by this restore:", *lines] if lines else [unchanged]))


def _files_on_server() -> set[str]:
    return {name for name in storage.current().names() if files.NAME.fullmatch(name)}


def _counts(data: Data) -> str:
    return ", ".join(f"{table} {len(data.get(table, []))}" for table in SAVED if table != "history_state")


def _confirmed(database: str) -> bool:
    phrase = f"replace {database}"
    try:
        return input(f'To replace it, type "{phrase}" and press Enter: ').strip() == phrase
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def _put_back_files(folder: Path, data: Data) -> None:
    """Adds the files that are missing or damaged. A file is named after its content, so none is ever changed."""
    settings.files_path.mkdir(parents=True, exist_ok=True)
    store = storage.current()
    for row in data.get("files", []):
        name = row["name"]
        try:
            if store.intact(name):
                continue
            with tempfile.NamedTemporaryFile(dir=settings.files_path, prefix=".upload-", delete=False) as new:
                part = Path(new.name)
            try:
                shutil.copyfile(folder / "files" / name, part)
                if _sha256(part) != name.split(".")[0]:
                    raise Refused(f"The file {name} did not arrive whole. The database was not changed.")
                store.put(part, name, row["content_type"])
            finally:
                part.unlink(missing_ok=True)
        except storage.Unavailable as why:
            raise Refused(f"{why}. The database was not changed.") from None


def _insert(db: Database, table: str, row: dict[str, Any]) -> None:
    columns = ", ".join(row)
    places = ", ".join(f":{column}" for column in row)
    db.execute(f"INSERT INTO {table} ({columns}) VALUES ({places})", **row)


def _replace_rows(db: Database, migrations: list[str], data: Data) -> None:
    for table in reversed((*SAVED, *NOT_SAVED, "schema_migrations")):
        db.execute(f"DROP TABLE IF EXISTS {table}")
    run_migrations(db, only=migrations)  # the tables as they were when the backup was made
    # Migrations can insert rows (007, 008). The backup includes edits and deletions of those rows.
    tables = _tables(db)
    for table in reversed(SAVED):
        if table in tables and table not in HISTORY:
            db.execute(f"DELETE FROM {table}")
    for table in SAVED:
        for row in [] if table in HISTORY else data.get(table, []):
            # A copy may name a replacement that is not in yet: those names are written afterwards.
            _insert(db, table, {**row, "replaced_by": None} if table == "mushafs" else row)
    for copy in data.get("mushafs", []):
        if copy["replaced_by"] is not None:
            db.execute(
                "UPDATE mushafs SET replaced_by = :replaced_by WHERE id = :id",
                replaced_by=copy["replaced_by"],
                id=copy["id"],
            )
    run_migrations(db)  # what is newer than the backup


def restore(source: str) -> int:
    """Puts a backup in place of what the server holds. 0: done."""
    folder = Path(source).expanduser().resolve()
    manifest, data = check(folder)  # before anything is touched
    if manifest["environment"] != settings.environment:
        raise Refused(
            f"Nothing was restored: this backup is from {manifest['environment']}, and this server is "
            f"{settings.environment}. The two are never mixed."
        )
    print(f"Backup of {manifest['created_at']}: {_counts(data)}. Checked, nothing is broken.")

    create_database_if_missing()
    with connect() as db:
        database = _database_name(db)
        migrations, now = _read(db)
    _not_newer(migrations, "The database")
    _must_not_come_back(now, data)

    on_server = _files_on_server()
    if any(now.values()) or on_server:
        where = storage.current().where
        print(f'The database "{database}" holds now: {_counts(now)}. Files in {where}: {len(on_server)}.')
        print("Everything in the database is replaced by the backup. Changes made since then are lost.")
        print("Only the history of changes is kept, and the restore is added to it.")
        if again := _shown_again(now, data):
            print(f"WARNING: phones would see these Quran copies again: {', '.join(again)}")
        if gone := _would_vanish(now, data):
            print(
                "WARNING: published since this backup, these Quran copies would vanish from the server: "
                f"{', '.join(gone)}"
            )
        if undone := _failed_reviews_undone(now, data):
            print(
                "WARNING: these Quran copies failed a review since this backup, and the restore would undo that: "
                f"{', '.join(undone)}"
            )
        if labels := _riwayah_undone(now, data):
            print(
                "WARNING: the riwayah of these Quran copies changed since this backup, and the restore would undo "
                f"that: {', '.join(labels)}"
            )
        if authorities := _authorities_undone(now, data):
            print(
                "WARNING: these Hijri authorities are not as they were in this backup, and the restore would undo "
                f"that: {', '.join(authorities)}"
            )
        if months := _hijri_undone(now, data):
            print(
                "WARNING: these announced Hijri months changed since this backup, and the restore would undo that: "
                f"{', '.join(months)}"
            )
        if not _confirmed(database):
            print("Nothing was restored.")
            return 1

    _put_back_files(folder, data)
    try:
        with connect() as db:
            _stop_other_changes(db)
            now = _read(db)[1]  # again: the question may have waited a long time
            _must_not_come_back(now, data)
            _replace_rows(db, manifest["migrations"], data)
            history.keep_after_restore(db, now, data)
            restored = _restored(now, data, manifest["created_at"])
            history.write(db, "restore", "restored", restore=restored)
    except (psycopg.Error, sqlite3.Error) as error:
        # Not the driver's text: it can quote what is in the rows.
        print(f"Restore failed ({type(error).__name__}). The database was left as it was.")
        return 1

    extra = len(on_server - {row["name"] for row in data.get("files", [])})
    if extra:
        where = storage.current().where
        print(f"{extra} files that are not in the backup were left in {where}. They are not served.")
    _say_what_changed(restored)
    print(f"Restored into {settings.environment}. Everyone who was signed in to the panel is signed out.")
    return 0
