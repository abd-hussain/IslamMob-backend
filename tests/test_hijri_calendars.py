"""The Islamic Reviewer's calendar list (docs/hijri-calendars.md) against what the server serves.

The server builds in no country, authority or label: the founder enters the authorities. So these tests check the
copy, what the documents tell a person to enter, and what the server answers once the list is entered.
"""

import hashlib
import re
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).parent.parent
SAVED = ROOT / "docs" / "hijri-calendars.md"
# The reviewer's own text, between the first two "---" lines. A corrected list needs a new number.
FINGERPRINT = "564d92f9251c2abeffea83aaf4b65e285ff5f76588ca49e7f77c59d9b59cfa87"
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
    assert "](hijri-calendars.md)" in api.split("### Hijri months")[1].split("\n## ")[0]


def test_the_readme_example_is_an_authority_of_the_list() -> None:
    """An authority's id can never change, so the example must not suggest a wrong body."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    code, authority = re.search(r"such as `([A-Z]{2})` and `([a-z0-9_-]+)`", readme).groups()
    named = [row[2].lower() for row in rows() if row[1] == code and (code, row[2]) not in LEFT_OUT]
    assert any(authority in name for name in named), (code, authority, named)


def test_entered_from_the_list_only_iraq_and_lebanon_have_a_choice(client: TestClient, admin: TestClient) -> None:
    announced = [row for row in rows() if row[3] == "Announced"]
    confirmed = [row for row in announced if (row[1], row[2]) not in LEFT_OUT]
    assert len(announced) - len(confirmed) == len(LEFT_OUT), "a left-out name no longer matches the list"
    entered = [row for row in confirmed if row[1] not in NOT_YET]
    for number, row in enumerate(entered):
        names = {"name_ar": "جهة للاختبار", "name_en": row[2]}
        assert admin.put(f"/v1/admin/hijri/{row[1]}/row{number}", json=names).status_code == 201, row

    served = {found["country"]: len(found["authorities"]) for found in client.get("/v1/hijri").json()["countries"]}

    # 22 countries, without Djibouti and Comoros (none confirmed) and without Yemen and Libya (not yet).
    assert len(served) == 18
    assert not {"DJ", "KM", *NOT_YET} & served.keys()
    assert {country for country, count in served.items() if count > 1} == {"IQ", "LB"}
