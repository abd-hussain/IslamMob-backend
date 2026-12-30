"""The announced Hijri months. The dates here are made up for the tests: they are not announcements."""

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import backup, clock, hijri
from app.db import connect
from tests.conftest import EMAIL, PASSWORD

# The evening before the made-up start of 1448-09.
NOW = datetime(2027, 2, 7, 18, 0, tzinfo=UTC)
NAMES = {"name_ar": "جهة للمثال", "name_en": "Example authority"}


@pytest.fixture(autouse=True)
def no_authorities(database: str) -> None:
    """Exercise manual entry from an empty list. test_hijri_calendars checks the initial list."""
    with connect() as db:
        db.execute("DELETE FROM hijri_authorities")


@pytest.fixture(autouse=True)
def today(monkeypatch: pytest.MonkeyPatch) -> None:
    """Autouse, so it is set before the admin signs in."""
    monkeypatch.setattr(clock, "utc_now", lambda: NOW)


def address(country: str = "JO", authority: str = "awqaf", month: str | None = None) -> str:
    path = f"/v1/admin/hijri/{country}/{authority}"
    return path if month is None else f"{path}/months/{month}"


def add(admin: TestClient, country: str = "JO", authority: str = "awqaf", **names: str):
    return admin.put(address(country, authority), json={**NAMES, **names})


def enter(admin: TestClient, month: str, starts_on: str, country: str = "JO", authority: str = "awqaf"):
    return admin.put(address(country, authority, month), json={"starts_on": starts_on})


def listed(client: TestClient) -> list:
    return client.get("/v1/hijri").json()["countries"]


def months(client: TestClient) -> list[tuple[str, str]]:
    """Of the only authority."""
    [country] = listed(client)
    [authority] = country["authorities"]
    return [(start["month"], start["starts_on"]) for start in authority["months"]]


def test_with_nothing_entered_the_answer_is_empty_and_needs_no_sign_in(client: TestClient) -> None:
    answer = client.get("/v1/hijri")
    assert answer.status_code == 200
    assert answer.json() == {"countries": []}


def test_an_authority_without_months_says_so(client: TestClient, admin: TestClient) -> None:
    assert add(admin).status_code == 201
    assert listed(client) == [{"country": "JO", "authorities": [{"id": "awqaf", **NAMES, "months": []}]}]


def test_what_the_founder_enters_is_what_everybody_reads(client: TestClient, admin: TestClient) -> None:
    add(admin)
    answer = enter(admin, "1448-09", "2027-02-08")
    assert answer.status_code == 201
    assert answer.json() == {"country": "JO", "authority": "awqaf", "month": "1448-09", "starts_on": "2027-02-08"}
    assert enter(admin, "1448-08", "2027-01-10").status_code == 201
    assert months(client) == [("1448-08", "2027-01-10"), ("1448-09", "2027-02-08")]


def test_a_month_can_be_corrected_and_removed(client: TestClient, admin: TestClient) -> None:
    add(admin)
    enter(admin, "1448-09", "2027-02-08")
    corrected = enter(admin, "1448-09", "2027-02-09")
    assert corrected.status_code == 200
    assert months(client) == [("1448-09", "2027-02-09")]

    assert admin.delete(address(month="1448-09")).status_code == 204
    assert months(client) == []
    assert admin.delete(address(month="1448-09")).status_code == 404


def test_countries_and_authorities_are_separate(client: TestClient, admin: TestClient) -> None:
    add(admin, "JO", "awqaf")
    add(admin, "IQ", "second")
    add(admin, "IQ", "first")
    enter(admin, "1448-09", "2027-02-08", "IQ", "first")
    enter(admin, "1448-09", "2027-02-09", "IQ", "second")
    found = [
        (country["country"], authority["id"], [start["starts_on"] for start in authority["months"]])
        for country in listed(client)
        for authority in country["authorities"]
    ]
    assert found == [("IQ", "first", ["2027-02-08"]), ("IQ", "second", ["2027-02-09"]), ("JO", "awqaf", [])]


def test_the_names_can_be_changed_and_the_months_stay(client: TestClient, admin: TestClient) -> None:
    add(admin)
    enter(admin, "1448-09", "2027-02-08")
    renamed = add(admin, name_en="New name")
    assert renamed.status_code == 200
    assert renamed.json() == {"country": "JO", "id": "awqaf", **NAMES, "name_en": "New name"}
    assert listed(client)[0]["authorities"][0]["name_en"] == "New name"
    assert months(client) == [("1448-09", "2027-02-08")]


def test_only_an_authority_without_months_is_removed(client: TestClient, admin: TestClient) -> None:
    add(admin)
    enter(admin, "1448-09", "2027-02-08")
    assert admin.delete(address()).status_code == 409
    assert months(client) == [("1448-09", "2027-02-08")]
    admin.delete(address(month="1448-09"))
    assert admin.delete(address()).status_code == 204
    assert listed(client) == []
    assert admin.delete(address()).status_code == 404


def test_a_month_needs_its_authority(client: TestClient, admin: TestClient) -> None:
    add(admin, "JO", "awqaf")
    assert enter(admin, "1448-09", "2027-02-08", "EG", "awqaf").status_code == 404
    assert enter(admin, "1448-09", "2027-02-08", "JO", "other").status_code == 404
    assert months(client) == []


@pytest.mark.parametrize(
    "starts_on",
    [
        "2027-02-30",  # no such day
        "08-02-2027",
        "20270208",
        "2027-02-08\n",
        "2027-02-08T00:00:00Z",
        "",
        "2027-02-10",  # 3 days after today: not announced yet
        "2027-01-09",  # the month before, not this one
        "2026-02-08",  # the wrong year
    ],
)
def test_a_day_that_cannot_be_right_is_refused(client: TestClient, admin: TestClient, starts_on: str) -> None:
    add(admin)
    answer = enter(admin, "1448-09", starts_on)
    assert answer.status_code == 422, answer.text
    [wrong] = answer.json()["detail"]
    assert set(wrong) == {"type", "loc", "msg"} and wrong["loc"] == ["body", "starts_on"]
    assert months(client) == []


def test_a_day_up_to_two_days_ahead_is_taken(client: TestClient, admin: TestClient) -> None:
    add(admin)
    assert enter(admin, "1448-09", "2027-02-09").status_code == 201


@pytest.mark.parametrize(("days_off", "status"), [(-4, 422), (-3, 201), (3, 201), (4, 422)])
def test_a_day_far_from_the_calendar_is_refused(admin: TestClient, days_off: int, status: int) -> None:
    add(admin)
    day = hijri.calculated_start(1447, 9) + timedelta(days=days_off)
    assert enter(admin, "1447-09", day.isoformat()).status_code == status


@pytest.mark.parametrize(
    ("year", "month", "umm_al_qura"),
    [(1447, 1, "2025-06-26"), (1447, 9, "2026-02-18"), (1448, 1, "2026-06-16"), (1448, 7, "2026-12-10")],
)
def test_the_typing_check_is_close_to_known_month_starts(year: int, month: int, umm_al_qura: str) -> None:
    known = date.fromisoformat(umm_al_qura)
    assert abs((hijri.calculated_start(year, month) - known).days) <= hijri.MOST_DAYS_OFF - 1


@pytest.mark.parametrize(
    ("other", "other_day", "day", "status"),
    [
        ("1448-08", "2027-01-10", "2027-02-07", 409),  # 28 days
        ("1448-08", "2027-01-10", "2027-02-08", 201),  # 29
        ("1448-08", "2027-01-09", "2027-02-08", 201),  # 30
        ("1448-08", "2027-01-08", "2027-02-08", 409),  # 31
        ("1448-10", "2027-03-09", "2027-02-09", 409),  # 28
        ("1448-10", "2027-03-09", "2027-02-08", 201),
        ("1448-10", "2027-03-09", "2027-02-07", 201),
        ("1448-10", "2027-03-09", "2027-02-06", 409),  # 31
    ],
)
def test_neighbouring_months_are_29_or_30_days_apart(
    client: TestClient, admin: TestClient, monkeypatch: pytest.MonkeyPatch, other: str, other_day: str, day: str,
    status: int,
) -> None:
    later = datetime(2027, 3, 9, tzinfo=UTC)  # so that the month after can be there
    monkeypatch.setattr(clock, "utc_now", lambda: later)
    token = admin.post("/v1/admin/login", json={"email": EMAIL, "password": PASSWORD})  # the first token is too old
    admin.headers["Authorization"] = f"Bearer {token.json()['token']}"
    add(admin)
    assert enter(admin, other, other_day).status_code == 201
    assert enter(admin, "1448-09", day).status_code == status
    assert len(months(client)) == (2 if status == 201 else 1)


def test_the_months_beside_cross_the_year() -> None:
    assert hijri._months_beside("1448-01") == ("1447-12", "1448-02")
    assert hijri._months_beside("1447-12") == ("1447-11", "1448-01")


def test_a_save_at_the_same_time_cannot_break_the_month_rule(client: TestClient, admin: TestClient) -> None:
    """One save of the month before is not written yet. The next month is checked against it all the same."""
    add(admin)
    with ThreadPoolExecutor(1) as pool:
        with connect() as db:
            db.execute("UPDATE hijri_authorities SET id = id WHERE country = 'JO' AND id = 'awqaf'")
            db.execute(
                "INSERT INTO hijri_months (country, authority, month, starts_on) "
                "VALUES ('JO', 'awqaf', '1448-08', '2027-01-08')"
            )
            second = pool.submit(enter, admin, "1448-09", "2027-02-08")  # 31 days later
            time.sleep(0.5)  # the second save now waits for the first
        assert second.result().status_code == 409
    assert months(client) == [("1448-08", "2027-01-08")]


@pytest.mark.parametrize(
    "path",
    [
        address("jo"),
        address("JOR"),
        address(authority="A"),
        address(authority="_a"),
        address(authority="a" * 41),
        address(month="1448-13"),
        address(month="1448-00"),
        address(month="1448-9"),
        address(month="2027-09"),
    ],
)
def test_a_wrong_address_is_422(client: TestClient, admin: TestClient, path: str) -> None:
    add(admin)
    body = {"starts_on": "2027-02-08"} if "/months/" in path else NAMES
    assert admin.put(path, json=body).status_code == 422
    assert admin.delete(path).status_code == 422
    assert months(client) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name_ar": "جهة"},
        {"name_en": "Example authority"},
        {**NAMES, "name_ar": ""},
        {**NAMES, "name_ar": "   "},
        {**NAMES, "name_ar": "\u200f"},  # an invisible direction mark: nothing to show
        {**NAMES, "name_en": "\u200b \u200e"},
        {**NAMES, "name_en": "-"},
        {**NAMES, "name_en": "   "},
        {**NAMES, "name_en": ""},
        {**NAMES, "name_en": "a" * 101},
        {**NAMES, "name_en": "a\0"},
        {**NAMES, "name_en": 5},
        {**NAMES, "name_en": None},
        {**NAMES, "country": "EG"},  # an unknown field
    ],
)
def test_wrong_names_are_422_and_save_nothing(client: TestClient, admin: TestClient, body: dict) -> None:
    assert admin.put(address(), json=body).status_code == 422
    assert listed(client) == []


@pytest.mark.parametrize("field", ["name_ar", "name_en"])
def test_a_change_cannot_take_a_served_name_away(client: TestClient, admin: TestClient, field: str) -> None:
    add(admin)
    assert add(admin, **{field: "\u200f"}).status_code == 422
    [country] = listed(client)
    assert country["authorities"] == [{"id": "awqaf", **NAMES, "months": []}]


def test_names_are_served_exactly_as_entered(client: TestClient, admin: TestClient) -> None:
    """Quotation marks, brackets, an apostrophe and Arabic vowel marks: nothing is trimmed or rewritten."""
    names = {"name_ar": "جِهَةٌ «لِلْمِثَالِ» (م)", "name_en": "Example’s \"authority\", (m) al-Ifta'"}
    assert add(admin, **names).status_code == 201
    [country] = listed(client)
    [authority] = country["authorities"]
    assert {key: authority[key] for key in names} == names


@pytest.mark.parametrize("body", [{}, {"starts_on": None}, {"starts_on": 20270208}, {"starts_on": "2027-02-08", "x": 1}])
def test_a_wrong_month_body_is_422(client: TestClient, admin: TestClient, body: dict) -> None:
    add(admin)
    assert admin.put(address(month="1448-09"), json=body).status_code == 422
    assert months(client) == []


def test_only_the_signed_in_founder_changes_anything(client: TestClient, admin: TestClient) -> None:
    add(admin)
    enter(admin, "1448-09", "2027-02-08")
    before = listed(client)
    for answer in (
        client.put(address(), json=NAMES),
        client.put(address(month="1448-09"), json={"starts_on": "2027-02-09"}),
        client.delete(address(month="1448-09")),
        client.delete(address()),
    ):
        assert answer.status_code == 401
    assert listed(client) == before


def test_any_page_may_read_the_months_but_only_the_panel_may_change_them(client: TestClient) -> None:
    anybody = client.get("/v1/hijri", headers={"Origin": "https://site.example"})
    assert anybody.headers["access-control-allow-origin"] == "*"
    assert "access-control-allow-credentials" not in anybody.headers
    assert anybody.headers["cache-control"] == "no-store"
    panel = client.get("/v1/hijri", headers={"Origin": "http://localhost:5000"})
    assert panel.headers.get_list("access-control-allow-origin") == ["http://localhost:5000"]

    ask = {"Origin": "https://site.example", "Access-Control-Request-Method": "PUT"}
    assert "access-control-allow-origin" not in client.options(address(), headers=ask).headers


def test_a_backup_keeps_the_months_and_warns_before_undoing_a_correction(
    admin: TestClient, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    add(admin)
    enter(admin, "1448-09", "2027-02-08")
    saved = backup.backup(str(tmp_path / "backups"))
    enter(admin, "1448-09", "2027-02-09")

    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert backup.restore(str(saved)) == 1
    assert (
        "WARNING: these announced Hijri months changed since this backup, and the restore would undo that: "
        "JO/awqaf 1448-09"
    ) in capsys.readouterr().out

    with connect() as db:
        name = backup._database_name(db)
    monkeypatch.setattr("builtins.input", lambda _: f"replace {name}")
    assert backup.restore(str(saved)) == 0
    assert months(client) == [("1448-09", "2027-02-08")]
