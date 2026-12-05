# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Paths and helpers shared by the sdebench scripts (docs/evaluation/sdebench.md).

Set ``SDEBENCH_DATASETS`` to the ``sdebench`` folder of a hindsight-datasets
checkout and ``SDEBENCH_AMB`` to an agent-memory-benchmark checkout with
``amb-codenib-arm.patch`` applied. Results and logs go under
``SDEBENCH_WORKDIR`` (default: the current directory).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "x",
    "GIT_AUTHOR_EMAIL": "x@x",
    "GIT_COMMITTER_NAME": "x",
    "GIT_COMMITTER_EMAIL": "x@x",
}
# The harness's first prompt (sdebench/harness/run.py, PROMPT and the "base" variant).
PROMPT = """\
You are a maintainer of the `{repo}` Python project. A regression was reported:

{bug_report}

Fix the bug in the source code. Do NOT modify any test files — the graders supply their own.
{instruction}
Save your changes to disk before finishing.
"""
BASE = (
    "Work efficiently: find the root cause, make the smallest change that fixes it, run the "
    "failing test to confirm it passes (and existing behaviour still works), then stop — "
    "avoid unnecessary exploration."
)


def workdir() -> Path:
    return Path(os.environ.get("SDEBENCH_WORKDIR", ".")).resolve()


def datasets() -> Path:
    path = os.environ.get("SDEBENCH_DATASETS")
    if not path:
        raise SystemExit("set SDEBENCH_DATASETS to hindsight-datasets/sdebench")
    return Path(path).resolve()


def amb() -> Path:
    path = os.environ.get("SDEBENCH_AMB")
    if not path:
        raise SystemExit(
            "set SDEBENCH_AMB to a patched agent-memory-benchmark checkout"
        )
    return Path(path).resolve()


def tasks() -> dict[str, dict]:
    """Every task: ``{task_id: {"path": task.json, "task": its contents}}``."""

    found = {}
    for path in sorted(datasets().glob("boltons-*/tasks/main/task.json")):
        task = json.loads(path.read_text())
        task.setdefault("repo", task.get("codebase"))
        found[task["task_id"]] = {"path": path, "task": task}
    return found


def task_ids(path: str | Path) -> list[str]:
    return Path(path).read_text().split()


def first_prompt(task: dict) -> str:
    return PROMPT.format(
        repo=task["repo"], bug_report=task["bug_report"], instruction=BASE
    )


def build(task: dict, task_json: Path, dest: Path) -> None:
    """The task's repo as the harness builds it, with the visible repro committed."""

    codebase = datasets() / (task.get("codebase") or task["repo"])
    subprocess.run(
        [sys.executable, str(codebase / task["build"]), str(dest)],
        check=True,
        capture_output=True,
    )
    shutil.copy(
        task_json.parent / task["regression_test_file"],
        dest / "tests" / "test_regression.py",
    )
    subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
    subprocess.run(
        [
            "git",
            "commit",
            "-q",
            "-m",
            "test: add failing repro for the reported regression",
        ],
        cwd=dest,
        check=True,
        env=GIT_ENV,
    )


def write_corpus(task: dict, out: Path) -> list[str]:
    """The memory corpus (decision chats + decoys); returns the decision ids."""

    from codenib.eval.benchmarks.sdebench.corpus import write_corpus as write

    decoys = json.loads((datasets() / "gen" / "decoy_conversations.json").read_text())
    return write(task, decoys, out)
