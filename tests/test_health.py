import pytest
from fastapi.testclient import TestClient

from app.main import app

PANEL = "http://localhost:5000"  # the address the tests list, see conftest.py


def test_health_says_which_environment_it_is() -> None:
    answer = TestClient(app).get("/health")
    assert answer.status_code == 200
    assert answer.json() == {"status": "ok", "environment": "development"}


def test_a_listed_address_may_read_health_from_a_browser(client: TestClient) -> None:
    answer = client.get("/health", headers={"Origin": PANEL})
    assert answer.status_code == 200
    assert answer.headers["access-control-allow-origin"] == PANEL


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "http://localhost:5001",  # another port
        "https://localhost:5000",  # another scheme
        "http://127.0.0.1:5000",  # the same computer under another name
        f"{PANEL}.evil.example",  # only begins like the panel
        "null",  # a page opened from a file
    ],
)
def test_no_other_address_may_read_health_from_a_browser(client: TestClient, origin: str) -> None:
    answer = client.get("/health", headers={"Origin": origin})
    assert answer.status_code == 200  # the browser is who keeps the answer from the page
    assert "access-control-allow-origin" not in answer.headers
