"""The history of the changes saved through the admin panel. The rules are in docs/api.md, section 5, "History".

No user and no address is recorded, and no route changes or removes an entry.

Every change that is recorded does three things in one transaction: `hold` first, then the change, then `write`.
"""

import json
import secrets
from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app import clock
from app.auth import require_admin
from app.db import Database, connect

PAGE = 50
MOST_PER_PAGE = 100
Rows = list[dict[str, Any]]

admin = APIRouter(prefix="/v1/admin", tags=["admin: history"], dependencies=[Depends(require_admin)])


def hold(db: Database) -> None:
    """The first statement of every recorded change. Such changes then take turns until they are saved, so the
    old values read next are the ones replaced, and the ids grow in the order of saving."""
    db.execute("UPDATE history_state SET last_id = last_id")


def differences(before: Mapping[str, Any] | None, after: Mapping[str, Any] | None) -> Rows:
    """Only the fields that changed. None stands for nothing there: added, or removed."""
    before, after = before or {}, after or {}
    return [
        {"field": field, "old": before.get(field), "new": after.get(field)}
        for field in dict.fromkeys([*before, *after])
        if before.get(field) != after.get(field)
    ]


def copy_then(row: Any) -> dict[str, Any]:
    """What names a Quran copy in an entry, as it is at this moment."""
    row = dict(row)
    return {"id": row["id"], "name": row["name"], "riwayah": row.get("riwayah")}  # an old backup has no riwayah


def replacement_of(row: Any, copies: Mapping[str, Any]) -> dict[str, Any] | None:
    """The copy that `row` names as its replacement, as it is among `copies`. None: it names none."""
    return copy_then(copies[row["replaced_by"]]) if row and row["replaced_by"] else None


def write(db: Database, kind: str, action: str, **entry: Any) -> str:
    """Adds one entry, and gives its uid."""
    db.execute("UPDATE history_state SET last_id = last_id + 1")
    uid = secrets.token_hex(16)
    db.execute(
        "INSERT INTO history (id, uid, happened_at, entry) "
        "VALUES ((SELECT last_id FROM history_state), :uid, :now, :entry)",
        uid=uid,
        now=clock.stamp(clock.utc_now()),
        entry=json.dumps({"kind": kind, "action": action, **entry}, ensure_ascii=False),
    )
    return uid


def complete_review(uid: str, warnings: list[str]) -> None:
    """For a "failed" review only: it is saved before the PDF is read, so its warnings are added right after."""
    with connect() as db:
        hold(db)
        row = db.one("SELECT entry FROM history WHERE uid = :uid", uid=uid)
        if row:
            entry = json.loads(row["entry"])
            entry["review"]["warnings"] = warnings
            db.execute(
                "UPDATE history SET entry = :entry WHERE uid = :uid",
                uid=uid,
                entry=json.dumps(entry, ensure_ascii=False),
            )


def keep_after_restore(db: Database, now: Mapping[str, Rows], saved: Mapping[str, Rows]) -> None:
    """Puts the history back after a restore has made the tables again: what the server held just before (`now`)
    together with what the backup holds (`saved`), so that a restore never removes an entry."""
    held = now.get("history", [])
    known = {row["uid"] for row in held}
    more = [row for row in saved.get("history", []) if row["uid"] not in known]
    if more:  # a new database, or one that went its own way: put both in the order of time
        held = sorted([*held, *more], key=lambda row: (row["happened_at"], row["id"]))
        held = [{**row, "id": number} for number, row in enumerate(held, start=1)]
    db.execute("DELETE FROM history")
    for row in held:
        db.execute("INSERT INTO history (id, uid, happened_at, entry) VALUES (:id, :uid, :happened_at, :entry)", **row)

    started = [row["started_at"] for data in (now, saved) for row in data.get("history_state", [])]
    started.append(db.one("SELECT started_at FROM history_state")["started_at"])
    db.execute(
        "UPDATE history_state SET started_at = :started, last_id = :last",
        started=min(filter(None, started)),
        last=max((row["id"] for row in held), default=0),
    )


class Change(BaseModel):
    field: str
    old: str | int | bool | None
    new: str | int | bool | None


class CopyThen(BaseModel):
    """A Quran copy as it was at that moment."""

    id: str
    name: str
    riwayah: str | None


class ReviewThen(BaseModel):
    result: str
    date: str
    note: str
    warnings: list[str] | None
    no_page_missing_or_repeated: bool | None


class ReplacementThen(BaseModel):
    """The replacement before and after, each as it was at that moment. None: no copy named."""

    old: CopyThen | None
    new: CopyThen | None


class CopyRestored(CopyThen):
    changes: list[Change]
    replacement: ReplacementThen | None


class MonthRestored(BaseModel):
    country: str
    authority: str
    month: str
    name_ar: str
    name_en: str
    old: str | None
    new: str | None


class Restored(BaseModel):
    backup_made_at: str
    mushafs: list[CopyRestored]
    hijri_months: list[MonthRestored]


class CurrentSettings(BaseModel):
    latest_version: str
    min_supported_version: str
    corrects_prayer_times: bool


class CurrentMonth(BaseModel):
    authority_exists: bool
    starts_on: str | None


class Entry(BaseModel):
    id: int
    at: str
    kind: str
    action: str
    platform: str | None = None
    mushaf: CopyThen | None = None
    country: str | None = None
    authority: str | None = None
    month: str | None = None
    name_ar: str | None = None
    name_en: str | None = None
    changes: list[Change] = []
    replacement: ReplacementThen | None = None
    review: ReviewThen | None = None
    restore: Restored | None = None
    current: CurrentSettings | CurrentMonth | None = None


class History(BaseModel):
    started_at: str
    older: int | None
    entries: list[Entry]


@admin.get("/history")
def history(
    before: Annotated[int | None, Query(ge=1, le=2**31 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=MOST_PER_PAGE)] = PAGE,
) -> History:
    """Newest first. With each old version or date comes what is saved now, to judge whether it can be used again."""
    older_than = "" if before is None else "WHERE id < :before "
    values = {} if before is None else {"before": before}
    with connect() as db:
        # history_state is asked first: a restore holds that table, and this then waits for it.
        started_at = db.one("SELECT started_at FROM history_state")["started_at"]
        rows = db.execute(
            f"SELECT id, happened_at, entry FROM history {older_than}ORDER BY id DESC LIMIT :limit",
            limit=limit + 1,  # one more, to know whether there are older ones
            **values,
        ).fetchall()
        settings = {row["platform"]: row for row in db.execute("SELECT * FROM app_settings").fetchall()}
        authorities = {
            (row["country"], row["id"])
            for row in db.execute("SELECT country, id FROM hijri_authorities").fetchall()
        }
        months = {
            (row["country"], row["authority"], row["month"]): row["starts_on"]
            for row in db.execute("SELECT * FROM hijri_months").fetchall()
        }

    entries = []
    for row in rows[:limit]:
        entry = Entry(id=row["id"], at=row["happened_at"], **json.loads(row["entry"]))
        if entry.kind == "app_settings" and entry.platform in settings:
            entry.current = CurrentSettings(**dict(settings[entry.platform]))
        elif entry.kind == "hijri_month":
            entry.current = CurrentMonth(
                authority_exists=(entry.country, entry.authority) in authorities,
                starts_on=months.get((entry.country, entry.authority, entry.month)),
            )
        entries.append(entry)
    older = entries[-1].id if len(rows) > limit else None
    return History(started_at=started_at, older=older, entries=entries)
