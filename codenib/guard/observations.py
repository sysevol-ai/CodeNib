# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Select regression tests from an explicit, commit-bound pytest recording."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .compare import changed_python_files, is_test_input, python_diff
from .impact import base_changed_lines, base_rewritten_lines, file_hunks
from .import_uses import imported_reads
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


def _unmatched_hunks(diff: str, hits: dict) -> list[dict]:
    """Do not let one matching edit obscure another edit in the same file."""
    gaps = []
    for old, _, hunks in file_hunks(diff):
        if old is None or is_test_input(old):
            continue
        for hunk in hunks:
            # Pure insertions have no base lines. Keep their neighbor hints
            # separate from evidence for replaced or deleted ranges.
            start, count = hunk.base_start, hunk.base_count
            if count and not any((old, n) in hits for n in range(start, start + count)):
                gaps.append({"path": old, "base_start": start, "base_count": count})
    return gaps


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


def _test_function(node: str) -> str:
    path, sep, item = node.partition("::")
    return path + sep + item.partition("[")[0]


@dataclass(frozen=True)
class BatchRequest:
    """Inputs that must stay fixed when asking for the next paired run."""

    snapshot: str
    python: str
    pytest_args: list[str]
    next_tests: str | None


def _graph_additions(
    ranked: list[str], suggested: list[str], recorded: list[str]
) -> tuple[list[str], list[str]]:
    # Account for every line match, including cases from earlier batches.
    covered = {_test_function(node) for node in ranked}
    extra = [node for node in suggested if _test_function(node) not in covered]
    # A graph name selects a whole parametrized function. An execution
    # match covers just one case. Replaying the bare name would collect
    # the first case twice, so only add other recorded IDs by name.
    shared = covered.intersection(suggested)
    used = set(ranked)
    siblings = [
        node for node in recorded if node not in used and _test_function(node) in shared
    ]
    return extra, siblings


def _select_batch(
    request: BatchRequest | None,
    limit: int,
    recording: bytes,
    ranked: list[str],
    recorded: list[str],
    recommend: Callable[[], list[str]] | None,
) -> dict:
    """Page one ordered selection without trusting test names from a prior report."""
    start = 0
    if request and request.next_tests is not None:
        match = re.fullmatch(r"([1-9][0-9]{0,9})\.[0-9a-f]{64}", request.next_tests)
        if not match or int(match[1]) % limit:
            raise SnapshotError("Invalid --next-tests token.")
        start = int(match[1])
    end = start + limit
    pending = recommend is not None and end <= len(ranked)
    suggested = None
    if recommend is not None and start > len(ranked):
        suggested = recommend()

    def token(offset: int, inputs: BatchRequest) -> str:
        # Bind the graph only after it has contributed to the selection.
        # The previous full batch may have deferred building it entirely.
        bound = [
            inputs.snapshot,
            inputs.python,
            inputs.pytest_args,
            hashlib.sha256(recording).hexdigest(),
            limit,
            offset,
            ranked,
            recommend is not None,
            suggested if offset > len(ranked) else None,
        ]
        return f"{offset}." + hashlib.sha256(json.dumps(bound).encode()).hexdigest()

    if request and start and token(start, request) != request.next_tests:
        raise SnapshotError(
            "Inputs changed for --next-tests. Restart without the token."
        )

    # Each group occupies a consecutive interval of the same ordered list.
    def page(nodes: list[str], preceding: int) -> list[str]:
        return nodes[max(0, start - preceding) : max(0, end - preceding)]

    result = {"targets": ranked[start:end]}
    total = len(ranked)
    if recommend is not None and not pending:
        if suggested is None:
            suggested = recommend()
        extra, cases = _graph_additions(ranked, suggested, recorded)
        result["graph_targets"] = page(extra, total)
        total += len(extra)
        result["graph_parameters"] = page(cases, total)
        total += len(cases)
        result["omitted_parameters"] = min(len(cases), max(0, total - end))
    if start > total:
        raise SnapshotError("Invalid --next-tests offset.")
    result["batch"] = {
        "number": start // limit + 1,
        "remaining": max(0, total - end),
        "graph_pending": pending,
    }
    if request and (pending or end < total):
        result["next_tests"] = token(end, request)
    return result


def select_observed(
    repo: Path,
    commit: str,
    recording: Path,
    limit: int | None,
    *,
    planning: bool = False,
    all_callers: bool = False,
    recommend: Callable[[], list[str]] | None = None,
    batch: BatchRequest | None = None,
) -> dict:
    if all_callers and limit is not None:
        raise ValueError("File selection requires an uncapped test run.")
    raw = recording.read_bytes()
    data = json.loads(raw.decode("utf-8"))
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

    def callers(indexes):
        if not isinstance(indexes, list) or any(
            type(i) is not int or not 0 <= i < len(ids) for i in indexes
        ):
            raise SnapshotError("Invalid test index in recording.")
        return {ids[i] for i in indexes if ids[i].partition("::")[0] not in changed}

    hits = {}
    proxies = {}
    file_callers = {}
    for name in sorted(changed if all_callers else anchors):
        if is_test_input(name) or name not in files:
            continue
        table = files[name]
        if not isinstance(table, dict):
            raise SnapshotError("Invalid line table in test recording.")
        for line in sorted(anchors.get(name, ())):
            nodes = callers(table.get(str(line), []))
            if nodes:
                hits[name, line] = nodes
                if line not in rewritten.get(name, set()):
                    proxies.setdefault(name, []).append(line)
        if all_callers:
            reached = set()
            for indexes in table.values():
                reached.update(callers(indexes))
            if reached:
                file_callers[name] = sorted(reached)
    ranked = rank_observed(hits)
    if limit is None:
        result = {"targets": ranked.copy()}
    else:
        result = _select_batch(batch, limit, raw, ranked, ids, recommend)
    selected = result["targets"]
    if all_callers:
        # Keep line matches first. A test that only executed another
        # function in a file cannot establish a changed-line hit.
        wide = set().union(*file_callers.values())
        uses = []
        for path, name, consumer, line, via in imported_reads(
            repo, commit, rewritten, files, with_bindings=True
        ):
            table = files[consumer]
            if not isinstance(table, dict):
                raise SnapshotError("Invalid line table in test recording.")
            tests = callers(table.get(str(line), []))
            if tests:
                wide.update(tests)
                uses.append(
                    {
                        "path": path,
                        "name": name,
                        "consumer": consumer,
                        "line": line,
                        "tests": sorted(tests),
                        **({"via": via} if via else {}),
                    }
                )
        additional = sorted(wide.difference(ranked))
        selected.extend(additional)
    result = {
        **result,
        "base_python_sha256": data["base_python_sha256"],
        "recorded_tests": len(ids),
        "matched_tests": len(selected) if all_callers else len(ranked),
        "insertion_anchors": proxies,
        "base_hits": [
            {"path": path, "line": line, "tests": [t for t in selected if t in tests]}
            for (path, line), tests in sorted(hits.items())
            if not tests.isdisjoint(selected)
        ],
    }
    if all_callers:
        result.update(
            file_callers=file_callers,
            additional_tests=additional,
            import_uses=uses,
        )
    if planning or all_callers:
        matched = {name for name, _ in hits} | file_callers.keys()
        result["unmatched_source"] = sorted(
            name for name in changed - matched if not is_test_input(name)
        )
        result["unmatched_hunks"] = _unmatched_hunks(diff, hits)
    if planning:
        result["timing"] = _call_cost(data, set(selected), changed)
    return result
