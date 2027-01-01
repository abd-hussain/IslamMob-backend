"""Check coverage against the calendar research and exact names against the later bilingual table."""

import hashlib
import re
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
SAVED = ROOT / "docs" / "hijri-calendars.md"
NAMES = ROOT / "drafts" / "hijri-authority-names.md"
# The reviewer's text with the names of notes 5 and 6, between the first two "---" lines.
# A corrected list needs a new number.
FINGERPRINT = "e022321555d0fc10c52f7b5d0afa904dbd0b074a70dc49cd4cf42728b1f52a4c"
# Note 1 at the end of the list: left out until confirmed.
LEFT_OUT = {
    ("YE", "Sanaa government"),
    ("IQ", "Kurdistan Region's Awqaf ministry"),
    ("LY", "Fatwa committee of the parliament-appointed government"),
    ("DJ", '"Religious authorities"'),
    ("KM", "Mufti of the Republic"),
}
# Note 4: no authority of these is added yet (Yemen, Libya).
NOT_YET = {"YE", "LY"}


def rows() -> list[list[str]]:
    """Country, code, authority, month is, source and date, certainty."""
    table = SAVED.read_text(encoding="utf-8").split("| Country | Code |")[1].split("\n\n")[0]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()[2:]]


def test_the_list_is_the_reviewers_text_unchanged() -> None:
    original = SAVED.read_text(encoding="utf-8").split("\n---\n")[1]
    assert hashlib.sha256(original.encode()).hexdigest() == FINGERPRINT
    # The other places the list is kept, where they exist.
    for copy in (ROOT / "drafts" / SAVED.name, ROOT / "docs" / "drafts" / SAVED.name):
        if copy.exists():
            assert copy.read_bytes() == SAVED.read_bytes(), copy


def test_the_api_document_links_the_list() -> None:
    api = (ROOT / "docs" / "api.md").read_text(encoding="utf-8")
    section = api.split("### Hijri months")[1].split("\n## ")[0]
    assert "](hijri-calendars.md)" in section
    assert "](../drafts/hijri-authority-names.md)" in section


def test_the_readme_example_is_an_authority_of_the_list(client: TestClient) -> None:
    """An authority's id can never change, so the example must not suggest a wrong body."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    code, authority = re.search(r"such as `([A-Z]{2})` and `([a-z0-9_-]+)`", readme).groups()
    [country] = [row for row in client.get("/v1/hijri").json()["countries"] if row["country"] == code]
    assert authority in {item["id"] for item in country["authorities"]}


def test_only_iraq_and_lebanon_have_a_choice(client: TestClient) -> None:
    announced = [row for row in rows() if row[3] == "Announced"]
    confirmed = [row for row in announced if (row[1], row[2]) not in LEFT_OUT]
    assert len(announced) - len(confirmed) == len(LEFT_OUT), "a left-out name no longer matches the list"
    expected = Counter(row[1] for row in confirmed if row[1] not in NOT_YET)
    served = {found["country"]: len(found["authorities"]) for found in client.get("/v1/hijri").json()["countries"]}
    assert served == expected
    assert len(served) == 18
    assert not {"DJ", "KM", *NOT_YET} & served.keys()
    assert {country for country, count in served.items() if count > 1} == {"IQ", "LB"}


def reviewed_names() -> list[list[str]]:
    """Country, id, Arabic, English."""
    table = NAMES.read_text(encoding="utf-8").split("|---|---|---|---|\n")[1].split("\n\n")[0]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in table.splitlines()]


def test_the_list_names_the_served_authorities_as_the_names_table_does() -> None:
    """Nobody who types a name from the older list may type an outdated one."""
    listed = [
        (row[1], row[2])
        for row in rows()
        if row[3] == "Announced" and row[1] not in NOT_YET and (row[1], row[2]) not in LEFT_OUT
    ]
    assert sorted(listed) == sorted((code, f"{en} / {ar}") for code, _, ar, en in reviewed_names())


def test_new_server_returns_exactly_the_reviewed_names_and_no_dates(client: TestClient) -> None:
    names = reviewed_names()
    assert len(names) == 20
    expected = {}
    for code, key, ar, en in sorted(names):
        assert re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", key)
        assert re.search("[ء-ي]", ar) and re.search("[A-Za-z]", en)
        expected.setdefault(code, []).append({"id": key, "name_ar": ar, "name_en": en, "months": []})

    assert len(expected) == 18
    answer = client.get("/v1/hijri")
    assert answer.status_code == 200
    assert answer.json() == {"countries": [{"country": c, "authorities": a} for c, a in expected.items()]}
