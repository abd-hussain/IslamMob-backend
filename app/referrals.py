"""Invite codes, and how many new installs each one brought. The rules are in docs/api.md, section 4.

Nobody is known here: an install is a random number the app made up, and only hashes of it are kept. The number is
hashed differently as a code's owner and as a counted install, so the two tables cannot be matched.
"""

import hashlib
import secrets
import threading
import time
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app import clock
from app.auth import require_admin, source_of
from app.db import Database, connect
from app.settings import settings

# No vowels, so a code spells no word, and nothing that is read as something else (0 O, 1 I L).
ALPHABET = "23456789BCDFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 8
# From one address within an hour. Only what saves a new row counts, so asking again is never refused. Phone
# networks share addresses between many people: the app tries a refused install again later.
MAX_NEW_CODES = 30
MAX_NEW_INSTALLS = 30
# The most links the admin list holds.
MOST_LINKS = 1000

public = APIRouter(prefix="/v1/referrals", tags=["invitations"])
admin = APIRouter(prefix="/v1/admin", tags=["admin: invitations"], dependencies=[Depends(require_admin)])

# How many rows each address has added this hour. In memory only: an address is never saved.
_added: dict[tuple[str, str], int] = {}
_hour = 0
_lock = threading.Lock()

# Exactly this shape, so that a phone number, a device id or an email can never be sent here by mistake.
InstallKey = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class Owner(BaseModel):
    model_config = ConfigDict(extra="forbid")

    install_key: InstallKey


class NewInstall(Owner):
    code: str = Field(min_length=1, max_length=40)


class OwnCode(BaseModel):
    code: str
    link: str | None
    installs: int


class Code(BaseModel):
    code: str


class Counted(BaseModel):
    counted: bool


class Link(BaseModel):
    code: str
    installs: int
    created_at: str


class Links(BaseModel):
    total_codes: int
    total_installs: int
    links: list[Link]


def _hash(use: str, install_key: str) -> str:
    return hashlib.sha256(f"{use}:{install_key}".encode()).hexdigest()


def _new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def _allow(kind: str, request: Request, most: int) -> bool:
    """Counts one more new row for this address. False: it has had its share for this hour."""
    global _hour
    key = (kind, source_of(request))
    with _lock:
        hour = int(time.monotonic() // 3600)
        if hour != _hour:
            _added.clear()
            _hour = hour
        if _added.get(key, 0) >= most:
            return False
        _added[key] = _added.get(key, 0) + 1
        return True


def _too_many() -> HTTPException:
    return HTTPException(429, "Too many from this address. Try again later.")


def _find(db: Database, typed: str) -> Any:
    """The row of a code as somebody typed it, or None."""
    code = typed.strip().upper()
    # Only what can be a code reaches the database: PostgreSQL fails on some texts, such as a zero byte.
    if len(code) != CODE_LENGTH or not set(code) <= set(ALPHABET):
        return None
    return db.one("SELECT code, owner_hash FROM referral_codes WHERE code = :code", code=code)


@public.post("/code", responses={201: {"model": OwnCode}})
def own_code(body: Owner, request: Request, response: Response) -> OwnCode:
    """The code of this install: made the first time, the same ever after."""
    owner = _hash("owner", body.install_key)
    mine = "SELECT code, installs FROM referral_codes WHERE owner_hash = :owner"
    with connect() as db:
        row = db.one(mine, owner=owner)
        allowed = bool(row) or _allow("code", request, MAX_NEW_CODES)
        while allowed and not row:
            made = db.execute(
                "INSERT INTO referral_codes (code, owner_hash, installs, created_at) "
                "VALUES (:code, :owner, 0, :now) ON CONFLICT DO NOTHING",
                code=_new_code(),
                owner=owner,
                now=clock.stamp(clock.utc_now()),
            ).rowcount
            if made:
                response.status_code = 201
            # Nothing made: the same install asked twice at once, or (almost never) the code was taken.
            row = db.one(mine, owner=owner)
    if not row:  # outside the block, as in known_code: raised inside, it would cost the connection
        raise _too_many()
    link =f"{settings.invite_url}?c={row['code']}" if settings.invite_url else None
    return OwnCode(code=row["code"], link=link, installs=row["installs"])


@public.get("/{code}")
def known_code(code: str) -> Code:
    """Is this a real code? Nothing about its owner is told."""
    with connect() as db:
        found = _find(db, code)
    if not found:  # outside the block: a wrong code is common, and must not cost the connection
        raise HTTPException(404, "Not found")
    return Code(code=found["code"])


def _count(db: Database, body: NewInstall, request: Request) -> bool | HTTPException:
    """Counts the install for the code. True: counted now. False: it had been counted before. A refusal is given
    back and not raised, so that the caller raises it after the database block (see known_code)."""
    install = _hash("install", body.install_key)
    found = _find(db, body.code)
    if not found:
        return HTTPException(404, "Not found")
    if found["owner_hash"] == _hash("owner", body.install_key):
        return HTTPException(409, "This is your own code")
    if db.one("SELECT 1 AS counted FROM referred_installs WHERE install_hash = :install", install=install):
        return False
    if not _allow("install", request, MAX_NEW_INSTALLS):
        return _too_many()
    # The key of the table decides: of two requests at once, only one adds the row and counts.
    new = db.execute(
        "INSERT INTO referred_installs (install_hash, counted_at) VALUES (:install, :now) ON CONFLICT DO NOTHING",
        install=install,
        now=clock.stamp(clock.utc_now()),
    ).rowcount
    if new:
        db.execute("UPDATE referral_codes SET installs = installs + 1 WHERE code = :code", code=found["code"])
    return bool(new)


@public.post("/installs", responses={201: {"model": Counted}})
def count_install(body: NewInstall, request: Request, response: Response) -> Counted:
    with connect() as db:
        counted = _count(db, body, request)
    if isinstance(counted, HTTPException):
        raise counted
    if counted:
        response.status_code = 201
    return Counted(counted=counted)


@admin.get("/referrals")
def all_referrals() -> Links:
    with connect() as db:
        totals = db.one("SELECT COUNT(*) AS codes, COALESCE(SUM(installs), 0) AS installs FROM referral_codes")
        rows = db.execute(
            "SELECT code, installs, created_at FROM referral_codes WHERE installs > 0 "
            "ORDER BY installs DESC, code LIMIT :most",
            most=MOST_LINKS,
        ).fetchall()
    return Links(
        total_codes=totals["codes"], total_installs=totals["installs"], links=[Link(**dict(row)) for row in rows]
    )
