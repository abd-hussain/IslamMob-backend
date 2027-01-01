"""./scripts.sh copy-files: brings the files to where the settings say they are kept, from the other place.

With ISLAMMOB_STORAGE=r2 from the folder to R2, with local from R2 to the folder. It only adds: nothing is deleted
or changed where the files come from, so setting ISLAMMOB_STORAGE back is safe. Run it again after a break.
"""

import hashlib
import tempfile
from pathlib import Path

from app import storage
from app.db import connect
from app.settings import settings


def copy_files() -> int:
    """0: every file of the database is where the settings say, each one read back and checked."""
    print(f"Environment: {settings.environment}")
    to_r2 = settings.storage == "r2"
    source, target = (storage.Folder(), storage.R2()) if to_r2 else (storage.R2(), storage.Folder())
    print(f"Copying from {source.where} to {target.where}.")
    storage.R2().names()  # a wrong key or bucket is said now, also when there is nothing to copy
    with connect() as db:
        rows = db.execute("SELECT name, content_type FROM files ORDER BY name").fetchall()

    settings.files_path.mkdir(parents=True, exist_ok=True)
    copied, there, failed = 0, 0, 0
    for row in rows:
        name = row["name"]
        if target.intact(name):
            there += 1
            continue
        # In the files folder, so that putting it into the folder is one rename.
        with tempfile.TemporaryDirectory(dir=settings.files_path, prefix=".upload-") as folder:
            copy = Path(folder) / name
            # `intact` reads the file back, so what counts as copied is what is really there.
            if source.fetch(name, copy) and _matches(copy, name):
                target.put(copy, name, row["content_type"])
                if target.intact(name):
                    copied += 1
                    continue
        failed += 1
        print(f"NOT copied: {name} is missing or damaged in {source.where}, or did not arrive whole.")
    print(f"Files in the database: {len(rows)}. Copied: {copied}. Already there: {there}. Failed: {failed}.")
    return 1 if failed else 0


def _matches(path: Path, name: str) -> bool:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest() == name.split(".")[0]
