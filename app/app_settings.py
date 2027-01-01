"""App settings for each platform: today the update check. A later setting is a new field, never a changed one."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from app import clock, history
from app.auth import require_admin
from app.db import Database, connect

Platform = Literal["ios", "android"]
# Three single digits, because version 2.1.0 compares versions without the dots. So they also sort as text.
Version = Annotated[str, Field(pattern=r"^[0-9]\.[0-9]\.[0-9]$")]

public = APIRouter(prefix="/v1", tags=["app settings"])
admin = APIRouter(prefix="/v1/admin", tags=["admin: app settings"], dependencies=[Depends(require_admin)])


class Versions(BaseModel):
    latest_version: str
    min_supported_version: str
    corrects_prayer_times: bool


class PublicSettings(Versions):
    platform: Platform


class AdminSettings(Versions):
    updated_at: str


class SavedSettings(AdminSettings):
    platform: Platform


class AllSettings(BaseModel):
    ios: AdminSettings | None
    android: AdminSettings | None


class NewSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latest_version: Version
    min_supported_version: Version
    corrects_prayer_times: StrictBool = False
    confirm_min_supported_version: Version | None = None

    @model_validator(mode="after")
    def minimum_not_above_latest(self) -> "NewSettings":
        if self.min_supported_version > self.latest_version:
            raise ValueError("min_supported_version is above latest_version")
        return self


def _as_recorded(db: Database, platform: Platform) -> dict[str, str | bool] | None:
    """The platform's values, as the history keeps them."""
    row = db.one(
        "SELECT latest_version, min_supported_version, corrects_prayer_times FROM app_settings "
        "WHERE platform = :platform",
        platform=platform,
    )
    if not row:
        return None
    return {**dict(row), "corrects_prayer_times": bool(row["corrects_prayer_times"])}


@public.get("/app-settings/{platform}")
def app_settings(platform: Platform) -> PublicSettings:
    with connect() as db:
        row = db.one(
            "SELECT platform, latest_version, min_supported_version, corrects_prayer_times "
            "FROM app_settings WHERE platform = :platform",
            platform=platform,
        )
    if not row:
        raise HTTPException(404, "Not filled in yet")
    return PublicSettings(**dict(row))


@admin.get("/app-settings")
def all_app_settings() -> AllSettings:
    with connect() as db:
        rows = db.execute(
            "SELECT platform, latest_version, min_supported_version, corrects_prayer_times, updated_at FROM app_settings"
        ).fetchall()
    saved = {row["platform"]: AdminSettings(**dict(row)) for row in rows}
    return AllSettings(ios=saved.get("ios"), android=saved.get("android"))


@admin.put("/app-settings/{platform}")
def save_app_settings(platform: Platform, new: NewSettings) -> SavedSettings:
    updated_at = clock.stamp(clock.utc_now())
    values = {
        "platform": platform,
        "latest": new.latest_version,
        "minimum": new.min_supported_version,
        "corrects_prayer_times": new.corrects_prayer_times,
        "updated_at": updated_at,
    }
    # A higher minimum forces people to update, so it must be repeated on purpose.
    confirmed = new.confirm_min_supported_version == new.min_supported_version
    with connect() as db:
        history.hold(db)
        before = _as_recorded(db, platform)
        if confirmed:
            db.execute(
                "INSERT INTO app_settings "
                "(platform, latest_version, min_supported_version, corrects_prayer_times, updated_at) "
                "VALUES (:platform, :latest, :minimum, :corrects_prayer_times, :updated_at) "
                "ON CONFLICT (platform) DO UPDATE SET latest_version = excluded.latest_version, "
                "corrects_prayer_times = excluded.corrects_prayer_times, "
                "min_supported_version = excluded.min_supported_version, updated_at = excluded.updated_at",
                **values,
            )
        else:
            # One statement both checks the saved minimum and writes, so no other save can come in between.
            changed = db.execute(
                "UPDATE app_settings SET latest_version = :latest, min_supported_version = :minimum, "
                "corrects_prayer_times = :corrects_prayer_times, "
                "updated_at = :updated_at WHERE platform = :platform AND min_supported_version >= :minimum",
                **values,
            ).rowcount
            if not changed:
                raise HTTPException(409, "Confirm the higher minimum version: everyone below it must update")
        if changes := history.differences(before, _as_recorded(db, platform)):
            history.write(db, "app_settings", "saved", platform=platform, changes=changes)
    return SavedSettings(
        platform=platform,
        latest_version=new.latest_version,
        min_supported_version=new.min_supported_version,
        corrects_prayer_times=new.corrects_prayer_times,
        updated_at=updated_at,
    )
