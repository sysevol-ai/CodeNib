# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Link failed assertions to changed defaults that ran before the test call."""

from __future__ import annotations

import ast
from collections import Counter, defaultdict
from dataclasses import asdict

from .impact import file_hunks
from .import_uses import _bindings, _parse


def _tree(root, path):
    source = root / path
    try:
        if (
            source.is_relative_to(root)
            and source.resolve() == source
            and source.is_file()
        ):
            return _parse(source.read_bytes())
    except (OSError, RuntimeError, ValueError):
        # Missing or unreadable source cannot supply a replay hint.
        return None
    return None


def _strings(node, *, initializer=False):
    """Only complete values. Keys, format fragments and test inputs are ambiguous."""
    if isinstance(node, ast.Constant):
        if isinstance(node.value, str) and node.value.strip():
            yield node
    elif isinstance(node, (ast.List, ast.Tuple, ast.Dict)):
        items = node.values if isinstance(node, ast.Dict) else node.elts
        for item in items:
            yield from _strings(item, initializer=initializer)
    elif initializer and isinstance(node, ast.Call) and len(node.args) == 1:
        # A translation function can wrap a message in a declaration.
        yield from _strings(node.args[0])


def _expected(node):
    """Read comparison operands only, excluding optional failure messages."""
    if isinstance(node, ast.Assert):
        expr = node.test
        if isinstance(expr, ast.Compare) and len(expr.ops) == 1:
            if isinstance(expr.ops[0], (ast.Eq, ast.In)):
                yield from _strings(expr.left)
            if isinstance(expr.ops[0], ast.Eq):
                yield from _strings(expr.comparators[0])
        return
    call = node.value
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
        return
    if call.func.attr == "assertEqual":
        for arg in call.args[:2]:
            yield from _strings(arg)
    elif call.func.attr == "assertIn" and call.args:
        yield from _strings(call.args[0])
    elif call.func.attr == "assertContains" and len(call.args) >= 2:
        yield from _strings(call.args[1])


def _sites(previous, current):
    selected = dict(current["selection"])
    files = defaultdict(lambda: defaultdict(list))
    tests = set(current["failed"]).intersection(current["calls"])
    for test in tests:
        path = selected.get(test)
        line = current["assertions"].get(test)
        if not line and current["call_errors"].get(test) == "AssertionError":
            # unittest may raise in a helper. Preserve its exception classification.
            frames = current["error_frames"].get(test, ())
            line = next((n for p, n in reversed(frames) if p == path), None)
        if path and line:
            files[path][line].append(test)
    sites = {}
    for path, rows in files.items():
        tree = _tree(previous, path)
        if tree is None:
            continue
        statements = defaultdict(list)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assert, ast.Expr)):
                for line in range(node.lineno, node.end_lineno + 1):
                    if line in rows:
                        statements[line].append(node)
        for line, nodes in statements.items():
            if len(nodes) != 1:
                continue
            values = {s.value for s in _expected(nodes[0])}
            if values:
                for test in rows[line]:
                    sites[test] = (line, values)
    return sites


def _reads(scope):
    """Potential reads within the declaring module or class, by name or key."""
    names, keys = defaultdict(set), defaultdict(set)
    for node in ast.walk(scope):
        if not isinstance(getattr(node, "ctx", None), ast.Load):
            continue
        if isinstance(node, ast.Name):
            names[node.id].add(node.lineno)
        elif isinstance(node, ast.Attribute):
            names[node.attr].add(node.lineno)
        elif isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant):
            keys[node.slice.value].add(node.lineno)
    return names, keys


def _bound_strings(scope):
    for name, binding in _bindings(scope):
        value = binding.value
        if isinstance(value, ast.Dict):
            for key, item in zip(value.keys, value.values, strict=True):
                for node in _strings(item, initializer=True):
                    yield name, key, node
        else:
            for node in _strings(value, initializer=True):
                yield name, None, node


def _defaults(tree, edited, hunks, wanted):
    counts = Counter(n.value for n in ast.walk(tree) if isinstance(n, ast.Constant))
    remaining = {n.value for n in ast.walk(edited) if isinstance(n, ast.Constant)}
    unique = {s for s in wanted - remaining if counts[s] == 1}
    if not unique:
        return
    scopes = [tree] + [node for node in tree.body if isinstance(node, ast.ClassDef)]
    for scope in scopes:
        reads = None
        for name, key, node in _bound_strings(scope):
            if node.value not in unique:
                continue
            if reads is None:
                reads = _reads(scope)
            names, keys = reads
            lines = names[name]
            if isinstance(key, ast.Constant):
                lines = lines | keys[key.value]
            for h in hunks:
                if (
                    h.base_count
                    and node.lineno < h.base_start + h.base_count
                    and h.base_start <= node.end_lineno
                ):
                    yield node, h, tuple(sorted(lines))


def plan_assertion_reads(diff, previous, latest, current):
    """Request specific base lines only. Never send the strings to the probe."""
    sites = _sites(previous, current)
    if not sites:
        return {}
    matches = defaultdict(set)
    for path, new, hunks in file_hunks(diff):
        if not path or path != new:
            continue
        tests = sites.keys() & set(current["file_tests"].get(path, ()))
        if not tests:
            continue
        tree, edited = _tree(previous, path), _tree(latest, path)
        if tree is None or edited is None:
            continue
        wanted = set().union(*(sites[t][1] for t in tests))
        for node, hunk, lines in _defaults(tree, edited, hunks, wanted):
            for test in tests:
                if node.value in sites[test][1]:
                    matches[test].add((path, node.lineno, node.col_offset, hunk, lines))
    result = {}
    for test in sorted(matches):
        if len(matches[test]) != 1:
            continue
        ((path, line, _, hunk, lines),) = matches[test]
        if lines:
            result[test] = {
                "test_line": sites[test][0],
                "path": path,
                "base_line": line,
                "hunk": asdict(hunk),
                "reads": lines,
            }
    return result


def confirmed_assertion_reads(plan, base):
    """Require a passing control and call-phase evidence for this exact test."""
    result = {}
    passed = set(base["passed"])
    for test, line in base.get("assertion_reads", {}).items():
        if test in plan and test in passed and line in plan[test]["reads"]:
            hint = plan[test].copy()
            del hint["reads"]
            result[test] = {**hint, "base_read": line}
    return result
