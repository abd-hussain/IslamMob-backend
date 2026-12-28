"""The other developers build on docs/api.md, so it must not drift from the server."""

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

DOC = (Path(__file__).parent.parent / "docs" / "api.md").read_text(encoding="utf-8")


def section(route: str) -> str:
    """The text under a route's heading, up to the next heading."""
    found = re.search(rf"^### `{re.escape(route)}`\n(.*?)(?=^##|\Z)", DOC, re.MULTILINE | re.DOTALL)
    assert found, f"docs/api.md has no heading for {route}"
    return found.group(1)


def json_examples(text: str) -> list[str]:
    return re.findall(r"^```json\n(.*?)^```", text, re.MULTILINE | re.DOTALL)


def test_every_route_of_the_server_is_described() -> None:
    for path, methods in app.openapi()["paths"].items():
        for method in methods:
            assert "Not built yet" not in section(f"{method.upper()} {path}"), f"{path} is built: update the doc"


def test_every_json_example_is_valid_json() -> None:
    examples = json_examples(DOC)
    assert examples
    for example in examples:
        json.loads(example)


def test_health_answers_as_the_document_says() -> None:
    [example] = json_examples(section("GET /health"))
    assert TestClient(app).get("/health").json() == json.loads(example)


def example_of(route: str) -> dict:
    [example] = json_examples(section(route))
    return json.loads(example)


def test_examples_follow_the_rules_of_the_document() -> None:
    """The other developers copy the examples, so they must not break the rules around them."""
    urls = [url for example in json_examples(DOC) for url in re.findall(r'"\w*url": "([^"]*)"', example)]
    assert urls and all(url.startswith("https://") for url in urls)

    for mushaf in [*example_of("GET /v1/mushafs")["mushafs"], example_of("PUT /v1/admin/mushafs/{id}")]:
        for pages in (mushaf["sorah_to_page_numbers"], mushaf["juz_to_page_numbers"]):
            assert all(type(page) is int and page >= 1 for page in pages.values())

    body = example_of("PUT /v1/admin/app-settings/{platform}")
    assert body["confirm_min_supported_version"] == body["min_supported_version"]
