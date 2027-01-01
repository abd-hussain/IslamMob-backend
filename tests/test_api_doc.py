"""The other developers build on docs/api.md, so it must not drift from the server."""

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.guards import NEVER_STORED
from app.history import History
from app.main import app

DOC = (Path(__file__).parent.parent / "docs" / "api.md").read_text(encoding="utf-8")


def section(route: str) -> str:
    """The text under a route's heading, up to the next heading."""
    found = re.search(rf"^### `{re.escape(route)}`\n(.*?)(?=^##|\Z)", DOC, re.MULTILINE | re.DOTALL)
    assert found, f"docs/api.md has no heading for {route}"
    return found.group(1)


def json_examples(text: str) -> list[str]:
    return re.findall(r"^```json\n(.*?)^```", text, re.MULTILINE | re.DOTALL)


def built_routes() -> set[str]:
    return {f"{method.upper()} {path}" for path, methods in app.openapi()["paths"].items() for method in methods}


def test_every_route_of_the_server_is_described() -> None:
    for route in built_routes():
        assert "Not built yet" not in section(route), f"{route} is built: update the doc"


def test_every_route_that_is_not_built_says_so() -> None:
    documented = set(re.findall(r"^### `((?:GET|POST|PUT|PATCH|DELETE) /[^`]*)`$", DOC, re.MULTILINE))
    assert documented  # the pattern finds the headings
    for route in documented - built_routes():
        assert "**Not built yet.**" in section(route), f"{route} is not built: say so"


def test_the_route_table_says_what_is_built() -> None:
    rows = re.findall(r"^\| `((?:GET|POST|PUT|PATCH|DELETE) /[^`]*)` \|[^|]*\| (\w+) \|$", DOC, re.MULTILINE)
    headings = set(re.findall(r"^### `((?:GET|POST|PUT|PATCH|DELETE) /[^`]*)`$", DOC, re.MULTILINE))
    assert sorted(route for route, _ in rows) == sorted(headings)
    for route, state in rows:
        assert state == ("Built" if route in built_routes() else "Planned"), route


def test_the_document_names_every_answer_that_is_never_cached() -> None:
    [rule] = re.findall(r"^- \*\*.*never cached:\*\*.*$", DOC, re.MULTILINE)
    for prefix in NEVER_STORED:
        assert f"`{prefix}`" in rule, prefix


def test_the_phone_id_rule_accepts_ids_and_refuses_paths() -> None:
    [rule] = set(re.findall(r"^(\^\[A-Za-z0-9\].*\$)$", DOC, re.MULTILINE))
    ids = ["example_mushaf", "A", "Madinah.v2", "a" * 100]
    ids += [mushaf["id"] for mushaf in example_of("GET /v1/mushafs")["mushafs"]]
    for good in ids:
        assert re.fullmatch(rule, good), good
    for bad in ["", ".part", "..", "../x", "a/b", "a b", "_a", "a\n", "a" * 101]:
        assert not re.fullmatch(rule, bad), repr(bad)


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


def test_app_settings_answer_as_the_document_says(client: TestClient, admin: TestClient) -> None:
    body = example_of("PUT /v1/admin/app-settings/{platform}")
    saved = admin.put("/v1/admin/app-settings/ios", json=body).json()
    assert set(saved) == {"platform", "latest_version", "min_supported_version", "corrects_prayer_times", "updated_at"}
    assert saved["corrects_prayer_times"] is body["corrects_prayer_times"]
    assert client.get("/v1/app-settings/ios").json() == example_of("GET /v1/app-settings/{platform}")

    both, documented = admin.get("/v1/admin/app-settings").json(), example_of("GET /v1/admin/app-settings")
    assert both.keys() == documented.keys() and both["ios"].keys() == documented["ios"].keys()


def test_the_mushaf_example_has_exactly_the_fields_of_the_table() -> None:
    route = "PUT /v1/admin/mushafs/{id}"
    fields = re.findall(r"^\| `(\w+)` \|", section(route), re.MULTILINE)
    assert sorted(fields) == sorted(example_of(route))


def test_every_copy_object_has_the_same_fields_and_a_state_that_fits() -> None:
    """The panel is built from these examples: review, publish and withdraw must answer like the list."""
    [listed] = example_of("GET /v1/admin/mushafs")["mushafs"]
    answers = [json.loads(example) for example in json_examples(DOC) if '"state": ' in example]
    copies = [answer for answer in answers if "mushafs" not in answer]
    assert {copy["state"] for copy in [listed, *copies]} == {"checked", "published", "withdrawn"}
    for copy in [listed, *copies]:
        assert copy.keys() == listed.keys(), copy["state"]
        assert copy["hidden"] == (copy["state"] != "published")
        assert (copy["withdrawn_at"] is not None) == (copy["state"] == "withdrawn")
        assert (copy["published_at"] is None) == (copy["state"] == "checked")
        if copy["state"] == "withdrawn":
            assert type(copy["replacement_coming"]) is bool
            assert copy["replacement_coming"] or copy["replaced_by"] is None
        else:
            assert copy["replaced_by"] is None and copy["replacement_coming"] is None


def test_the_request_examples_send_the_fields_of_their_tables() -> None:
    # Publish shows the usual request first; its second one holds every field.
    for action, position in (("review", 0), ("publish", 1), ("withdraw", 0)):
        route = f"POST /v1/admin/mushafs/{{id}}/{action}"
        request = json.loads(json_examples(section(route))[position])
        table = section(route).split("| Field | Rule |")[1]
        assert sorted(re.findall(r"^\| `(\w+)` \|", table, re.MULTILINE)) == sorted(request), route


def test_the_usual_publish_request_sends_no_confirmation() -> None:
    usual, confirmed = json_examples(section("POST /v1/admin/mushafs/{id}/publish"))[:2]
    assert json.loads(usual) == {"revision": 2}
    assert set(json.loads(confirmed)) == {"revision", "confirm_pdf_sha256"}


def test_a_withdrawn_copy_is_not_listed_and_its_replacement_is() -> None:
    public = example_of("GET /v1/mushafs")
    listed = {mushaf["id"] for mushaf in public["mushafs"]}
    for gone in public["withdrawn"]:
        assert set(gone) == {"id", "replaced_by", "replacement_coming"}
        assert gone["id"] not in listed
        assert gone["replaced_by"] is None or gone["replaced_by"] in listed
    # The example shows the three cases a phone must handle: ready, coming and gone.
    cases = {(gone["replaced_by"] is not None, gone["replacement_coming"]) for gone in public["withdrawn"]}
    assert cases == {(True, True), (False, True), (False, False)}


def test_the_server_will_keep_every_saved_field_of_a_copy() -> None:
    [columns] = re.findall(r"^\| `mushafs` \|(.*)\|$", DOC, re.MULTILINE)
    for field in ("published_at", "withdrawn_at", "replaced_by", "replacement_coming"):
        assert f"`{field}`" in columns, field


def test_examples_follow_the_rules_of_the_document() -> None:
    """The other developers copy the examples, so they must not break the rules around them."""
    urls = [url for example in json_examples(DOC) for url in re.findall(r'"\w*url": "([^"]*)"', example)]
    assert urls and all(url.startswith("https://") for url in urls)

    for mushaf in [*example_of("GET /v1/mushafs")["mushafs"], example_of("PUT /v1/admin/mushafs/{id}")]:
        for pages in (mushaf["sorah_to_page_numbers"], mushaf["juz_to_page_numbers"]):
            assert all(type(page) is int and page >= 1 for page in pages.values())

    body = example_of("PUT /v1/admin/app-settings/{platform}")
    assert body["confirm_min_supported_version"] == body["min_supported_version"]


def test_the_history_example_has_exactly_the_keys_the_server_answers() -> None:
    example = example_of("GET /v1/admin/history")
    # Nothing is left out and nothing is added: reading it through the server's own model changes nothing.
    assert History.model_validate(example).model_dump() == example
    assert {entry["kind"] for entry in example["entries"]} == {"app_settings", "mushaf", "hijri_month", "restore"}
