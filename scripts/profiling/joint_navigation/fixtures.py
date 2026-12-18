# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Offline Python exercises, source receipts and independent runtime labels."""

from __future__ import annotations

import ast
import hashlib
import os
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from importlib.metadata import distribution
from pathlib import Path

DEV = ("requests", "click")
HELD = ("yaml", "toml", "pyparsing", "dateutil", "pluggy", "httpcore")
DIST = {
    "markdown_it": "markdown-it-py",
    "bs4": "beautifulsoup4",
    "yaml": "PyYAML",
    "dateutil": "python-dateutil",
}


def exercises(pkg):
    if pkg == "requests":
        from requests import Request

        return [
            (
                "How is a JSON request prepared for posting?",
                lambda: Request(
                    "POST", "https://example.invalid/api", json={"v": 1}
                ).prepare(),
            ),
            (
                "How are query parameters encoded into a URL?",
                lambda: Request(
                    "GET", "https://example.invalid/q", params={"tag": ["abc", "x y"]}
                ).prepare(),
            ),
        ]
    if pkg == "click":
        from click import Command, Option

        cmd = Command("test", params=[Option(["--num"], type=int, default=2)])
        return [
            (
                "Where are numeric command line arguments converted?",
                lambda: cmd.make_context("test", ["--num", "8"]).close(),
            ),
            (
                "How does a command produce its help text?",
                lambda: cmd.get_help(cmd.make_context("test", [])),
            ),
        ]
    if pkg == "yaml":
        import yaml

        return [
            (
                "How does a nested mapping get parsed into native values?",
                lambda: yaml.safe_load("rows:\n - v: 5\n - v: null\n"),
            ),
            (
                "How is a document emitted with keys in sorted order?",
                lambda: yaml.safe_dump({"z": [1, False], "a": "value"}, sort_keys=True),
            ),
        ]
    if pkg == "toml":
        import toml

        return [
            (
                "How is a table containing integer arrays parsed?",
                lambda: toml.loads("[config]\nitems = [1, 2, 3]\n"),
            ),
            (
                "How are nested configuration tables serialized?",
                lambda: toml.dumps({"server": {"timeout": 7, "name": "demo"}}),
            ),
        ]
    if pkg == "pyparsing":
        import pyparsing as pp

        return [
            (
                "Where are names separated by commas parsed into a list?",
                lambda: pp.DelimitedList(pp.Word(pp.alphas)).parse_string(
                    "aa,bb,c", parse_all=True
                ),
            ),
            (
                "How does repeated matching extract numbers from text?",
                lambda: pp.Word(pp.nums).search_string("a 12 b 34 c 5"),
            ),
        ]
    if pkg == "dateutil":
        from dateutil import parser, rrule

        return [
            (
                "How is a date string with a time zone turned into a datetime?",
                lambda: parser.parse("June 7 2024 11:30 +0200"),
            ),
            (
                "How does weekly calendar recurrence generate future dates?",
                lambda: list(
                    rrule.rrule(rrule.WEEKLY, dtstart=datetime(2024, 1, 1), count=3)
                ),
            ),
        ]
    if pkg == "pluggy":
        import pluggy

        hook = pluggy.HookimplMarker("study")

        class Plugin:
            @hook
            def echo(self, value):
                return value

        def install():
            manager = pluggy.PluginManager("study")
            manager.register(Plugin(), "demo")
            return manager

        return [
            (
                "How does a registered plugin get called with keyword arguments?",
                lambda: install().hook.echo(value=4),
            ),
            (
                "Where does removing a plugin detach its callbacks?",
                lambda: install().unregister(name="demo"),
            ),
        ]
    if pkg == "httpcore":
        import httpcore

        return [
            (
                "How is a request URL turned into host and body headers?",
                lambda: httpcore.Request(
                    "POST", "https://example.invalid/path", content=b"abc"
                ),
            ),
            (
                "How are response bytes buffered for a later read?",
                lambda: httpcore.Response(200, content=[b"ab", b"cd"]).read(),
            ),
        ]
    raise ValueError(pkg)


@dataclass(frozen=True)
class Definition:
    path: str
    name: str
    line: int
    end: int
    first: int

    @property
    def key(self):
        return f"{self.path}:{self.name}()"


def declarations(path, data):
    tree = ast.parse(data, filename=path)
    for top in tree.body:
        cls = isinstance(top, ast.ClassDef)
        for node in top.body if cls else [top]:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = f"{top.name}.{node.name}" if cls else node.name
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                yield Definition(
                    path, name, node.lineno - 1, node.end_lineno - 1, start
                )


def digest(files):
    h = hashlib.sha256()
    for path, data in sorted(files.items()):
        h.update(path.encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()


def snapshot(pkg, root):
    dist = distribution(DIST.get(pkg, pkg))
    installed = dist.locate_file(pkg).resolve()
    files = {
        p.relative_to(installed.parent).as_posix(): p.read_bytes()
        for p in sorted(installed.rglob("*.py"))
    }
    if not files:
        raise ValueError(pkg)
    for key, data in files.items():
        target = root / key
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return installed, dist.version, files


def labels(pkg, installed, files, *, jobs=exercises):
    funcs = [d for path, raw in files.items() for d in declarations(path, raw)]
    keys = Counter(d.key for d in funcs)
    ids = {
        (str((installed.parent / d.path).resolve()), d.name, d.first): d.key
        for d in funcs
        if keys[d.key] == 1
    }
    prefix = str(installed) + os.sep
    real = lru_cache(maxsize=4096)(os.path.realpath)
    out = []
    for question, exercise in jobs(pkg):
        visits = set()
        pairs = set()
        counts = Counter()

        def ident(code):
            return ids.get(
                (real(code.co_filename), code.co_qualname, code.co_firstlineno)
            )

        def trace(frame, event, arg, visits=visits, counts=counts, pairs=pairs):
            if event != "call" or not real(frame.f_code.co_filename).startswith(prefix):
                return
            b = ident(frame.f_code)
            if b:
                visits.add(b)
            if not frame.f_back or not real(frame.f_back.f_code.co_filename).startswith(
                prefix
            ):
                return
            a = ident(frame.f_back.f_code)
            counts["internal"] += 1
            if a is None or b is None:
                counts["unmapped"] += 1
            elif a == b:
                counts["self"] += 1
            else:
                pairs.add((a, b))

        old = sys.getprofile()
        try:
            sys.setprofile(trace)
            exercise()
        finally:
            sys.setprofile(old)
        if not visits:
            raise ValueError(f"No mapped visits for {pkg}")
        out.append(
            dict(
                query=question,
                events=counts,
                pairs=sorted(pairs),
                visits=sorted(visits),
            )
        )
    return out


def questions(files):
    funcs = [
        d
        for p, raw in files.items()
        for d in declarations(p, raw)
        if "." in d.name and not d.name.split(".")[-1].startswith("__")
    ]
    counts = Counter(d.name for d in funcs)
    names = [d for d in funcs if counts[d.name] == 1]
    leaf = Counter(d.name.split(".")[-1] for d in names)
    names.sort(
        key=lambda d: (
            leaf[d.name.split(".")[-1]] < 2,
            hashlib.sha256(d.key.encode()).digest(),
        )
    )
    first = {}
    for d in names[:24]:
        yield f"Where is {d.name} defined?", [d.key]
        key = d.name.split(".")[-1]
        if key not in first:
            first[key] = d
        elif first[key] is not None:
            prev = first[key]
            yield f"Where are {prev.name} and {d.name} defined?", [prev.key, d.key]
            first[key] = None


def prepare(base: Path):
    """Create a new work directory, never modify an existing checkout."""
    import json

    base.mkdir(parents=True, exist_ok=False)
    (base / "runs").mkdir()
    from .callbacks import CHECK, cases
    from .extension import EXTRA
    from .extension import exercises as extra_jobs

    for pkg in DEV + HELD + EXTRA + CHECK:
        installed, version, files = snapshot(pkg, base / "src" / pkg)
        calls = labels(
            pkg,
            installed,
            files,
            jobs=cases if pkg in CHECK else extra_jobs if pkg in EXTRA else exercises,
        )
        data = dict(
            pkg=pkg,
            version=version,
            digest=digest(files),
            calls=calls,
            definitions=list(questions(files)),
        )
        (base / "runs" / (pkg + ".inputs")).write_text(json.dumps(data, sort_keys=True))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve())
