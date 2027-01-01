"""A stand-in for Cloudflare R2 on this computer: no account, no internet.

It answers the five requests the server makes (put, get, get a part, head, list) as S3 does, and refuses a wrong
signature or content, so a request R2 would refuse fails here too.
"""

import hashlib
import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.sax.saxutils import escape

from app.storage import signed_headers

BUCKET = "islammob-files-test"
KEY_ID = "stand-in-key-id"  # made up: they open nothing
SECRET = "stand-in-secret-not-real"


class StandIn:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.types: dict[str, str] = {}
        self.requests: list[tuple[str, str]] = []  # (method, name)
        self.page = 1000  # names in one page of the list
        self.break_with: tuple[int, str] | None = None  # answer everything with this status and code
        self.cut_after: int | None = None  # a download stops after so many bytes
        self.endpoint = ""


def _handler(stand_in: StandIn) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *values: object) -> None:
            pass

        def _answer(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            headers = {"Content-Length": str(len(body)), **(headers or {})}
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _error(self, status: int, code: str) -> None:
            self._answer(status, f"<Error><Code>{code}</Code><Message>secret detail</Message></Error>".encode())

        def _signed(self, path: str, query: dict[str, str]) -> bool:
            given = self.headers.get("Authorization", "")
            found = re.search(r"SignedHeaders=([a-z0-9;-]+),", given)
            if not found:
                return False
            names = [n for n in found.group(1).split(";") if n not in ("x-amz-content-sha256", "x-amz-date")]
            moment = datetime.strptime(self.headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            expected = signed_headers(
                self.command, path, query, {name: self.headers[name] for name in names},
                self.headers["x-amz-content-sha256"], KEY_ID, SECRET, "auto", moment,
            )["Authorization"]
            return given == expected

        def _serve(self) -> None:
            parts = urlsplit(self.path)
            path, query = unquote(parts.path), dict(parse_qsl(parts.query, keep_blank_values=True))
            bucket, _, name = path.lstrip("/").partition("/")
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            stand_in.requests.append((self.command, name))
            if not self._signed(path, query):
                return self._error(403, "SignatureDoesNotMatch")
            if stand_in.break_with:
                return self._error(*stand_in.break_with)
            if bucket != BUCKET:
                return self._error(404, "NoSuchBucket")
            if self.command == "PUT":
                if hashlib.sha256(body).hexdigest() != self.headers["x-amz-content-sha256"]:
                    return self._error(400, "XAmzContentSHA256Mismatch")
                stand_in.objects[name], stand_in.types[name] = body, self.headers["Content-Type"]
                return self._answer(200)
            if not name:
                return self._list(query)
            if name not in stand_in.objects:
                return self._error(404, "NoSuchKey")
            return self._object(stand_in.objects[name])

        def _object(self, content: bytes) -> None:
            status, headers, size = 200, {}, len(content)
            asked = re.fullmatch(r"bytes=([0-9]+)-([0-9]+)", self.headers.get("Range", ""))
            if asked:
                start, end = int(asked[1]), min(int(asked[2]), size - 1)
                if start >= size:
                    return self._error(416, "InvalidRange")
                status, content = 206, content[start : end + 1]
                headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            headers["Content-Length"] = str(len(content))
            if stand_in.cut_after is not None and self.command == "GET":
                content, self.close_connection = content[: stand_in.cut_after], True
            self._answer(status, content, headers)

        def _list(self, query: dict[str, str]) -> None:
            names = sorted(name for name in stand_in.objects if name > query.get("continuation-token", ""))
            shown, more = names[: stand_in.page], len(names) > stand_in.page
            keys = "".join(f"<Contents><Key>{escape(name)}</Key></Contents>" for name in shown)
            rest = f"<NextContinuationToken>{shown[-1]}</NextContinuationToken>" if more else ""
            text = (
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"{keys}<IsTruncated>{str(more).lower()}</IsTruncated>{rest}</ListBucketResult>"
            )
            self._answer(200, text.encode())

        do_GET = do_HEAD = do_PUT = _serve

    return Handler


@contextmanager
def running() -> Iterator[StandIn]:
    stand_in = StandIn()
    server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(stand_in))
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    stand_in.endpoint = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield stand_in
    finally:
        server.shutdown()
        server.server_close()
