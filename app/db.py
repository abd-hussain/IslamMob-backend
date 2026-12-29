"""The database: PostgreSQL. The tests may use a SQLite file instead, so they run on any computer.

Write SQL that both understand, with `:name` for values. Tables are made by the files in migrations/.
"""

import re
import sqlite3
from collections.abc import Collection, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from app.settings import settings

MIGRATIONS = Path(__file__).parent.parent / "migrations"
SQLITE = "sqlite:///"
# Any fixed number. Servers that start at the same moment take turns at the tables.
MIGRATION_LOCK = 4_815_001


class Database:
    def __init__(self, connection: Any, postgres: bool) -> None:
        self._connection = connection
        self.postgres = postgres

    def execute(self, query: str, **values: Any) -> Any:
        if not self.postgres:
            return self._connection.execute(query, values)
        query = re.sub(r"(?<![:\w]):([a-z_]\w*)", r"%(\1)s", query)
        return self._connection.execute(query, values or None)

    def one(self, query: str, **values: Any) -> Any:
        """The first row, or None."""
        return self.execute(query, **values).fetchone()


def _postgres_options() -> dict[str, Any]:
    options: dict[str, Any] = {"connect_timeout": 3}
    if password := settings.database_password.get_secret_value():
        options["password"] = password
    return options


@contextmanager
def connect() -> Iterator[Database]:
    """One connection and one transaction: saved at the end, undone on an error."""
    url = settings.database_url
    if url.startswith(SQLITE):
        connection = sqlite3.connect(url.removeprefix(SQLITE))
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield Database(connection, postgres=False)
        finally:
            connection.close()
    else:
        with psycopg.connect(url, row_factory=dict_row, **_postgres_options()) as connection:
            yield Database(connection, postgres=True)


def create_database_if_missing() -> None:
    """For a first start in development, so nobody has to create the database by hand."""
    url = settings.database_url
    if url.startswith(SQLITE):
        return
    try:
        with connect():
            return
    except psycopg.OperationalError as error:
        if settings.environment != "development":
            raise
        name = conninfo_to_dict(url).get("dbname")
        maintenance = make_conninfo(url, dbname="postgres")
        with psycopg.connect(maintenance, autocommit=True, **_postgres_options()) as connection:
            if not name or connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
                raise error
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(str(name))))


def migrate() -> list[str]:
    """Runs the migration files that have not run yet, in the order of their names.

    On PostgreSQL they are saved all together or not at all, and a second server waits for the first.
    """
    with connect() as db:
        if db.postgres:  # before anything: two servers must not even make the first table together
            db.execute("SET LOCAL lock_timeout = '60s'")  # a start never hangs for ever
            db.execute("SELECT pg_advisory_xact_lock(:key)", key=MIGRATION_LOCK)
        return run_migrations(db)


def run_migrations(db: Database, only: Collection[str] | None = None) -> list[str]:
    """The same, in a transaction that is already open. `only`: run no other files than these."""
    applied = []
    db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY)")
    done = {row["name"] for row in db.execute("SELECT name FROM schema_migrations").fetchall()}
    for file in sorted(MIGRATIONS.glob("*.sql")):
        if file.name in done or (only is not None and file.name not in only):
            continue
        statements = re.sub(r"--.*", "", file.read_text(encoding="utf-8")).split(";")
        try:
            for statement in filter(str.strip, statements):
                db.execute(statement)
        except (psycopg.Error, sqlite3.Error):
            print(f"Database change {file.name} failed.")  # the file, never the driver's own text
            raise
        db.execute("INSERT INTO schema_migrations (name) VALUES (:name)", name=file.name)
        applied.append(file.name)
    return applied
