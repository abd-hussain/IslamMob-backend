"""Fly only: give the disk to the server's user, then leave administrator rights before any server code runs.

The Fly image starts here. `--check` asks the running server. In the host's shell, which is the administrator's,
`python -I -S /srv/islammob/app/volume.py manage <command>` runs a command of app/manage.py as the server's user,
so that it leaves no file the server cannot change.
"""

import os
import pwd
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent


def main(arguments: list[str]) -> None:
    user = pwd.getpwnam("islammob")
    if user.pw_uid != 10001 or user.pw_gid == 0:
        raise SystemExit("Unexpected server account")
    module = "app.serve"
    if arguments[:1] == ["manage"]:
        module, arguments = "app.manage", arguments[1:]
    elif not arguments:  # the server's start
        # A new disk belongs to the administrator. Never follow a link or walk uploaded content as root.
        directory = os.open("/data", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fchown(directory, user.pw_uid, user.pw_gid)
            os.fchmod(directory, 0o700)
        finally:
            os.close(directory)
    os.setgroups([])
    os.setgid(user.pw_gid)
    os.setuid(user.pw_uid)
    # The database library looks for certificates in the home folder, and stops if that is the
    # administrator's, which is closed to this user.
    os.environ["HOME"] = user.pw_dir
    os.chdir(PROJECT)  # where `-m` finds the app, wherever the command was typed
    os.execv(sys.executable, [sys.executable, "-m", module, *arguments])


if __name__ == "__main__":
    main(sys.argv[1:])
