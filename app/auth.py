"""The one admin: email and password, made on the server's computer. Only hashes are saved."""

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app import clock
from app.db import connect

SESSION = timedelta(hours=8)
WINDOW = timedelta(minutes=15)
MAX_WRONG_TRIES = 5
MIN_PASSWORD = 12
MAX_PASSWORD = 1024
# scrypt cost, one of the settings OWASP recommends (16 MB of memory for each try).
SCRYPT = {"n": 2**14, "r": 8, "p": 5}

router = APIRouter(prefix="/v1/admin", tags=["admin sign-in"])
bearer = HTTPBearer(auto_error=False)


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode("utf-8", "surrogatepass"), salt=salt, n=n, r=r, p=p)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = SCRYPT["n"], SCRYPT["r"], SCRYPT["p"]
    return f"{n}${r}${p}${salt.hex()}${_scrypt(password, salt, n, r, p).hex()}"


def password_matches(password: str, saved: str) -> bool:
    n, r, p, salt, digest = saved.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt), int(n), int(r), int(p)), bytes.fromhex(digest))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _clean_email(email: str) -> str:
    return email.strip().lower()


def create_admin(email: str, password: str) -> None:
    """Makes the account, or replaces it. Every sign-in ends."""
    email = _clean_email(email)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+", email) or len(email) > 254:
        raise ValueError("That is not an email address.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"The password needs at least {MIN_PASSWORD} characters (at most {MAX_PASSWORD}).")
    with connect() as db:
        db.execute("DELETE FROM admin")  # must stay first: see login
        db.execute("DELETE FROM admin_tokens")
        db.execute("DELETE FROM login_failures")
        db.execute(
            "INSERT INTO admin (email, password_hash) VALUES (:email, :password_hash)",
            email=email,
            password_hash=hash_password(password),
        )


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=MAX_PASSWORD)


class Token(BaseModel):
    token: str
    expires_at: str


@router.post("/login")
def login(body: Login) -> Token:
    now = clock.utc_now()
    attempt = secrets.token_hex(16)

    # The try is saved before the password is checked, so many tries at once cannot pass the limit.
    with connect() as db:
        admin = db.one("SELECT email, password_hash FROM admin")
        if admin:
            db.execute("DELETE FROM login_failures WHERE tried_at <= :old", old=clock.stamp(now - WINDOW))
            db.execute("INSERT INTO login_failures (id, tried_at) VALUES (:id, :now)", id=attempt, now=clock.stamp(now))
    if not admin:
        raise HTTPException(503, "No admin account has been made on the server")

    with connect() as db:
        too_many = db.one("SELECT COUNT(*) AS tries FROM login_failures")["tries"] > MAX_WRONG_TRIES
        if too_many:  # a refused try does not make the wait longer
            db.execute("DELETE FROM login_failures WHERE id = :id", id=attempt)
    if too_many:
        raise HTTPException(429, "Too many wrong tries. Wait 15 minutes.")

    # The password is checked also for a wrong email, so both take the same time.
    right_password = password_matches(body.password, admin["password_hash"])
    right_email = hmac.compare_digest(
        _clean_email(body.email).encode("utf-8", "surrogatepass"), admin["email"].encode("utf-8", "surrogatepass")
    )
    if not (right_password and right_email):
        raise HTTPException(401, "Wrong email or password")

    token = secrets.token_urlsafe(32)
    expires_at = clock.stamp(now + SESSION)
    with connect() as db:
        # The account may have been replaced while the password was checked. This changes nothing, but it
        # finds the account only if it is still the same one, and holds it until the token is saved.
        # create_admin deletes the account first, so it waits for that and then removes this token too.
        same_account = db.execute(
            "UPDATE admin SET password_hash = password_hash WHERE password_hash = :password_hash",
            password_hash=admin["password_hash"],
        ).rowcount
        if not same_account:
            raise HTTPException(401, "Wrong email or password")
        db.execute("DELETE FROM login_failures WHERE id = :id", id=attempt)
        db.execute("DELETE FROM admin_tokens WHERE expires_at <= :now", now=clock.stamp(now))
        db.execute(
            "INSERT INTO admin_tokens (token_hash, expires_at) VALUES (:token_hash, :expires_at)",
            token_hash=token_hash(token),
            expires_at=expires_at,
        )
    return Token(token=token, expires_at=expires_at)


def require_admin(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    """For every admin route. Gives the hash of the token that was sent."""
    if credentials:
        sent = token_hash(credentials.credentials)
        with connect() as db:
            saved = db.one("SELECT expires_at FROM admin_tokens WHERE token_hash = :token_hash", token_hash=sent)
        if saved and saved["expires_at"] > clock.stamp(clock.utc_now()):
            return sent
    raise HTTPException(401, "Sign in again", headers={"WWW-Authenticate": "Bearer"})


@router.post("/logout", status_code=204, response_class=Response)
def logout(sent: str = Depends(require_admin)) -> None:
    with connect() as db:
        db.execute("DELETE FROM admin_tokens WHERE token_hash = :token_hash", token_hash=sent)
