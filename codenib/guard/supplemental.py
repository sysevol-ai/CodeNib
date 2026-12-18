# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Match unchanged pytest cases across insertions in a sibling test."""

from __future__ import annotations

import ast

from .impact import file_hunks
from .snapshot import SnapshotError


def _name(node):
    return node.partition("::")[2].partition("[")[0]


def _require(value):
    if not value:
        raise SnapshotError(
            "Cannot verify an independent test addition in the original test file. "
            "Use a separate test file or run verify again."
        )


def _functions(tree, wanted):
    result = {}
    for stmt in tree.body:
        if (
            isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
            and stmt.name in wanted
        ):
            _require(stmt.name not in result and stmt.name.startswith("test_"))
            result[stmt.name] = stmt
    return result


def _positions(statements):
    # A successful test may take the same branch condition yet skip an
    # assertion inside the branch. Keep nested statement locations too.
    return sorted(
        {
            node.lineno
            for stmt in statements
            for node in ast.walk(stmt)
            if isinstance(node, ast.stmt)
        }
    )


def _insertions(old, new, hunks, protected, requested):
    # Verify the physical mapping against the pinned bytes. Git line numbers
    # alone are insufficient with filters, ambiguous context or a stale diff.
    _require(hunks and all(not h.base_count for h in hunks))
    inserted = {
        line
        for h in hunks
        for line in range(h.current_start, h.current_start + h.current_count)
    }
    lines = new.splitlines(keepends=True)
    retained = [i for i in range(1, len(lines) + 1) if i not in inserted]
    _require(inserted and min(inserted) >= 1 and max(inserted) <= len(lines))
    _require(b"".join(lines[i - 1] for i in retained) == old)
    before, after = ast.parse(old), ast.parse(new)
    previous = _functions(before, protected | requested)
    fresh = _functions(after, protected | requested)
    _require(protected <= previous.keys() and fresh.keys() == protected | requested)
    _require(protected.isdisjoint(requested))

    def added(stmt):
        span = set(range(stmt.lineno, stmt.end_lineno + 1))
        _require(span <= inserted)
        claimed.update(span)

    claimed = set()
    starts = {}
    for name in sorted(requested):
        func = fresh[name]
        if name not in previous:
            # A new definition must not execute decorators, annotations or
            # defaults at import time. Plain fixture parameters are fine.
            _require(
                not func.decorator_list
                and not func.returns
                and not getattr(func, "type_params", ())
                and not any(isinstance(n, ast.expr) for n in ast.walk(func.args))
            )
            added(func)
            starts[name] = _positions(func.body)
            after.body.remove(func)
        else:
            # Strip whole new statements only. Removing an expression inside
            # an old assertion could disguise a change to its meaning.
            extra = []
            remaining = []
            for stmt in func.body:
                if stmt.lineno in inserted:
                    added(stmt)
                    extra.append(stmt)
                else:
                    remaining.append(stmt)
            _require(extra)
            starts[name] = _positions(extra)
            func.body = remaining
    _require(all(not lines[i - 1].strip() for i in inserted - claimed))
    _require(ast.dump(before) == ast.dump(after))
    for name in protected:
        a, b = previous[name], fresh[name]
        _require(a.end_lineno - a.lineno == b.end_lineno - b.lineno)
    return retained, previous, starts


def align_tests(pinned, current, diff, focus, tests):
    """Keep the saved outcomes immutable. Translate only a proven local site."""
    shared = {n.partition("::")[0] for n in tests} & {
        n.partition("::")[0] for n in focus
    }
    aligned = {}
    evidence = {}
    if shared:
        changes = {old: hs for old, new, hs in file_hunks(diff) if old == new}
        for path in sorted(shared):
            _require(pinned and (pinned / path).is_file())
            original = {n: _name(n) for n in focus if n.partition("::")[0] == path}
            extra = {n: _name(n) for n in tests if n.partition("::")[0] == path}
            try:
                retained, previous, starts = _insertions(
                    (pinned / path).read_bytes(),
                    (current / path).read_bytes(),
                    changes.get(path),
                    set(original.values()),
                    set(extra.values()),
                )
            except (SyntaxError, ValueError, RecursionError) as exc:
                raise SnapshotError("Cannot parse the shared test module.") from exc
            for test, name in extra.items():
                evidence[test] = starts[name]
            for test, outcome in focus.items():
                _require(isinstance(outcome, list) and len(outcome) in (1, 2, 4))
                if (outcome[0] == "exception" and outcome[-2] == path) or (
                    outcome[0] == "assertion" and test in original
                ):
                    _require(test in original)
                    func = previous[original[test]]
                    line = outcome[-1]
                    _require(
                        type(line) is int and func.lineno <= line <= func.end_lineno
                    )
                    if retained[line - 1] != line:
                        aligned[test] = dict(diagnosis=line, current=retained[line - 1])
    return aligned, evidence


def added_hits(run, additions):
    """Each parameter must reach its own addition in the pytest call phase."""
    rows = {}
    for test, positions in additions.items():
        hits = run["hunk_tests"].get(test.partition("::")[0], {})
        rows[test] = [p for p in positions if test in hits.get(str(p), ())]
    return rows


def check_hits(record, outcome, observations, baseline):
    """A green candidate may have returned before a check the original reached."""
    for row, hits in zip(
        record["runs"][-len(observations) :], observations, strict=True
    ):
        row["added_hits"] = hits
    state, outcomes, _ = outcome
    if state != "stable":
        return outcome
    first, repeat = observations
    if first != repeat:
        return "unstable", None, None
    missing = sorted(
        test
        for test, hits in first.items()
        if outcomes.get(test) == ("pass",)
        and (not hits or not set(baseline.get(test, ())).issubset(hits))
    )
    if missing:
        record["missing_additions"] = missing
        return "missing_additions", None, None
    return outcome
