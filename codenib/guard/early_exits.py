# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Locate changed guard clauses before an unchanged traceback frame."""

from __future__ import annotations

import ast
from dataclasses import asdict

from .impact import file_hunks
from .import_uses import _parse


def _unchanged(before, after, hunks):
    """Map one-based lines only when every unchanged span agrees byte for byte."""
    mapping = {}
    i = j = 0
    for h in hunks:
        x = h.base_start - bool(h.base_count)
        y = h.current_start - bool(h.current_count)
        if x < i or y < j or before[i:x] != after[j:y]:
            return {}
        mapping.update((k + 1, k + 1 + j - i) for k in range(i, x))
        i, j = x + h.base_count, y + h.current_count
    if before[i:] != after[j:]:
        return {}
    mapping.update((k + 1, k + 1 + j - i) for k in range(i, len(before)))
    return mapping


def _guards(tree, edited, hunks, mapping, frames):
    """Match direct statements of the same function, including outer callers."""
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    bodies = {
        fn.lineno: {stmt.lineno: stmt for stmt in fn.body}
        for fn in ast.walk(edited)
        if isinstance(fn, functions)
    }
    changes = {h.base_start: h for h in hunks if h.base_count}
    for fn in ast.walk(tree):
        if not isinstance(fn, functions):
            continue
        body = bodies.get(mapping.get(fn.lineno))
        if not body:
            continue
        guards = []
        for node in fn.body:
            frame = mapping.get(node.lineno)
            if (
                frame in frames
                and frame in body
                and isinstance(
                    node, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return, ast.Raise)
                )
            ):
                for condition, action, edit in guards:
                    yield fn.lineno, condition, action, edit, node.lineno, frame
            if not isinstance(node, ast.If) or node.orelse or len(node.body) != 1:
                continue
            action = node.body[0]
            if (
                not isinstance(action, (ast.Return, ast.Raise))
                or action.lineno == node.lineno
            ):
                continue
            h = changes.get(node.lineno)
            if not h:
                continue
            if h.current_count:
                # A comment on the condition cannot explain a different path.
                replacement = body.get(h.current_start)
                if not isinstance(replacement, ast.If) or action.lineno not in mapping:
                    continue
                try:
                    if ast.dump(node.test) == ast.dump(replacement.test):
                        continue
                except RecursionError:
                    continue
            elif h.base_start + h.base_count <= action.end_lineno:
                continue
            guards.append((node.lineno, action, h))


def find_early_exits(diff, previous, latest, current, base):
    """Suggest a replay from paired line evidence, never infer a cause from order.

    A test can exercise both paths on base. Require one function exit at
    the failing test site. If the current run also reached the old exit,
    per-test coverage cannot distinguish invocations, so omit the hint.
    """
    found = {}
    old_hits = base.get("frame_hits", {})
    new_hits = current.get("frame_hits", {})
    for name, new, hunks in file_hunks(diff):
        if name != new or name not in old_hits or name not in new_hits:
            continue
        tests = old_hits[name].keys() & new_hits[name].keys()
        tests.intersection_update(base["passed"], current["failed"], current["calls"])
        tests.difference_update(current["changed_error_lines"])
        if not tests:
            continue
        source = (previous / name).read_bytes()
        new_source = (latest / name).read_bytes()
        tree, edited = _parse(source), _parse(new_source)
        if tree is None or edited is None:
            continue
        mapping = _unchanged(
            source.splitlines(True), new_source.splitlines(True), hunks
        )
        frames = {}
        for test in sorted(tests):
            for file, line in current["error_frames"][test]:
                if file == name:
                    frames.setdefault(line, set()).add(test)
        for function, condition, action, h, old_frame, frame in _guards(
            tree, edited, hunks, mapping, frames
        ):
            for test in sorted(frames[frame]):
                before, after = old_hits[name][test], new_hits[name][test]
                site = base["exit_sites"].get(test)
                if (
                    condition not in before
                    or action.lineno not in before
                    or not site
                    or site["exits"].get(name, {}).get(str(function)) != action.lineno
                    or frame not in after
                    or mapping.get(action.lineno) in after
                    or (h.current_count and h.current_start not in after)
                ):
                    continue
                found.setdefault(test, []).append(
                    {
                        "path": name,
                        "kind": "return" if isinstance(action, ast.Return) else "raise",
                        "base_condition": condition,
                        "base_exit": action.lineno,
                        "test_lines": site["lines"],
                        "base_frame": old_frame,
                        "current_frame": frame,
                        "hunk": asdict(h),
                    }
                )
    return found
