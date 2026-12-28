import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from app.db import connect


def versions(latest: str, minimum: str, **more: str) -> dict[str, str]:
    return {"latest_version": latest, "min_supported_version": minimum, **more}


def save(admin: TestClient, latest: str, minimum: str, platform: str = "ios", **more: str):
    return admin.put(f"/v1/admin/app-settings/{platform}", json=versions(latest, minimum, **more))


def public(client: TestClient, platform: str = "ios"):
    return client.get(f"/v1/app-settings/{platform}")


def test_nothing_filled_in_is_404(client: TestClient, admin: TestClient) -> None:
    assert public(client).status_code == 404
    assert admin.get("/v1/admin/app-settings").json() == {"ios": None, "android": None}


def test_an_unknown_platform_is_422(client: TestClient, admin: TestClient) -> None:
    assert public(client, "windows").status_code == 422
    assert save(admin, "3.0.0", "2.1.0", "windows", confirm_min_supported_version="2.1.0").status_code == 422


def test_what_the_admin_saves_is_what_phones_get(client: TestClient, admin: TestClient) -> None:
    answer = save(admin, "3.0.0", "2.1.0", confirm_min_supported_version="2.1.0")
    assert answer.status_code == 200
    saved = answer.json()
    assert saved.pop("updated_at").endswith("Z")
    assert saved == {"platform": "ios", **versions("3.0.0", "2.1.0")}
    assert public(client).json() == {"platform": "ios", **versions("3.0.0", "2.1.0")}

    # The other platform is separate.
    assert public(client, "android").status_code == 404
    both = admin.get("/v1/admin/app-settings").json()
    assert both["android"] is None and set(both["ios"]) == {"latest_version", "min_supported_version", "updated_at"}


@pytest.mark.parametrize("confirm", [{}, {"confirm_min_supported_version": "2.0.0"}])
def test_a_first_or_higher_minimum_must_be_confirmed(client: TestClient, admin: TestClient, confirm: dict) -> None:
    assert save(admin, "3.0.0", "2.1.0", **confirm).status_code == 409
    assert public(client).status_code == 404

    save(admin, "3.0.0", "2.1.0", confirm_min_supported_version="2.1.0")
    assert save(admin, "3.0.1", "3.0.0", **confirm).status_code == 409
    assert public(client).json() == {"platform": "ios", **versions("3.0.0", "2.1.0")}  # nothing changed


def test_the_same_or_a_lower_minimum_needs_no_confirmation(client: TestClient, admin: TestClient) -> None:
    save(admin, "3.0.0", "3.0.0", confirm_min_supported_version="3.0.0")
    assert save(admin, "3.1.0", "3.0.0").status_code == 200
    assert save(admin, "3.1.0", "2.1.0").status_code == 200
    assert public(client).json()["min_supported_version"] == "2.1.0"
    # Going up again is a higher minimum again.
    assert save(admin, "3.1.0", "3.0.0").status_code == 409


def test_a_save_at_the_same_time_cannot_raise_the_minimum_unconfirmed(client: TestClient, admin: TestClient) -> None:
    """One save has lowered the minimum and is not written yet. Another sends the old one without confirming."""
    save(admin, "3.0.0", "3.0.0", confirm_min_supported_version="3.0.0")
    with ThreadPoolExecutor(1) as pool:
        with connect() as db:
            db.execute("UPDATE app_settings SET min_supported_version = '2.1.0' WHERE platform = 'ios'")
            second = pool.submit(save, admin, "3.0.0", "3.0.0")
            time.sleep(0.5)  # the second save now waits for the first
        assert second.result().status_code == 409
    assert public(client).json()["min_supported_version"] == "2.1.0"


@pytest.mark.parametrize(
    "body",
    [
        versions("2.10.0", "2.1.0"),
        versions("3.0", "2.1.0"),
        versions("3.0.0", "2.1"),
        versions("3.0.0\n", "2.1.0"),
        versions(" 3.0.0", "2.1.0"),
        versions("٣.٠.٠", "2.1.0"),  # Arabic digits
        versions("", "2.1.0"),
        versions("2.0.0", "2.1.0"),  # minimum above the latest
        {"latest_version": "3.0.0"},
        {"latest_version": 300, "min_supported_version": "2.1.0"},
        {"latest_version": "3.0.0", "min_supported_version": None},
        versions("3.0.0", "2.1.0", platform="android"),  # an unknown field
    ],
)
def test_wrong_bodies_are_422_and_save_nothing(client: TestClient, admin: TestClient, body: dict) -> None:
    body = {"confirm_min_supported_version": "2.1.0", **body}
    answer = admin.put("/v1/admin/app-settings/ios", json=body)
    assert answer.status_code == 422, answer.text
    assert all(set(wrong) == {"type", "loc", "msg"} for wrong in answer.json()["detail"])
    assert public(client).status_code == 404


@pytest.mark.parametrize("header", [None, "Bearer wrong", "Basic wrong", "Bearer "])
def test_admin_routes_need_a_token(client: TestClient, header: str | None) -> None:
    headers = {"Authorization": header} if header else {}
    body = versions("3.0.0", "3.0.0", confirm_min_supported_version="3.0.0")
    for answer in (
        client.get("/v1/admin/app-settings", headers=headers),
        client.put("/v1/admin/app-settings/ios", headers=headers, json=body),
        client.put("/v1/admin/app-settings/ios", headers=headers, json={}),
        client.post("/v1/admin/logout", headers=headers),
    ):
        assert answer.status_code == 401
        assert answer.headers["WWW-Authenticate"] == "Bearer"
    assert public(client).status_code == 404


def test_only_the_admin_panel_may_call_from_a_browser(client: TestClient) -> None:
    def preflight(origin: str):
        headers = {"Origin": origin, "Access-Control-Request-Method": "PUT"}
        return client.options("/v1/admin/app-settings/ios", headers=headers)

    assert preflight("http://localhost:5000").headers["access-control-allow-origin"] == "http://localhost:5000"
    assert "access-control-allow-origin" not in preflight("https://evil.example").headers
