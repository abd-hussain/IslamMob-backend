"""The announced start of each Hijri month, by country and authority, as the founder enters it.

The server never gives anybody a date that was not entered: what is missing is left out, and the reader shows
the calculated Umm al-Qura date with its label. The rules are in docs/api.md, sections 4, 5 and 7.
"""

import math
import re
from datetime import date, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Response
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from app import clock, history
from app.auth import require_admin
from app.db import Database, connect

# A month is announced on the evening before it starts, or two.
MOST_DAYS_AHEAD = timedelta(days=2)
# Announced months are at most this far from the arithmetic calendar. A wrong month or year is 29 days or more.
MOST_DAYS_OFF = 3
MONTH_LENGTHS = (29, 30)
DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")

Country = Annotated[str, Path(pattern=r"^[A-Z]{2}$")]
Authority = Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9_-]{1,39}$")]
Month = Annotated[str, Path(pattern=r"^1[45][0-9]{2}-(0[1-9]|1[0-2])$")]

public = APIRouter(prefix="/v1", tags=["hijri months"])
admin = APIRouter(prefix="/v1/admin/hijri", tags=["admin: hijri months"], dependencies=[Depends(require_admin)])


def _a_name(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("Text") from None
    # A letter, because spaces and invisible direction marks would show as no name at all.
    if not any(char.isalpha() for char in text) or "\0" in text:
        raise ValueError("Text with at least one letter")
    return text


Name = Annotated[str, Field(min_length=1, max_length=100), AfterValidator(_a_name)]


class Names(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    name_ar: Name
    name_en: Name


class NewMonth(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    starts_on: str


class Start(BaseModel):
    month: str
    starts_on: str


class Listed(BaseModel):
    id: str
    name_ar: str
    name_en: str
    months: list[Start]


class CountryMonths(BaseModel):
    country: str
    authorities: list[Listed]


class Announced(BaseModel):
    countries: list[CountryMonths]


class SavedAuthority(BaseModel):
    country: str
    id: str
    name_ar: str
    name_en: str


class SavedMonth(Start):
    country: str
    authority: str


@public.get("/hijri")
def announced_months(response: Response) -> Announced:
    """Everything at once, so that nobody has to say which country they are in."""
    # Public and the same for everybody, so the website may read it from a browser.
    response.headers["Access-Control-Allow-Origin"] = "*"
    with connect() as db:
        authorities = db.execute("SELECT country, id, name_ar, name_en FROM hijri_authorities").fetchall()
        months = db.execute("SELECT country, authority, month, starts_on FROM hijri_months").fetchall()

    starts: dict[tuple[str, str], list[Start]] = {}
    for row in sorted(months, key=lambda row: row["month"]):
        start = Start(month=row["month"], starts_on=row["starts_on"])
        starts.setdefault((row["country"], row["authority"]), []).append(start)
    countries: dict[str, list[Listed]] = {}
    for row in sorted(authorities, key=lambda row: (row["country"], row["id"])):
        countries.setdefault(row["country"], []).append(
            Listed(
                id=row["id"],
                name_ar=row["name_ar"],
                name_en=row["name_en"],
                months=starts.get((row["country"], row["id"]), []),
            )
        )
    return Announced(
        countries=[CountryMonths(country=country, authorities=found) for country, found in countries.items()]
    )


def _hold(db: Database, country: str, authority: str) -> None:
    """404 without this authority. It changes nothing, but holds it until we have saved, so that two saves at the
    same moment cannot both pass the rules of the months around."""
    found = db.execute(
        "UPDATE hijri_authorities SET id = id WHERE country = :country AND id = :id", country=country, id=authority
    ).rowcount
    if not found:
        raise HTTPException(404, "No such authority")


def _saved_months(db: Database, country: str, authority: str) -> dict[str, date]:
    rows = db.execute(
        "SELECT month, starts_on FROM hijri_months WHERE country = :country AND authority = :authority",
        country=country,
        authority=authority,
    ).fetchall()
    return {row["month"]: date.fromisoformat(row["starts_on"]) for row in rows}


def _names_of(db: Database, country: str, authority: str) -> dict[str, str] | None:
    row = db.one(
        "SELECT name_ar, name_en FROM hijri_authorities WHERE country = :country AND id = :id",
        country=country,
        id=authority,
    )
    return dict(row) if row else None


def _record_authority(
    db: Database, action: str, country: str, authority: str,
    before: dict[str, str] | None, after: dict[str, str] | None,
) -> None:
    if changes := history.differences(before, after):
        names = after or before
        history.write(db, "hijri_authority", action, country=country, authority=authority, changes=changes, **names)


def _record_month(
    db: Database, action: str, country: str, authority: str, month: str, old: str | None, new: str | None
) -> None:
    if old != new:
        history.write(
            db,
            "hijri_month",
            action,
            country=country,
            authority=authority,
            month=month,
            changes=[{"field": "starts_on", "old": old, "new": new}],
            **_names_of(db, country, authority),
        )


@admin.put("/{country}/{authority}", responses={201: {"model": SavedAuthority}})
def save_authority(country: Country, authority: Authority, new: Names, response: Response) -> SavedAuthority:
    values = {"country": country, "id": authority, "name_ar": new.name_ar, "name_en": new.name_en}
    with connect() as db:
        history.hold(db)
        before = _names_of(db, country, authority)
        created = db.execute(
            "INSERT INTO hijri_authorities (country, id, name_ar, name_en) VALUES (:country, :id, :name_ar, :name_en) "
            "ON CONFLICT (country, id) DO NOTHING",
            **values,
        ).rowcount
        if created:
            response.status_code = 201
        else:
            db.execute(
                "UPDATE hijri_authorities SET name_ar = :name_ar, name_en = :name_en "
                "WHERE country = :country AND id = :id",
                **values,
            )
        after = {"name_ar": new.name_ar, "name_en": new.name_en}
        _record_authority(db, "added" if created else "renamed", country, authority, before, after)
    return SavedAuthority(**values)


@admin.delete("/{country}/{authority}", status_code=204, response_class=Response)
def delete_authority(country: Country, authority: Authority) -> None:
    with connect() as db:
        history.hold(db)
        _hold(db, country, authority)
        if _saved_months(db, country, authority):
            raise HTTPException(409, "This authority has months: remove them first")
        before = _names_of(db, country, authority)
        db.execute(
            "DELETE FROM hijri_authorities WHERE country = :country AND id = :id", country=country, id=authority
        )
        _record_authority(db, "removed", country, authority, before, None)


def calculated_start(year: int, month: int) -> date:
    """Where the arithmetic calendar puts the 1st of a month. Only to catch a typing mistake in what is entered:
    it is never saved and never answered."""
    julian_day = math.ceil(29.5 * (month - 1)) + (year - 1) * 354 + (3 + 11 * year) // 30 + 1948440
    return date.fromordinal(julian_day - 1721425)


def _months_beside(month: str) -> tuple[str, str]:
    """The month before and the month after, written the same way."""
    count = int(month[:4]) * 12 + int(month[5:]) - 1
    before, after = (f"{near // 12}-{near % 12 + 1:02d}" for near in (count - 1, count + 1))
    return before, after


def _refused_day(message: str) -> HTTPException:
    """A 422 that looks like every other one."""
    return HTTPException(422, [{"type": "value_error", "loc": ["body", "starts_on"], "msg": message}])


def _day_of(starts_on: str, month: str) -> date:
    try:
        day = date.fromisoformat(starts_on) if DAY.fullmatch(starts_on) else None
    except ValueError:  # such as 2027-02-30
        day = None
    if day is None:
        raise _refused_day("A day such as 2027-02-08")
    if day > clock.utc_now().date() + MOST_DAYS_AHEAD:
        raise _refused_day("Not announced yet: at most 2 days after today (UTC)")
    if abs((day - calculated_start(int(month[:4]), int(month[5:]))).days) > MOST_DAYS_OFF:
        raise _refused_day(f"{month} cannot start on this day: check the year, the month and the day")
    return day


@admin.put("/{country}/{authority}/months/{month}", responses={201: {"model": SavedMonth}})
def save_month(country: Country, authority: Authority, month: Month, new: NewMonth, response: Response) -> SavedMonth:
    day = _day_of(new.starts_on, month)
    before, after = _months_beside(month)
    with connect() as db:
        history.hold(db)
        _hold(db, country, authority)
        saved = _saved_months(db, country, authority)
        if before in saved and (day - saved[before]).days not in MONTH_LENGTHS:
            raise HTTPException(409, f"{before} starts on {saved[before]}: {month} starts 29 or 30 days later")
        if after in saved and (saved[after] - day).days not in MONTH_LENGTHS:
            raise HTTPException(409, f"{after} starts on {saved[after]}: {month} starts 29 or 30 days earlier")
        values = {"country": country, "authority": authority, "month": month, "starts_on": new.starts_on}
        db.execute(
            "INSERT INTO hijri_months (country, authority, month, starts_on) "
            "VALUES (:country, :authority, :month, :starts_on) "
            "ON CONFLICT (country, authority, month) DO UPDATE SET starts_on = excluded.starts_on",
            **values,
        )
        if month not in saved:
            response.status_code = 201
        old = saved[month].isoformat() if month in saved else None
        _record_month(db, "corrected" if old else "entered", country, authority, month, old, new.starts_on)
    return SavedMonth(**values)


@admin.delete("/{country}/{authority}/months/{month}", status_code=204, response_class=Response)
def delete_month(country: Country, authority: Authority, month: Month) -> None:
    with connect() as db:
        history.hold(db)
        saved = _saved_months(db, country, authority)
        deleted = db.execute(
            "DELETE FROM hijri_months WHERE country = :country AND authority = :authority AND month = :month",
            country=country,
            authority=authority,
            month=month,
        ).rowcount
        if not deleted:
            raise HTTPException(404, "Nothing is saved for this month")
        _record_month(db, "removed", country, authority, month, saved[month].isoformat(), None)
