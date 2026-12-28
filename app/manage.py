"""Commands run on the server's computer, through scripts.sh: migrate, create-admin."""

import getpass
import sys

import psycopg

from app.auth import MIN_PASSWORD, create_admin
from app.db import create_database_if_missing, migrate


def why_the_database_failed(error: psycopg.Error) -> str:
    """Never repeats the driver's own text: with a mistyped address it can quote part of the password."""
    text = str(error)
    if "password" in text:
        reason = "The password is missing or wrong: set ISLAMMOB_DATABASE_PASSWORD in the file .env."
    elif "Connection refused" in text or "No such file" in text:
        reason = "PostgreSQL is not running."
    else:
        reason = "Check ISLAMMOB_DATABASE_URL in .env, and that PostgreSQL is running."
    return f"Cannot use the database. {reason}"


def ask_for_admin() -> None:
    email = input("Admin email: ")
    password = getpass.getpass(f"Password (at least {MIN_PASSWORD} characters): ")
    if getpass.getpass("The same password again: ") != password:
        raise ValueError("The two passwords are not the same.")
    create_admin(email, password)
    print("Admin account saved. Everyone who was signed in is signed out.")


def main(arguments: list[str]) -> int:
    if arguments not in (["migrate"], ["create-admin"]):
        print("Commands: migrate, create-admin")
        return 1
    try:
        create_database_if_missing()
        for name in migrate():
            print(f"Database updated: {name}")
        if arguments == ["create-admin"]:
            ask_for_admin()
    except psycopg.Error as error:
        print(why_the_database_failed(error))
        return 1
    except ValueError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
