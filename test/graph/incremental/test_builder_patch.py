# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Rebuilding changed files with the graph's builder gives the fresh graph."""

from __future__ import annotations

import shutil
import subprocess
import textwrap

import pytest

from codenib.compiler.verification import FactProjectionVerifier
from codenib.graph.incremental import builder_patch
from codenib.graph.incremental.builder_patch import (
    BuilderPatchUnavailable,
    rebuild_changed_files,
)
from codenib.graph.incremental.change_mgr import detect_changed_files
from codenib.scip_interface.pyrefly_glean import SYMBOL_TABLE_NAME, read_symbol_table
from codenib.scip_interface.scip_indexer_python import SCIPPythonIndexer

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("pyrefly") is None, reason="needs pyrefly"),
]

BASE = {
    "shop/__init__.py": "",
    "shop/pricing.py": textwrap.dedent(
        """\
        from typing import overload


        class Cart:
            def __init__(self, items=None):
                self.items = list(items or [])

            @overload
            def total(self, tax: None = None) -> int: ...
            @overload
            def total(self, tax: float) -> float: ...
            def total(self, tax=None):
                return sum(self.items)
        """
    ),
    "shop/checkout.py": textwrap.dedent(
        """\
        from shop.pricing import Cart


        def checkout(items):
            cart = Cart(items)
            return cart.total()
        """
    ),
    "shop/report.py": textwrap.dedent(
        """\
        from shop.checkout import checkout


        def report(items):
            return f"total {checkout(items)}"
        """
    ),
}
# Lines added above the overloads move them, a new function appears, and
# checkout starts calling it.
EDITED = {
    "shop/pricing.py": BASE["shop/pricing.py"].replace(
        "class Cart:",
        "def round_cents(value):\n    return round(value, 2)\n\n\nclass Cart:",
    ),
    "shop/checkout.py": textwrap.dedent(
        """\
        from shop.pricing import Cart, round_cents


        def checkout(items):
            cart = Cart(items)
            return round_cents(cart.total())
        """
    ),
}


def _git(root, *arguments):
    subprocess.run(
        ["git", "-C", str(root), *arguments], check=True, capture_output=True
    )


def _commit(root, files, message):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "-q",
        "-m",
        message,
    )


def _build(root, output):
    output.mkdir()
    graph = SCIPPythonIndexer(project_root=root, output_dir=output).run_pipeline(
        output_file=str(output / "graph.pkl"), skip_level=None, report_profile=False
    )
    assert graph is not None
    return graph


def test_patched_graph_states_the_facts_of_a_fresh_build(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "pyrefly")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, BASE, "base")
    graph = _build(repo, tmp_path / "base")
    table = tmp_path / "base" / SYMBOL_TABLE_NAME
    assert table.is_file()

    _commit(repo, EDITED, "edit")
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})
    stats = rebuild_changed_files(graph, repo, changed, symbol_table=table)
    fresh = _build(repo, tmp_path / "fresh")

    result = FactProjectionVerifier().verify(
        index_type="symbol_graph", patched=graph, fresh=fresh
    )
    assert result.verified, result.details
    assert stats["files_rebuilt"] == 2
    # report.py was not rebuilt and still reaches checkout.
    names = set(graph.graph.vs["name"])
    assert any(name.endswith("report.py:report()") for name in names)

    # The table was carried forward, so a second patch follows the first.
    _commit(
        repo,
        {"shop/report.py": BASE["shop/report.py"].replace("total {", "sum {")},
        "second",
    )
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})
    rebuild_changed_files(graph, repo, changed, symbol_table=table)
    again = _build(repo, tmp_path / "fresh2")
    assert (
        FactProjectionVerifier()
        .verify(index_type="symbol_graph", patched=graph, fresh=again)
        .verified
    )


PRICING = BASE["shop/pricing.py"]
SAME_DEFINITIONS = PRICING.replace("sum(self.items)", "sum(self.items) + 0")
NEW_DEFINITION = EDITED["shop/pricing.py"]


def _recorded_runs(monkeypatch, *, fail_at=None):
    """The files of each run of the builder; run ``fail_at`` (from 1) fails."""

    rebuilt_part = builder_patch._rebuilt_part
    runs = []

    def record(graph, root, output_dir, present, gone, **options):
        runs.append(sorted(present))
        if len(runs) == fail_at:
            raise BuilderPatchUnavailable("the builder failed")
        return rebuilt_part(graph, root, output_dir, present, gone, **options)

    monkeypatch.setattr(builder_patch, "_rebuilt_part", record)
    return runs


@pytest.mark.parametrize(
    ("always_rebuilt", "pricing", "expected"),
    [
        (20, SAME_DEFINITIONS, [["shop/checkout.py", "shop/pricing.py"]]),
        (0, SAME_DEFINITIONS, [["shop/pricing.py"]]),
        (
            0,
            NEW_DEFINITION,
            [["shop/pricing.py"], ["shop/checkout.py", "shop/pricing.py"]],
        ),
    ],
    ids=["few-join-the-first-run", "many-are-left", "many-need-a-second-run"],
)
def test_the_builder_runs_again_only_for_many_files_and_new_definitions(
    tmp_path, monkeypatch, always_rebuilt, pricing, expected
):
    # ``shop/checkout.py`` is the one file that refers into pricing.py, so a
    # limit of 0 makes it one too many.
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "pyrefly")
    monkeypatch.setattr(builder_patch, "ALWAYS_REBUILT_DEPENDENTS", always_rebuilt)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, BASE, "base")
    graph = _build(repo, tmp_path / "base")
    _commit(repo, {"shop/pricing.py": pricing}, "edit")
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})

    runs = _recorded_runs(monkeypatch)
    stats = rebuild_changed_files(
        graph, repo, changed, symbol_table=tmp_path / "base" / SYMBOL_TABLE_NAME
    )
    fresh = _build(repo, tmp_path / "fresh")

    assert runs == expected
    assert stats["files_rebuilt"] == 1
    assert stats.get("dependents_rebuilt", 0) == len(expected[-1]) - 1
    result = FactProjectionVerifier().verify(
        index_type="symbol_graph", patched=graph, fresh=fresh
    )
    assert result.verified, result.details
    assert sorted(graph.lsp_occurrence_index.occurrences, key=repr) == sorted(
        fresh.lsp_occurrence_index.occurrences, key=repr
    )


def test_a_failed_second_run_changes_neither_graph_nor_symbol_table(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "pyrefly")
    monkeypatch.setattr(builder_patch, "ALWAYS_REBUILT_DEPENDENTS", 0)
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, BASE, "base")
    graph = _build(repo, tmp_path / "base")
    table = tmp_path / "base" / SYMBOL_TABLE_NAME
    _commit(repo, {"shop/pricing.py": NEW_DEFINITION}, "edit")
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})

    def state():
        return (
            [vertex.attributes() for vertex in graph.graph.vs],
            [(edge.tuple, edge.attributes()) for edge in graph.graph.es],
            graph.lsp_occurrence_index.occurrences,
            table.read_bytes(),
            sorted(path.name for path in table.parent.iterdir()),
        )

    before = state()
    runs = _recorded_runs(monkeypatch, fail_at=2)
    with pytest.raises(BuilderPatchUnavailable, match="the builder failed"):
        rebuild_changed_files(graph, repo, changed, symbol_table=table)

    assert len(runs) == 2
    assert state() == before


def test_graph_without_a_symbol_table_is_handed_back(tmp_path):
    from codenib.graph.code_graph import CodeGraph

    with pytest.raises(BuilderPatchUnavailable, match="symbol table"):
        rebuild_changed_files(
            CodeGraph(str(tmp_path)),
            tmp_path,
            {"modified": ["a.py"]},
            symbol_table=tmp_path / SYMBOL_TABLE_NAME,
        )


def test_a_package_moved_away_leaves_no_empty_directory(tmp_path, monkeypatch):
    # requests' move into src/: every file of shop/ goes to lib/shop/, so a
    # fresh build has no shop/ directory at all.
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "pyrefly")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, BASE, "base")
    graph = _build(repo, tmp_path / "base")

    (repo / "lib").mkdir()
    _git(repo, "mv", "shop", "lib/shop")
    _commit(repo, {}, "move the package")
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})
    assert changed["renamed"]
    stats = rebuild_changed_files(
        graph, repo, changed, symbol_table=tmp_path / "base" / SYMBOL_TABLE_NAME
    )
    fresh = _build(repo, tmp_path / "fresh")

    assert stats["directories_deleted"] == 1
    assert "shop" not in set(graph.graph.vs["name"])
    result = FactProjectionVerifier().verify(
        index_type="symbol_graph", patched=graph, fresh=fresh
    )
    assert result.verified, result.details


PROPERTY = {
    "app/__init__.py": "",
    "app/core.py": textwrap.dedent(
        """\
        class App:
            def __init__(self):
                self._debug = False

            @property
            def debug(self) -> bool:
                return self._debug

            @debug.setter
            def debug(self, value: bool) -> None:
                self._debug = value
        """
    ),
    "app/run.py": textwrap.dedent(
        """\
        from app.core import App


        def run(app: App):
            app.debug = not app.debug
            return app.debug
        """
    ),
}


@pytest.mark.parametrize(
    "edit",
    [
        ("class App:", "VERSION = 1\n\n\nclass App:"),
        ("    @debug.setter", "    # set it\n    @debug.setter"),
    ],
    ids=["above-both", "between"],
)
def test_same_named_definitions_that_move_keep_one_reference_each(
    tmp_path, monkeypatch, edit
):
    # flask's App.debug: a getter and a setter share a name, so their symbols
    # carry their positions; a file that was not rebuilt refers to both.
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "pyrefly")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, PROPERTY, "base")
    graph = _build(repo, tmp_path / "base")

    _commit(repo, {"app/core.py": PROPERTY["app/core.py"].replace(*edit)}, "move")
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})
    rebuild_changed_files(
        graph,
        repo,
        changed,
        symbol_table=tmp_path / "base" / SYMBOL_TABLE_NAME,
        follow_dependents=False,
    )
    fresh = _build(repo, tmp_path / "fresh")

    result = FactProjectionVerifier().verify(
        index_type="symbol_graph", patched=graph, fresh=fresh
    )
    assert result.verified, result.details
    assert sorted(graph.lsp_occurrence_index.occurrences, key=repr) == sorted(
        fresh.lsp_occurrence_index.occurrences, key=repr
    )


# ``shapes/point.py`` imports its own class again inside a function, as
# SymPy's does, and ``shapes/line.py`` reaches ``Point.distance`` by
# inheritance.
SHAPES = {
    "shapes/__init__.py": "from .point import Point, Point3D\n",
    "shapes/entity.py": "class Entity:\n    def args(self):\n        return ()\n",
    "shapes/point.py": textwrap.dedent(
        """\
        from .entity import Entity


        class Point(Entity):
            def distance(self, other):
                return 0

            def rotate(self):
                from shapes import Point

                return Point()


        class Point3D(Point):
            pass
        """
    ),
    "shapes/line.py": textwrap.dedent(
        """\
        from .point import Point3D


        def length(start, end):
            start = Point3D()
            return Point3D.distance(start, end), start.args()
        """
    ),
}


def _called(graph, caller):
    return {
        graph.graph.vs[edge.target]["unified_name"]
        for edge in graph.graph.es
        if edge["type"] == "reference"
        and graph.graph.vs[edge.source]["unified_name"] == caller
    }


def test_a_rebuilt_package_keeps_the_aliases_of_its_other_modules(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("CODENIB_PYTHON_GRAPH_PROVIDER", "pyrefly")
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _commit(repo, SHAPES, "base")
    graph = _build(repo, tmp_path / "base")
    table = tmp_path / "base" / SYMBOL_TABLE_NAME
    inherited = {
        "shapes/point.py:Point.distance()",
        "shapes/entity.py:Entity.args()",
    }
    assert inherited <= _called(graph, "shapes/line.py:length()")

    # The package's own file and the caller change; ``shapes/point.py``, which
    # imports the base class, does not.
    edited = {
        "shapes/__init__.py": SHAPES["shapes/__init__.py"] + "VERSION = 1\n",
        "shapes/line.py": SHAPES["shapes/line.py"] + "\n\nUNIT = 1\n",
    }
    _commit(repo, edited, "edit")
    changed = detect_changed_files(str(repo), "HEAD~1", "HEAD", extensions={".py"})
    before = read_symbol_table(table)["aliases"]
    rebuild_changed_files(graph, repo, changed, symbol_table=table)
    fresh = _build(repo, tmp_path / "fresh")

    assert inherited <= _called(graph, "shapes/line.py:length()")
    assert read_symbol_table(table)["aliases"] == before
    result = FactProjectionVerifier().verify(
        index_type="symbol_graph", patched=graph, fresh=fresh
    )
    assert result.verified, result.details
