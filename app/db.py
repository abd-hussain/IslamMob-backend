"""The database: PostgreSQL. The tests may use a SQLite file instead, so they run on any computer.

Write SQL that both understand, with `:name` for values. Tables are made by the files in migrations/.
"""

import atexit
import re
import sqlite3
import threading
import time
from collections.abc import Collection, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from psycopg.rows import dict_row

from app import clock
from app.settings import settings

MIGRATIONS = Path(__file__).parent.parent / "migrations"
SQLITE = "sqlite:///"
HISTORY = "009_history.sql"
# Any fixed number. Servers that start at the same moment take turns at the tables.
MIGRATION_LOCK = 4_815_001
# A hosted database takes only so many connections at once, and refuses the rest. Requests above the
# number wait their turn here, each for a few milliseconds.
_free = threading.BoundedSemaphore(settings.database_connections)
# The longest wait for a turn. The app gave up long before.
LONGEST_WAIT = 10
# PostgreSQL connections left open for the next request, by address, each with the time it was put down.
# Opening one for every request used up the computer's network ports at a few hundred phones a second.
_idle: dict[str, list[tuple[psycopg.Connection, float]]] = {}
# One that waited longer is not used again: the database or the network may have dropped it without a word.
IDLE_SECONDS = 60
# A network can drop a connection without a word, and a question on it then waits for many minutes. With
# these the computer finds out in seconds. A system that lacks one ignores it: tcp_user_timeout works on
# Linux, where the server is hosted, not on a Mac.
NETWORK_OPTIONS = {
    "keepalives": 1,
    "keepalives_idle": 15,  # seconds of quiet before the database is asked whether it is still there
    "keepalives_interval": 5,  # seconds between two such questions
    "keepalives_count": 3,  # unanswered ones before the connection counts as lost
    "tcp_user_timeout": 5000,  # milliseconds that sent data may wait for its receipt
}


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
    options: dict[str, Any] = {"connect_timeout": 3, **NETWORK_OPTIONS}
    if password := settings.database_password.get_secret_value():
        options["password"] = password
    return options


def _answers(connection: psycopg.Connection) -> bool:
    try:
        connection.autocommit = True  # one question and one answer, outside any transaction
        connection.execute("SELECT 1")
        connection.autocommit = False
    except psycopg.Error:
        return False
    return True


def _take(url: str) -> psycopg.Connection:
    """A connection an earlier request left, if it still answers, or else a new one."""
    idle = _idle.setdefault(url, [])
    while True:
        try:
            connection, since = idle.pop()
        except IndexError:  # none left, or another request just took the last one
            break
        if time.monotonic() - since < IDLE_SECONDS and _answers(connection):
            return connection
        connection.close()
    # prepare_threshold=None: nothing is remembered in the database from one request to the next.
    connection = psycopg.connect(url, row_factory=dict_row, prepare_threshold=None, **_postgres_options())
    # libpq can ignore sslmode on a Unix socket. Check the actual app-to-database connection.
    if settings.hosted and not connection.pgconn.ssl_in_use:
        connection.close()
        raise psycopg.OperationalError("Hosted PostgreSQL connection has no TLS")
    return connection


def close_idle() -> None:
    """Closes the connections that wait for a next request: when the program ends, and in tests."""
    for idle in _idle.values():
        while idle:
            idle.pop()[0].close()


atexit.register(close_idle)


@contextmanager
def connect() -> Iterator[Database]:
    """One connection and one transaction: saved at the end, undone on an error.

    Never open a second one inside it: with every turn taken, both would wait for each other.
    """
    if not _free.acquire(timeout=LONGEST_WAIT):
        raise psycopg.OperationalError("No database connection became free")
    try:
        with _open() as db:
            yield db
    finally:
        _free.release()


@contextmanager
def _open() -> Iterator[Database]:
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
        connection = _take(url)
        try:
            yield Database(connection, postgres=True)
            connection.commit()
        except BaseException:
            # Undone and thrown away: a connection something went wrong on is not used again.
            with suppress(psycopg.Error):
                connection.rollback()
            connection.close()
            raise
        _idle[url].append((connection, time.monotonic()))


def create_database_if_missing() -> None:
    """For a first start in development, so nobody has to create the database by hand."""
    url = settings.database_url
    if url.startswith(SQLITE):
        return
    try:
        with connect():
            return
    except psycopg.OperationalError as error:
        if settings.on_host:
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
        if file.name == HISTORY:  # SQL that both databases understand cannot write our kind of time
            db.execute("UPDATE history_state SET started_at = :now", now=clock.stamp(clock.utc_now()))
    return applied
