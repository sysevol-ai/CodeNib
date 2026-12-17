# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay controlled changes in disposable copies of a Python implementation."""

from __future__ import annotations

import shutil
from dataclasses import asdict
from pathlib import Path

from .compare import python_digest
from .impact import DiffHunk, file_hunks
from .reduce import implementation_changes, overlay, reduce_patch
from .snapshot import SnapshotError


def _slice(start: int, count: int) -> slice:
    offset = start - 1 if count else start
    return slice(offset, offset + count)


def _read(root: Path, name: str) -> list[bytes]:
    path = root / name
    if not path.is_relative_to(root) or path.resolve() != path or not path.is_file():
        raise SnapshotError(f"Expected a regular implementation file at {name!r}")
    # Git splits blobs at LF. Keep CRLF, unusual bytes and missing final newlines.
    with path.open("rb") as stream:
        return stream.readlines()


def _restore(old: list[bytes], new: list[bytes], hunk: DiffHunk) -> None:
    before = _slice(hunk.base_start, hunk.base_count)
    after = _slice(hunk.current_start, hunk.current_count)
    new[after] = old[before]


def _outcomes(status, run, expected):
    """Comparable executions must collect and call the same unique tests."""
    calls = run["calls"]
    if (
        status not in (0, 1)
        or run["collection_errors"]
        or run["fixture_errors"]
        or run["selection"] != expected["selection"]
        or calls != expected["calls"]
        or len(set(calls)) != len(calls)
        or len({item[0] for item in run["selection"]}) != len(run["selection"])
    ):
        return None
    passed, failed = set(run["passed"]), set(run["failed"])
    if passed & failed or passed | failed != set(calls) or bool(status) != bool(failed):
        return None
    outcomes = {}
    for test in calls:
        if test in passed:
            outcomes[test] = ("pass",)
        elif test in run["assertions"]:
            outcomes[test] = ("assertion", run["assertions"][test])
        elif run["error_frames"].get(test):
            path, line = run["error_frames"][test][-1]
            outcomes[test] = ("exception", run["call_errors"][test], path, line)
        else:
            return None
    return outcomes


def _reached(run, path):
    return set(run["file_tests"].get(path, ()))


def _statement_tests(run, path, start, count, tests):
    hits = run["hunk_tests"].get(path, {})
    return {
        test
        for i in range(start, start + count)
        for test in hits.get(str(i), ())
        if test in tests
    }


def _candidates(diff, current, base, changed):
    """Try direct hits first. Keep other edits in reached files eligible."""
    candidates = []
    for old, new, hunks in file_hunks(diff):
        if old is None or old != new:
            continue
        tests = changed & _reached(current["run"], old) & _reached(base["run"], old)
        if not tests:
            continue
        for h in hunks:
            direct = _statement_tests(
                current["run"], old, h.current_start, h.current_count, tests
            )
            direct |= _statement_tests(
                base["run"], old, h.base_start, h.base_count, tests
            )
            candidates.append((direct, old, h, tests, hunks))
    return candidates


def _ranked(candidates, limit):
    """Spend a small trial budget on distinct test calls before repeating hits."""
    remaining = sorted(candidates, key=lambda row: (row[1], row[2].base_start))
    seen = set()
    for _ in range(min(limit, len(remaining))):
        # Break ties by total support, then the stable source order. Reaching
        # a statement is a scheduling hint, never a reproduced outcome.
        best = max(remaining, key=lambda row: (len(row[0] - seen), len(row[0])))
        remaining.remove(best)
        seen.update(best[0])
        yield best


def _variant(base: Path, current: Path, path, hunk, hunks):
    original = _read(base, path)
    edited = _read(current, path)
    # A filter or newline conversion can make Git's hunk coordinates
    # disagree with the bytes that pytest will see. Refuse ambiguous edits.
    check = edited.copy()
    for item in reversed(hunks):
        _restore(original, check, item)
    if check != original:
        return None
    _restore(original, edited, hunk)
    return b"".join(edited)


def isolate(
    scratch,
    diff,
    limit,
    current,
    base,
    current_exit,
    base_exit,
    replay,
    *,
    by_file=False,
) -> dict:
    """Repeat both controls and require two consistent runs of a positive variant.

    The two pristine seeds are never executed. Each replay starts at the
    same private cwd with a fresh copy of one seed, and is discarded after
    the probe returns. Hunk trials restore one edit on the current seed.
    File trials start from the base and apply only selected files.
    """
    expected = current["run"]
    now = _outcomes(current_exit, expected, expected)
    old = _outcomes(base_exit, base["run"], expected)
    report = {
        "status": "inconclusive",
        "limit": limit,
        "controls": [],
        "trials": [],
        "extra_runs": 0,
    }
    if now is None or old is None:
        return report
    changed = {t for t in now if now[t] != old[t] and ("pass",) in (now[t], old[t])}
    if not changed:
        return {**report, "status": "no_contrast"}
    previous = scratch / "seed-base"
    latest = scratch / "seed-current"
    if by_file and len(expected["calls"]) != len(expected["selection"]):
        return report
    candidates = (
        implementation_changes(previous, latest)
        if by_file
        else _candidates(diff, current, base, changed)
    )
    report["eligible"] = len(candidates)
    if not candidates:
        return {**report, "status": "no_candidates"}

    root = scratch / "repo"
    shutil.rmtree(root)

    def run(seed, receipts, patch=None, *, kept=None):
        shutil.copytree(seed, root, symlinks=True)
        if kept is not None:
            overlay(root, latest, kept)
        if patch is not None:
            name, data = patch
            (root / name).write_bytes(data)
        digest = python_digest(root)
        report["extra_runs"] += 1
        receipt = {"python_sha256": digest}
        receipts.append(receipt)
        try:
            code, result = replay(root, scratch / f"probe-{report['extra_runs']}")
            if python_digest(root) != digest:
                receipt["error"] = "changed_inputs"
                return None, None
        except SnapshotError:
            receipt["error"] = "probe_failed"
            return None, None
        finally:
            shutil.rmtree(root)
        calls = result["run"]
        outcomes = _outcomes(code, calls, expected)
        receipt.update(exit_code=code, outcomes=outcomes)
        if outcomes is None:
            if calls["collection_errors"]:
                receipt["error"] = "collection_failed"
            elif calls["fixture_errors"]:
                receipt["error"] = "fixture_failed"
            else:
                receipt["error"] = "incomparable"
        return outcomes, calls

    for seed, control, original in (
        (latest, now, expected),
        (previous, old, base["run"]),
    ):
        outcomes, calls = run(seed, report["controls"])
        if outcomes != control or calls["file_tests"] != original["file_tests"]:
            return {**report, "status": "unstable_controls"}

    if by_file:
        return reduce_patch(
            report,
            candidates,
            changed,
            expected,
            base["run"],
            now,
            old,
            lambda kept, receipts: run(previous, receipts, kept=kept),
        )

    isolated = False
    for direct, path, hunk, tests, hunks in _ranked(candidates, limit):
        row = {
            "path": path,
            **asdict(hunk),
            "runs": [],
            "tests": [],
            "priority": "statement" if direct else "file",
            "statement_tests": sorted(direct),
        }
        report["trials"].append(row)
        data = _variant(previous, latest, path, hunk, hunks)
        if data is None:
            row["status"] = "unmatched_source"
            continue
        outcomes, calls = run(latest, row["runs"], (path, data))
        if outcomes is None:
            row["status"] = "invalid_run"
            continue
        if any(outcomes[t] not in (now[t], old[t]) for t in now):
            row["status"] = "different_failure"
            continue
        flipped = {t for t in tests & _reached(calls, path) if outcomes[t] == old[t]}
        if not flipped:
            row["status"] = "no_match"
            continue
        repeat, again = run(latest, row["runs"], (path, data))
        if repeat != outcomes or not flipped.issubset(_reached(again, path)):
            row["status"] = "unstable_variant"
            continue
        row.update(status="reproduced", tests=sorted(flipped))
        isolated = True
    return {**report, "status": "isolated" if isolated else "no_match"}
