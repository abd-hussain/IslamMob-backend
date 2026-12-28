from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.auth import create_admin
from app.db import connect
from tests.conftest import EMAIL, PASSWORD


def login(client: TestClient, email: str = EMAIL, password: str = PASSWORD):
    return client.post("/v1/admin/login", json={"email": email, "password": password})


def use(client: TestClient, token: str) -> int:
    return client.get("/v1/admin/app-settings", headers={"Authorization": f"Bearer {token}"}).status_code


@pytest.fixture
def later(monkeypatch: pytest.MonkeyPatch):
    """Moves the server's clock."""
    start = clock.utc_now()

    def move(**by: int) -> datetime:
        moment = start + timedelta(**by)
        monkeypatch.setattr(clock, "utc_now", lambda: moment)
        return moment

    move()
    return move


def test_no_account_yet_is_503(client: TestClient) -> None:
    assert login(client).status_code == 503


def test_signing_in_gives_a_token_for_8_hours(client: TestClient, later) -> None:
    create_admin(EMAIL, PASSWORD)
    answer = login(client, "  Admin@Example.org ").json()
    assert answer["expires_at"] == clock.stamp(clock.utc_now() + timedelta(hours=8))
    assert use(client, answer["token"]) == 200
    later(hours=7, minutes=59, seconds=59)
    assert use(client, answer["token"]) == 200  # using it does not extend it
    later(hours=8)
    assert use(client, answer["token"]) == 401


def test_only_hashes_are_saved(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    token = login(client).json()["token"]
    with connect() as db:
        saved = str([dict(row) for table in ("admin", "admin_tokens") for row in
                     db.execute(f"SELECT * FROM {table}").fetchall()])
    assert PASSWORD not in saved and token not in saved


def test_wrong_email_and_wrong_password_look_the_same(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    wrong_email, wrong_password = login(client, email="x@example.org"), login(client, password="x" * 12)
    assert wrong_email.status_code == wrong_password.status_code == 401
    assert wrong_email.json() == wrong_password.json()


def test_a_wrong_field_does_not_send_the_password_back(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    for body in ({"password": PASSWORD}, {"email": EMAIL, "password": [PASSWORD]}, {"email": EMAIL}):
        answer = client.post("/v1/admin/login", json=body)
        assert answer.status_code == 422
        assert PASSWORD not in answer.text and EMAIL not in answer.text


def test_five_wrong_tries_close_sign_in_for_15_minutes(client: TestClient, later) -> None:
    create_admin(EMAIL, PASSWORD)
    for _ in range(5):
        assert login(client, password="wrong-password").status_code == 401
    assert login(client).status_code == 429  # also the right password
    later(minutes=14, seconds=59)
    assert login(client).status_code == 429  # and refused tries do not add time
    later(minutes=15)
    assert login(client).status_code == 200


def test_right_tries_do_not_count(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    for _ in range(4):
        login(client, password="wrong-password")
    for _ in range(3):
        assert login(client).status_code == 200


def test_many_tries_at_once_cannot_pass_the_limit(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    with ThreadPoolExecutor(20) as pool:
        codes = list(pool.map(lambda _: login(client, password="wrong-password").status_code, range(20)))
    assert set(codes) <= {401, 429}
    assert codes.count(401) <= 5


def test_logout_ends_only_this_token(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    first, second = login(client).json()["token"], login(client).json()["token"]
    answer = client.post("/v1/admin/logout", headers={"Authorization": f"Bearer {first}"})
    assert answer.status_code == 204 and answer.content == b""
    assert use(client, first) == 401
    assert use(client, second) == 200


def test_making_the_account_again_replaces_it_and_ends_every_sign_in(client: TestClient) -> None:
    create_admin(EMAIL, PASSWORD)
    token = login(client).json()["token"]
    create_admin("new@example.org", "another-test-password")
    assert use(client, token) == 401
    assert login(client).status_code == 401
    assert login(client, "new@example.org", "another-test-password").status_code == 200


@pytest.mark.parametrize(("email", "password"), [("no-at-sign", PASSWORD), (EMAIL, "x" * 11), (EMAIL, "x" * 1025)])
def test_an_account_needs_an_email_and_12_characters(email: str, password: str) -> None:
    with pytest.raises(ValueError):
        create_admin(email, password)
