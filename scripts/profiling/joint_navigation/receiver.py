# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""File-local receiver evidence. No execution, imports or runtime labels."""
from __future__ import annotations

import ast
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReceiverFacts:
    bindings: tuple
    operations: tuple


def attribute(node):
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id in {"self", "cls"}
    ):
        return node.attr
    return None


def collect(tree, by_line):
    """Class-valued aliases and instance-valued assignments are different facts."""
    bindings = []
    operations = []
    for top in tree.body:
        if not isinstance(top, ast.ClassDef):
            continue

        def assign(node, declared, top=top):
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
            elif isinstance(node, ast.AnnAssign):
                target = node.target
            else:
                return
            attr = (
                target.id
                if declared and isinstance(target, ast.Name)
                else attribute(target)
            )
            if not attr:
                return
            value = node.value
            instance = isinstance(value, ast.Call)
            name = value.func if instance else value
            if isinstance(name, ast.Name):
                bindings.append((top.name, attr, name.id, instance))

        for fn in top.body:
            assign(fn, True)
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            caller = by_line[fn.lineno - 1]
            todo = list(fn.body)
            while todo:
                n = todo.pop()
                if isinstance(
                    n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
                ):
                    continue
                todo.extend(ast.iter_child_nodes(n))
                assign(n, False)
                if isinstance(n, ast.Subscript):
                    op = (
                        "__setitem__"
                        if isinstance(n.ctx, ast.Store)
                        else (
                            "__delitem__"
                            if isinstance(n.ctx, ast.Del)
                            else "__getitem__"
                        )
                    )
                    operations.append((caller, attribute(n.value), op))
                elif isinstance(n, ast.For):
                    operations.append((caller, attribute(n.iter), "__iter__"))
                elif (
                    isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Name)
                    and n.func.id == "len"
                    and n.args
                ):
                    operations.append((caller, attribute(n.args[0]), "__len__"))
    return ReceiverFacts(tuple(bindings), tuple(operations))
