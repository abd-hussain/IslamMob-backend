"""The files that replace Firebase Storage: Mushaf PDFs and their preview images.

A file is named after its SHA-256, so it never changes under its name and the same file is kept once.
The content is in the folder ISLAMMOB_FILES_DIR or in Cloudflare R2 (app/storage.py), the list of files in the
table `files`.
"""

import hashlib
import logging
import os
import re
import stat
import subprocess
import sys
import tempfile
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

from app import clock, storage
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
FOREVER = "public, max-age=31536000, immutable"
log = logging.getLogger("uvicorn.error")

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
    """Is the file where the server keeps it, with exactly the content its name says? Reads all of it."""
    return storage.current().intact(name)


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
    if not storage.Folder().intact(path.name):
        raise ValueError("Damaged PDF")
    return _read_pages(path)


def _read_pages(path: Path) -> int:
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


def _ends_like_a_pdf(path: Path, size: int) -> bool:
    with path.open("rb") as file:
        file.seek(max(0, size - 1024))
        return b"%%EOF" in file.read(1024)


def _pages_note(name: str) -> Path:
    """R2 only: the count, kept in the folder. A file never changes under its name, so neither does its count."""
    return settings.files_path / f".pages-{name}"


def _noted_pages(name: str) -> int | None:
    """The saved count. 0: the pages could not be counted. None: nothing usable is saved."""
    try:
        note = _pages_note(name).read_bytes()
    except OSError:
        return None
    return int(note) if re.fullmatch(rb"[0-9]{1,10}", note) else None


def _note_pages(path: Path, name: str, size: int) -> None:
    """Counts the pages of a copy that is on the disk now, so that it need not be downloaded for that.

    "Could not be counted" is saved too, as 0. Uploading the same file again counts it again.
    """
    pages = 0
    try:
        if _ends_like_a_pdf(path, size):
            pages = _read_pages(path)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    new = None
    try:
        # Written aside and renamed, so that nobody ever reads half a number.
        handle, new = tempfile.mkstemp(dir=settings.files_path, prefix=".upload-")
        with os.fdopen(handle, "w") as file:
            file.write(str(pages))
        os.replace(new, _pages_note(name))
    except OSError:  # only the note is lost: the file is fetched and counted again later
        if new:
            Path(new).unlink(missing_ok=True)


def _count_pages_in_r2(name: str, size: int) -> int | None:
    store = storage.R2()
    if store.size(name) != size:
        return None
    pages = _noted_pages(name)
    if pages is None:  # a new server or disk: the file is fetched once
        settings.files_path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=settings.files_path, prefix=".upload-") as folder:
            copy = Path(folder) / name
            if not store.fetch(name, copy):
                return None
            with copy.open("rb") as file:
                if hashlib.file_digest(file, "sha256").hexdigest() != name.split(".")[0]:
                    return None
            _note_pages(copy, name, size)
        pages = _noted_pages(name)
    return pages or None


def page_count(name: str, size: int, note_if_no_answer: bool = False) -> int | None:
    """Read even an old upload without a database change. A bad file must not break the admin list.

    `note_if_no_answer`: when R2 does not answer, give the saved count (for the check of a "passed" review).
    """
    if not NAME.fullmatch(name) or not name.endswith(".pdf"):
        return None
    try:
        if settings.storage == "r2":
            try:
                return _count_pages_in_r2(name, size)
            except storage.Unavailable:
                return (_noted_pages(name) or None) if note_if_no_answer else None
        path = (settings.files_path / name).absolute()
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != size:
            return None
        if not _ends_like_a_pdf(path, size):
            return None
        return _count_pages(path, info.st_ino, info.st_ctime_ns)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def page_count_without_r2(name: str, size: int) -> int | None:
    """For answers that must never wait for R2: there only the saved count is read. The folder is read as usual."""
    if settings.storage == "r2":
        return _noted_pages(name) or None
    return page_count(name, size)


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
        # The Linux PDF reader did not count an upload under its temporary name, so it gets its real one first,
        # in a folder of its own, where nothing is served from.
        with tempfile.TemporaryDirectory(dir=settings.files_path, prefix=".upload-") as folder:
            staged = Path(self._file.name).rename(Path(folder) / name)
            # Also when the file is known: this puts back content that was lost or damaged.
            storage.current().put(staged, name, self.content_type)  # before the record: no record without a file
            if settings.storage == "r2" and self.ending == "pdf":
                _note_pages(staged, name, self.size)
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
    except storage.Unavailable as why:
        log.warning("An upload was not stored: %s.", why)
        # Not 503: the panel reads that as "there is no admin account".
        raise HTTPException(502, "The file could not be stored at the moment. Send it again later") from None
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


class _FromStore(StreamingResponse):
    """Closes the file, or the connection to R2, as soon as the answer ends, also when the phone broke off.

    Left to itself, a file stays open until Python next tidies its memory when the phone leaves while a piece
    is being read. A piece that is being read is always waited for first, so closing here never cuts into it.
    """

    def __init__(self, pieces: Any, **answer: Any) -> None:  # what `open` of app/storage.py gives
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
    if not saved:
        raise HTTPException(404, "Not found")

    size = saved["size_bytes"]
    etag = f'"{name.split(".")[0]}"'
    headers = {"Accept-Ranges": "bytes", "Cache-Control": FOREVER, "ETag": etag, "X-Content-Type-Options": "nosniff"}
    part = None
    status, start, end = 200, 0, size - 1
    try:
        store = storage.current()
        # If-Range: "only the part, if the file is still this one". Otherwise the whole file.
        if request.headers.get("if-range", etag) == etag:
            try:
                part = _wanted_part(request.headers.get("range", ""), size)
            except HTTPException:
                if store.size(name) != size:  # a file that is not there is 404, whatever part was asked
                    raise HTTPException(404, "Not found") from None
                raise
        if part:
            status, (start, end) = 206, part
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        headers["Content-Length"] = str(end - start + 1)
        pieces = store.open(name, size, start, end, part=bool(part))
    except storage.Unavailable as why:
        log.warning("A file cannot be read: %s.", why)
        raise HTTPException(502, "The file cannot be read at the moment. Try again later") from None
    # A file that is missing or cut short where it is kept is never sent.
    if pieces is None:
        raise HTTPException(404, "Not found")
    return _FromStore(pieces, status_code=status, headers=headers, media_type=saved["content_type"])
