# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A repository's documents linked to its code, and their certain breakage."""

from __future__ import annotations

from pathlib import Path

from codenib.wiki.doc_grounding import (
    DOC_LINK_TYPE,
    DocGrounder,
    read_repository_file,
    repository_file_exists,
    split_sections,
    walk_files,
)
from codenib.wiki.repo_docs import doc_page


class _Symbols:
    """The two calls the grounder makes of the Wiki's symbol index."""

    def __init__(self, entries):
        self.entries = entries
        self.calls = 0

    def definitions(self, name):
        self.calls += 1
        name = name.removesuffix("()")
        return [
            entry
            for entry in self.entries
            if entry["name"].removesuffix("()") == name
            or entry["name"].removesuffix("()").rsplit(".", 1)[-1] == name
        ]


def _write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return root


_SOURCE = {
    "widget/__init__.py": "from .core import Router, serve\n",
    "widget/core.py": (
        "class Router:\n"
        "    def dispatch(self, request):\n"
        "        return handle(request)\n"
        "\n\n"
        "def handle(request):\n"
        "    return request\n"
        "\n\n"
        "def serve(port=8000):\n"
        "    return Router()\n"
    ),
    "widget/cli.py": "def main():\n    pass\n\n\ndef run():\n    pass\n",
    "widget/dynamic.py": "def __getattr__(name):\n    return name\n",
    "tests/test_core.py": "class TestRouter:\n    def test_dispatch(self):\n        pass\n",
}

_GUIDE = """\
# Guide

Start with `widget/core.py`, the `Router` class and [the CLI](../widget/cli.py#L5).

## Usage

```python
from widget.core import Router, missing_thing
import widget.cli
widget.core.serve(8080)
```

```bash
widget run --port 1
python -m widget.cli
```

Run `tests/test_core.py::TestRouter::test_dispatch`.

## Broken

The old file `widget/old.py` and [gone](../widget/gone.py) are gone.
Call `widget.core.vanished()` and run `tests/test_core.py::TestRouter::test_gone`.
"""

_NOT_BROKEN = """\
# Elsewhere

Names of other projects: `json.loads`, `os.path.join`, `Session`.
Placeholders and built files: `path/to/your_file.py`, `build/lib/widget/x.py`,
`docs/_build/html/index.md`, `src/{name}.py`, `vendor/other/x.py`.
A variable that shares a package's name: `widget.later()`.
A module that makes its names at run time: `widget.dynamic.anything`.
Another project's module that a nested file shares a name with:
`python -m engine.launch_server`.
Pages the site generator writes: [API](reference/widget.md), [nav](nav-only.md).
Links that are not files: [site](https://example.com/x.py), [top](#elsewhere),
[folder](../widget/), [root](/abs/x.py).

```text
widget/missing_in_output.txt
```
"""


def _grounder(root: Path, **kwargs) -> DocGrounder:
    return DocGrounder(
        walk_files(root),
        read_file=read_repository_file(root),
        file_exists=repository_file_exists(root),
        programs={"widget": "widget/cli.py"},
        **kwargs,
    )


def test_sections_follow_headings_and_ignore_fenced_ones() -> None:
    text = (
        "Intro line\n"
        "\n"
        "# Title\n"
        "\n"
        "```python\n"
        "# not a heading\n"
        "```\n"
        "Setext Heading\n"
        "--------------\n"
        "body\n"
        "## Title\n"
        "last\n"
    )

    sections = split_sections(text)

    assert [(s.id, s.title, s.level, s.start_line, s.end_line) for s in sections] == [
        ("top", "", 0, 1, 2),
        ("title", "Title", 1, 3, 7),
        ("setext-heading", "Setext Heading", 2, 8, 10),
        ("title-1", "Title", 2, 11, 12),
    ]


def test_front_matter_is_not_a_section_heading() -> None:
    text = "---\ntitle: x\n---\n# Real\nbody\n"
    assert [s.title for s in split_sections(text)] == ["Real"]


def test_sections_link_files_symbols_and_commands(tmp_path: Path) -> None:
    root = _write(tmp_path, {**_SOURCE, "docs/guide.md": _GUIDE})
    symbols = _Symbols(
        [
            {
                "name": "Router",
                "kind": "class",
                "file": "widget/core.py",
                "line": 1,
                "end_line": 3,
            },
        ]
    )
    grounded = _grounder(root, symbols=symbols).ground(
        "docs/guide.md", _GUIDE, doc_id="doc--docs-guide"
    )

    guide, usage, broken = grounded["sections"]
    assert (guide["title"], guide["start_line"], guide["end_line"]) == ("Guide", 1, 4)
    assert {
        (link["kind"], link["file"], link["start_line"]) for link in guide["links"]
    } == {
        ("file", "widget/core.py", 1),
        ("symbol", "widget/core.py", 1),
        ("file", "widget/cli.py", 5),
    }
    usage_links = {
        (link["kind"], link["text"], link["file"], link.get("symbol"))
        for link in usage["links"]
    }
    assert ("file", "widget.cli", "widget/cli.py", None) in usage_links
    assert ("symbol", "widget.core.Router", "widget/core.py", "Router") in usage_links
    assert ("symbol", "widget.core.serve", "widget/core.py", "serve") in usage_links
    assert ("command", "widget run", "widget/cli.py", "run") in usage_links
    assert (
        "symbol",
        "tests/test_core.py::TestRouter::test_dispatch",
        "tests/test_core.py",
        "test_dispatch",
    ) in usage_links
    assert all(link["doc_line"] >= usage["start_line"] for link in usage["links"])

    assert [(b["kind"], b["text"]) for b in usage["broken"]] == [
        ("member", "widget.core.missing_thing")
    ]
    assert {(b["kind"], b["text"]) for b in broken["broken"]} == {
        ("link", "../widget/gone.py"),
        ("path", "widget/old.py"),
        ("member", "widget.core.vanished"),
        ("member", "tests/test_core.py::TestRouter::test_gone"),
    }
    gone = next(b for b in broken["broken"] if b["kind"] == "path")
    assert gone["request"] == (
        "Fix the reference to `widget/old.py` in this section: "
        "no file widget/old.py in the repository."
    )
    assert gone["anchor"] == {
        "page": "doc--docs-guide",
        "section": "Broken",
        "quote": "The old file `widget/old.py` and [gone](../widget/gone.py) are gone.",
        "path": "docs/guide.md",
        "start_line": 22,
        "end_line": 22,
    }
    assert grounded["broken_count"] == 5


def test_only_certain_breakage_is_reported(tmp_path: Path) -> None:
    root = _write(
        tmp_path,
        {
            **_SOURCE,
            "widget/server/__init__.py": "",
            "widget/server/engine.py": "def start():\n    pass\n",
            "docs/elsewhere.md": _NOT_BROKEN,
            "docs/index.md": "# Home\n",
        },
    )
    grounder = _grounder(
        root, nav_paths={"docs/nav-only.md"}, generated_docs="docs/reference"
    )

    grounded = grounder.ground("docs/elsewhere.md", _NOT_BROKEN)

    assert grounded["broken_count"] == 0, grounded["sections"]


def test_without_a_symbol_index_names_stay_unlinked(tmp_path: Path) -> None:
    root = _write(tmp_path, dict(_SOURCE))
    text = "# X\n\nThe `Router` and `handle` and `widget/core.py`.\n"

    grounded = _grounder(root).ground("README.md", text)

    links = grounded["sections"][0]["links"]
    assert [(link["kind"], link["file"]) for link in links] == [
        ("file", "widget/core.py")
    ]


def test_a_name_defined_in_many_files_is_not_linked(tmp_path: Path) -> None:
    root = _write(tmp_path, dict(_SOURCE))
    symbols = _Symbols(
        [
            {"name": "run", "file": "widget/cli.py", "line": 5, "end_line": 6},
            {"name": "run", "file": "widget/core.py", "line": 9, "end_line": 10},
        ]
    )

    grounded = _grounder(root, symbols=symbols).ground("README.md", "Use `run`.\n")

    assert grounded["link_count"] == 0


def test_results_are_cached_by_content(tmp_path: Path) -> None:
    root = _write(tmp_path, dict(_SOURCE))
    symbols = _Symbols([])
    grounder = _grounder(root, symbols=symbols)

    first = grounder.ground("README.md", "Use `Router`.\n")
    calls = symbols.calls
    assert grounder.ground("README.md", "Use `Router`.\n") is first
    assert symbols.calls == calls
    assert grounder.ground("README.md", "Use `handle`.\n") is not first


def test_a_document_page_cites_the_code_it_links_to(tmp_path: Path) -> None:
    root = _write(tmp_path, {**_SOURCE, "docs/guide.md": _GUIDE})
    grounder = _grounder(root)

    page = doc_page(
        root,
        "doc--docs-guide",
        grounding=lambda doc, text: grounder.ground(doc.path, text, doc_id=doc.id),
    )

    assert page["citations"][0]["type"] == "document"
    links = page["citations"][1:]
    assert links and {c["type"] for c in links} == {DOC_LINK_TYPE}
    assert {"file": "widget/cli.py", "start_line": 5, "end_line": 5} in [
        {key: c[key] for key in ("file", "start_line", "end_line")} for c in links
    ]
    health = page["doc_health"]
    assert health["checked"] is True and health["links"] >= len(links)
    assert {item["kind"] for item in health["broken"]} == {"path", "link", "member"}
    assert [s["title"] for s in health["sections"]] == ["Guide", "Usage", "Broken"]
    assert "doc_health" not in doc_page(root, "doc--docs-guide")


def test_a_sample_module_in_tests_is_not_what_a_doc_names(tmp_path: Path) -> None:
    # Flask's deploying docs say ``hello.create_app`` about the reader's own
    # app; a test fixture named hello.py must not make it a broken reference.
    doc = "# Deploy\n\nRun `gunicorn 'hello:create_app()'`, which calls `hello.create_app`.\n"
    root = _write(
        tmp_path,
        {
            **_SOURCE,
            "tests/test_apps/helloworld/hello.py": "app = None\n",
            "docs/deploy.md": doc,
        },
    )

    grounded = _grounder(root).ground("docs/deploy.md", doc)

    assert grounded["broken_count"] == 0, grounded["sections"]


def test_a_design_doc_names_unbuilt_code_as_planned_not_broken(
    tmp_path: Path,
) -> None:
    from codenib.wiki.doc_grounding import doc_health, is_design_doc

    assert is_design_doc("docs/design/scanner.md")
    assert is_design_doc("specs/api.md") and is_design_doc("DESIGN.md")
    assert not is_design_doc("docs/guide.md") and not is_design_doc("design.py")

    root = _write(tmp_path, {**_SOURCE})
    design = (
        "# Resolver\n\n"
        "It lives in `linkrot/resolver.py`, beside `widget/core.py`.\n\n"
        "## Router\n\n"
        "`widget/core.py::Router.retry` retries.\n"
    )
    health = doc_health(
        _grounder(root).ground("docs/design/resolver.md", design, doc_id="d")
    )

    assert health["design"] is True and health["broken"] == []
    # Unbuilt even though its folder does not exist yet.
    planned = {item["text"]: item for item in health["planned"]}
    assert set(planned) == {"linkrot/resolver.py", "widget/core.py::Router.retry"}
    item = planned["linkrot/resolver.py"]
    assert item["reason"] == "not built yet" and item["section"] == "Resolver"
    assert item["request"].startswith("Build `linkrot/resolver.py`")
    assert item["anchor"]["page"] == "d" and item["doc_line"] == 3
    assert health["links"] == 1  # widget/core.py exists and is linked
    assert [s["planned"] for s in health["sections"]] == [1, 1]

    # The same words in an ordinary doc are breakage, and a missing folder
    # is not reported at all.
    guide = doc_health(_grounder(root).ground("docs/guide.md", design))
    assert guide["design"] is False and guide["planned"] == []
    assert [b["text"] for b in guide["broken"]] == ["widget/core.py::Router.retry"]


def test_a_link_to_a_missing_top_level_file_is_broken(tmp_path: Path) -> None:
    root = _write(tmp_path, {"README.md": "x", "pkg/a.py": ""})
    grounded = _grounder(root).ground(
        "README.md", "# Demo\n\nSee [the rules](CLAUDE.md) and [pkg](pkg/a.py).\n"
    )
    broken = [b["text"] for s in grounded["sections"] for b in s["broken"]]
    assert broken == ["CLAUDE.md"]
