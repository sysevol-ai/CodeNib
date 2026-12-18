# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Capture two offline exercises per installed package in independent processes."""
import json
import subprocess
import sys
import time
from pathlib import Path

from .fixtures import digest, labels, snapshot

PACKAGES = (
    "jinja2",
    "werkzeug",
    "httpx",
    "tomlkit",
    "rich",
    "packaging",
    "tinycss2",
    "tenacity",
)


def exercises(pkg):
    if pkg == "jinja2":
        from jinja2 import Template

        return [
            (
                "loop",
                lambda: Template("{% for v in vs %}{{ v|upper }}{% endfor %}").render(
                    vs=["hello"]
                ),
            ),
            (
                "macro",
                lambda: Template(
                    "{% macro m(x) %}{% if x %}{{x}}{% endif %}{% endmacro %}{{ m(3) }}"
                ).render(),
            ),
        ]
    if pkg == "werkzeug":
        from werkzeug.routing import Map, Rule

        def routes():
            return Map([Rule("/item/<int:id>", endpoint="item")]).bind(
                "example.invalid"
            )

        return [
            ("match", lambda: routes().match("/item/3")),
            ("build", lambda: routes().build("item", {"id": 9, "page": 2})),
        ]
    if pkg == "httpx":
        import httpx

        return [
            (
                "request",
                lambda: httpx.Request(
                    "GET", "https://example.invalid/", params={"q": "a b"}
                ),
            ),
            ("response", lambda: httpx.Response(200, content=b'{"ok":true}').json()),
        ]
    if pkg == "tomlkit":
        import tomlkit

        def write():
            doc = tomlkit.document()
            doc.add("config", {"port": 80, "enabled": True})
            return tomlkit.dumps(doc)

        return [
            ("parse", lambda: tomlkit.parse("[item]\nname='foo'\n")),
            ("write", write),
        ]
    if pkg == "rich":
        from io import StringIO

        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table

        def render(table):
            con = Console(file=StringIO(), width=64, color_system=None)
            if table:
                obj = Table("Key", "Value")
                obj.add_row("count", "1")
            else:
                obj = Panel("A [bold]message[/bold]", title="News")
            con.print(obj)

        return [("table", lambda: render(True)), ("panel", lambda: render(False))]
    if pkg == "packaging":
        from packaging.requirements import Requirement
        from packaging.specifiers import SpecifierSet

        return [
            ("parse", lambda: Requirement("thing[dev]>=1.0; python_version > '3.9'")),
            ("check", lambda: SpecifierSet(">=1.0,<2").contains("1.2.3")),
        ]
    if pkg == "tinycss2":
        import tinycss2

        return [
            ("sheet", lambda: tinycss2.parse_stylesheet("a { color: blue; }")),
            (
                "write",
                lambda: tinycss2.serialize(
                    tinycss2.parse_declaration_list("width: calc(2em + 4px);")
                ),
            ),
        ]
    if pkg == "tenacity":
        from tenacity import Retrying, stop_after_attempt

        def run(retry):
            values = iter([False, True] if retry else [True])

            def attempt():
                if not next(values):
                    raise ValueError("retry")
                return True

            return Retrying(stop=stop_after_attempt(2), sleep=lambda _: None)(attempt)

        return [("ok", lambda: run(False)), ("retry", lambda: run(True))]
    from .refill_cases import exercises as fresh_exercises

    return fresh_exercises(pkg)


def capture(base, pkg, index):
    """Only the first worker writes a source copy. Each worker reads its own files."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        dest = base / "src" / pkg if index == 0 else Path(tmp)
        installed, version, files = snapshot(pkg, dest)
        selected = exercises(pkg)[index]
        started = time.perf_counter()
        (data,) = labels(pkg, installed, files, jobs=lambda _: [selected])
        data.update(
            capture_ms=1000 * (time.perf_counter() - started),
            version=version,
            digest=digest(files),
        )
        (base / "runs" / f"{pkg}.{index}.json").write_text(
            json.dumps(data, sort_keys=True)
        )


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    if len(sys.argv) == 4:
        capture(root, sys.argv[2], int(sys.argv[3]))
    else:
        root.mkdir(parents=True, exist_ok=False)
        (root / "runs").mkdir()
        from .refill_cases import FRESH

        selected = {(): PACKAGES, ("--fresh",): FRESH}[tuple(sys.argv[2:])]
        for name in selected:
            for position in range(2):
                subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-m",
                        __spec__.name,
                        str(root),
                        name,
                        str(position),
                    ],
                    check=True,
                )
            print(name, flush=True)
