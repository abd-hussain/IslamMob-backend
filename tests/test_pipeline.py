"""The test step of the check on GitHub, run here with a made-up scripts.sh: it must fail when the tests fail,
and name them in GitHub's error summary."""

import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

WORKFLOW = (Path(__file__).parent.parent / ".github" / "workflows" / "check.yml").read_text(encoding="utf-8")


def run_step(folder: Path, says: list[str], status: int) -> subprocess.CompletedProcess:
    """As GitHub runs it: with `bash -e`, and `./scripts.sh test` ending with `status`."""
    [block] = re.findall(r"- name: Test on PostgreSQL\n(?:        #.*\n)*        run: \|\n((?:          .*\n)+)", WORKFLOW)
    (folder / "said").write_text("".join(f"{line}\n" for line in says), encoding="utf-8")
    fake = folder / "scripts.sh"
    fake.write_text(f"#!/bin/bash\ncat said\nexit {status}\n", encoding="utf-8")
    fake.chmod(0o755)
    return subprocess.run(
        ["bash", "-e", "-c", textwrap.dedent(block)],
        cwd=folder, env={**os.environ, "RUNNER_TEMP": str(folder)}, capture_output=True, text=True, timeout=30,
    )


def errors(done: subprocess.CompletedProcess) -> list[str]:
    return [line for line in done.stdout.splitlines() if line.startswith("::error::")]


def test_passing_tests_pass_and_add_no_error(tmp_path: Path) -> None:
    done = run_step(tmp_path, ["....", "4 passed"], 0)
    assert done.returncode == 0 and errors(done) == []
    assert "4 passed" in done.stdout  # the log is still shown


@pytest.mark.parametrize("status", [1, 2])
def test_failed_tests_fail_the_step_and_are_named(tmp_path: Path, status: int) -> None:
    said = ["..F", "FAILED tests/test_a.py::test_b - assert '50%' == 1", "ERROR tests/test_c.py - " + "x" * 500]
    done = run_step(tmp_path, said, status)
    assert done.returncode == status
    first, second = errors(done)
    assert first == "::error::FAILED tests/test_a.py::test_b - assert '50%25' == 1"  # as GitHub reads a %
    assert second.startswith("::error::ERROR tests/test_c.py") and len(second) == len("::error::") + 300


def test_no_more_errors_than_github_shows(tmp_path: Path) -> None:
    done = run_step(tmp_path, [f"FAILED tests/test_a.py::test_{number}" for number in range(50)], 1)
    assert done.returncode == 1 and len(errors(done)) == 9


def test_a_run_that_stops_without_naming_a_test_still_fails(tmp_path: Path) -> None:
    done = run_step(tmp_path, ["the computer ran out of memory"], 137)
    assert done.returncode != 0 and errors(done) == []
