# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Replay controlled changes in disposable copies of a Python implementation."""

from __future__ import annotations

import ast
import shutil
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .compare import _missing_targets, python_digest
from .impact import DiffHunk, file_hunks
from .reduce import implementation_changes, overlay, reduce_patch
from .return_sites import link_returns, plan_result_calls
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


@dataclass
class _Trial:
    path: str
    restore: tuple[DiffHunk, ...]
    hits: set[str]
    tests: set[str]
    hunks: list[DiffHunk]
    supporting_lines: tuple[int, ...] = ()
    early_exit_tests: frozenset[str] = frozenset()
    assertion_tests: frozenset[str] = frozenset()
    return_tests: set[str] = field(default_factory=set)
    field_tests: frozenset[str] = frozenset()


def _links(source, hunks, *, current=False):
    """Find changed declarations referenced by other edits in this file.

    A test call may reach a use but never execute its import or signature.
    These lexical matches only propose groups. Replays decide the outcome.
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return {}
    owner = {}
    for h in hunks:
        start, size = (
            (h.current_start, h.current_count)
            if current
            else (h.base_start, h.base_count)
        )
        owner.update(dict.fromkeys(range(start, start + size), h))
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    bindings = {}
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                bindings[alias.asname or alias.name.split(".")[0]] = alias.lineno
        elif isinstance(node, functions):
            bindings[node.name] = node.lineno

    links = defaultdict(set)
    stack = [(tree, bindings)]
    while stack:
        node, scope = stack.pop()
        if isinstance(node, (*functions, ast.Lambda)):
            scope = scope.copy()
            for arg in ast.iter_child_nodes(node.args):
                if isinstance(arg, ast.arg):
                    scope[arg.arg] = arg.lineno
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            use = owner.get(node.lineno)
            line = scope.get(node.id)
            if use and line in owner and owner[line] != use:
                links[use].add((owner[line], line))
        stack.extend((child, scope) for child in ast.iter_child_nodes(node))
    return links


def _expand(touched, links):
    selected = set(touched)
    pending = list(touched)
    lines = set()
    while pending:
        for other, line in links.get(pending.pop(), ()):
            if other not in touched:
                lines.add(line)
            if other not in selected:
                selected.add(other)
                pending.append(other)
    return tuple(sorted(selected, key=lambda h: h.base_start)), lines


def _candidates(diff, current, base, changed, *, group_root=None):
    """Attach replay hints separately from observed execution in a reached file."""
    candidates = []
    exits = defaultdict(set)
    assertions = defaultdict(set)
    writes = defaultdict(set)
    for test, links in current.get("field_trace", {}).get("links", {}).items():
        for link in links:
            writes[tuple(link["write"])].add(test)
    comparison = current.get("comparison", {})
    for test, hint in comparison.get("asserted_literals", {}).items():
        assertions[hint["path"], DiffHunk(**hint["hunk"])].add(test)
    for test, hints in comparison.get("early_exits", {}).items():
        for hint in hints:
            exits[hint["path"], DiffHunk(**hint["hunk"])].add(test)
    for old, new, hunks in file_hunks(diff):
        if old is None or old != new:
            continue
        tests = changed & _reached(current["run"], old) & _reached(base["run"], old)
        if not tests:
            continue
        per_test = defaultdict(set)
        for h in hunks:
            direct = _statement_tests(
                current["run"], old, h.current_start, h.current_count, tests
            )
            direct |= _statement_tests(
                base["run"], old, h.base_start, h.base_count, tests
            )
            if group_root is None:
                linked = frozenset(tests.intersection(exits.get((old, h), ())))
                fields = (
                    frozenset(
                        test
                        for line in range(
                            h.current_start, h.current_start + h.current_count
                        )
                        for test in writes.get((old, line), ())
                        if test in direct
                    )
                    if writes
                    else frozenset()
                )
                candidates.append(
                    _Trial(
                        old,
                        (h,),
                        direct,
                        tests,
                        hunks,
                        early_exit_tests=linked,
                        field_tests=fields,
                        assertion_tests=frozenset(
                            tests.intersection(assertions.get((old, h), ()))
                        ),
                    )
                )
            else:
                for test in direct:
                    per_test[test].add(h)
        if not per_test or len(hunks) < 3:
            continue
        links = _links(b"".join(_read(group_root, old)), hunks)
        grouped = defaultdict(set)
        support = defaultdict(set)
        for test, touched in per_test.items():
            restore, lines = _expand(touched, links)
            # Avoid spending a trial on a single edit or a whole-file reset.
            if 1 < len(restore) < len(hunks):
                grouped[restore].add(test)
                support[restore].update(lines)
        for restore, hits in grouped.items():
            candidates.append(
                _Trial(
                    old, restore, hits, tests, hunks, tuple(sorted(support[restore]))
                )
            )
    return candidates


def _ranked(candidates, limit):
    """Spend a small trial budget on distinct test calls before repeating hits."""
    remaining = sorted(
        candidates,
        key=lambda row: (row.path, tuple(h.base_start for h in row.restore)),
    )
    seen = set()
    for _ in range(min(limit, len(remaining))):
        # A changed default may never execute during the test. Give its
        # exact assertion match one opportunity before using direct hits.
        best = max(
            remaining,
            key=lambda row: (
                len(row.assertion_tests - seen),
                len(row.hits - seen),
                len(row.hits),
                len(row.early_exit_tests),
                len(row.return_tests - seen),
                len(row.field_tests - seen),
            ),
        )
        remaining.remove(best)
        seen.update(best.hits | best.assertion_tests)
        yield best


def _variant(base: Path, current: Path, path, restore, hunks, *, allow_whole=False):
    original = _read(base, path)
    edited = _read(current, path)
    # A filter or newline conversion can make Git's hunk coordinates
    # disagree with the bytes that pytest will see. Refuse ambiguous edits.
    check = edited.copy()
    for item in reversed(hunks):
        _restore(original, check, item)
    if check != original:
        return None
    for item in reversed(restore):
        _restore(original, edited, item)
    if not allow_whole and len(restore) > 1 and edited == original:
        return None
    return b"".join(edited)


def _different_failure(row, outcomes, now, old):
    if all(outcomes[t] in (now[t], old[t]) for t in now):
        return False
    row["status"] = "different_failure"
    row["failed_only_in_trial"] = sorted(
        t for t in now if now[t] == old[t] == ("pass",) and outcomes[t] != ("pass",)
    )
    return True


def _combine(members, report, previous, latest, now, old, run):
    """Replay one union of confirmed edits, retaining every original witness."""
    row = report["combination"]
    row["members"] = list(members)
    if len(members) < 2:
        row["status"] = "insufficient_trials"
        return

    selected = defaultdict(set)
    paths = {}
    for trial in members.values():
        selected[trial.path].update(trial.restore)
        paths[trial.path] = trial
    patches = {}
    for path, trial in paths.items():
        # Keep Git order and apply each edit once, even for overlapping groups.
        restore = [h for h in trial.hunks if h in selected[path]]
        row["files"][path] = [asdict(h) for h in restore]
        data = _variant(previous, latest, path, restore, trial.hunks, allow_whole=True)
        if data is None:
            row["status"] = "unmatched_source"
            return
        patches[path] = data

    # Across files a whole-file revert can still be a proper subset. Exclude
    # both full controls and every prior trial by the actual Python input.
    seen = {item["python_sha256"] for item in report["controls"]}
    seen.update(r["python_sha256"] for t in report["trials"] for r in t["runs"])
    runs = row["runs"]
    outcomes, calls = run(latest, runs, patches, skip=seen)
    if not runs:
        row["status"] = "already_tested"
        return
    if outcomes is None:
        row["status"] = "invalid_run"
        return
    repeat, again = run(latest, runs, patches)
    if repeat != outcomes or runs[0]["python_sha256"] != runs[1]["python_sha256"]:
        row["status"] = "unstable_variant"
        return

    reached = {}
    for path, trial in paths.items():
        first = trial.tests & _reached(calls, path)
        if first != trial.tests & _reached(again, path):
            row["status"] = "unstable_variant"
            return
        reached[path] = first
    # Track all pass/fail changes, even for a test without a confirmed
    # execution in the parent file. It must not silently lose its outcome
    # or be credited as an additional result of the combination.
    parents = {n: report["trials"][n - 1] for n in members}
    before = set()
    for parent in parents.values():
        before.update(_restored(parent["runs"][0]["outcomes"], now, old))
    restored = _restored(outcomes, now, old)
    row["lost"] = sorted(before - restored)
    if _different_failure(row, outcomes, now, old):
        return
    if row["lost"]:
        row["status"] = "lost"
        return
    if any(not reached[p["path"]].issuperset(p["tests"]) for p in parents.values()):
        row["status"] = "missing_execution"
        return
    verified = restored & set().union(*reached.values())
    row.update(
        status="reproduced",
        tests=sorted(verified),
        additional=sorted(verified - before),
    )


def _restored(outcomes, now, old):
    return {
        t
        for t in now
        if now[t] != old[t] and ("pass",) in (now[t], old[t]) and outcomes[t] == old[t]
    }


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
    by_import=False,
    diagnose=False,
    check_regressions=False,
    targets=(),
    group_limit=0,
    combine=False,
) -> dict:
    """Repeat both controls and require two consistent runs of a positive variant.

    The two pristine seeds are never executed. Each replay starts at the
    same private cwd with a fresh copy of one seed, and is discarded after
    the probe returns. Hunk trials restore selected edits on the current seed.
    File trials start from the base and apply only selected files.
    With both hunk budgets, groups run only if no single reproduced a
    contrast. Both stages use the same seeds, test IDs and controls.
    """
    expected = current["run"]
    now = _outcomes(current_exit, expected, expected)
    old = _outcomes(base_exit, base["run"], expected)
    report = {
        "status": "inconclusive",
        "limit": limit + group_limit,
        "controls": [],
        "trials": [],
        "extra_runs": 0,
    }
    if diagnose:
        report.update(
            selected=None,
            restored=[],
            remaining=sorted(expected["failed"]),
            budget_reached=False,
        )
    if by_import:
        report.update(limit=1, tests=[])
    if combine:
        report["combination"] = {
            "status": "not_run",
            "members": [],
            "files": {},
            "runs": [],
            "tests": [],
            "additional": [],
        }
    if limit and group_limit:
        report["mode"] = "single_then_groups"
        report["fallback"] = {"limit": group_limit}
    elif group_limit:
        report["mode"] = "groups"
    if now is None or old is None:
        return report
    changed = {t for t in now if now[t] != old[t] and ("pass",) in (now[t], old[t])}
    if not changed:
        return {**report, "status": "no_contrast"}
    previous = scratch / "seed-base"
    latest = scratch / "seed-current"
    if (by_file or by_import or diagnose) and len(expected["calls"]) != len(
        expected["selection"]
    ):
        return report
    if by_import or diagnose:
        missing = _missing_targets(targets, expected, base["run"], set(now))
        if missing:
            return {**report, "not_run": missing}
        files = implementation_changes(previous, latest)
    if diagnose:
        if base_exit or set(expected["calls"]) != {t for t, _ in expected["selection"]}:
            return report
        candidates = files
    elif by_import:
        from .import_pair import candidates as find_pairs
        from .import_pair import check_pair

        failures = {t for t in changed if old[t] == ("pass",)}
        candidates = find_pairs(previous, files, base["run"], failures)
        if candidates:
            report.update(candidates[0])
    elif by_file:
        candidates = implementation_changes(previous, latest)
    else:
        candidates = _candidates(
            diff, current, base, changed, group_root=None if limit else previous
        )
    report["eligible"] = len(candidates)
    if not candidates:
        return {**report, "status": "no_candidates"}

    root = scratch / "repo"
    shutil.rmtree(root)

    def run(seed, receipts, patches=None, *, kept=None, skip=(), result_calls=None):
        shutil.copytree(seed, root, symlinks=True)
        if kept is not None:
            overlay(root, latest, kept)
        for name, data in (patches or {}).items():
            (root / name).write_bytes(data)
        digest = python_digest(root)
        if digest in skip:
            shutil.rmtree(root)
            return None, None
        report["extra_runs"] += 1
        receipt = {"python_sha256": digest}
        receipts.append(receipt)
        try:
            options = {"result_calls": result_calls} if result_calls else {}
            code, result = replay(
                root, scratch / f"probe-{report['extra_runs']}", **options
            )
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

    # Only the two repeat controls need profiling. A candidate may fail
    # at an entirely different assertion, so never inherit its call site.
    plan = {}
    observed = []
    singles = _candidates(diff, current, base, changed) if diagnose else candidates
    if check_regressions and not base_exit and limit and not (by_file or by_import):
        plan = plan_result_calls(previous, expected, singles)
    for seed, control, original in (
        (latest, now, expected),
        (previous, old, base["run"]),
    ):
        outcomes, calls = run(seed, report["controls"], result_calls=plan)
        if outcomes != control or calls["file_tests"] != original["file_tests"]:
            return {**report, "status": "unstable_controls"}

        if (by_import or diagnose) and (
            calls["modules"] != original["modules"]
            or calls["missing"] != original["missing"]
        ):
            return {**report, "status": "unstable_controls"}

        if plan:
            observed.append(calls.get("return_sites", {}))

    if plan:
        links = link_returns(plan, singles, previous, latest, *observed)
        if links:
            report["return_links"] = links

    if diagnose:
        from .diagnose import follow_failures

        trials = _candidates(diff, current, base, changed, group_root=previous)
        trials.extend(singles)

        def patch(path, restore, hunks):
            return _variant(previous, latest, path, restore, hunks, allow_whole=True)

        return follow_failures(
            report,
            files,
            previous,
            run,
            patch,
            trials,
            expected,
            base["run"],
            now,
            diff,
        )
    if by_import:
        return check_pair(report, files, previous, run, base["run"], now, old)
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

    reproduced = {}

    def attempt(trial):
        path = trial.path
        row = {
            "path": path,
            "runs": [],
            "tests": [],
            "priority": "statement" if trial.hits else "file",
            "statement_tests": sorted(trial.hits),
        }
        if trial.assertion_tests:
            row["priority"] = "assertion"
            row["assertion_tests"] = sorted(trial.assertion_tests)
        if trial.field_tests:
            row["field_tests"] = sorted(trial.field_tests)
        if trial.return_tests:
            row["return_tests"] = sorted(trial.return_tests)
        if trial.early_exit_tests:
            row["early_exit_tests"] = sorted(trial.early_exit_tests)
        if len(trial.restore) > 1:
            row["hunks"] = [asdict(h) for h in trial.restore]
            row["file_hunks"] = len(trial.hunks)
            row["supporting_lines"] = list(trial.supporting_lines)
        else:
            row.update(asdict(trial.restore[0]))
        report["trials"].append(row)
        data = _variant(previous, latest, path, trial.restore, trial.hunks)
        if data is None:
            row["status"] = "unmatched_source"
            return
        outcomes, calls = run(latest, row["runs"], {path: data})
        if outcomes is None:
            row["status"] = "invalid_run"
            return
        if _different_failure(row, outcomes, now, old):
            return
        flipped = {
            t for t in trial.tests & _reached(calls, path) if outcomes[t] == old[t]
        }
        if not flipped:
            row["status"] = "no_match"
            return
        repeat, again = run(latest, row["runs"], {path: data})
        first, second = row["runs"]
        if (
            repeat != outcomes
            or first["python_sha256"] != second["python_sha256"]
            or not flipped.issubset(_reached(again, path))
        ):
            row["status"] = "unstable_variant"
            return
        row.update(status="reproduced", tests=sorted(flipped))
        reproduced[len(report["trials"])] = trial

    for trial in _ranked(candidates, limit or group_limit):
        attempt(trial)
    if limit and group_limit and not reproduced:
        groups = _candidates(diff, current, base, changed, group_root=previous)
        report["fallback"]["eligible"] = len(groups)
        report["eligible"] += len(groups)
        for trial in _ranked(groups, group_limit):
            attempt(trial)
    if combine:
        _combine(reproduced, report, previous, latest, now, old, run)
    return {**report, "status": "isolated" if reproduced else "no_match"}
