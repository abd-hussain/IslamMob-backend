"""The phones: a process of its own that calls a listening server on this computer. Standard library only.

It reads one JSON order from its input and writes one JSON result to its output. Each request uses a new
connection, as a phone that just opened the app does. See docs/load.md.
"""

import asyncio
import errno
import hashlib
import json
import resource
import sys
from collections import Counter
from contextlib import asynccontextmanager
from time import perf_counter

# The app's time-out for settings and the Mushaf list, docs/api.md section 7.
PATIENCE = 5
# A download with no data for this long counts as failed, same section.
NO_DATA = 30
PIECE = 64 * 1024


class Failed(Exception):
    pass


def kind_of(error: BaseException) -> str:
    """One short name for what went wrong, so that equal failures are counted together."""
    if isinstance(error, Failed):
        return str(error)
    if isinstance(error, TimeoutError):
        return "no answer in time"
    if isinstance(error, asyncio.IncompleteReadError):
        return "answer cut off"
    if isinstance(error, OSError) and error.errno:
        return errno.errorcode.get(error.errno, type(error).__name__)
    return type(error).__name__


@asynccontextmanager
async def request(port: int, path: str, extra: str = ""):
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n{extra}\r\n".encode())
        first = await reader.readline()
        if not first:
            raise Failed("closed without an answer")
        headers = {}
        while (line := await reader.readline()) not in (b"\r\n", b""):
            name, _, value = line.decode("latin-1").partition(":")
            headers[name.lower()] = value.strip()
        yield int(first.split()[1]), headers, reader
    finally:
        writer.close()


async def ask(port: int, path: str, expected: dict) -> float:
    start = perf_counter()
    async with asyncio.timeout(PATIENCE), request(port, path) as (status, headers, reader):
        if status != 200:
            raise Failed(f"HTTP {status}")
        body = await reader.readexactly(int(headers["content-length"]))
        if headers.get("cache-control") != "no-store" or json.loads(body) != expected:
            raise Failed("wrong answer")
    return perf_counter() - start


class Downloads:
    """What all downloads share."""

    def __init__(self, port: int, pdf: dict, pace: int) -> None:
        self.port, self.pdf, self.pace = port, pdf, pace
        self.received = 0  # bytes, all downloads together
        self.go_on = asyncio.Event()  # unset: each stands still after its first part
        self.phones_done = asyncio.Event()  # moving downloads start again until this is set

    async def take(self, reader: asyncio.StreamReader, digest, count: int) -> int:
        """Reads up to `count` bytes, no faster than `pace` bytes a second (0: as fast as they come)."""
        taken = 0
        while taken < count:
            async with asyncio.timeout(NO_DATA):
                piece = await reader.read(min(PIECE, count - taken))
            if not piece:
                break
            digest.update(piece)
            taken += len(piece)
            self.received += len(piece)
            if self.pace:
                await asyncio.sleep(len(piece) / self.pace)
        return taken

    async def once(self, cut: int, started: asyncio.Event) -> float:
        """Takes `cut` bytes, breaks off, and continues with a second request. Gives the whole time."""
        path = f"/v1/files/{self.pdf['sha256']}.pdf"
        size, etag = self.pdf["size_bytes"], f'"{self.pdf["sha256"]}"'
        start = perf_counter()
        digest = hashlib.sha256()
        async with request(self.port, path) as (status, headers, reader):
            if status != 200 or headers.get("etag") != etag:
                raise Failed(f"HTTP {status}")
            received = await self.take(reader, digest, min(PIECE, cut))
            if self.go_on.is_set():
                started.set()  # a moving one counts as started when its first bytes are here
            received += await self.take(reader, digest, cut - received)
            started.set()
            await self.go_on.wait()
        if received != cut:
            raise Failed("cut off early")
        async with request(self.port, path, f"Range: bytes={cut}-\r\nIf-Range: {etag}\r\n") as (status, headers, reader):
            if status != 206 or headers.get("content-range") != f"bytes {cut}-{size - 1}/{size}":
                raise Failed(f"HTTP {status}")
            received += await self.take(reader, digest, size - cut)
        if received != size:  # the line broke: the app would go on from here
            raise Failed("cut off early")
        if digest.hexdigest() != self.pdf["sha256"]:  # all bytes are there and they are not the file
            raise Failed("wrong content")
        return perf_counter() - start

    async def run(self, number: int, started: asyncio.Event, times: list[float]) -> None:
        cut = 300_001 + number * 97
        try:
            while True:
                times.append(await self.once(cut, started))
                # One that stood still is done. A moving one starts again while phones are still opening.
                if not self.pace or self.phones_done.is_set():
                    return
        finally:
            started.set()  # a failed one must not leave the others waiting


async def open_app(port: int, number: int, after: float, order: dict, jobs: list) -> None:
    """One phone: the settings of its platform and the Mushaf list, both at once."""
    await asyncio.sleep(after)
    platform = "ios" if number % 2 else "android"
    jobs.append(("settings", asyncio.create_task(ask(port, f"/v1/app-settings/{platform}", order[platform]))))
    jobs.append(("list", asyncio.create_task(ask(port, "/v1/mushafs", order["list"]))))


async def run(order: dict) -> dict:
    """`phones` open the app, evenly over `over_seconds` (0: all at the same instant).

    `downloads` run at the same time. With `pace` 0 they stand still while the phones open, then each breaks off
    and goes on. With a `pace` (bytes a second for each) they keep receiving while the phones open.
    """
    port, phones, over = order["port"], order["phones"], order["over_seconds"]
    errors: Counter[str] = Counter()
    download_times: list[float] = []
    downloads = Downloads(port, order["list"]["mushafs"][0]["pdf"], order["pace"])
    if order["pace"]:
        downloads.go_on.set()
    started = [asyncio.Event() for _ in range(order["downloads"])]
    transfers = [asyncio.create_task(downloads.run(i, event, download_times)) for i, event in enumerate(started)]
    for event in started:
        await event.wait()

    jobs: list = []
    before = downloads.received
    start = perf_counter()
    await asyncio.gather(*(open_app(port, i, i * over / phones, order, jobs) for i in range(phones)))
    await asyncio.gather(*(task for _, task in jobs), return_exceptions=True)
    opened = perf_counter() - start
    moved = downloads.received - before
    downloads.go_on.set()
    downloads.phones_done.set()
    await asyncio.gather(*transfers, return_exceptions=True)

    times: dict[str, list[float]] = {"settings": [], "list": [], "download": [round(t, 4) for t in download_times]}
    for name, task in jobs:
        if error := task.exception():
            errors[f"{name}: {kind_of(error)}"] += 1
        else:
            times[name].append(round(task.result(), 4))
    for task in transfers:
        if error := task.exception():
            errors[f"download: {kind_of(error)}"] += 1
    return {"times": times, "errors": dict(errors), "seconds_to_open": opened, "bytes_while_opening": moved}


def main() -> None:
    # The phones are many computers in real life, so this process takes all the open files it may have.
    _, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    for wanted in (hard, 30_000, 10_000):
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
            break
        except (ValueError, OSError):
            continue
    json.dump(asyncio.run(run(json.load(sys.stdin))), sys.stdout)


if __name__ == "__main__":
    main()
