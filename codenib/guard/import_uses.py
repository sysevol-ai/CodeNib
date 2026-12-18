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


def _bindings(tree):
    """Simple module bindings, with the expression used to initialize them."""
    for node in tree.body:
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, ast.Name):
                yield target.id, node


def _assignments(source, changed):
    tree = _parse(source)
    if tree is None:
        return
    for name, node in _bindings(tree):
        if not changed.isdisjoint(range(node.lineno, node.end_lineno + 1)):
            yield name


def _derived(tree, local):
    """A module may build a lookup table before any recorded test starts."""
    for target, node in _bindings(tree):
        if any(
            isinstance(n, ast.Name) and n.id == local and isinstance(n.ctx, ast.Load)
            for n in ast.walk(node.value)
        ):
            yield target


def _reads(tree, package, changed, with_bindings):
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
                candidates = {local}
                if with_bindings and scope is tree:
                    # Follow just one assignment within the importing module.
                    candidates.update(_derived(tree, local))
                for use in ast.walk(scope):
                    if (
                        isinstance(use, ast.Name)
                        and use.id in candidates
                        and isinstance(use.ctx, ast.Load)
                    ):
                        via = "" if use.id == local else use.id
                        yield path, alias.name, use.lineno, via


def imported_reads(repo, commit, rewritten, files, *, with_bindings=False):
    """Resolve reads on the recorded Git revision, never on edited text.

    Direct callers receive (source, name, consumer, line). Asking for
    bindings follows one more assignment and appends the intermediate
    name to each result, using an empty string for a direct read.
    """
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
        reads = _reads(tree, package, changed, with_bindings)
        for path, name, line, via in sorted(set(reads)):
            if path == consumer:
                continue
            if with_bindings:
                yield path, name, consumer, line, via
            else:
                yield path, name, consumer, line
