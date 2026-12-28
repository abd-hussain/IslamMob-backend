"""Moving over from Firebase: the import and the comparison. The rules are in docs/api.md, section 8.

Both only read Firebase. The import adds what the server does not have and never changes what it has.
The comparison changes nothing at all.
"""

import hashlib
import json
from collections.abc import Callable, Iterator
from typing import Any

from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError

from app import clock, files, firebase, mushafs
from app.app_settings import NewSettings
from app.db import connect
from app.settings import settings

PLATFORMS = ("ios", "android")
IMAGES = ("image/jpeg", "image/png", "image/webp")
PDF = ("application/pdf",)
# The name in Firebase of each field that has a rule.
FIREBASE_NAMES = {
    "name": "name_referance",
    "description": "description",
    "language": "language",
    "sorah_to_page_numbers": "sorahToPageNumbers",
    "juz_to_page_numbers": "juz2ToPageNumbers",
}
LONGEST = {"name": 100, "description": 500}

Documents = list[tuple[str, dict[str, Any]]]


class Broken(Exception):
    """The document breaks a rule. The text says which, for the founder to read."""


def _quoted(text: str) -> str:
    """In quotes, with nothing in it that could steer the Terminal."""
    quoted = json.dumps(text, ensure_ascii=False)
    return quoted if quoted.isprintable() else json.dumps(text)


def _shown(name: str) -> str:
    return name if name.isprintable() else json.dumps(name)


def _found(value: Any) -> str:
    """What is there instead of true or false."""
    if value is None:
        return "an empty value"
    if isinstance(value, str):
        return f"text {_quoted(value)}"
    if isinstance(value, int | float):
        return f"number {value}"
    return "another kind of value"


def _contradictions(documents: Documents) -> list[str]:
    """What stops the whole import: a `hidden` that is not true or false, or one fieldName twice."""
    problems = [
        f'quran_prints/{_shown(document)}: "hidden" must be true or false, found {_found(fields["hidden"])}'
        for document, fields in documents
        if not isinstance(fields.get("hidden", False), bool)
    ]
    owners: dict[str, list[str]] = {}
    for document, fields in documents:
        if isinstance(name := fields.get("fieldName"), str) and name:
            owners.setdefault(name, []).append(f"quran_prints/{_shown(document)}")
    problems += [
        f'{" and ".join(both)}: the same "fieldName" {_quoted(name)}' for name, both in owners.items() if len(both) > 1
    ]
    return problems


def _text(fields: dict[str, Any], key: str) -> str:
    value = fields.get(key)
    if not isinstance(value, str) or not value:
        raise Broken(f'"{key}" is missing, empty or not text')
    return value


def _pages(fields: dict[str, Any], key: str) -> dict[str, int]:
    value = fields.get(key)
    if not isinstance(value, dict) or not all(type(page) is int for page in value.values()):
        raise Broken(f'"{key}" is missing, or holds something that is not a whole number')
    return value


def _content(fields: dict[str, Any]) -> tuple[dict[str, Any], str | None, str]:
    """What the server would save for this document, and the addresses of its preview and its PDF."""
    name = _text(fields, "fieldName")
    if not mushafs.PHONE_ID.fullmatch(name):
        raise Broken(
            f'"fieldName" {_quoted(name)} does not fit the rule for ids. Do not rename it: '
            "the Backend Developer widens the rule"
        )
    # A description may be missing; the app then shows none.
    description = "" if fields.get("description") is None else fields["description"]
    if not isinstance(description, str):
        raise Broken('"description" is not text')
    content = {
        "name": _text(fields, "name_referance"),
        "description": description if description.strip() else "",
        "language": _text(fields, "language"),
        "sorah_to_page_numbers": _pages(fields, "sorahToPageNumbers"),
        "juz_to_page_numbers": _pages(fields, "juz2ToPageNumbers"),
    }
    for field, value in content.items():
        key = FIREBASE_NAMES[field]
        if field in LONGEST and len(value) > LONGEST[field]:
            raise Broken(
                f'"{key}" is longer than {LONGEST[field]} characters. Do not cut it: '
                "the Backend Developer widens the limit"
            )
        if field == "description" and not value:
            continue
        try:
            mushafs.check_field(field, value, {})
        except RequestValidationError as error:
            raise Broken(f'"{key}": {error.errors()[0]["msg"]}') from None
    preview = fields.get("previewImage")
    if preview is not None and not isinstance(preview, str):
        raise Broken('"previewImage" is not text')
    return content, preview or None, _text(fields, "attachmentLocation")


def _beginning(pieces: Iterator[bytes], allowed: tuple[str, ...]) -> tuple[str, bytes]:
    """The type of the file, read from its first bytes, and those bytes."""
    start = b""
    for piece in pieces:
        start += piece
        if len(start) >= 16:
            break
    content_type = files.type_of(start)
    if content_type not in allowed:
        raise files.WrongContent(f"the content is not {', '.join(allowed)}")
    return content_type, start


def _keep(pieces: Iterator[bytes], allowed: tuple[str, ...]) -> str:
    """Saves the file on the server and gives its name."""
    content_type, start = _beginning(pieces, allowed)
    with files.NewFile(content_type) as new:
        new.write(start)
        for piece in pieces:
            new.write(piece)
        stored, _ = new.save()
    return stored.name


def _look(pieces: Iterator[bytes], allowed: tuple[str, ...]) -> str:
    """The name the file would have on the server. Writes nothing."""
    content_type, start = _beginning(pieces, allowed)
    digest, size = hashlib.sha256(start), len(start)
    for piece in pieces:
        digest.update(piece)
        size += len(piece)
        if size > settings.max_upload_mb * 1024 * 1024:
            raise files.TooLarge(f"The file is larger than {settings.max_upload_mb} MB")
    return f"{digest.hexdigest()}.{files.TYPES[content_type][0]}"


def _download(url: str, allowed: tuple[str, ...], what: str, take: Callable[..., str]) -> str:
    try:
        return firebase.fetch(url, lambda pieces: take(pieces, allowed))
    except files.TooLarge as why:
        raise Broken(f"{what}: {why} (ISLAMMOB_MAX_UPLOAD_MB)") from None
    except (firebase.Unreadable, files.WrongContent) as why:
        raise Broken(f"{what}: {why}") from None


def _versions(fields: dict[str, Any] | None) -> NewSettings | None:
    """The two versions, if both are there and valid."""
    if fields is None:
        return None
    try:
        return NewSettings(
            latest_version=fields.get("latestVersion"), min_supported_version=fields.get("minSupportedVersion")
        )
    except ValidationError:
        return None


def _read_firebase() -> tuple[Documents, dict[str, dict[str, Any] | None]]:
    project = settings.firebase_project
    documents = firebase.collection(project, "quran_prints")
    return documents, {platform: firebase.document(project, f"version/{platform}") for platform in PLATFORMS}


def _save(new: list[dict[str, Any]], versions: dict[str, dict[str, Any] | None]) -> tuple[list[str], int]:
    """Adds the copies and settings the server does not have, all or nothing. Gives the report and the count."""
    now = clock.stamp(clock.utc_now())
    report, added = [], 0
    with connect() as db:
        filled = {row["platform"] for row in db.execute("SELECT platform FROM app_settings").fetchall()}
        for platform, fields in versions.items():
            found = _versions(fields)
            if platform in filled:
                report.append(f"version/{platform}: already filled in on the server, left as it is")
            elif fields is None:
                report.append(f"version/{platform}: not in Firebase. Not imported.")
            elif found is None:
                report.append(f"version/{platform}: the two versions are not both there and valid. Not imported.")
            else:
                db.execute(
                    "INSERT INTO app_settings (platform, latest_version, min_supported_version, updated_at) "
                    "VALUES (:platform, :latest, :minimum, :now) ON CONFLICT (platform) DO NOTHING",
                    platform=platform,
                    latest=found.latest_version,
                    minimum=found.min_supported_version,
                    now=now,
                )
                report.append(
                    f"version/{platform}: imported (latest {found.latest_version}, "
                    f"minimum {found.min_supported_version})"
                )

        # Only the first import shows copies to phones: it takes over what version 2.1.0 already shows.
        first = not db.one("SELECT id FROM mushafs LIMIT 1")
        for copy in new:
            values = mushafs.for_the_database(dict(copy))
            values.update(hidden=values["hidden"] or not first, revision=1, published_at=now, updated_at=now)
            columns = ", ".join(values)
            places = ", ".join(f":{column}" for column in values)
            created = db.execute(
                f"INSERT INTO mushafs ({columns}) VALUES ({places}) ON CONFLICT (id) DO NOTHING", **values
            ).rowcount
            added += created
            state = "hidden" if values["hidden"] else "published"
            report.append(f"{copy['id']}: " + (f"imported, {state}" if created else "already on the server"))
    return report, added


def import_from_firebase() -> int:
    """./scripts.sh import. 0: everything that should be on the server is there."""
    print(f"Environment: {settings.environment}")
    try:
        documents, versions = _read_firebase()
    except firebase.Unreadable as why:
        print(f"Import failed: cannot read Firebase: {why}. Nothing was saved.")
        return 1
    problems = _contradictions(documents)
    if not documents:
        problems = ["quran_prints is empty: is ISLAMMOB_FIREBASE_PROJECT the right project?"]
    if problems:
        for problem in problems:
            print(f"Import failed: {problem}. Nothing was saved.")
        return 1

    with connect() as db:
        have = set(mushafs.all_rows(db))
    new, failed = [], False
    # The position is the place in Firebase's order, which is the order version 2.1.0 shows.
    for position, (document, fields) in enumerate(documents, start=1):
        name, hidden = fields.get("fieldName"), fields.get("hidden", False)
        if isinstance(name, str) and name in have:
            print(f"{_shown(name)}: already on the server, left as it is")
            continue
        try:
            content, preview, pdf = _content(fields)
            content["preview_file"] = _download(preview, IMAGES, "the preview", _keep) if preview else None
            content["pdf_file"] = _download(pdf, PDF, "the PDF", _keep)
        except Broken as why:
            failed = failed or not hidden
            end = "It is hidden: skipped" if hidden else "Not imported"
            print(f"quran_prints/{_shown(document)}: {why}. {end}.")
        else:
            new.append({"id": name, "position": min(position, 1000), "hidden": hidden, **content})

    report, added = _save(new, versions)
    print("\n".join(report))
    if failed:
        print(f"Import failed: some documents were not imported, see above. Copies added: {added}.")
        return 1
    print(f"Import finished. Copies added: {added}.")
    return 0


def _file_differences(what: str, url: str | None, allowed: tuple[str, ...], saved: str | None) -> list[str]:
    found = []
    if saved and not files.intact(saved):
        found.append(f"the {what} is missing or damaged on the server")
    if url is None:
        return [*found, f"the server has a {what}, Firebase has none"] if saved else found
    try:
        theirs = _download(url, allowed, f"the {what}", _look)
    except Broken as why:
        return [*found, f"cannot be read in Firebase: {why}"]
    if saved is None:
        found.append(f"Firebase has a {what}, the server has none")
    elif theirs != saved:
        found.append(f"the {what} differs (another SHA-256)")
    return found


def _differences(row: Any, fields: dict[str, Any], hidden: bool) -> list[str]:
    """What differs between a copy on the server and its Firebase document."""
    state = mushafs.state_of(row)
    if state == "withdrawn":  # its correction has another id, so only this is left to hold
        return [] if hidden else ["withdrawn on the server, but not hidden in Firebase"]
    found = []
    if hidden and state == "published":
        found.append("hidden in Firebase, but published on the server")
    if not hidden and state != "published":
        found.append(f"shown in Firebase, but {state} on the server")
    try:
        content, preview, pdf = _content(fields)
    except Broken as why:
        return [*found, f"cannot be read in Firebase: {why}"]
    saved = mushafs.saved_content(row)
    for field in ("name", "description", "language"):
        if content[field] != saved[field]:
            theirs, ours = _quoted(content[field]), _quoted(saved[field])
            found.append(f"{field} differs (Firebase {theirs}, server {ours})")
    for field, keys in mushafs.PAGE_LISTS.items():
        for key in keys:
            theirs, ours = content[field].get(key), saved[field].get(key)
            if theirs != ours:
                found.append(f"{field} {key} differs (Firebase {theirs}, server {ours})")
    found += _file_differences("preview", preview, IMAGES, saved["preview_file"])
    found += _file_differences("PDF", pdf, PDF, saved["pdf_file"])
    return found


def _version_differences(platform: str, theirs: NewSettings | None, ours: Any) -> list[str]:
    if theirs is None and ours is None:
        return []
    if theirs is None:
        return [f"version/{platform}: filled in on the server, but missing or not valid in Firebase"]
    if ours is None:
        return [f"version/{platform}: not filled in on the server"]
    return [
        f"version/{platform}: {field} differs (Firebase {getattr(theirs, field)}, server {ours[field]})"
        for field in ("latest_version", "min_supported_version")
        if getattr(theirs, field) != ours[field]
    ]


def _compare_all(documents: Documents, rows: dict[str, Any]) -> tuple[list[str], int]:
    """The differences between the Mushaf copies, and how many copies were compared."""
    differences = _contradictions(documents)
    if not documents:
        differences.append("quran_prints: the Firebase list is empty")
    compared: set[str] = set()
    for document, fields in documents:
        name, hidden = fields.get("fieldName"), fields.get("hidden") is True
        label = _shown(name) if isinstance(name, str) and name else f"quran_prints/{_shown(document)}"
        if isinstance(name, str) and name in rows:
            compared.add(name)
            differences += [f"{label}: {what}" for what in _differences(rows[name], fields, hidden)]
            continue
        if hidden:
            # The import skips a hidden document that breaks a rule, so it is left out here too.
            try:
                _, preview, pdf = _content(fields)
                if preview:
                    _download(preview, IMAGES, "the preview", _look)
                _download(pdf, PDF, "the PDF", _look)
            except Broken:
                continue
        differences.append(f"{label}: not on the server")
    differences += [
        f"{_shown(name)}: published on the server, not in Firebase"
        for name, row in rows.items()
        if name not in compared and mushafs.state_of(row) == "published"
    ]
    return differences, len(compared)


def compare() -> int:
    """./scripts.sh compare. 0: the server says what Firebase says."""
    print(f"Environment: {settings.environment}")
    try:
        documents, versions = _read_firebase()
    except firebase.Unreadable as why:
        print(f"Firebase: cannot be read: {why}")
        print("Compare failed.")
        return 1
    with connect() as db:
        rows = mushafs.all_rows(db)
        saved = db.execute("SELECT platform, latest_version, min_supported_version FROM app_settings").fetchall()
    ours = {row["platform"]: row for row in saved}
    differences = [
        line
        for platform in PLATFORMS
        for line in _version_differences(platform, _versions(versions[platform]), ours.get(platform))
    ]
    mushaf_differences, compared = _compare_all(documents, rows)
    differences += mushaf_differences
    if differences:
        print("\n".join(differences))
        print("Compare failed.")
        return 1
    print(f"Compare passed: {compared} copies.")
    return 0
