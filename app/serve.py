"""The production start, used by the container image: `python -m app.serve`. See docs/hosting.md.

First the database changes, then the server: no restart on code changes, no request log.
`python -m app.serve --check` asks the running server whether it is ready (the image's health check).
"""

import ipaddress
import os
import sys
import urllib.request

import uvicorn

from app import manage, ready
from app.settings import settings


def port() -> int:
    return int(os.environ.get("PORT") or 8000)


def check() -> int:
    # The server next door: never through a proxy named in the environment.
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with direct.open(f"http://127.0.0.1:{port()}/health/ready", timeout=5):
            return 0
    except OSError:  # no answer, or 503
        return 1


def main(arguments: list[str]) -> int:
    if arguments == ["--check"]:
        return check()
    if arguments:
        print("python -m app.serve   or   python -m app.serve --check")
        return 1
    if settings.hosted:
        # Without a trusted proxy all visitors could share one sign-in limit.
        sources = os.environ.get("FORWARDED_ALLOW_IPS", "").split(",")
        try:
            for source in sources:
                if ipaddress.ip_network(source.strip()).prefixlen == 0:
                    raise ValueError
        except ValueError:
            print("Set FORWARDED_ALLOW_IPS to the verified proxy addresses or networks.")
            return 1
    if not ready.files_folder_writable():
        print(f"Cannot write to the files folder {settings.files_dir}. Give it to the user the server runs as.")
        return 1
    if manage.main(["migrate"]):
        return 1
    # The proxy's address comes from FORWARDED_ALLOW_IPS, which uvicorn reads itself.
    uvicorn.run("app.main:app", host="0.0.0.0", port=port(), server_header=False, access_log=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
