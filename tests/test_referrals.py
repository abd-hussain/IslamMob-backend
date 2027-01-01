"""Invite codes and counted installs: docs/api.md, section 4."""

import logging
import re
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import backup, referrals
from app.db import connect
from app.main import app
from app.settings import Settings, settings
from tests.conftest import TEST_DATABASE

CODE = "/v1/referrals/code"
INSTALLS = "/v1/referrals/installs"


@pytest.fixture(autouse=True)
def quiet_hour(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Each test begins with nothing counted against any address, at a clock it can move."""
    now = [7200.0]
    monkeypatch.setattr(referrals.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(referrals, "_added", {})
    return now


def key() -> str:
    return secrets.token_hex(32)


def get_code(client: TestClient, install_key: str):
    return client.post(CODE, json={"install_key": install_key})


def install(client: TestClient, install_key: str, code: str):
    return client.post(INSTALLS, json={"install_key": install_key, "code": code})


def installs_of(client: TestClient, owner: str) -> int:
    return get_code(client, owner).json()["installs"]


def saved(table: str) -> list[dict]:
    with connect() as db:
        return [dict(row) for row in db.execute(f"SELECT * FROM {table}").fetchall()]


def test_a_code_is_made_once_and_stays(client: TestClient) -> None:
    owner = key()
    first = get_code(client, owner)
    assert first.status_code == 201
    code = first.json()["code"]
    assert re.fullmatch(f"[{referrals.ALPHABET}]{{8}}", code)
    assert first.json() == {"code": code, "link": None, "installs": 0}  # no invitation page is set

    again = get_code(client, owner)
    assert (again.status_code, again.json()) == (200, first.json())
    assert get_code(client, key()).json()["code"] != code
    assert len(saved("referral_codes")) == 2


def test_the_link_is_the_invitation_page_with_the_code(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "invite_url", "https://example.org/invite/")
    answer = get_code(client, key()).json()
    assert answer["link"] == f"https://example.org/invite/?c={answer['code']}"


def test_the_documented_onelink_sample_is_what_the_server_sends(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "invite_url", "https://example.onelink.me/AbCd")
    monkeypatch.setattr(referrals, "_new_code", lambda: "K7M2QX9F")
    link = get_code(client, key()).json()["link"]
    doc = (Path(__file__).parent.parent / "docs" / "api.md").read_text(encoding="utf-8")
    assert f"| Sent by the server today | `{link}` |" in doc


def test_a_code_that_is_taken_is_not_given_twice(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    made = iter(["BBBBBBBB", "BBBBBBBB", "CCCCCCCC"])
    monkeypatch.setattr(referrals, "_new_code", lambda: next(made))
    assert get_code(client, key()).json()["code"] == "BBBBBBBB"
    second = get_code(client, key())
    assert (second.status_code, second.json()["code"]) == (201, "CCCCCCCC")


def test_a_code_is_resolved_without_saying_whose_it_is(client: TestClient) -> None:
    code = get_code(client, key()).json()["code"]
    for typed in (code, code.lower(), f" {code} "):
        answer = client.get(f"/v1/referrals/{typed}")
        assert (answer.status_code, answer.json()) == (200, {"code": code})
    for unknown in ("BBBBBBBB", "x", "a" * 500, "code"):
        assert client.get(f"/v1/referrals/{unknown}").status_code == 404


@pytest.mark.parametrize("junk", ["\\u0000", "BBBB\\u0000BBB", "\\ud800", "' OR 1=1 --"])
def test_junk_as_a_code_is_not_found_and_breaks_nothing(junk: str) -> None:
    """PostgreSQL cannot hold some of these: asked for one, it would be a server error."""
    client = TestClient(app, raise_server_exceptions=False)
    body = f'{{"install_key": "{key()}", "code": "{junk}"}}'
    answer = client.post(INSTALLS, content=body, headers={"Content-Type": "application/json"})
    assert answer.status_code in (404, 422), answer.text
    assert client.get("/v1/referrals/%00").status_code == 404


def test_an_install_is_counted_once(client: TestClient) -> None:
    first, second, newcomer = key(), key(), key()
    mine = get_code(client, first).json()["code"]
    other = get_code(client, second).json()["code"]

    counted = install(client, newcomer, mine.lower())
    assert (counted.status_code, counted.json()) == (201, {"counted": True})
    for code in (mine, mine, other):  # the same install again, also for another code
        again = install(client, newcomer, code)
        assert (again.status_code, again.json()) == (200, {"counted": False})
    assert (installs_of(client, first), installs_of(client, second)) == (1, 0)

    assert install(client, key(), mine).status_code == 201
    assert installs_of(client, first) == 2


def test_nobody_counts_for_their_own_code(client: TestClient) -> None:
    owner = key()
    code = get_code(client, owner).json()["code"]
    assert install(client, owner, code).status_code == 409
    assert installs_of(client, owner) == 0 and saved("referred_installs") == []


def test_an_unknown_code_counts_nothing(client: TestClient) -> None:
    newcomer = key()
    assert install(client, newcomer, "BBBBBBBB").status_code == 404
    assert saved("referred_installs") == []
    code = get_code(client, key()).json()["code"]
    assert install(client, newcomer, code).status_code == 201  # a mistyped code did not use up the install


@pytest.mark.parametrize(
    "wrong",
    [
        "+962791234567",  # a phone number
        "9774d56d682e549c",  # an Android id
        "6D92078A-8246-4BA4-AE5B-76104861E7DC",  # an advertising id
        "someone@example.org",
        "a" * 63,
        "a" * 65,
        "A" * 64,
        "a" * 64 + "\n",
        "",
        None,
        1,
    ],
)
def test_only_a_random_key_is_taken(client: TestClient, wrong) -> None:
    code = get_code(client, key()).json()["code"]
    for answer in (client.post(CODE, json={"install_key": wrong}), install(client, wrong, code)):
        assert answer.status_code == 422, answer.text
        assert all(set(problem) == {"type", "loc", "msg"} for problem in answer.json()["detail"])  # not sent back
    assert len(saved("referral_codes")) == 1 and saved("referred_installs") == []


@pytest.mark.parametrize("extra", ["phone", "contacts", "device_id"])
def test_nothing_else_is_taken(client: TestClient, extra: str) -> None:
    assert client.post(CODE, json={"install_key": key(), extra: "x"}).status_code == 422
    body = {"install_key": key(), "code": "BBBBBBBB", extra: "x"}
    assert client.post(INSTALLS, json=body).status_code == 422
    assert saved("referral_codes") == []


def test_no_key_is_saved_and_nobody_can_be_matched(client: TestClient) -> None:
    """Somebody who reads the database learns counts, not who invited whom."""
    owner, newcomer = key(), key()
    code = get_code(client, owner).json()["code"]
    install(client, newcomer, code)
    newcomer_code = get_code(client, newcomer).json()["code"]  # the newcomer invites in turn

    codes, marks = saved("referral_codes"), saved("referred_installs")
    assert all(row.keys() == {"code", "owner_hash", "installs", "created_at"} for row in codes)
    assert [set(row) for row in marks] == [{"install_hash", "counted_at"}]
    everything = str(codes) + str(marks)
    for secret in (owner, newcomer, "testclient"):  # neither a key nor the caller's address
        assert secret not in everything
    assert newcomer_code in everything
    assert marks[0]["install_hash"] not in {row["owner_hash"] for row in codes}


def test_one_address_cannot_make_codes_without_end(client: TestClient, quiet_hour: list[float]) -> None:
    owners = [key() for _ in range(referrals.MAX_NEW_CODES)]
    assert {get_code(client, owner).status_code for owner in owners} == {201}
    assert get_code(client, key()).status_code == 429
    assert get_code(client, owners[0]).status_code == 200  # a code already made is never refused
    assert get_code(TestClient(app, client=("203.0.113.9", 50000)), key()).status_code == 201  # another address
    assert len(saved("referral_codes")) == referrals.MAX_NEW_CODES + 1

    quiet_hour[0] += 3600
    assert get_code(client, key()).status_code == 201
    assert list(referrals._added.values()) == [1]  # the last hour's addresses are forgotten


@pytest.mark.skipif(not TEST_DATABASE, reason="needs PostgreSQL: the check on GitHub runs it")
def test_a_refused_request_keeps_the_database_connection(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """404, 409 and 429 are ordinary answers. A connection thrown away for each would use up the network ports."""
    owner = key()
    code = get_code(client, owner).json()["code"]
    monkeypatch.setattr(referrals, "MAX_NEW_CODES", 1)  # the owner's code above was the one
    monkeypatch.setattr(referrals, "MAX_NEW_INSTALLS", 0)

    def backend() -> int:
        with connect() as db:
            return db.one("SELECT pg_backend_pid() AS pid")["pid"]

    first = backend()
    refused = [
        (404, lambda: install(client, key(), "BBBBBBBB")),
        (404, lambda: client.get("/v1/referrals/BBBBBBBB")),
        (409, lambda: install(client, owner, code)),
        (429, lambda: install(client, key(), code)),
        (429, lambda: get_code(client, key())),
    ]
    for status, ask in refused:
        assert ask().status_code == status
        assert backend() == first, status
    assert len(saved("referral_codes")) == 1 and saved("referred_installs") == []


def test_one_address_cannot_count_installs_without_end(client: TestClient, quiet_hour: list[float]) -> None:
    owner = key()
    code = get_code(client, owner).json()["code"]
    newcomers = [key() for _ in range(referrals.MAX_NEW_INSTALLS)]
    assert {install(client, newcomer, code).status_code for newcomer in newcomers} == {201}

    late = key()
    assert install(client, late, code).status_code == 429
    assert install(client, newcomers[0], code).status_code == 200  # a repeat is still answered
    assert installs_of(client, owner) == referrals.MAX_NEW_INSTALLS

    quiet_hour[0] += 3600
    assert install(client, late, code).status_code == 201  # nothing was lost: it counts later


def test_repeats_do_not_use_up_the_limit(client: TestClient) -> None:
    code = get_code(client, key()).json()["code"]
    newcomer = key()
    codes = [install(client, newcomer, code).status_code for _ in range(referrals.MAX_NEW_INSTALLS + 5)]
    assert codes == [201] + [200] * (referrals.MAX_NEW_INSTALLS + 4)
    assert install(client, key(), code).status_code == 201


def test_the_same_install_at_the_same_moment_counts_once(client: TestClient) -> None:
    owner, newcomer = key(), key()
    code = get_code(client, owner).json()["code"]
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: install(client, newcomer, code).status_code, range(8)))
    assert sorted(codes) == [200] * 7 + [201]
    assert installs_of(client, owner) == 1


def test_different_installs_at_the_same_moment_all_count(client: TestClient) -> None:
    owner = key()
    code = get_code(client, owner).json()["code"]
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(lambda _: install(client, key(), code).status_code, range(16)))
    assert codes == [201] * 16
    assert installs_of(client, owner) == 16


def test_one_install_asking_at_the_same_moment_gets_one_code(client: TestClient) -> None:
    owner = key()
    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: get_code(client, owner), range(8)))
    assert {answer.status_code for answer in answers} <= {200, 201}
    assert len({answer.json()["code"] for answer in answers}) == 1
    assert len(saved("referral_codes")) == 1


def test_the_admin_sees_what_each_link_brought(client: TestClient, admin: TestClient) -> None:
    assert admin.get("/v1/admin/referrals").json() == {"total_codes": 0, "total_installs": 0, "links": []}
    codes = [get_code(client, key()).json()["code"] for _ in range(3)]
    for code, installs in zip(codes, (1, 2, 0), strict=True):
        for _ in range(installs):
            install(client, key(), code)

    answer = admin.get("/v1/admin/referrals").json()
    assert (answer["total_codes"], answer["total_installs"]) == (3, 3)
    assert [(link["code"], link["installs"]) for link in answer["links"]] == [(codes[1], 2), (codes[0], 1)]
    assert all(link.keys() == {"code", "installs", "created_at"} for link in answer["links"])


def test_the_admin_list_is_limited_and_the_totals_are_not(
    client: TestClient, admin: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(referrals, "MOST_LINKS", 1)
    for _ in range(2):
        install(client, key(), get_code(client, key()).json()["code"])
    answer = admin.get("/v1/admin/referrals").json()
    assert len(answer["links"]) == 1 and (answer["total_codes"], answer["total_installs"]) == (2, 2)


def test_the_counts_are_only_for_the_admin(client: TestClient) -> None:
    assert client.get("/v1/admin/referrals").status_code == 401


def test_invitation_answers_are_never_stored(client: TestClient) -> None:
    owner = key()
    made = get_code(client, owner)
    for answer in (made, client.get(f"/v1/referrals/{made.json()['code']}"), install(client, owner, "BBBBBBBB")):
        assert answer.headers["Cache-Control"] == "no-store"


def test_nothing_about_an_install_is_logged(client: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    owner, newcomer = key(), key()
    with caplog.at_level(logging.DEBUG, logger="app"):
        code = get_code(client, owner).json()["code"]
        install(client, newcomer, code)
    ours = "".join(record.getMessage() for record in caplog.records if not record.name.startswith("httpx"))
    assert owner not in ours and newcomer not in ours


def test_counts_are_in_the_backup_and_come_back(client: TestClient, admin: TestClient, tmp_path: Path) -> None:
    owner, newcomer = key(), key()
    code = get_code(client, owner).json()["code"]
    install(client, newcomer, code)
    saved_to = backup.backup(str(tmp_path / "backups"))
    with connect() as db:
        db.execute("DELETE FROM referral_codes")
        db.execute("DELETE FROM referred_installs")

    with pytest.MonkeyPatch.context() as patch:
        with connect() as db:
            name = backup._database_name(db)
        patch.setattr("builtins.input", lambda _: f"replace {name}")
        assert backup.restore(str(saved_to)) == 0

    assert installs_of(client, owner) == 1
    assert install(client, newcomer, code).status_code == 200  # still counted only once


@pytest.mark.parametrize(
    "address", ["example.org/invite", "https://example.org/invite?x=1", "https://example.org/#c", "https://a b/"]
)
def test_a_wrong_invitation_address_stops_the_server(address: str) -> None:
    with pytest.raises(ValueError, match="ISLAMMOB_INVITE_URL"):
        Settings(_env_file=None, database_url="sqlite:///x.db", invite_url=address)


def test_production_takes_only_an_https_invitation_address(tmp_path: Path) -> None:
    def production(address: str) -> Settings:
        return Settings(
            _env_file=None, environment="production", public_url="https://api.example.org",
            database_url="postgresql://app@db/islammob", files_dir="/srv/islammob/files", admin_origins="",
            invite_url=address,
        )

    with pytest.raises(ValueError, match="ISLAMMOB_INVITE_URL"):
        production("http://example.org/invite/")
    assert production("https://example.org/invite/").invite_url == "https://example.org/invite/"
    assert production("").invite_url == ""
