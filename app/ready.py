"""Can the server do its work? Asked by `GET /health/ready` and by the production start."""

import sqlite3
import tempfile

import psycopg

from app.db import MIGRATIONS, connect
from app.settings import settings


def files_folder_writable() -> bool:
    try:
        settings.files_path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=settings.files_path, prefix=".ready-"):
            return True
    except OSError:
        return False


def problem() -> str | None:
    """What is wrong, or None. The text goes to the server's log, never to the caller."""
    try:
        with connect() as db:
            applied = {row["name"] for row in db.execute("SELECT name FROM schema_migrations").fetchall()}
    except (psycopg.Error, sqlite3.Error):  # the driver's own text is left out: it can quote the password
        return "the database does not answer"
    if not {file.name for file in MIGRATIONS.glob("*.sql")} <= applied:
        return "database changes are missing"
    if not files_folder_writable():
        return "the files folder cannot be written to"
    return None
