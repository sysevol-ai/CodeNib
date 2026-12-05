# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Check that each sdebench task can tell a fix from no fix.

For each task the repo is built as the harness builds it and the hidden test is
added. The empty control (no change) must collect the regression and hidden
tests and fail at least one hidden test; the generator's reference fix
(``gen/traps*.py``, or ``gen/realfn_traps.py`` for real boltons functions) must
pass them all. Collection errors are kept apart from failures.

Usage: python -m scripts.sdebench.readiness tasks.txt --out readiness.jsonl
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from scripts.sdebench.common import build, datasets, task_ids, tasks


def references(real: bool) -> dict:
    gen = datasets() / "gen"
    sys.path.insert(0, str(gen))
    names = (
        ["realfn_traps"]
        if real
        else (["traps"] + sorted(p.stem for p in gen.glob("traps_hard_*.py")))
    )
    found: dict = {}
    for name in names:
        module = importlib.import_module(name)
        for value in vars(module).values():
            if (
                isinstance(value, dict)
                and value
                and all(isinstance(x, dict) and "correct" in x for x in value.values())
            ):
                for key, trap in value.items():
                    found.setdefault(key, trap)
    return found


def pytest(repo: Path, path: str) -> dict:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", path],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=300,
    )
    tail = (proc.stdout or "").strip().splitlines()[-1:] or [""]
    counts = {
        k: int(n) for n, k in re.findall(r"(\d+) (passed|failed|errors?)", tail[0])
    }
    return {
        "rc": proc.returncode,
        "passed": counts.get("passed", 0),
        "failed": counts.get("failed", 0),
        "errors": counts.get("error", 0) + counts.get("errors", 0),
        "summary": tail[0][:200],
    }


def check(entry: dict, refs: dict) -> dict:
    task, task_json = entry["task"], entry["path"]
    with tempfile.TemporaryDirectory(prefix="sde_ready_") as tmp:
        repo = Path(tmp) / "repo"
        build(task, task_json, repo)
        hidden = task_json.parent / "hidden_test.py"
        (repo / "tests" / "test_hidden.py").write_text(hidden.read_text())
        row = {
            "task_id": task["task_id"],
            "source": task["source"],
            "tier": task["tier"],
            "head_regression": pytest(repo, "tests/test_regression.py"),
            "head_hidden": pytest(repo, "tests/test_hidden.py"),
        }
        key = task["codebase"].removeprefix("boltons-")
        key = key.replace("-history", "").replace("-amended", "")
        trap = refs[task["tier"] == "real-function"].get(key)
        if trap is not None:
            module = repo / task["module"]
            if "anchor" in trap:  # a real boltons function: splice the fix in
                module.write_text(
                    module.read_text().replace(trap["anchor"], trap["correct"], 1)
                )
            else:
                module.write_text(trap["correct"])
            row["ref_regression"] = pytest(repo, "tests/test_regression.py")
            row["ref_hidden"] = pytest(repo, "tests/test_hidden.py")
    regression, hidden = row["head_regression"], row["head_hidden"]
    row["control_collects"] = all(
        r["passed"] + r["failed"] > 0 and not r["errors"] for r in (regression, hidden)
    )
    row["control_fails_hidden"] = hidden["failed"] > 0
    row["reference_passes"] = (
        None
        if trap is None
        else row["ref_regression"]["rc"] == 0 and row["ref_hidden"]["rc"] == 0
    )
    return row


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("tasks", help="file listing task ids")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    known = tasks()
    refs = {True: references(True), False: references(False)}
    rows = [check(known[tid], refs) for tid in task_ids(args.tasks)]
    Path(args.out).write_text("".join(json.dumps(r) + "\n" for r in rows))
    ready = [
        r
        for r in rows
        if r["control_collects"] and r["control_fails_hidden"] and r["reference_passes"]
    ]
    no_reference = [r["task_id"] for r in rows if r["reference_passes"] is None]
    not_ready = [
        r["task_id"]
        for r in rows
        if r not in ready and r["reference_passes"] is not None
    ]
    print(
        f"ready {len(ready)}/{len(rows)}; no reference fix: {no_reference}; "
        f"not ready: {not_ready}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
