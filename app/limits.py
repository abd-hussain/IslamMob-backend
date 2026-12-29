"""What the server asks of its computer, so that many phones at once don't use it up."""

import logging
import resource

# Every connection of a phone is an open file and a download is two, plus one for each database connection.
# A Mac gives a program 256, which 100 downloads at once use up (docs/load.md).
OPEN_FILES = 8192


def allow_more_open_files() -> None:
    """Raises this program's own limit, as far as the computer lets it. Needs no administrator."""
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft == resource.RLIM_INFINITY:
        return
    for wanted in (OPEN_FILES, OPEN_FILES // 2, OPEN_FILES // 8):
        if hard != resource.RLIM_INFINITY:
            wanted = min(wanted, hard)
        if soft >= wanted:
            return
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
            return
        except (ValueError, OSError):  # macOS refuses more than its own highest number
            continue
    logging.getLogger("uvicorn.error").warning("This computer allows only %s open files.", soft)
