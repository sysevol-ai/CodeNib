# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Repository documents placed among the generated pages, and what none covers."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.web.doc_coverage import annotate_tree, doc_coverage

TREE = [
    {"id": "overview", "title": "Overview", "children": []},
    {
        "id": "routing",
        "title": "Routing",
        "children": [{"id": "dispatch", "title": "Dispatch", "children": []}],
    },
    {"id": "storage", "title": "Storage", "children": []},
]
PAGES = [
    {"id": "overview", "citations": [{"file": "src/router.py"}, {"file": "README.md"}]},
    {
        "id": "routing",
        "citations": [{"file": "src/router.py", "start_line": 1, "end_line": 40}],
    },
    {
        "id": "dispatch",
        "citations": [
            {
                "file": "src/router.py",
                "start_line": 10,
                "end_line": 20,
                "node_name": "Router.dispatch",
            }
        ],
    },
    {
        "id": "storage",
        "citations": [
            {"file": "src/store.py", "start_line": 1, "end_line": 9},
            {"file": "src/disk.py", "start_line": 1, "end_line": 9},
        ],
    },
]


def _grounding(*links):
    return {"sections": [{"id": "s", "links": list(links), "broken": []}]}


def _symbol(file, start, end, symbol):
    return {
        "kind": "symbol",
        "file": file,
        "start_line": start,
        "end_line": end,
        "symbol": symbol,
    }


def test_a_document_belongs_to_the_area_its_links_reach() -> None:
    docs = [
        {"id": "doc--docs-routing", "path": "docs/routing.md"},
        {"id": "doc--readme", "path": "README.md"},
    ]
    groundings = {
        "doc--docs-routing": _grounding(
            _symbol("src/router.py", 12, 18, "Router.dispatch"),
            {"kind": "file", "file": "src/router.py", "start_line": 1, "end_line": 80},
            {"kind": "file", "file": "README.md", "start_line": 1, "end_line": 9},
        ),
        # One weak link to each of two areas: about the whole project.
        "doc--readme": _grounding(
            {"kind": "file", "file": "src/router.py"},
            {"kind": "file", "file": "src/store.py"},
        ),
    }

    placed = doc_coverage(docs, groundings, PAGES, TREE)

    assert placed["docs"]["doc--docs-routing"] == {
        "area": "routing",
        "pages": ["routing", "dispatch"],
    }
    assert placed["docs"]["doc--readme"] == {"area": None, "pages": []}
    assert placed["pages"] == {
        "routing": ["doc--docs-routing"],
        "dispatch": ["doc--docs-routing"],
    }
    coverage = placed["coverage"]
    assert [(a["id"], a["docs"], a["documented"]) for a in coverage["areas"]] == [
        ("routing", ["doc--docs-routing"], True),
        ("storage", [], False),
    ]
    assert coverage["undocumented_areas"] == ["storage"]
    assert coverage["files"] == {"cited": 3, "documented": 2}
    assert coverage["undocumented_files"] == ["src/disk.py"]


def test_a_page_lists_the_documents_most_about_it_first() -> None:
    # A guide that also covers storage comes first by file order, but the doc
    # that is only about dispatch is more about this page.
    docs = [
        {"id": "doc--guide", "path": "docs/guide.md"},
        {"id": "doc--dispatch", "path": "docs/dispatch.md"},
    ]
    groundings = {
        "doc--guide": _grounding(
            _symbol("src/router.py", 12, 18, "Router.dispatch"),
            _symbol("src/store.py", 2, 4, "Store"),
            _symbol("src/disk.py", 2, 4, "Disk"),
        ),
        "doc--dispatch": _grounding(
            _symbol("src/router.py", 12, 18, "Router.dispatch")
        ),
    }

    placed = doc_coverage(docs, groundings, PAGES, TREE)

    assert placed["pages"]["dispatch"] == ["doc--dispatch", "doc--guide"]


def test_annotated_tree_lists_related_documents_on_every_page() -> None:
    tree = annotate_tree(TREE, {"dispatch": ["doc--a"]})

    assert tree[1]["docs"] == [] and tree[1]["children"][0]["docs"] == ["doc--a"]
    assert "docs" not in TREE[1]["children"][0]


def test_tree_places_documents_beside_pages(monkeypatch, tmp_path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "router.py").write_text("class Router:\n    pass\n" * 5)
    (tmp_path / "src" / "store.py").write_text("x = 1\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "routing.md").write_text(
        "# Routing\n\nSee `src/router.py` and [the router](../src/router.py).\n"
    )
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="acme/widget", repo_dir=str(tmp_path))
    )

    class Registry:
        @contextmanager
        def pin(self, repo_id):
            yield bundle

    written = {
        "routing": {
            "citations": [{"file": "src/router.py", "start_line": 1, "end_line": 10}]
        }
    }
    tree = [
        {"id": "overview", "title": "Overview", "children": []},
        {"id": "routing", "title": "Routing", "children": []},
        {"id": "storage", "title": "Storage", "children": []},
    ]
    builder = SimpleNamespace(
        page_tree=lambda: tree,
        cached_page_tree=lambda: tree,
        cached_page=written.get,
        page=written.get,
        cached_outline=lambda: {
            "pages": [
                {"id": "overview", "files": ["src/router.py"]},
                {"id": "routing", "files": ["src/router.py"]},
                {"id": "storage", "files": ["src/store.py"]},
            ]
        },
    )
    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(web_app, "_wiki", lambda repo_id, bundle=None: builder)
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: True)
    web_app._doc_placement_cache.clear()

    found = TestClient(web_app.app).get("/api/repos/widget/wiki").json()

    (doc,) = found["docs"]
    assert (doc["id"], doc["source"], doc["area"]) == (
        "doc--docs-routing",
        "repository",
        "routing",
    )
    assert [page["docs"] for page in found["pages"]] == [[], ["doc--docs-routing"], []]
    assert found["coverage"]["undocumented_areas"] == ["storage"]
    assert found["coverage"]["undocumented_files"] == ["src/store.py"]
