# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Break replay ties using an asserted call observed on both pristine controls."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict

from .asserted_literals import _tree


def _literal(node):
    if isinstance(node, ast.Constant):
        return True
    if isinstance(node, (ast.List, ast.Tuple)):
        return all(_literal(n) for n in node.elts)
    if isinstance(node, ast.Dict):
        return all(_literal(n) for n in (*node.keys, *node.values))
    return False


def _producer(body, index):
    """Follow one local binding across simple, read-only checks of the result."""
    expr = body[index].test
    if (
        not isinstance(expr, ast.Compare)
        or len(expr.ops) != 1
        or not isinstance(expr.ops[0], ast.Eq)
    ):
        return None
    value, expected = expr.left, expr.comparators[0]
    if _literal(value):
        value, expected = expected, value
    if not _literal(expected):
        return None
    if isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Constant):
        value = value.value
    if isinstance(value, ast.Name):
        for stmt in reversed(body[:index]):
            if isinstance(stmt, ast.Assert) and not any(
                isinstance(node, (ast.Call, ast.NamedExpr, ast.Yield, ast.YieldFrom))
                for node in ast.walk(stmt.test)
            ):
                continue
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target = stmt.targets[0]
                if isinstance(target, ast.Name) and target.id == value.id:
                    value = stmt.value
            break
    if (
        not isinstance(value, ast.Call)
        or sum(isinstance(n, ast.Call) for n in ast.walk(value)) != 1
    ):
        return None
    func = value.func
    if isinstance(func, ast.Name):
        return value.lineno, func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return value.lineno, func.attr
    return None


def _sites(tree):
    """A physical line cannot distinguish semicolon-separated statements."""
    starts = Counter(n.lineno for n in ast.walk(tree) if isinstance(n, ast.stmt))
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef):
            continue
        for i, stmt in enumerate(fn.body):
            if isinstance(stmt, ast.Assert) and starts[stmt.lineno] == 1:
                call = _producer(fn.body, i)
                if call and starts[call[0]] == 1:
                    yield stmt.lineno, call


def plan_result_calls(previous, expected, trials):
    """Only profile failed assertions with competing hits in the same file."""
    counts = Counter((t.path, test) for t in trials for test in t.hits)
    tied = {test for (_, test), count in counts.items() if count > 1}
    sites = {}
    plan = {}
    for test, path in expected["selection"]:
        line = expected["assertions"].get(test)
        if not line or test not in tied:
            continue
        if path not in sites:
            tree = _tree(previous, path)
            sites[path] = dict(_sites(tree)) if tree else {}
        if line in sites[path]:
            call_line, name = sites[path][line]
            plan[test] = {"test_line": line, "call_line": call_line, "name": name}
    return plan


def _source(root, path):
    tree = _tree(root, path)
    returns = Counter()
    names = defaultdict(set)
    if tree:
        for node in ast.walk(tree):
            if isinstance(node, ast.Return):
                returns[node.lineno] += 1
            elif isinstance(node, ast.Name) and node.id not in ("self", "cls"):
                names[node.lineno].add(node.id)
            elif isinstance(node, ast.Attribute):
                names[node.lineno].add(node.attr)
    return returns, names


def _span(trial, current):
    (h,) = trial.restore
    start, count = (
        (h.current_start, h.current_count) if current else (h.base_start, h.base_count)
    )
    return range(start, start + count)


def _unique_return(source, line, local, current):
    returns, names = source
    if returns[line] != 1:
        return None
    # A changed upstream write can feed a perfectly valid changed return.
    # Shared names are a conservative veto, never proof of data flow.
    found = None
    own, others = set(), set()
    for trial in local:
        lines = _span(trial, current)
        if line in lines:
            found = trial
        target = own if line in lines else others
        for n in lines:
            target.update(names.get(n, ()))
    return None if own & others else found


def link_returns(plan, trials, previous, latest, observed_now, observed_old):
    """Both calls must exit on explicit returns in the same changed hunk."""
    sources = {}
    links = {}
    for test, site in plan.items():
        if test not in observed_now or test not in observed_old:
            continue
        path, new = observed_now[test]
        before, old = observed_old[test]
        local = [t for t in trials if t.path == path and test in t.hits]
        if before != path or len(local) < 2:
            continue
        if path not in sources:
            sources[path] = _source(previous, path), _source(latest, path)
        base, current = sources[path]
        match = _unique_return(base, old, local, False)
        if match is None or match is not _unique_return(current, new, local, True):
            continue
        match.return_tests.add(test)
        links[test] = {
            "test_line": site["test_line"],
            "call_line": site["call_line"],
            "path": path,
            "base_return": old,
            "current_return": new,
        }
    return links
