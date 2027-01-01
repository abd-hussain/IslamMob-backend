"""Commands run on the server's computer, through scripts.sh.

migrate, create-admin, import, compare, copy-files, backup, restore.
"""

import getpass
import sqlite3
import sys

import psycopg

from app import backup, copying, moving
from app.auth import MIN_PASSWORD, create_admin
from app.db import create_database_if_missing, migrate
from app.settings import settings

COMMANDS = ("migrate", "create-admin", "import", "compare", "copy-files", "backup", "restore")
# How many words may follow a command. The others take none.
ARGUMENTS = {"backup": (0, 1), "restore": (1,)}


def why_the_database_failed(error: psycopg.Error | sqlite3.Error) -> str:
    """Never repeats the driver's own text: with a mistyped address it can quote part of the password."""
    text = str(error)
    if "password" in text:
        reason = "The password is missing or wrong: set ISLAMMOB_DATABASE_PASSWORD (in .env, or on the host)."
    elif "SSL" in text or "TLS" in text:
        reason = "The secure (TLS) connection failed. Check the database's TLS and sslmode; never turn TLS off on a host."
    elif "Connection refused" in text or "No such file" in text:
        reason = "PostgreSQL is not running."
    else:
        reason = "Check ISLAMMOB_DATABASE_URL (in .env, or on the host), and that PostgreSQL is running."
    return f"Cannot use the database. {reason}"


def ask_for_admin() -> None:
    email = input("Admin email: ")
    password = getpass.getpass(f"Password (at least {MIN_PASSWORD} characters): ")
    if getpass.getpass("The same password again: ") != password:
        raise ValueError("The two passwords are not the same.")
    create_admin(email, password)
    print("Admin account saved. Everyone who was signed in is signed out.")


def save_or_restore(command: str, folder: str | None) -> int:
    """Neither runs the migrations first: a backup changes nothing, and a restore makes the tables itself."""
    print(f"Environment: {settings.environment}")
    try:
        if command == "restore":
            return backup.restore(folder)
        print(f"Backup made and checked: {backup.backup(folder)}")
        return 0
    except OSError as error:
        print(f"Cannot {command}: {error.strerror}: {error.filename}")
        return 1


def main(arguments: list[str]) -> int:
    command, *rest = arguments or [""]
    if command not in COMMANDS or len(rest) not in ARGUMENTS.get(command, (0,)):
        print(f"Commands: {', '.join(COMMANDS[:-2])}, backup [folder], restore <folder of one backup>")
        if command == "restore":
            print(f"Backups are in {backup.default_folder()} unless another folder was given.")
        return 1
    if command in ("import", "compare") and not settings.firebase_project:
        print("Set ISLAMMOB_FIREBASE_PROJECT in the file .env: the Project ID in the Firebase console.")
        return 1
    try:
        if command in ARGUMENTS:
            return save_or_restore(command, rest[0] if rest else None)
        if command == "compare":  # changes nothing, so it makes no database and no tables
            return moving.compare()
        if command == "copy-files":  # reads the list of files, and changes nothing in the database
            return copying.copy_files()
        create_database_if_missing()
        for name in migrate():
            print(f"Database updated: {name}")
        if command == "create-admin":
            ask_for_admin()
        if command == "import":
            return moving.import_from_firebase()
    except (psycopg.Error, sqlite3.Error) as error:
        print(why_the_database_failed(error))
        return 1
    except ValueError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
