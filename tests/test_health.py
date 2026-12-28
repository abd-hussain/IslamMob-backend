from fastapi.testclient import TestClient

from app.main import app


def test_health_says_which_environment_it_is() -> None:
    answer = TestClient(app).get("/health")
    assert answer.status_code == 200
    assert answer.json() == {"status": "ok", "environment": "development"}
