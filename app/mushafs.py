"""The Quran copies (Mushafs). The rules are in docs/api.md, sections 4 and 5.

Two rules protect the reader, and every route here keeps them:
- Nothing new reaches phones without a passed review of the Islamic Reviewer.
- A copy that was published is never changed. A correction is a new copy. The one exception is the
  riwayah, a label beside the Quran file: it can be changed while the copy is hidden, and then needs a
  new passed review.

Every change is written only if the copy still has the `revision` it was read with.
"""

import json
import re
import sqlite3
from contextlib import suppress
from datetime import date, timedelta
from typing import Annotated, Any, Literal

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app import clock, files, history
from app.auth import require_admin
from app.db import Database, connect

# Ids made here. Imported ones keep the name Firebase had, and follow the wider rule of the phone.
NEW_ID = re.compile(r"[a-z0-9][a-z0-9_-]{2,39}")
PHONE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
SORAH_KEYS = [f"quranSorahName{number}" for number in range(1, 115)]
JUZ_KEYS = [str(number) for number in range(1, 31)]
PAGE_LISTS = {"sorah_to_page_numbers": SORAH_KEYS, "juz_to_page_numbers": JUZ_KEYS}
PREVIEW_ENDINGS = (".jpg", ".png", ".webp")
CHANGED_MEANWHILE = "The copy was changed at the same time: load it again"

public = APIRouter(prefix="/v1", tags=["mushafs"])
admin = APIRouter(prefix="/v1/admin", tags=["admin: mushafs"], dependencies=[Depends(require_admin)])

State = Literal["draft", "checked", "published", "hidden", "withdrawn"]


class Pdf(BaseModel):
    url: str
    size_bytes: int
    sha256: str


class AdminPdf(Pdf):
    page_count: int | None


class Mushaf(BaseModel):
    id: str
    name: str
    description: str
    language: str
    riwayah: str | None
    preview_url: str | None
    pdf: Pdf
    sorah_to_page_numbers: dict[str, int]
    juz_to_page_numbers: dict[str, int]


class Withdrawn(BaseModel):
    id: str
    replaced_by: str | None
    replacement_coming: bool


class PublicList(BaseModel):
    mushafs: list[Mushaf]
    withdrawn: list[Withdrawn]


class Review(BaseModel):
    result: str
    date: str
    note: str


class Copy(Mushaf):
    """A copy as the admin panel sees it."""

    pdf: AdminPdf
    preview_file: str | None
    pdf_file: str
    position: int
    hidden: bool
    state: State
    revision: int
    review: Review | None
    published_at: str | None
    withdrawn_at: str | None
    replaced_by: str | None
    replacement_coming: bool | None
    updated_at: str


class Copies(BaseModel):
    mushafs: list[Copy]


# Strict: numbers are not accepted as text, nor text as numbers.
class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class CopyContent(Body):
    """Only the types. The rules are checked by `_check`, on the values that differ from the saved ones."""

    name: str
    description: str
    language: str
    preview_file: str | None
    pdf_file: str
    sorah_to_page_numbers: dict[str, int]
    juz_to_page_numbers: dict[str, int]
    position: int
    # May be left out: then the saved one stays, so a caller that does not know the field never erases it.
    riwayah: str | None = None


class NewReview(Body):
    revision: int
    result: Literal["passed", "failed"]
    date: str
    note: Annotated[str, Field(max_length=500)] = ""
    # The panel's tick. Only the history keeps it.
    no_page_missing_or_repeated: bool | None = None


class Publish(Body):
    revision: int
    confirm_pdf_sha256: str | None = None


class Withdraw(Body):
    revision: int
    confirm_id: str
    replaced_by: str | None
    replacement_coming: bool

    @model_validator(mode="after")
    def a_named_replacement_is_coming(self) -> "Withdraw":
        if self.replaced_by is not None and not self.replacement_coming:
            raise ValueError("with a copy in replaced_by, replacement_coming is true")
        return self


def _wrong(where: str, field: str, message: str) -> RequestValidationError:
    """A 422 that looks like every other one."""
    return RequestValidationError([{"type": "value_error", "loc": (where, field), "msg": message}])


def _can_be_saved(text: str) -> bool:
    """The database takes no zero character and no half of a character."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return "\0" not in text


def state_of(row: Any) -> State:
    if row["withdrawn_at"] is not None:
        return "withdrawn"
    if row["published_at"] is None:
        return "checked" if row["review_result"] == "passed" else "draft"
    return "hidden" if row["hidden"] else "published"


def all_rows(db: Database) -> dict[str, Any]:
    """Every copy by id, in the order to show them. There are only a few."""
    rows = db.execute("SELECT * FROM mushafs").fetchall()
    return {row["id"]: row for row in sorted(rows, key=lambda row: (row["position"], row["id"]))}


def _sizes(db: Database) -> dict[str, int]:
    return {row["name"]: row["size_bytes"] for row in db.execute("SELECT name, size_bytes FROM files").fetchall()}


def saved_content(row: Any) -> dict[str, Any]:
    """The fields of CopyContent, as saved."""
    content = {field: row[field] for field in CopyContent.model_fields}
    for field in PAGE_LISTS:
        content[field] = json.loads(content[field])
    return content


def _phone_fields(row: Any, sizes: dict[str, int]) -> dict[str, Any]:
    content = saved_content(row)
    return {
        "id": row["id"],
        "name": content["name"],
        "description": content["description"],
        "language": content["language"],
        "riwayah": content["riwayah"],
        "preview_url": files.url(content["preview_file"]) if content["preview_file"] else None,
        "pdf": {
            "url": files.url(content["pdf_file"]),
            "size_bytes": sizes[content["pdf_file"]],
            "sha256": content["pdf_file"].removesuffix(".pdf"),
        },
        "sorah_to_page_numbers": content["sorah_to_page_numbers"],
        "juz_to_page_numbers": content["juz_to_page_numbers"],
    }


def _copy(row: Any, sizes: dict[str, int], page_count: int | None) -> Copy:
    review = None
    if row["review_result"]:
        review = Review(result=row["review_result"], date=row["review_date"], note=row["review_note"])
    coming = row["replacement_coming"]
    fields = _phone_fields(row, sizes)
    fields["pdf"]["page_count"] = page_count
    return Copy(
        **fields,
        preview_file=row["preview_file"],
        pdf_file=row["pdf_file"],
        position=row["position"],
        hidden=bool(row["hidden"]),
        state=state_of(row),
        revision=row["revision"],
        review=review,
        published_at=row["published_at"],
        withdrawn_at=row["withdrawn_at"],
        replaced_by=row["replaced_by"],
        replacement_coming=None if coming is None else bool(coming),
        updated_at=row["updated_at"],
    )


def _instead_of(row: Any, rows: dict[str, Any]) -> Withdrawn:
    """What a phone does after it removed this copy. A replacement that was withdrawn too is followed."""
    target, coming = row["replaced_by"], bool(row["replacement_coming"])
    seen = {row["id"]}
    while target in rows and target not in seen and rows[target]["withdrawn_at"] is not None:
        seen.add(target)
        target, coming = rows[target]["replaced_by"], bool(rows[target]["replacement_coming"])
    if target is not None and (target not in rows or state_of(rows[target]) != "published"):
        target, coming = None, True  # hidden for now: the fix is coming
    return Withdrawn(id=row["id"], replaced_by=target, replacement_coming=coming)


@public.get("/mushafs")
def mushafs() -> PublicList:
    with connect() as db:
        rows = all_rows(db)
        sizes = _sizes(db)
    return PublicList(
        mushafs=[Mushaf(**_phone_fields(row, sizes)) for row in rows.values() if state_of(row) == "published"],
        withdrawn=sorted(
            (_instead_of(row, rows) for row in rows.values() if state_of(row) == "withdrawn"), key=lambda gone: gone.id
        ),
    )


@admin.get("/mushafs")
def all_mushafs() -> Copies:
    with connect() as db:
        rows = all_rows(db)
        sizes = _sizes(db)
    names = {row["pdf_file"] for row in rows.values()}
    counts = files.page_counts({name: sizes[name] for name in names})
    return Copies(mushafs=[_copy(row, sizes, counts[row["pdf_file"]]) for row in rows.values()])


def _find(rows: dict[str, Any], mushaf_id: str) -> Any:
    row = rows.get(mushaf_id)
    if row is None:
        raise HTTPException(404, "No such copy")
    return row


def _current(row: Any, revision: int) -> None:
    if row["revision"] != revision:
        raise HTTPException(409, "The copy has changed since you looked at it: load it again")


def _change(db: Database, row: Any, **values: Any) -> None:
    """Saves the new values, unless somebody changed the copy since it was read."""
    values.update(revision=row["revision"] + 1, updated_at=clock.stamp(clock.utc_now()))
    columns = ", ".join(f"{column} = :{column}" for column in values)  # the names come from this file only
    changed = db.execute(
        f"UPDATE mushafs SET {columns} WHERE id = :id AND revision = :was",
        **values,
        id=row["id"],
        was=row["revision"],
    ).rowcount
    if not changed:
        raise HTTPException(409, CHANGED_MEANWHILE)


def _read_back(db: Database, mushaf_id: str) -> tuple[Any, dict[str, int]]:
    """The copy as this transaction leaves it, for `_answer`."""
    return _find(all_rows(db), mushaf_id), _sizes(db)


def _answer(row: Any, sizes: dict[str, int]) -> Copy:
    """Reads the PDF, so only call it after the change is saved: a slow file never delays a change."""
    name = row["pdf_file"]
    return _copy(row, sizes, files.page_count(name, sizes[name]))


def _answer_at_once(row: Any, sizes: dict[str, int]) -> Copy:
    """For hiding and withdrawing a wrong copy: the answer does not wait for R2 either."""
    name = row["pdf_file"]
    return _copy(row, sizes, files.page_count_without_r2(name, sizes[name]))


def check_field(field: str, value: Any, sizes: dict[str, int]) -> None:
    """The rule of one field, see the table in docs/api.md."""
    if field == "riwayah" and value is None:
        return  # not entered yet
    if field in ("name", "description", "riwayah"):
        longest = 500 if field == "description" else 100
        if not (value.strip() and len(value) <= longest and _can_be_saved(value)):
            raise _wrong("body", field, f"Text, 1 to {longest} characters, not only spaces")
    elif field == "language":
        if value not in ("ar", "en"):
            raise _wrong("body", field, "ar or en")
    elif field == "pdf_file":
        if value not in sizes or not value.endswith(".pdf"):
            raise _wrong("body", field, "The name of an uploaded pdf")
    elif field == "preview_file":
        if value not in sizes or not value.endswith(PREVIEW_ENDINGS):
            raise _wrong("body", field, "The name of an uploaded jpg, png or webp")
    elif field == "position":
        if not 1 <= value <= 1000:
            raise _wrong("body", field, "A whole number from 1 to 1000")
    else:
        keys = PAGE_LISTS[field]
        if set(value) != set(keys):
            raise _wrong("body", field, f"Exactly the keys {keys[0]} to {keys[-1]}")
        pages = [value[key] for key in keys]
        if pages[0] < 1 or pages != sorted(pages):
            raise _wrong("body", field, "Pages from 1 up, never going backwards")


def for_the_database(content: dict[str, Any]) -> dict[str, Any]:
    for field, keys in PAGE_LISTS.items():
        if field in content:  # written in the order of the sorahs and juz
            content[field] = json.dumps({key: content[field][key] for key in keys if key in content[field]})
    return content


def _pdf_pages(mushaf_id: str) -> tuple[str, int | None]:
    """The copy's PDF and how many pages it has, None when they cannot be counted."""
    with connect() as db:
        name = _find(all_rows(db), mushaf_id)["pdf_file"]
        size = _sizes(db)[name]
    return name, files.page_count(name, size, note_if_no_answer=True)


def _past_the_end(row: Any, pages: int) -> str:
    """The first sorah and the first juz that start after page `pages`, and how many more do. "" when none."""
    found = []
    for field, one, many in (("sorah_to_page_numbers", "surah", "surahs"), ("juz_to_page_numbers", "juz", "juz")):
        starts = json.loads(row[field])
        past = [(number, starts[key]) for number, key in enumerate(PAGE_LISTS[field], 1) if starts[key] > pages]
        if past:
            (number, page), more = past[0], len(past) - 1
            others = f" (and {more} more {one if more == 1 else many})" if more else ""
            found.append(f"{one} {number} starts on page {page}{others}")
    return "; ".join(found)


def _as_recorded(row: Any) -> dict[str, Any]:
    """What the history compares: every start page is a field of its own."""
    values = saved_content(row)
    for field in PAGE_LISTS:
        values.update({f"{field}.{key}": page for key, page in values.pop(field).items()})
    coming = row["replacement_coming"]
    values.update(
        state=state_of(row),
        review_result=row["review_result"],
        review_date=row["review_date"],
        review_note=row["review_note"],
        replaced_by=row["replaced_by"],
        replacement_coming=None if coming is None else bool(coming),
    )
    return values


def _record(db: Database, action: str, before: Any, after: Any, **more: Any) -> str | None:
    """Adds the change to the history, with the copy's id, name and riwayah as they are now. A review is kept
    also when it says again what was saved."""
    changes = history.differences(
        None if before is None else _as_recorded(before), None if after is None else _as_recorded(after)
    )
    if not changes and action != "reviewed":
        return None
    row = before if after is None else after
    return history.write(db, "mushaf", action, mushaf=history.copy_then(row), changes=changes, **more)


def _page_warnings(pages: int | None, row: Any) -> list[str]:
    if pages is None:
        return ["page_count_unknown"]
    return ["start_page_past_end"] if _past_the_end(row, pages) else []


@admin.put("/mushafs/{id}", responses={201: {"model": Copy}})
def save_mushaf(id: str, new: CopyContent, response: Response) -> Copy:
    content = new.model_dump()
    if "riwayah" not in new.model_fields_set:
        del content["riwayah"]
    with connect() as db:
        history.hold(db)
        rows = all_rows(db)
        sizes = _sizes(db)
        row = rows.get(id)
        if row is None:
            if not NEW_ID.fullmatch(id):
                raise _wrong("path", "id", "3 to 40 of a-z 0-9 _ -, starting with a letter or digit")
            changed = content
        else:
            saved = saved_content(row)
            changed = {field: value for field, value in content.items() if value != saved[field]}
        if row is not None and row["published_at"] is not None:
            locked = set(changed) - {"position"}
            if locked == {"riwayah"} and state_of(row) == "hidden":
                locked = set()
            if locked == {"riwayah"} and state_of(row) == "published":
                raise HTTPException(409, "Hide the copy before changing its riwayah")
            if locked:
                raise HTTPException(409, "A published copy is never changed: save the correction as a new copy")
        for field, value in changed.items():
            check_field(field, value, sizes)

        if row is None:
            values = for_the_database(content)
            values.update(id=id, hidden=True, revision=1, updated_at=clock.stamp(clock.utc_now()))
            columns = ", ".join(values)
            places = ", ".join(f":{column}" for column in values)
            created = db.execute(
                f"INSERT INTO mushafs ({columns}) VALUES ({places}) ON CONFLICT (id) DO NOTHING", **values
            ).rowcount
            if not created:
                raise HTTPException(409, CHANGED_MEANWHILE)
            response.status_code = 201
        elif changed:
            if set(changed) - {"position"}:  # the reviewer has not seen this
                changed.update(review_result=None, review_date=None, review_note=None)
            _change(db, row, **for_the_database(changed))
        saved = _read_back(db, id)
        action = "added" if row is None else "moved" if set(changed) == {"position"} else "edited"
        _record(db, action, row, saved[0])
    return _answer(*saved)


@admin.post("/mushafs/{id}/review")
def review_mushaf(id: str, review: NewReview) -> Copy:
    latest = clock.utc_now().date() + timedelta(days=1)
    try:
        day = date.fromisoformat(review.date) if DAY.fullmatch(review.date) else None
    except ValueError:  # such as 2026-02-30
        day = None
    if day is None or day > latest:
        raise _wrong("body", "date", "A day such as 2026-12-28, not after tomorrow (UTC)")
    if not _can_be_saved(review.note):
        raise _wrong("body", "note", "Text")

    # Read before the transaction, so a slow file holds no database connection and delays no other change.
    counted = _pdf_pages(id) if review.result == "passed" else None
    with connect() as db:
        history.hold(db)
        row = _find(all_rows(db), id)
        _current(row, review.revision)
        state = state_of(row)
        if state == "withdrawn":
            raise HTTPException(409, "This copy is withdrawn")
        if state == "published" and row["review_result"]:
            raise HTTPException(409, "Hide the copy before reviewing it again")
        if counted:
            pdf_file, pages = counted
            if row["pdf_file"] != pdf_file:  # deleted and saved again under this id since it was read
                raise HTTPException(409, CHANGED_MEANWHILE)
            # Without a count the reviewer's result stands: the panel warns and asks for a check by hand.
            if pages is not None and (wrong := _past_the_end(row, pages)):
                raise HTTPException(409, f"A start page is past the end of the PDF, which has {pages} pages: {wrong}")
        values = {"review_result": review.result, "review_date": review.date, "review_note": review.note}
        if state == "published" and review.result == "failed":  # an imported copy, in its first review
            values["hidden"] = True
        _change(db, row, **values)
        saved = _read_back(db, id)
        entry = _record(
            db,
            "reviewed",
            row,
            saved[0],
            review={
                "result": review.result,
                "date": review.date,
                "note": review.note,
                "no_page_missing_or_repeated": review.no_page_missing_or_repeated,
                "warnings": _page_warnings(counted[1], row) if counted else None,
            },
        )
    if counted:  # read already: do not wait for R2 a second time
        return _copy(*saved, counted[1])
    answer = _answer(*saved)
    with suppress(psycopg.Error, sqlite3.Error):  # the review is saved: only its warnings would be missing
        history.complete_review(entry, _page_warnings(answer.pdf.page_count, saved[0]))
    return answer


@admin.post("/mushafs/{id}/publish")
def publish_mushaf(id: str, publish: Publish) -> Copy:
    with connect() as db:
        history.hold(db)
        rows = all_rows(db)
        row = _find(rows, id)
        _current(row, publish.revision)
        state = state_of(row)
        if state == "withdrawn":
            raise HTTPException(409, "A withdrawn copy is never shown again")
        sha256 = row["pdf_file"].removesuffix(".pdf")
        needs_confirmation = state != "published" and any(
            other["withdrawn_at"] is not None and other["pdf_file"] == row["pdf_file"] for other in rows.values()
        )
        if state != "published" and row["review_result"] != "passed":
            raise HTTPException(409, "The copy needs a passed review first")
        if publish.confirm_pdf_sha256 != (sha256 if needs_confirmation else None):
            raise HTTPException(
                409,
                "This PDF belongs to a withdrawn copy: confirm that the file itself is correct"
                if needs_confirmation
                else "No confirmation is needed: send none",
            )
        if state != "published":
            _change(db, row, hidden=False, published_at=row["published_at"] or clock.stamp(clock.utc_now()))
        saved = _read_back(db, id)
        _record(db, "published", row, saved[0])
    return _answer(*saved)


@admin.post("/mushafs/{id}/hide")
def hide_mushaf(id: str) -> Copy:
    with connect() as db:
        history.hold(db)
        row = _find(all_rows(db), id)
        if row["published_at"] is None:
            raise HTTPException(409, "This copy was never published")
        # One statement, so that hiding never fails because of another save. Hidden and withdrawn stay as they are.
        db.execute(
            "UPDATE mushafs SET hidden = :yes, revision = revision + 1, updated_at = :now "
            "WHERE id = :id AND NOT hidden AND withdrawn_at IS NULL",
            yes=True,
            now=clock.stamp(clock.utc_now()),
            id=row["id"],
        )
        saved = _read_back(db, id)
        _record(db, "hidden", row, saved[0])
    return _answer_at_once(*saved)


@admin.post("/mushafs/{id}/withdraw")
def withdraw_mushaf(id: str, withdraw: Withdraw) -> Copy:
    with connect() as db:
        history.hold(db)
        rows = all_rows(db)
        row = _find(rows, id)
        target = withdraw.replaced_by
        if target is not None and (target == id or target not in rows):
            raise _wrong("body", "replaced_by", "The id of another copy, or null")
        if withdraw.confirm_id != id:
            raise HTTPException(409, "confirm_id is not the id of this copy")
        _current(row, withdraw.revision)
        if row["published_at"] is None:
            raise HTTPException(409, "This copy was never published: delete it instead")
        if target is not None:
            # Changes nothing, but finds the replacement only if phones see it, and holds it until we have saved.
            found = db.execute(
                "UPDATE mushafs SET hidden = hidden WHERE id = :id AND published_at IS NOT NULL "
                "AND withdrawn_at IS NULL AND NOT hidden AND review_result = 'passed'",
                id=target,
            ).rowcount
            if not found:
                raise HTTPException(409, "The replacement must be published, with a passed review")
        coming = None if row["replacement_coming"] is None else bool(row["replacement_coming"])
        if row["withdrawn_at"] is None or (row["replaced_by"], coming) != (target, withdraw.replacement_coming):
            _change(
                db,
                row,
                hidden=True,
                withdrawn_at=row["withdrawn_at"] or clock.stamp(clock.utc_now()),
                replaced_by=target,
                replacement_coming=withdraw.replacement_coming,
            )
        saved = _read_back(db, id)
        # Named now: a replacement's riwayah can still change later, while it is hidden.
        replacement = {"old": history.replacement_of(row, rows), "new": history.replacement_of(saved[0], rows)}
        action = "withdrawn" if row["withdrawn_at"] is None else "replacement_changed"
        _record(db, action, row, saved[0], replacement=replacement)
    return _answer_at_once(*saved)


@admin.delete("/mushafs/{id}", status_code=204, response_class=Response)
def delete_mushaf(id: str) -> None:
    with connect() as db:
        history.hold(db)
        row = _find(all_rows(db), id)
        deleted = db.execute("DELETE FROM mushafs WHERE id = :id AND published_at IS NULL", id=row["id"]).rowcount
        if not deleted:
            raise HTTPException(409, "A copy that was published is never deleted")
        _record(db, "deleted", row, None)
