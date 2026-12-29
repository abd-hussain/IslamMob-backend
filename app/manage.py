"""Commands run on the server's computer, through scripts.sh: migrate, create-admin, import, compare."""

import getpass
import sqlite3
import sys

import psycopg

from app import moving
from app.auth import MIN_PASSWORD, create_admin
from app.db import create_database_if_missing, migrate
from app.settings import settings

COMMANDS = ("migrate", "create-admin", "import", "compare")


def why_the_database_failed(error: psycopg.Error | sqlite3.Error) -> str:
    """Never repeats the driver's own text: with a mistyped address it can quote part of the password."""
    text = str(error)
    if "password" in text:
        reason = "The password is missing or wrong: set ISLAMMOB_DATABASE_PASSWORD (in .env, or on the host)."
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


def main(arguments: list[str]) -> int:
    if len(arguments) != 1 or arguments[0] not in COMMANDS:
        print(f"Commands: {', '.join(COMMANDS)}")
        return 1
    [command] = arguments
    if command in ("import", "compare") and not settings.firebase_project:
        print("Set ISLAMMOB_FIREBASE_PROJECT in the file .env: the Project ID in the Firebase console.")
        return 1
    try:
        if command == "compare":  # changes nothing, so it makes no database and no tables
            return moving.compare()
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
