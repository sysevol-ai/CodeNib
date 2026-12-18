# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A second independent set of graph-only exercises and a third candidate."""
from __future__ import annotations

import ast
from collections import defaultdict

EXTRA = ("marshmallow", "markdown", "bs4", "h11", "json5", "parso")


def exercises(pkg):
    if pkg == "marshmallow":
        from marshmallow import Schema, fields

        class Demo(Schema):
            value = fields.Integer(required=True)
            tags = fields.List(fields.String())

        return [
            ("load", lambda: Demo().load({"value": "3", "tags": ["x", "y"]})),
            ("dump", lambda: Demo().dump({"value": 7, "tags": ["one"]})),
        ]
    if pkg == "markdown":
        import markdown

        return [
            ("lists", lambda: markdown.markdown("# Title\n\n* **item**\n* link")),
            ("code", lambda: markdown.markdown("Before `item`\n\n> quote")),
        ]
    if pkg == "bs4":
        from bs4 import BeautifulSoup

        def soup():
            return BeautifulSoup("<ul><li>one<li>two</ul>", "html.parser")

        return [
            ("find", lambda: soup().find_all("li")),
            ("render", lambda: soup().prettify()),
        ]
    if pkg == "h11":
        import h11

        def receive():
            stream = h11.Connection(h11.SERVER)
            stream.receive_data(b"GET / HTTP/1.1\r\nHost: example.invalid\r\n\r\n")
            return stream.next_event()

        def send():
            stream = h11.Connection(h11.CLIENT)
            return stream.send(
                h11.Request(
                    method=b"GET", target=b"/", headers=[(b"host", b"example.invalid")]
                )
            )

        return [("receive", receive), ("send", send)]
    if pkg == "json5":
        import json5

        return [
            ("parse", lambda: json5.loads("{a: 7, b: ['value',],}")),
            ("write", lambda: json5.dumps({"name": "value", "items": [5, 6]})),
        ]
    if pkg == "parso":
        import parso

        grammar = parso.load_grammar()
        return [
            (
                "parse",
                lambda: grammar.parse("class C:\n    pass\n", cache=False).get_code(),
            ),
            (
                "errors",
                lambda: list(
                    grammar.iter_errors(grammar.parse("a = )\n", cache=False))
                ),
            ),
        ]
    raise ValueError(pkg)


def callbacks(rows):
    """Find assignments and uses independently, joining only inside a class."""
    for path, raw in rows.files.items():
        for cls in ast.parse(raw, filename=path).body:
            if not isinstance(cls, ast.ClassDef):
                continue
            assigned = defaultdict(set)
            used = defaultdict(set)

            def local(n):
                return (
                    isinstance(n, ast.Attribute)
                    and isinstance(n.value, ast.Name)
                    and n.value.id in {"self", "cls"}
                )

            for fn in cls.body:
                if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                caller = f"{path}:{cls.name}.{fn.name}()"
                if caller not in rows.ids:
                    continue
                todo = list(fn.body)
                while todo:
                    n = todo.pop()
                    if isinstance(
                        n,
                        (
                            ast.ClassDef,
                            ast.FunctionDef,
                            ast.AsyncFunctionDef,
                            ast.Lambda,
                        ),
                    ):
                        continue
                    todo.extend(ast.iter_child_nodes(n))
                    if (
                        isinstance(n, ast.Assign)
                        and len(n.targets) == 1
                        and local(n.targets[0])
                        and local(n.value)
                    ):
                        assigned[n.targets[0].attr].add(
                            f"{path}:{cls.name}.{n.value.attr}()"
                        )
                    if isinstance(n, ast.Call):
                        if local(n.func):
                            used[n.func.attr].add(caller)
                        if isinstance(n.func, ast.Name) and n.func.id == "cls":
                            target = f"{path}:{cls.name}.__init__()"
                            if target in rows.ids and target != caller:
                                yield (caller, target)
            for slot, sources in used.items():
                targets = assigned[slot]
                if len(targets) > 5:
                    continue
                for source in sources:
                    for target in targets:
                        if source != target and target in rows.ids:
                            yield (source, target)


def combined(rows, native):
    from .projection import initial_scores, receiver_scores

    scores = initial_scores(rows, native)
    for pair, score in receiver_scores(rows, native).items():
        scores[pair] = max(score, scores.get(pair, 0))
    for pair in callbacks(rows):
        scores[pair] = max(2.5, scores.get(pair, 0))
    return scores
