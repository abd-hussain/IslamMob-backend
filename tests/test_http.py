"""What holds for every request: no stored answers, small bodies, strict fields."""

import json
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.auth import create_admin
from tests.conftest import EMAIL, PASSWORD

LOGIN = "/v1/admin/login"
JSON = {"Content-Type": "application/json"}


def test_update_and_admin_answers_are_never_stored(client: TestClient, admin: TestClient) -> None:
    body = {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "confirm_min_supported_version": "2.1.0"}
    answers = [
        client.get("/v1/app-settings/ios"),  # 404
        client.get("/v1/app-settings/windows"),  # 422
        admin.put("/v1/admin/app-settings/ios", json=body),
        client.get("/v1/app-settings/ios"),  # 200
        admin.get("/v1/admin/app-settings"),
        client.get("/v1/admin/app-settings"),  # 401
        client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD}),  # holds a token
    ]
    assert [answer.status_code for answer in answers] == [404, 422, 200, 200, 200, 401, 200]
    for answer in answers:
        assert answer.headers["Cache-Control"] == "no-store", answer.url


def chunks() -> Iterator[bytes]:
    """Sent without saying how long it is."""
    for _ in range(100):
        yield b" " * 1024


@pytest.mark.parametrize("content", [b" " * (64 * 1024 + 1), chunks()], ids=["with a length", "in pieces"])
def test_a_large_body_is_refused_before_it_is_read_as_json(client: TestClient, content) -> None:
    answer = client.post(LOGIN, content=content, headers={**JSON, "Origin": "http://localhost:5000"})
    assert answer.status_code == 413
    assert answer.json() == {"detail": "The request is too large"}
    assert answer.headers["access-control-allow-origin"] == "http://localhost:5000"  # the panel can read it


def test_the_longest_real_sign_in_is_not_too_large(client: TestClient) -> None:
    longest = "😀" * 1024
    create_admin(EMAIL, longest)
    content = json.dumps({"email": EMAIL, "password": longest}).encode()  # 12 bytes for each character
    assert len(content) > 12_000
    assert client.post(LOGIN, content=content, headers=JSON).status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        {"email": EMAIL, "password": PASSWORD, "remember": True},
        {"email": "", "password": PASSWORD},
        {"email": EMAIL, "password": ""},
    ],
)
def test_sign_in_takes_only_its_two_fields(client: TestClient, body: dict) -> None:
    create_admin(EMAIL, PASSWORD)
    answer = client.post(LOGIN, json=body)
    assert answer.status_code == 422
    assert PASSWORD not in answer.text


def test_a_field_name_that_is_not_text_is_still_a_422(client: TestClient) -> None:
    answer = client.post(LOGIN, content=b'{"\\ud800": 1}', headers=JSON)
    assert answer.status_code == 422


@pytest.mark.parametrize("confirm", ["2.1", "2.1.0 ", "x" * 1000, 210])
def test_a_confirmation_is_written_like_a_version(admin: TestClient, confirm) -> None:
    body = {"latest_version": "3.0.0", "min_supported_version": "2.1.0", "confirm_min_supported_version": confirm}
    assert admin.put("/v1/admin/app-settings/ios", json=body).status_code == 422


@pytest.mark.parametrize("email", ["@", "a@", "@example.org", "a b@example.org", "a@b@example.org"])
def test_an_account_needs_a_whole_email_address(email: str) -> None:
    with pytest.raises(ValueError):
        create_admin(email, PASSWORD)
