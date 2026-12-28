"""Reads from Firebase what version 2.1.0 reads: without signing in, without a key, and only reading.

Used by the import and the comparison (app/moving.py). The address of a file is never put in a message: it can
hold a download token.
"""

import http.client
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Iterator
from typing import Any

FIRESTORE = "https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents"
TIMEOUT = 30  # seconds without any data
TRIES = 3
PAUSE = 2  # seconds before the second try, twice that before the third
CHUNK = 256 * 1024


class Unreadable(Exception):
    def __init__(self, why: str, status: int | None = None, may_pass: bool = False) -> None:
        super().__init__(why)
        self.status = status
        self.may_pass = may_pass  # worth another try


class Other:
    """A kind of value the app never reads here, such as a date or a place."""


def _require_https(url: str) -> None:
    if not url.lower().startswith("https://"):
        raise Unreadable("the address is not https")


class OnlyHttps(urllib.request.HTTPRedirectHandler):
    """A redirect may not lead away from https either."""

    def redirect_request(self, request: Any, answer: Any, code: int, message: str, headers: Any, new_url: str) -> Any:
        _require_https(new_url)
        return super().redirect_request(request, answer, code, message, headers, new_url)


def handlers() -> list[urllib.request.BaseHandler]:
    """The tests put a stand-in for the internet here."""
    return [OnlyHttps()]


def _pieces(url: str) -> Iterator[bytes]:
    _require_https(url)
    try:
        with urllib.request.build_opener(*handlers()).open(url, timeout=TIMEOUT) as answer:
            expected = answer.headers.get("Content-Length")
            received = 0
            while piece := answer.read(CHUNK):
                received += len(piece)
                yield piece
            # Python does not notice by itself that a connection closed too early.
            if expected is not None and expected != str(received):
                raise Unreadable("the download was cut off", may_pass=True)
    except urllib.error.HTTPError as error:
        error.close()
        passing = error.code == 429 or error.code >= 500
        raise Unreadable(f"the web server answered {error.code}", error.code, passing) from None
    except (OSError, http.client.HTTPException) as error:
        if isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError):
            raise Unreadable(
                "this computer cannot check the web server's certificate (with Python from python.org, run its "
                "'Install Certificates.command' once)"
            ) from None
        raise Unreadable(f"no connection, or it broke ({type(error).__name__})", may_pass=True) from None
    except ValueError:
        raise Unreadable("not a web address") from None


def fetch(url: str, take: Callable[[Iterator[bytes]], Any]) -> Any:
    """Gives the content, piece by piece, to `take`, again from the start after a passing fault."""
    for attempt in range(1, TRIES):
        try:
            return take(_pieces(url))
        except Unreadable as error:
            if not error.may_pass:
                raise
            time.sleep(attempt * PAUSE)
    return take(_pieces(url))  # the last try


def _value(value: dict[str, Any]) -> Any:
    """One value of Firestore's web format, such as {"integerValue": "5"}, as Python."""
    [(kind, content)] = value.items()
    if kind in ("stringValue", "booleanValue"):
        return content
    if kind == "integerValue":
        return int(content)
    if kind == "doubleValue":
        return float(content)
    if kind == "nullValue":
        return None
    if kind == "mapValue":
        return _fields(content)
    if kind == "arrayValue":
        return [_value(item) for item in content.get("values", [])]
    return Other()


def _fields(holder: dict[str, Any]) -> dict[str, Any]:
    return {name: _value(value) for name, value in holder.get("fields", {}).items()}


def _ask(project: str, path: str) -> dict[str, Any]:
    body = fetch(f"{FIRESTORE.format(project=project)}/{path}", b"".join)
    try:
        answer = json.loads(body)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise Unreadable("an answer that cannot be read")
    return answer


def document(project: str, path: str) -> dict[str, Any] | None:
    """The fields of one document, or None if there is none."""
    try:
        answer = _ask(project, path)
    except Unreadable as error:
        if error.status == 404:
            return None
        raise
    try:
        return _fields(answer)
    except (AttributeError, TypeError, ValueError):
        raise Unreadable("an answer that cannot be read") from None


def collection(project: str, name: str) -> list[tuple[str, dict[str, Any]]]:
    """Every document as (its name, its fields), in the order of the names: the order the app shows."""
    documents: list[tuple[str, dict[str, Any]]] = []
    page = {"pageSize": "300"}
    while True:
        answer = _ask(project, f"{name}?{urllib.parse.urlencode(page)}")
        try:
            documents += [(one["name"].rsplit("/", 1)[-1], _fields(one)) for one in answer.get("documents", [])]
        except (AttributeError, KeyError, TypeError, ValueError):
            raise Unreadable("an answer that cannot be read") from None
        if not answer.get("nextPageToken"):
            return sorted(documents, key=lambda one: one[0])
        page["pageToken"] = answer["nextPageToken"]
