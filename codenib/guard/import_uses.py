# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Join a changed module assignment to recorded reads of a direct import."""

from __future__ import annotations

import ast
from importlib.util import resolve_name
from pathlib import PurePosixPath

from .compare import is_test_input, python_sources


def _module(path):
    parts = PurePosixPath(path).with_suffix("").parts
    if parts[0] == "src" and len(parts) > 1:
        parts = parts[1:]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _parse(source):
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        # A previous Python dialect may still have valid execution data.
        return None


def _assignments(source, changed):
    tree = _parse(source)
    if tree is None:
        return
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        else:
            continue
        if not changed.isdisjoint(range(node.lineno, node.end_lineno + 1)):
            yield from (t.id for t in targets if isinstance(t, ast.Name))


def _reads(tree, package, changed):
    """Local imports can only suggest reads in the importing lexical scope."""
    stack = [(tree, tree)]
    while stack:
        node, scope = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            scope = node
        stack.extend((child, scope) for child in ast.iter_child_nodes(node))
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        try:
            module = resolve_name("." * node.level + node.module, package)
        except ImportError:
            continue
        for alias in node.names:
            for path in changed.get((module, alias.name), ()):
                local = alias.asname or alias.name
                for use in ast.walk(scope):
                    if (
                        isinstance(use, ast.Name)
                        and use.id == local
                        and isinstance(use.ctx, ast.Load)
                    ):
                        yield path, alias.name, use.lineno


def imported_reads(repo, commit, rewritten, files):
    """Resolve candidates on the recorded Git revision, never on edited text."""
    changed = {}
    sources = {p for p in rewritten if not is_test_input(p)}
    if not sources:
        return
    for path, source in python_sources(repo, commit, sources):
        for name in _assignments(source, rewritten[path]):
            changed.setdefault((_module(path), name), set()).add(path)
    if not changed:
        return
    for consumer, source in python_sources(repo, commit, files):
        if is_test_input(consumer) or b"import" not in source:
            continue
        tree = _parse(source)
        if tree is None:
            continue
        package = _module(consumer)
        if not consumer.endswith("/__init__.py"):
            package = package.rpartition(".")[0]
        for path, name, line in sorted(set(_reads(tree, package, changed))):
            if path != consumer:
                yield path, name, consumer, line
