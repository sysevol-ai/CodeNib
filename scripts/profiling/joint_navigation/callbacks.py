# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Join invoked formal parameter slots to the callables supplied by other sites."""
from __future__ import annotations

import ast
from collections import defaultdict

CHECK = ("lark", "markdown_it", "pycparser", "jmespath")


def cases(pkg):
    if pkg == "lark":
        from lark import Lark

        grammar = 'start: WORD ("," WORD)*\n%import common.WORD'
        return [
            (
                "lalr",
                lambda: Lark(grammar, parser="lalr", cache=False).parse("one,two"),
            ),
            ("earley", lambda: Lark(grammar, parser="earley").parse("three,four")),
        ]
    if pkg == "markdown_it":
        from markdown_it import MarkdownIt

        return [
            ("blocks", lambda: MarkdownIt().render("# demo\n\n* a\n* b")),
            ("inline", lambda: MarkdownIt().renderInline("**bold** and [link](#x)")),
        ]
    if pkg == "pycparser":
        from pycparser import c_parser

        parser = c_parser.CParser()
        return [
            ("declaration", lambda: parser.parse("int value = 123;")),
            ("body", lambda: parser.parse("int sum(int a, int b) { return a + b; }")),
        ]
    if pkg == "jmespath":
        import jmespath

        return [
            ("project", lambda: jmespath.search("items[*].v", {"items": [{"v": 3}]})),
            (
                "sort",
                lambda: jmespath.search(
                    "sort_by(items, &v)[0]", {"items": [{"v": 2}, {"v": 1}]}
                ),
            ),
        ]
    raise ValueError(pkg)


def within(nodes):
    todo = list(nodes)
    while todo:
        node = todo.pop()
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            continue
        yield node
        todo.extend(ast.iter_child_nodes(node))


def direct_name(node):
    return node.id if isinstance(node, ast.Name) else None


def invoked_slots(fn):
    """Map a parameter to direct or collection invocation, excluding rebinding."""
    nodes = list(within(fn.body))
    stored = {
        n.id
        for n in nodes
        if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del))
    }
    params = [a.arg for a in [*fn.args.posonlyargs, *fn.args.args]]
    if params and params[0] in ("self", "cls"):
        params = params[1:]
    direct = set()
    collection = set()
    for n in nodes:
        if isinstance(n, ast.Call):
            direct.add(direct_name(n.func))
            if isinstance(n.func, ast.Subscript):
                collection.add(direct_name(n.func.value))
        if isinstance(n, ast.For) and isinstance(n.target, ast.Name):
            src = n.iter.value if isinstance(n.iter, ast.Subscript) else n.iter
            if any(
                isinstance(v, ast.Call) and direct_name(v.func) == n.target.id
                for v in within(n.body)
            ):
                collection.add(direct_name(src))
    return [
        (i, p, p in collection)
        for i, p in enumerate(params)
        if p not in stored and (p in direct) != (p in collection)
    ]


def functions(rows):
    for path, raw in rows.files.items():
        for top in ast.parse(raw, filename=path).body:
            cls = isinstance(top, ast.ClassDef)
            for fn in top.body if cls else [top]:
                if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    prefix = top.name + "." if cls else ""
                    ident = f"{path}:{prefix}{fn.name}()"
                    if ident in rows.ids:
                        yield ident, fn


def transfers(rows, native):
    anchors = defaultdict(set)
    for (source, target), lines in native.direct.items():
        leaf = rows.defs[target].name.split(".")[-1]
        for line in lines:
            anchors[source, line, leaf].add(target)

    def resolve(scope, node):
        d = rows.defs[scope]
        if isinstance(node, ast.Name):
            leaf = node.id
            local = f"{d.path}:{leaf}()"
        elif isinstance(node, ast.Attribute):
            leaf = node.attr
            local = None
            if direct_name(node.value) in ("self", "cls") and "." in d.name:
                local = f"{d.path}:{d.name.split('.')[0]}.{leaf}()"
        else:
            return None
        targets = set(anchors.get((scope, node.end_lineno - 1, leaf), ()))
        if local in rows.ids:
            targets.add(local)
        return next(iter(targets)) if len(targets) == 1 else None

    decls = dict(functions(rows))
    slots = {key: invoked_slots(fn) for key, fn in decls.items()}
    if not any(slots.values()):
        return
    for scope, fn in decls.items():
        # A lambda can supply actual arguments. It must not cause its enclosing
        # function to be marked as invoking that function's formal parameters.
        for call in ast.walk(fn):
            if not isinstance(call, ast.Call) or any(
                isinstance(a, ast.Starred) for a in call.args
            ):
                continue
            receiver = resolve(scope, call.func)
            for pos, param, many in slots.get(receiver, ()):
                arg = (
                    call.args[pos]
                    if pos < len(call.args)
                    else next(
                        (kw.value for kw in call.keywords if kw.arg == param), None
                    )
                )
                values = (
                    arg.elts
                    if many and isinstance(arg, (ast.List, ast.Tuple))
                    else [] if many else [arg]
                )
                for value in values:
                    target = resolve(scope, value)
                    if target and target != receiver:
                        yield receiver, target


def augmented(rows, native, prior):
    scores = prior.copy()
    for pair in transfers(rows, native):
        scores[pair] = max(3.5, scores.get(pair, 0))
    return scores
