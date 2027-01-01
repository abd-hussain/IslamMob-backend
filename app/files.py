"""The files that replace Firebase Storage: Mushaf PDFs and their preview images.

A file is named after its SHA-256, so it never changes under its name and the same file is kept once.
The content is in the folder ISLAMMOB_FILES_DIR, the list of files in the table `files`.
"""

import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor, wait
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
from starlette.types import Receive, Scope, Send

from app import clock
from app.auth import require_admin
from app.db import connect
from app.settings import settings

# The allowed types: the ending of the name, and how the content must begin.
TYPES = {
    "application/pdf": ("pdf", re.compile(rb"%PDF-")),
    "image/jpeg": ("jpg", re.compile(rb"\xff\xd8\xff")),
    "image/png": ("png", re.compile(rb"\x89PNG\r\n\x1a\n")),
    "image/webp": ("webp", re.compile(rb"RIFF.{4}WEBP", re.DOTALL)),
}
NAME = re.compile(r"[0-9a-f]{64}\.(pdf|jpg|png|webp)")
# One part of a file: "bytes=10-20", "bytes=10-" or "bytes=-20".
RANGE = re.compile(r"bytes=([0-9]{0,18})-([0-9]{0,18})")
CHUNK = 256 * 1024
FOREVER = "public, max-age=31536000, immutable"

public = APIRouter(prefix="/v1", tags=["files"])
admin = APIRouter(prefix="/v1/admin", tags=["admin: files"], dependencies=[Depends(require_admin)])


class TooLarge(ValueError):
    pass


class WrongContent(ValueError):
    pass


class StoredFile(BaseModel):
    name: str
    url: str
    size_bytes: int
    sha256: str
    page_count: int | None = None


def url(name: str) -> str:
    """Built from the server's own setting, never from the request."""
    return f"{settings.public_url.rstrip('/')}/v1/files/{name}"


def type_of(start: bytes) -> str | None:
    """The allowed type that content beginning like this has, if any. 16 bytes are enough."""
    return next((content_type for content_type, (_, begins) in TYPES.items() if begins.match(start)), None)


def intact(name: str) -> bool:
    """Is the file on the disk, with exactly the content its name says? Reads all of it."""
    path = settings.files_path / name
    if not path.is_file():
        return False
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == name.split(".")[0]


# Use the Mac's PDF reader locally and qpdf on Linux. Only the file path is passed as an argument.
_READERS = ThreadPoolExecutor(max_workers=2)
_LIST_TIMEOUT = 20  # The panel stops waiting after 30 seconds.
_PDFKIT = """
ObjC.import('PDFKit')
function run(args) {
    const pdf = $.PDFDocument.alloc.initWithURL($.NSURL.fileURLWithPath(args[0]))
    if (pdf.isNil() || pdf.isLocked || !pdf.pageCount) return ''
    if (pdf.pageAtIndex(pdf.pageCount - 1).isNil()) return ''
    return String(pdf.pageCount)
}
"""


@lru_cache(maxsize=128)
def _count_pages(path: Path, inode: int, changed_ns: int) -> int:
    """Cache a successful read only while the same file is unchanged."""
    if not intact(path.name):
        raise ValueError("Damaged PDF")
    on_mac = sys.platform == "darwin"
    command = (
        ["/usr/bin/osascript", "-l", "JavaScript", "-e", _PDFKIT, str(path)]
        if on_mac
        else ["/usr/bin/qpdf", "--suppress-recovery", "--show-pages", str(path)]
    )
    # Keep parser failures, file contents and environment settings out of the response and logs.
    output = subprocess.check_output(command, stderr=subprocess.DEVNULL, timeout=10, env={"LC_ALL": "C"})
    if not on_mac:  # the pages qpdf finds are counted: --show-npages only repeats what the file claims
        output = b"%d" % len(re.findall(rb"(?m)^page [0-9]+: ", output))
    if not re.fullmatch(rb"[1-9][0-9]{0,9}", output.strip()):
        raise ValueError("No PDF page count")
    return int(output)


def page_count(name: str, size: int) -> int | None:
    """Read even an old upload without a database change. A bad file must not break the admin list."""
    if not NAME.fullmatch(name) or not name.endswith(".pdf"):
        return None
    path = (settings.files_path / name).absolute()
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return None
        with path.open("rb") as file:
            file.seek(max(0, size - 1024))
            if b"%%EOF" not in file.read(1024):
                return None
        return _count_pages(path, info.st_ino, info.st_ctime_ns)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def page_counts(pdfs: dict[str, int]) -> dict[str, int | None]:
    """Read each distinct file once. Slow readers share one time limit for the whole list."""
    pending = {name: _READERS.submit(page_count, name, size) for name, size in pdfs.items()}
    done, unfinished = wait(pending.values(), timeout=_LIST_TIMEOUT)
    for task in unfinished:
        task.cancel()
    return {name: task.result() if task in done else None for name, task in pending.items()}


class NewFile:
    """Takes a file piece by piece. It gets its real name only when all of it is here and it is what it says.

    with NewFile("application/pdf") as new:
        new.write(piece)
        stored, created = new.save()
    """

    def __init__(self, content_type: str) -> None:
        self.content_type = content_type
        self.ending, self.start_of_content = TYPES[content_type]
        self.size = 0
        self._hash = hashlib.sha256()
        self._start = b""
        settings.files_path.mkdir(parents=True, exist_ok=True)
        # A name no file is served under, in the same folder, so that the last step is one rename.
        self._file = tempfile.NamedTemporaryFile(dir=settings.files_path, prefix=".upload-", delete=False)

    def __enter__(self) -> "NewFile":
        return self

    def __exit__(self, *error: object) -> None:
        self._file.close()
        Path(self._file.name).unlink(missing_ok=True)  # gone already after a successful save

    def write(self, piece: bytes) -> None:
        self.size += len(piece)
        if self.size > settings.max_upload_mb * 1024 * 1024:
            raise TooLarge(f"The file is larger than {settings.max_upload_mb} MB")
        if len(self._start) < 16:
            self._start += piece[:16]
        self._hash.update(piece)
        self._file.write(piece)

    def save(self) -> tuple[StoredFile, bool]:
        """The stored file, and whether it is new."""
        if not self.start_of_content.match(self._start):
            raise WrongContent("The content does not match the file type")
        sha256 = self._hash.hexdigest()
        name = f"{sha256}.{self.ending}"
        self._file.flush()
        os.fsync(self._file.fileno())
        self._file.close()
        # Also when the file is known: this puts back content that was lost or damaged.
        os.replace(self._file.name, settings.files_path / name)
        with connect() as db:
            created = db.execute(
                "INSERT INTO files (name, content_type, size_bytes, created_at) "
                "VALUES (:name, :content_type, :size_bytes, :created_at) ON CONFLICT (name) DO NOTHING",
                name=name,
                content_type=self.content_type,
                size_bytes=self.size,
                created_at=clock.stamp(clock.utc_now()),
            ).rowcount
        return StoredFile(name=name, url=url(name), size_bytes=self.size, sha256=sha256), bool(created)


# For the /docs page only: the body is the file itself, not a form.
BODY = {"required": True, "content": {kind: {"schema": {"type": "string", "format": "binary"}} for kind in TYPES}}


@admin.post("/files", status_code=201, openapi_extra={"requestBody": BODY}, response_model_exclude_unset=True)
async def upload_file(request: Request, response: Response) -> StoredFile:
    content_type = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if content_type not in TYPES:
        raise HTTPException(415, f"Send the file itself, with Content-Type {', '.join(TYPES)}")
    length = request.headers.get("content-length", "")
    try:
        # Refused before a byte is read, when the sender says how long it is.
        if length.isdecimal() and int(length) > settings.max_upload_mb * 1024 * 1024:
            raise TooLarge(f"The file is larger than {settings.max_upload_mb} MB")
        with NewFile(content_type) as new:
            async for piece in request.stream():
                new.write(piece)
            stored, created = await run_in_threadpool(new.save)
    except TooLarge as error:
        raise HTTPException(413, str(error)) from None
    except WrongContent as error:
        raise HTTPException(415, str(error)) from None
    except ClientDisconnect:
        raise HTTPException(400, "The upload was cut off") from None
    if not created:
        response.status_code = 200
    if content_type == "application/pdf":
        stored.page_count = await run_in_threadpool(page_count, stored.name, stored.size_bytes)
    return stored


def _only_withdrawn_copies_use(db: Any, name: str) -> bool:
    uses = db.execute(
        "SELECT withdrawn_at FROM mushafs WHERE pdf_file = :name OR preview_file = :name", name=name
    ).fetchall()
    return bool(uses) and all(use["withdrawn_at"] is not None for use in uses)


def _wanted_part(header: str, size: int) -> tuple[int, int] | None:
    """The first and last byte asked for. None: send the whole file (also for a header we don't understand)."""
    found = RANGE.fullmatch(header.strip())
    if not found or found.groups() == ("", ""):
        return None
    first, last = found.groups()
    if not first:  # the last so many bytes
        start, end = max(size - int(last), 0), size - 1
    else:
        start, end = int(first), min(int(last), size - 1) if last else size - 1
        if last and int(last) < start:
            return None
    if start >= size or (not first and int(last) == 0):
        raise HTTPException(416, "That part of the file does not exist", {"Content-Range": f"bytes */{size}"})
    return start, end


def _read(path: Path, start: int, length: int) -> Generator[bytes, None, None]:
    with path.open("rb") as file:
        file.seek(start)
        while length > 0 and (piece := file.read(min(CHUNK, length))):
            length -= len(piece)
            yield piece


class _FromDisk(StreamingResponse):
    """Closes the file as soon as the answer ends, also when the phone broke the download off.

    Left to itself, a file stays open until Python next tidies its memory when the phone leaves while a piece
    is being read. A piece that is being read is always waited for first, so closing here never cuts into it.
    """

    def __init__(self, pieces: Generator[bytes, None, None], **answer: Any) -> None:
        super().__init__(pieces, **answer)
        self._pieces = pieces

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._pieces.close()


@public.get("/files/{name}", response_class=StreamingResponse)
def download_file(name: str, request: Request) -> StreamingResponse:
    saved = None
    if NAME.fullmatch(name):
        with connect() as db:
            saved = db.one("SELECT content_type, size_bytes FROM files WHERE name = :name", name=name)
            if saved and _only_withdrawn_copies_use(db, name):
                saved = None
    path = settings.files_path / name
    # A file that is missing or cut short on the disk is never sent.
    if not saved or not path.is_file() or path.stat().st_size != saved["size_bytes"]:
        raise HTTPException(404, "Not found")

    size = saved["size_bytes"]
    etag = f'"{name.split(".")[0]}"'
    headers = {"Accept-Ranges": "bytes", "Cache-Control": FOREVER, "ETag": etag, "X-Content-Type-Options": "nosniff"}
    part = None
    # If-Range: "only the part, if the file is still this one". Otherwise the whole file.
    if request.headers.get("if-range", etag) == etag:
        part = _wanted_part(request.headers.get("range", ""), size)
    status, start, end = 200, 0, size - 1
    if part:
        status, (start, end) = 206, part
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    headers["Content-Length"] = str(end - start + 1)
    return _FromDisk(
        _read(path, start, end - start + 1), status_code=status, headers=headers, media_type=saved["content_type"]
    )
