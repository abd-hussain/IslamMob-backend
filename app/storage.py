"""Where the content of the files is kept: the folder ISLAMMOB_FILES_DIR, or a private Cloudflare R2 bucket.

ISLAMMOB_STORAGE chooses; the folder is the default. Either way the table `files` says which files there are, and
phones read them only from GET /v1/files/{name} of this server, so a withdrawn copy can always be refused.
R2 is spoken to through its S3 interface with Python's own library: no extra package. Setup: docs/r2.md.

A file is named after the SHA-256 of its content (see app/files.py).
"""

import hashlib
import hmac
import http.client
import os
import re
import shutil
from collections.abc import Generator
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree

from app import clock
from app.settings import settings

CHUNK = 256 * 1024
CONNECT_TIMEOUT = 5  # When R2 cannot be reached, requests must not pile up behind it.
TIMEOUT = 30  # seconds without any data
HEAD_TIMEOUT = 10  # "Is the file there?" has a short answer, and the panel gives up after 30 seconds.
EMPTY = hashlib.sha256(b"").hexdigest()


class Unavailable(ValueError):
    """R2 did not answer as it should, so nothing is known about the file. The text holds no key and no address."""


def _hash_of(pieces) -> str:
    digest = hashlib.sha256()
    for piece in pieces:
        digest.update(piece)
    return digest.hexdigest()


# The folder


def _read(path: Path, start: int, length: int) -> Generator[bytes, None, None]:
    with path.open("rb") as file:
        file.seek(start)
        while length > 0 and (piece := file.read(min(CHUNK, length))):
            length -= len(piece)
            yield piece


class Folder:
    @property
    def where(self) -> str:
        return f"the files folder {settings.files_path}"

    def size(self, name: str) -> int | None:
        path = settings.files_path / name
        return path.stat().st_size if path.is_file() else None

    def open(self, name: str, size: int, start: int, end: int, part: bool) -> Generator[bytes, None, None] | None:
        """The bytes from `start` to `end`. None: the file is missing or not `size` bytes long."""
        if self.size(name) != size:
            return None
        return _read(settings.files_path / name, start, end - start + 1)

    def put(self, source: Path, name: str, content_type: str) -> None:
        """`source` is in the files folder, so this is one rename: no half file is ever there."""
        os.replace(source, settings.files_path / name)

    def intact(self, name: str) -> bool:
        """Is the file there, with exactly the content its name says? Reads all of it."""
        path = settings.files_path / name
        if not path.is_file():
            return False
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").hexdigest() == name.split(".")[0]

    def fetch(self, name: str, to: Path) -> bool:
        """A copy of the file at `to`. False: there is no such file."""
        path = settings.files_path / name
        if not path.is_file():
            return False
        shutil.copyfile(path, to)
        return True

    def names(self) -> set[str]:
        if not settings.files_path.is_dir():
            return set()
        return {path.name for path in settings.files_path.iterdir() if path.is_file()}


# Cloudflare R2


def signed_headers(
    method: str,
    path: str,
    query: dict[str, str],
    headers: dict[str, str],
    payload_sha256: str,
    access_key: str,
    secret_key: str,
    region: str,
    now: datetime,
) -> dict[str, str]:
    """The headers of an S3 request, with its signature (AWS Signature Version 4). `headers` must hold Host."""
    moment = now.strftime("%Y%m%dT%H%M%SZ")
    headers = {**headers, "x-amz-content-sha256": payload_sha256, "x-amz-date": moment}
    canonical = sorted((name.lower(), " ".join(value.split())) for name, value in headers.items())
    signed = ";".join(name for name, _ in canonical)
    request = "\n".join(
        [
            method,
            _encoded_path(path),
            _encoded_query(query),
            "".join(f"{name}:{value}\n" for name, value in canonical),
            signed,
            payload_sha256,
        ]
    )
    scope = f"{moment[:8]}/{region}/s3/aws4_request"
    text = "\n".join(["AWS4-HMAC-SHA256", moment, scope, hashlib.sha256(request.encode()).hexdigest()])
    key = f"AWS4{secret_key}".encode()
    for part in scope.split("/"):
        key = hmac.digest(key, part.encode(), "sha256")
    signature = hmac.new(key, text.encode(), "sha256").hexdigest()
    headers["Authorization"] = (
        f"AWS4-HMAC-SHA256 Credential={access_key}/{scope}, SignedHeaders={signed}, Signature={signature}"
    )
    return headers


def _encoded_path(path: str) -> str:
    return quote(path, safe="/-_.~")


def _encoded_query(query: dict[str, str]) -> str:
    return "&".join(f"{quote(name, safe='-_.~')}={quote(value, safe='-_.~')}" for name, value in sorted(query.items()))


def _error_code(answer: http.client.HTTPResponse) -> str:
    """R2's short word for what is wrong, such as NoSuchKey. Never the rest of its text: it can quote the request."""
    found = re.search(rb"<Code>([A-Za-z0-9]{1,60})</Code>", answer.read(4096))
    return found.group(1).decode() if found else ""


class _Download:
    """The pieces of one answer of R2. `close` ends the connection, also when not everything was read."""

    def __init__(self, connection: http.client.HTTPConnection, answer: http.client.HTTPResponse, length: int) -> None:
        self._connection, self._answer, self._left = connection, answer, length

    def __iter__(self) -> "_Download":
        return self

    def __next__(self) -> bytes:
        if self._left <= 0:
            self.close()
            raise StopIteration
        try:
            piece = self._answer.read(min(CHUNK, self._left))
        except (OSError, http.client.HTTPException):
            piece = b""
        if not piece:
            self.close()
            raise Unavailable("The download from R2 stopped half way")
        self._left -= len(piece)
        return piece

    def close(self) -> None:
        self._answer.close()
        self._connection.close()


class R2:
    REGION = "auto"  # R2's name for its one region

    def __init__(self) -> None:
        if missing := settings.missing_r2_settings():
            raise Unavailable(f"R2 is not set up: {', '.join(missing)} is empty (docs/r2.md)")

    @property
    def where(self) -> str:
        return f"the R2 bucket {settings.r2_bucket}"

    def _send(
        self,
        method: str,
        name: str = "",
        query: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        body=None,
        payload_sha256: str = EMPTY,
    ) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
        endpoint = urlsplit(settings.r2_endpoint)
        path = f"/{settings.r2_bucket}" + (f"/{name}" if name else "")
        query = query or {}
        signed = signed_headers(
            method,
            path,
            query,
            {**(headers or {}), "Host": endpoint.netloc},
            payload_sha256,
            settings.r2_access_key_id.get_secret_value(),
            settings.r2_secret_access_key.get_secret_value(),
            self.REGION,
            clock.utc_now(),
        )
        # http.client follows no redirect and reads no proxy from the environment: the keys go to this address only.
        secure = endpoint.scheme == "https"
        kind = http.client.HTTPSConnection if secure else http.client.HTTPConnection
        target = _encoded_path(path) + (f"?{_encoded_query(query)}" if query else "")
        connection = None
        try:
            connection = kind(endpoint.netloc, timeout=CONNECT_TIMEOUT)
            connection.connect()
            connection.sock.settimeout(HEAD_TIMEOUT if method == "HEAD" else TIMEOUT)
            connection.request(method, target, body=body, headers=signed)
            return connection, connection.getresponse()
        # ValueError too: Python's own text for an unusable address or header quotes it, signature and all.
        except (OSError, http.client.HTTPException, ValueError):
            if connection:
                connection.close()
            raise Unavailable("R2 did not answer. Check the internet and ISLAMMOB_R2_ENDPOINT") from None

    def _refused(self, connection: http.client.HTTPConnection, answer: http.client.HTTPResponse, code: str = ""):
        try:
            code = code or _error_code(answer)
        except (OSError, http.client.HTTPException):
            pass
        connection.close()
        return Unavailable(f"R2 answered HTTP {answer.status} {code}".strip())

    def size(self, name: str) -> int | None:
        connection, answer = self._send("HEAD", name)
        length = answer.headers.get("Content-Length", "")
        if answer.status == 200 and length.isdecimal():
            connection.close()
            return int(length)
        if answer.status == 404:
            connection.close()
            return None
        raise self._refused(connection, answer)

    def _get(self, name: str, part: tuple[int, int] | None = None) -> tuple[_Download | None, int]:
        """The download and the size of the whole file. (None, 0): there is no such file, or not that part of it."""
        headers = {"Range": f"bytes={part[0]}-{part[1]}"} if part else {}
        connection, answer = self._send("GET", name, headers=headers)
        length = answer.headers.get("Content-Length", "")
        if not part and answer.status == 200 and length.isdecimal():
            return _Download(connection, answer, int(length)), int(length)
        if part and answer.status == 206:
            found = re.fullmatch(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", answer.headers.get("Content-Range", ""))
            if found and (int(found[1]), int(found[2])) == (part[0], min(part[1], int(found[3]) - 1)):
                return _Download(connection, answer, int(found[2]) - int(found[1]) + 1), int(found[3])
        try:
            code = _error_code(answer) if answer.status == 404 else ""
        except (OSError, http.client.HTTPException):
            code = ""
        # Only "this file is not there" is a missing file. A wrong bucket name is also a 404, and a phone
        # would throw away its half-done download if it were told 404 for that.
        if (answer.status == 404 and code == "NoSuchKey") or answer.status == 416:
            connection.close()
            return None, 0
        raise self._refused(connection, answer, code)

    def open(self, name: str, size: int, start: int, end: int, part: bool) -> _Download | None:
        download, whole = self._get(name, (start, end) if part else None)
        if download and whole != size:
            download.close()
            return None
        return download

    def put(self, source: Path, name: str, content_type: str) -> None:
        """`source` must have the content the name says: R2 is told that SHA-256 and refuses anything else.
        `source` stays where it is."""
        headers = {"Content-Type": content_type, "Content-Length": str(source.stat().st_size)}
        with source.open("rb") as file:
            connection, answer = self._send(
                "PUT", name, headers=headers, body=file, payload_sha256=name.split(".")[0]
            )
        if answer.status != 200:
            raise self._refused(connection, answer)
        connection.close()

    def intact(self, name: str) -> bool:
        download, _ = self._get(name)
        return download is not None and _hash_of(download) == name.split(".")[0]

    def fetch(self, name: str, to: Path) -> bool:
        download, _ = self._get(name)
        if download is None:
            return False
        try:
            with to.open("wb") as file:
                for piece in download:
                    file.write(piece)
        finally:
            download.close()
        return True

    def names(self) -> set[str]:
        """Every name in the bucket. R2 gives them a thousand at a time."""
        found: set[str] = set()
        query = {"list-type": "2"}
        while True:
            connection, answer = self._send("GET", query=query)
            if answer.status != 200:
                raise self._refused(connection, answer)
            try:
                root = ElementTree.fromstring(answer.read())
                # R2 puts a namespace before each tag.
                values = [(element.tag.rpartition("}")[2], element.text or "") for element in root.iter()]
                found.update(text for tag, text in values if tag == "Key")
                more = ("IsTruncated", "true") in values
                if more:
                    query["continuation-token"] = next(text for tag, text in values if tag == "NextContinuationToken")
            except (OSError, http.client.HTTPException, ElementTree.ParseError, StopIteration):
                raise Unavailable("R2's list of files cannot be read") from None
            finally:
                connection.close()
            if not more:
                return found


def current() -> Folder | R2:
    """Where the settings say the files are kept."""
    return R2() if settings.storage == "r2" else Folder()
