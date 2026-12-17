# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Test one direct import with both single-file interventions and their union."""

from __future__ import annotations

import ast
from collections import defaultdict
from importlib.util import resolve_name

from .import_uses import _parse


def _imports(tree, package):
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name, node.lineno
        if isinstance(node, ast.ImportFrom):
            try:
                name = resolve_name("." * node.level + (node.module or ""), package)
            except ImportError:
                continue
            yield name, node.lineno
            for alias in node.names:
                yield f"{name}.{alias.name}", node.lineno


def candidates(root, files, base, failures):
    """Resolve syntax only against modules observed in the pinned checkout.

    An import is a hypothesis, including for 'from package import name'.
    Requiring a common call excludes imports seen only during collection.
    """
    modules = base["modules"]
    reached = {
        path: failures.intersection(base["file_tests"].get(path, ())) for path in files
    }
    edges = defaultdict(set)
    for module, path in modules.items():
        if not reached.get(path):
            continue
        tree = _parse((root / path).read_bytes())
        if tree is None:
            continue
        package = module if path.endswith("/__init__.py") else module.rpartition(".")[0]
        for name, line in _imports(tree, package):
            target = modules.get(name)
            if target == path or not reached.get(target):
                continue
            if reached[path] & reached[target]:
                edges[path, target, module, name].add(line)
    ranked = [
        dict(
            importer=path,
            provider=target,
            importer_module=module,
            module=name,
            lines=sorted(lines),
            shared=sorted(reached[path] & reached[target]),
        )
        for (path, target, module, name), lines in edges.items()
    ]
    return sorted(
        ranked,
        key=lambda e: (
            -len(e["shared"]),
            e["importer"],
            e["lines"],
            e["provider"],
            e["module"],
            e["importer_module"],
        ),
    )


def _trial(row, replay, expected, pair):
    first = None
    for _ in range(2):
        outcomes, calls = replay(row["runs"])
        if outcomes is None:
            row["status"] = "incomparable" if first is None else "unstable_variant"
            return None
        missing = sorted(
            test
            for test, name in calls["missing"].items()
            if name == pair["module"]
            and any(
                path == pair["importer"] and line in pair["lines"]
                for path, line in calls["error_frames"].get(test, ())
            )
        )
        evidence = row["runs"][-1], calls["file_tests"], calls["modules"], missing
        if first is not None and evidence != first:
            row["status"] = "unstable_variant"
            return None
        first = evidence
    row.update(status="stable", missing_module=missing)
    row["restored"] = sorted(t for t in expected if outcomes[t] == ("pass",))
    return outcomes, calls


def check_pair(report, files, previous, run, base, now, old):
    """Hold every other file fixed. A failure to collect is never a failed call."""
    importer, provider = report["importer"], report["provider"]
    failures = {t for t in now if old[t] == ("pass",) and now[t] != old[t]}
    variants = []
    for restore in ([importer], [provider], [importer, provider]):
        row = {"restore": restore, "runs": []}
        report["trials"].append(row)
        kept = files.difference(restore)
        if not kept:
            # The two base executions already tested exactly this input.
            row.update(status="stable", reused_base=True, restored=sorted(failures))
            result = old, base
        else:
            result = _trial(
                row,
                lambda receipts, k=kept: run(previous, receipts, kept=k),
                failures,
                report,
            )
        variants.append(result)
    if any(v is None for v in variants):
        report["status"] = next(
            r["status"] for r in report["trials"] if r["status"] != "stable"
        )
        return report
    (left, _), (right, _), (both, calls) = variants
    report["failed_in_pair"] = sorted(
        t for t in now if now[t] == old[t] == ("pass",) and both[t] != ("pass",)
    )
    report["lost"] = sorted(
        t
        for t in failures
        if (left[t] == old[t] or right[t] == old[t]) and both[t] != old[t]
    )
    if report["lost"] or any(both[t] not in (old[t], now[t]) for t in now):
        report["status"] = "different_outcome"
        return report
    unique = {
        t
        for t in report["shared"]
        if left[t] != old[t] and right[t] != old[t] and both[t] == old[t]
    }
    reached = set(calls["file_tests"][importer]) & set(calls["file_tests"][provider])
    report["joint_execution"] = sorted(unique & reached)
    if not unique:
        report["status"] = "no_match"
    elif (
        not unique <= reached
        or calls["modules"].get(report["module"]) != provider
        or calls["modules"].get(report["importer_module"]) != importer
    ):
        report["status"] = "missing_execution"
    else:
        report.update(status="confirmed", tests=sorted(unique))
    return report


def render_pair(report):
    lines = [f"Import pair — {report['status']}, {report['extra_runs']} extra runs."]
    if "importer" not in report:
        return lines
    lines.append(
        f"  Base import at {report['importer']} lines {report['lines']} — "
        f"{report['module']} ({report['provider']})."
    )
    for row in report["trials"]:
        origin = " (base controls)" if row.get("reused_base") else ""
        lines.append(f"  Restore {', '.join(row['restore'])} — {row['status']}{origin}")
        for test in row.get("missing_module", ()):
            lines.append(f"    {test} could not import {report['module']}.")
    for test in report["tests"]:
        lines.append(
            f"  {test} failed with either file alone and passed twice with both."
        )
    for key in ("lost", "failed_in_pair"):
        for test in report.get(key, ()):
            lines.append(f"  {key.replace('_',' ')} — {test}")
    return lines
