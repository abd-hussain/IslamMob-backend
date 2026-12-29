"""docs/admin-practice.md quotes scripts.sh and README.md by line number, for readers who cannot open them."""

import re
from pathlib import Path

ROOT = Path(__file__).parent.parent
DOC = (ROOT / "docs" / "admin-practice.md").read_text(encoding="utf-8")
QUOTE = re.compile(r"^`(scripts\.sh|README\.md)`, lines? (\d+)(?:-(\d+))?:\n\n~~~\w+\n(.*?)^~~~$", re.M | re.S)


def test_the_quotes_are_the_named_lines() -> None:
    quotes = QUOTE.findall(DOC)
    assert {name for name, *_ in quotes} == {"scripts.sh", "README.md"}
    assert len(quotes) == len(re.findall(r"^~~~$", DOC, re.M))  # no quote goes unchecked
    for name, first, last, quoted in quotes:
        lines = (ROOT / name).read_text(encoding="utf-8").splitlines(keepends=True)
        named = "".join(lines[int(first) - 1 : int(last or first)])
        assert quoted == named, f"{name}, line {first} on: the file changed, so quote it again"
