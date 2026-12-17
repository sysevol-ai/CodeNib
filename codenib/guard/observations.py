# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Select regression tests from an explicit, commit-bound pytest recording."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path, PurePosixPath

from .compare import changed_python_files, is_test_input, python_diff
from .impact import base_changed_lines, base_rewritten_lines
from .snapshot import SnapshotError

SCHEMA = "codenib.guard.observations.v1"


def valid_node(node: str) -> bool:
    """Only allow relative file::item selectors, never options or response files."""
    if not isinstance(node, str) or not node.isprintable():
        return False
    path, _, item = node.partition("::")
    return (
        bool(item)
        and path.endswith(".py")
        and not path.startswith(("-", "@", "/"))
        and ":" not in path
        and "\\" not in path
        and ".." not in PurePosixPath(path).parts
        and PurePosixPath(path).as_posix() == path
    )


def rank_observed(hits: dict[tuple[str, int], set[str]]) -> list[str]:
    """Give each base line one vote split among its observed callers."""
    scores = Counter()
    for key in sorted(hits):
        callers = hits[key]
        for node in callers:
            scores[node] += 1 / len(callers)
    return sorted(scores, key=lambda node: (-scores[node], node))


def _call_cost(data: dict, selected: set[str], changed: set[str]) -> dict | None:
    """Count only omitted calls in untouched files as possible savings."""
    if "timing" not in data:
        return None
    timing = data["timing"]
    if not isinstance(timing, dict):
        raise SnapshotError("Invalid timing in test recording.")
    durations = timing.get("call_ns")
    probe, record = timing.get("probe_ns"), timing.get("record_ns")
    if (
        not isinstance(durations, list)
        or len(durations) != len(data["tests"])
        or not all(type(n) is int and n >= 0 for n in durations)
        or type(probe) is not int
        or type(record) is not int
        or not (0 < probe <= record < 2**63)
        or sum(durations) > probe
    ):
        raise SnapshotError("Invalid timing in test recording. Record again.")

    selected_ns = touched_ns = omitted_ns = 0
    for node, ns in zip(data["tests"], durations, strict=True):
        if node.partition("::")[0] in changed:
            # The old cost of edited, renamed and deleted tests is uncertain.
            touched_ns += ns
        elif node in selected:
            selected_ns += ns
        else:
            omitted_ns += ns
    return {
        "record_ns": record,
        "probe_ns": probe,
        "other_ns": probe - sum(durations),
        "selected_call_ns": selected_ns,
        "touched_call_ns": touched_ns,
        "omitted_call_ns": omitted_ns,
    }


def select_observed(
    repo: Path,
    commit: str,
    recording: Path,
    limit: int | None,
    *,
    planning: bool = False,
) -> dict:
    data = json.loads(recording.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != SCHEMA:
        raise SnapshotError("Expected a JSON report from guard record.")
    if data.get("base_commit") != commit:
        raise SnapshotError(
            "Recording belongs to a different base commit. Record again."
        )
    ids, files = data.get("tests"), data.get("files")
    if (
        not isinstance(ids, list)
        or not all(valid_node(node) for node in ids)
        or len(set(ids)) != len(ids)
        or not isinstance(files, dict)
        or not isinstance(data.get("base_python_sha256"), str)
    ):
        raise SnapshotError("Invalid test recording. Run guard record again.")

    changed = changed_python_files(repo, commit)
    diff = python_diff(repo, commit)
    anchors, _ = base_changed_lines(diff, both_insertion_neighbors=True)
    rewritten = base_rewritten_lines(diff)
    hits = {}
    proxies = {}
    for name, lines in anchors.items():
        if is_test_input(name) or name not in files:
            continue
        table = files[name]
        if not isinstance(table, dict):
            raise SnapshotError("Invalid line table in test recording.")
        for line in sorted(lines):
            indexes = table.get(str(line), [])
            if not isinstance(indexes, list) or any(
                type(i) is not int or not 0 <= i < len(ids) for i in indexes
            ):
                raise SnapshotError("Invalid test index in recording.")
            nodes = {
                ids[i] for i in indexes if ids[i].partition("::")[0] not in changed
            }
            if nodes:
                hits[name, line] = nodes
                if line not in rewritten.get(name, set()):
                    proxies.setdefault(name, []).append(line)
    ranked = rank_observed(hits)
    selected = ranked[:limit]
    result = {
        "base_python_sha256": data["base_python_sha256"],
        "recorded_tests": len(ids),
        "matched_tests": len(ranked),
        "targets": selected,
        "insertion_anchors": proxies,
        "base_hits": [
            {"path": path, "line": line, "tests": [t for t in selected if t in tests]}
            for (path, line), tests in sorted(hits.items())
            if not tests.isdisjoint(selected)
        ],
    }
    if planning:
        result["timing"] = _call_cost(data, set(selected), changed)
        reached = {name for name, _ in hits}
        result["unmatched_source"] = sorted(
            name for name in changed - reached if not is_test_input(name)
        )
    return result
