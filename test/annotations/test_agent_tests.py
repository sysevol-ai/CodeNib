# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""When the agent's own test run stands for CodeNib's."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from codenib.annotations import checks
from codenib.annotations.agent_tests import passing_run

GOOD = "PYTHONPATH=$PWD .venv/bin/python -m pytest -q -p no:cacheprovider 2>&1"
OUT = "...... [100%]\n6 passed, 2 warnings in 0.10s\n"


def _stamp(seconds_ago: float) -> str:
    when = datetime.fromtimestamp(time.time() - seconds_ago, timezone.utc)
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def _ran(command: str, output: str = OUT, exit: int = 0, seq: int = 1):
    call = f"c{seq}"
    return [
        {"seq": seq, "at": _stamp(60), "kind": "run", "command": command, "call": call},
        {"seq": seq + 1, "kind": "out", "call": call, "output": output, "exit": exit},
    ]


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    (tmp_path / "a.py").write_text("A = 2\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("import a\n")
    (tmp_path / "tests" / "test_b.py").write_text("import a\n")
    for path in tmp_path.rglob("*.py"):
        os.utime(path, (time.time() - 300, time.time() - 300))
    return tmp_path


def _take(tree: Path, events, label: str = "pytest", **kwargs):
    given = {"near": ["tests/test_a.py"], "source": str(tree), **kwargs}
    return passing_run(events, label=label, worktree=tree, changed=["a.py"], **given)


@pytest.mark.parametrize(
    "command",
    [
        GOOD,
        f"{GOOD} | tail -15",
        f"ruff check .; {GOOD} | tail -5; git status --short",
        "python -c 'import a\nprint(1; 2)'; " + GOOD,
        "PYTHONPATH=. timeout 600 pytest -q tests",
        "PYTHONPATH=. pytest -q tests/test_a.py",
        "cd $PWD && PYTHONPATH=$PWD python3 -m pytest",
        "export PYTHONPATH=$PWD && pytest -q tests",
        "set -euo pipefail; source .venv/bin/activate && PYTHONPATH=. pytest -q",
    ],
)
def test_a_whole_passing_run_is_taken(tree: Path, command: str) -> None:
    found = _take(tree, _ran(command))
    assert found and found["summary"] == "6 passed, 2 warnings in 0.10s"


@pytest.mark.parametrize(
    "command",
    [
        "PYTHONPATH=. pytest -q tests/test_b.py",  # not the test near the change
        "PYTHONPATH=. pytest -q -k one",
        "PYTHONPATH=. pytest -q -m fast",
        "PYTHONPATH=. pytest -q tests/test_a.py::test_one",
        "PYTHONPATH=. pytest -q --lf",
        "PYTHONPATH=. PYTEST_ADDOPTS=-x pytest -q",
        f"export PYTEST_ADDOPTS='-k one'; {GOOD}",
        f"PYTEST_ADDOPTS='-k one'; {GOOD}",
        f"PYTEST_ADDOPTS+=' -x'; {GOOD}",
        f"A=1 source ./dev.sh; {GOOD}",
        f"if true; then export PYTEST_ADDOPTS=-x; fi; {GOOD}",
        "export PYTHONPATH=/elsewhere; pytest -q",
        "PYTHONPATH=.; pytest -q",  # not exported: pytest may not see it
        f"source ./dev.sh && {GOOD}",
        f"f() {{ export X=1; }}; f; {GOOD}",
        "pytest -q",  # may test the checkout, not the change
        "PYTHONPATH=/elsewhere pytest -q",
        f"cd /tmp && {GOOD}",
        f"{GOOD} | grep passed",
        f"{GOOD}; git checkout a.py",
        f"{GOOD}; {GOOD}",
        f"cat > a.py <<EOF\nA = 3\nEOF\n{GOOD}",
        "echo 'pytest: 6 passed'",
    ],
)
def test_an_unclear_run_is_not_taken(tree: Path, command: str) -> None:
    assert _take(tree, _ran(command)) is None


def test_only_the_last_run_on_the_files_as_they_are_counts(tree: Path) -> None:
    good = _ran(GOOD)
    assert _take(tree, []) is None
    assert _take(tree, good)
    coloured = "\x1b[32m\x1b[1m6 passed\x1b[0m\x1b[32m in 0.10s\x1b[0m\x1b[0m\n"
    assert _take(tree, _ran(GOOD, coloured))["summary"] == "6 passed in 0.10s"
    # Its output does not end in a clean pass.
    assert _take(tree, _ran(GOOD, "1 failed, 5 passed in 0.1s\n")) is None
    assert _take(tree, _ran(GOOD, "5 passed, 1 error in 0.1s\n")) is None
    assert _take(tree, _ran(GOOD, exit=1)) is None
    assert _take(tree, good[:1]) is None
    # A later run, edit or undo.
    assert _take(tree, good + _ran("PYTHONPATH=. pytest -k x", seq=3)) is None
    assert _take(tree, good + [{"seq": 3, "kind": "edit", "path": "a.py"}]) is None
    assert _take(tree, good + _ran("git stash", seq=3)) is None
    assert _take(tree, good + _ran("git diff --stat", seq=3))
    # Some agents keep one shell for all their commands.
    options = _ran("export PYTEST_ADDOPTS='-k one'", "")
    assert _take(tree, options + _ran(GOOD, seq=3)) is None
    # The whole suite is wanted.
    assert _take(tree, _ran("PYTHONPATH=. pytest tests/test_a.py"), near=None) is None
    assert _take(tree, good, near=None)
    # The tier the project leaves out may be left out here too.
    slow = ["-m", "not slow"]
    assert _take(tree, _ran("PYTHONPATH=. pytest -m 'not slow'"), tier=slow)
    # A file written after the run, by whatever means.
    (tree / "a.py").write_text("A = 3\n")
    assert _take(tree, good) is None


def test_go_and_cargo_runs(tree: Path) -> None:
    go = "ok  \texample.com/a\t0.1s\nok  \texample.com/a/b\t0.2s\n"
    run = "gofmt -l . ; GOFLAGS=-count=1 go test ./... 2>&1 | tail -30"
    assert _take(tree, _ran(run, go), "go test ./...")["summary"] == "2 packages ok"
    assert _take(tree, _ran(run, go + "FAIL\n"), "go test ./...") is None
    assert _take(tree, _ran("go test -run One ./...", go), "go test ./...") is None
    for before in ("GOFLAGS+=' -run=One'", "go env -w GOFLAGS=-run=One"):
        ran = _ran(f"{before}; go test ./...", go)
        assert _take(tree, ran, "go test ./...") is None
    ran = _ran("export GOFLAGS='-count=1'; go test ./...", go)
    assert _take(tree, ran, "go test ./...")
    rust = "test result: ok. 3 passed; 0 failed; 0 ignored\n"
    assert _take(tree, _ran("cargo test", rust), "cargo test")
    bad = rust + "error: test failed, to rerun pass `--lib`\n"
    assert _take(tree, _ran("cargo test", bad), "cargo test") is None


def test_the_check_says_who_ran_the_tests(tree: Path, monkeypatch) -> None:
    monkeypatch.setattr(checks, "changed_files", lambda w, b: ["a.py"])
    detected = (["python", "-m", "pytest"], {"PYTHONPATH": str(tree)}, "pytest")
    monkeypatch.setattr(checks, "detect", lambda *a: detected)

    def never(*args, **kwargs):
        raise AssertionError("the tests ran again")

    monkeypatch.setattr(checks.subprocess, "run", never)
    found = checks.run_checks(
        tree, tree, tree / "run", base="x", events=_ran(GOOD), by="Claude Code"
    )
    assert found["status"] == "passed"
    assert found["summary"] == "6 passed, 2 warnings in 0.10s (run by Claude Code)"
