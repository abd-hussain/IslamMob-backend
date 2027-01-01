"""The Islamic Reviewer's calendar list is kept as it was written (drafts/hijri-calendars.md).

The reviewer cannot save files, so the backend keeps the list. The docs/ copy is the one shared with colleagues.
If the reviewer corrects the list, save both copies again and record the new fingerprint.
"""

import hashlib
import re
from pathlib import Path
from urllib.parse import unquote

PROJECT = Path(__file__).parent.parent
SAVED = PROJECT / "drafts" / "hijri-calendars.md"
SHARED = PROJECT / "docs" / "drafts" / "hijri-calendars.md"
# The text between the first two "---" lines is the reviewer's own, with the authority names of notes 5 and 6. Notes
# after it may change.
FINGERPRINT = "e022321555d0fc10c52f7b5d0afa904dbd0b074a70dc49cd4cf42728b1f52a4c"


def original() -> str:
    return SAVED.read_text(encoding="utf-8").split("\n---\n")[1]


def rows() -> list[list[str]]:
    table = original().split("| Country | Code |")[1].split("\n\n")[0]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()[2:]]


def test_the_shared_copy_is_the_same_file() -> None:
    assert SHARED.read_bytes() == SAVED.read_bytes()


def test_the_reviewers_text_has_not_changed() -> None:
    assert hashlib.sha256(original().encode()).hexdigest() == FINGERPRINT


def test_the_table_is_complete() -> None:
    assert "| Authority or calendar | Month is | Source and date | Certainty |" in original()
    assert "**Report date:** 30 December 2026" in SAVED.read_text(encoding="utf-8")
    assert len(rows()) == 28
    assert len({row[1] for row in rows()}) == 22
    for row in rows():
        assert len(row) == 6 and all(row), row


def test_no_link_was_cut_inside_a_letter() -> None:
    """A link may end early, as the publisher's own does, but every %-encoded letter in it must be whole."""
    links = re.findall(r"\]\((https://[^)]+)\)", original())
    assert links
    for link in links:
        unquote(link, errors="strict")
