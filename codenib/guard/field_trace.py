# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Plan and validate a supplemental field trace independently of coverage."""

from __future__ import annotations

import ast
import shutil

from .asserted_literals import _tree
from .compare import python_digest
from .isolate import _outcomes
from .snapshot import SnapshotError


def _plan(root, current, base):
    run = current["run"]
    errors = run["error_frames"]
    eligible = set(base["run"]["passed"]).intersection(run["failed"], errors)
    plan = {}
    for path, lines in run["hunk_tests"].items():
        tests = eligible.intersection(base["run"]["file_tests"].get(path, ()))
        if not tests or not lines:
            continue
        tree = _tree(root, path)
        if not tree:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if not (
                isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name)
            ):
                continue
            for test in tests.intersection(lines.get(str(node.lineno), ())):
                if errors[test]:
                    row = plan.setdefault(
                        test, {"error": errors[test][-1], "writes": []}
                    )
                    row["writes"].append([path, node.lineno, target.attr])
    return plan


def trace_fields(scratch, latest, current, base, replay):
    """A field trace never changes the verdict or supplies missing coverage."""
    result = {"status": "no_targets", "extra_runs": 0, "links": {}}
    expected = current["run"]
    plan = _plan(latest, current, base)
    if not plan:
        return result
    original = _outcomes(1, expected, expected)
    if original is None:
        return {**result, "status": "incomparable"}
    root = scratch / "field-run"
    shutil.copytree(latest, root, symlinks=True)
    digest = current["comparison"]["current_python_sha256"]
    try:
        if python_digest(root) != digest:
            return {**result, "status": "changed_inputs"}
        result.update(extra_runs=1, python_sha256=digest)
        code, data = replay(root, scratch / "field-events", field_plan=plan)
        if python_digest(root) != digest:
            return {**result, "status": "changed_inputs"}
    except SnapshotError:
        return {**result, "status": "probe_failed"}
    finally:
        shutil.rmtree(root)
    run = data["run"]
    result["exit_code"] = code
    if (
        _outcomes(code, run, expected) != original
        or run["error_frames"] != expected["error_frames"]
    ):
        return {**result, "status": "unstable"}
    observations = run.get("fields", {})
    if observations.keys() != plan.keys():
        return {**result, "status": "incomplete"}
    for test, row in observations.items():
        if row.get("skipped"):
            result.setdefault("skipped", {})[test] = row["skipped"]
        elif row.get("links"):
            result["links"][test] = row["links"]
    result["status"] = (
        "observed"
        if result["links"]
        else ("incomplete" if "skipped" in result else "no_link")
    )
    return result
