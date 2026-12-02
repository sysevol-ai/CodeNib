# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Run a change's tests after the agent, so its review says whether they pass.

A change task's agent has the file tools only: it writes tests but cannot run
them. Once it is done, CodeNib runs the repository's own test command in the
change's worktree, one fixed command per kind of project, and keeps the
result on the task:

- Python (a ``test_*.py`` or ``*_test.py`` file, or a ``conftest.py``):
  ``python -m pytest``, with the checkout's own virtual environment when it
  has one;
- Go (``go.mod``): ``go test ./...``;
- Rust (``Cargo.toml``): ``cargo test``.

Nothing is left in the worktree to be committed with the change: Python
writes no bytecode or pytest cache, and Cargo builds in the task's run folder.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

#: Longest a test run may take before it is stopped.
TIMEOUT_SECONDS = 300.0
#: How much of the end of the output is kept for the review.
OUTPUT_TAIL = 4000
_SKIP_DIRS = {".git", ".codenib", "node_modules", ".venv", "venv", "target"}
_PYTEST_SUMMARY = re.compile(r"^=*\s*(\d+ (passed|failed|error|errors|skipped).*?)\s*=*$")


def _has_python_tests(root: Path, depth: int = 4) -> bool:
    stack: List[Tuple[Path, int]] = [(root, 0)]
    while stack:
        folder, level = stack.pop()
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                if level < depth and entry.name not in _SKIP_DIRS:
                    stack.append((entry, level + 1))
            elif entry.name == "conftest.py" or (
                entry.suffix == ".py"
                and (entry.name.startswith("test_") or entry.stem.endswith("_test"))
            ):
                return True
    return False


def _python(repo: Path) -> str:
    """The checkout's own interpreter when it has a virtual environment."""

    for folder in (".venv", "venv"):
        candidate = repo / folder / "bin" / "python"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which("python3") or shutil.which("python") or "python3"


def detect(
    worktree: Path, repo: Path, run_dir: Path
) -> Optional[Tuple[List[str], Dict[str, str], str]]:
    """The test command for this checkout, its extra environment and a label,
    or None when it has no tests CodeNib knows how to run."""

    if (worktree / "Cargo.toml").is_file():
        return (
            ["cargo", "test", "--quiet"],
            {"CARGO_TARGET_DIR": str(run_dir / "cargo-target")},
            "cargo test",
        )
    if (worktree / "go.mod").is_file():
        return ["go", "test", "./..."], {"GOFLAGS": "-count=1"}, "go test ./..."
    if _has_python_tests(worktree):
        python = _python(repo)
        return (
            [python, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
            {"PYTHONDONTWRITEBYTECODE": "1"},
            "pytest",
        )
    return None


def _summary(label: str, output: str, code: int) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if label == "pytest":
        for line in reversed(lines):
            match = _PYTEST_SUMMARY.match(line)
            if match:
                return match.group(1)
        if "No module named pytest" in output:
            return "pytest is not installed for this Python"
    if label == "cargo test":
        results = [line for line in lines if line.startswith("test result:")]
        if results:
            return results[-1].removeprefix("test result:").strip()
    if label.startswith("go test"):
        failed = sum(1 for line in lines if line.startswith("FAIL"))
        passed = sum(1 for line in lines if line.startswith("ok"))
        if failed or passed:
            return f"{passed} packages ok, {failed} failed"
    if code == 0:
        return "passed"
    return lines[-1][:200] if lines else f"exited {code}"


def run_checks(
    worktree: Path,
    repo: Path,
    run_dir: Path,
    *,
    timeout: float = TIMEOUT_SECONDS,
) -> Dict[str, Any]:
    """Run the checkout's tests in the worktree; ``{}`` when it has none."""

    found = detect(worktree, repo, run_dir)
    if found is None:
        return {}
    argv, extra, label = found
    run_dir.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    env = {**os.environ, **extra}
    try:
        done = subprocess.run(
            argv,
            cwd=worktree,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return {
            "command": label,
            "status": "error",
            "summary": f"{argv[0]} is not installed",
            "output": "",
            "seconds": 0.0,
        }
    except subprocess.TimeoutExpired as exc:
        output = exc.output if isinstance(exc.output, str) else ""
        return {
            "command": label,
            "status": "timeout",
            "summary": f"stopped after {int(timeout)} seconds",
            "output": output[-OUTPUT_TAIL:],
            "seconds": round(time.monotonic() - started, 1),
        }
    output = done.stdout or ""
    summary = _summary(label, output, done.returncode)
    if done.returncode == 0:
        status = "passed"
    elif label == "pytest" and done.returncode in (2, 3, 4) or (
        "not installed" in summary
    ):
        status = "error"  # interrupted, internal error, usage, or no pytest
    elif label == "pytest" and done.returncode == 5:
        status, summary = "none", "no tests were collected"
    else:
        status = "failed"
    (run_dir / "checks.log").write_text(output, encoding="utf-8")
    return {
        "command": label,
        "status": status,
        "summary": summary,
        "output": output[-OUTPUT_TAIL:],
        "seconds": round(time.monotonic() - started, 1),
    }
