# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A local Wiki lists and serves the repository's own documents."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

import codenib.web.app as web_app


@pytest.fixture()
def client(monkeypatch, tmp_path):
    (tmp_path / "README.md").write_text("# Widget\n\nHello.\n")
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="acme/widget", repo_dir=str(tmp_path))
    )

    class Registry:
        @contextmanager
        def pin(self, repo_id):
            yield bundle if repo_id == "widget" else None

    builder = SimpleNamespace(
        page_tree=lambda: [{"id": "overview", "title": "Overview", "children": []}],
        page=lambda page_id: None,
    )
    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(web_app, "_wiki", lambda repo_id, bundle=None: builder)
    return TestClient(web_app.app)


@pytest.mark.parametrize("enabled", [True, False])
def test_documents_only_on_a_local_wiki(client, monkeypatch, enabled):
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: enabled)
    tree = client.get("/api/repos/widget/wiki").json()
    page = client.get("/api/repos/widget/wiki/doc--readme")
    if enabled:
        assert tree["docs"] == [
            {
                "id": "doc--readme",
                "title": "Widget",
                "path": "README.md",
                "source": "repository",
                "area": None,
                "pages": [],
            }
        ]
        assert tree["pages"][0]["docs"] == []
        assert tree["coverage"]["undocumented_areas"] == []
        assert page.status_code == 200
        assert page.json()["generation"]["mode"] == "document"
        assert page.json()["markdown"].startswith("# Widget")
    else:
        assert "docs" not in tree
        assert page.status_code == 404


@pytest.fixture()
def grounded_client(monkeypatch, tmp_path):
    (tmp_path / "widget").mkdir()
    (tmp_path / "widget" / "core.py").write_text("def serve():\n    pass\n")
    (tmp_path / "README.md").write_text(
        "# Widget\n\nStart at `widget/core.py`.\n\n## Old\n\nSee `widget/gone.py`.\n"
    )
    bundle = SimpleNamespace(
        entry=SimpleNamespace(repo="acme/widget", repo_dir=str(tmp_path))
    )

    class Registry:
        @contextmanager
        def pin(self, repo_id):
            yield bundle if repo_id == "widget" else None

    builder = SimpleNamespace(page_tree=lambda: [], page=lambda page_id: None)
    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(web_app, "_wiki", lambda repo_id, bundle=None: builder)
    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: True)
    return TestClient(web_app.app)


def test_a_document_page_links_its_sections_to_code(grounded_client):
    page = grounded_client.get("/api/repos/widget/wiki/doc--readme").json()

    own, *links = page["citations"]
    assert own["file"] == "README.md" and own["type"] == "document"
    assert [(c["file"], c["start_line"], c["end_line"], c["type"]) for c in links] == [
        ("widget/core.py", 1, 2, "doc_link")
    ]
    assert [
        (b["kind"], b["text"], b["doc_line"]) for b in page["doc_health"]["broken"]
    ] == [("path", "widget/gone.py", 7)]


def test_docs_health_lists_each_document(grounded_client, monkeypatch):
    health = grounded_client.get("/api/repos/widget/docs/health").json()

    assert health["available"] is True and health["broken"] == 1
    (readme,) = health["docs"]
    assert readme["id"] == "doc--readme" and readme["links"] == 1
    assert readme["broken"][0]["anchor"]["path"] == "README.md"
    assert [s["title"] for s in readme["sections"]] == ["Widget", "Old"]

    monkeypatch.setattr(web_app, "_repo_docs_enabled", lambda: False)
    assert grounded_client.get("/api/repos/widget/docs/health").status_code == 404


def test_agent_conventions_are_served_apart_from_pages(grounded_client, tmp_path):
    (tmp_path / "AGENTS.md").write_text("# Rules\n\nRun the tests.\n")

    found = grounded_client.get("/api/repos/widget/docs/conventions").json()
    tree = grounded_client.get("/api/repos/widget/wiki").json()

    assert [(c["path"], c["scope"]) for c in found["conventions"]] == [
        ("AGENTS.md", "")
    ]
    assert found["conventions"][0]["markdown"].startswith("# Rules")
    assert "AGENTS.md" not in [doc["path"] for doc in tree["docs"]]


def test_a_configured_github_wiki_clone_adds_its_pages(
    grounded_client, monkeypatch, tmp_path
):
    clone = tmp_path / "wiki-clone"
    clone.mkdir()
    (clone / "Home.md").write_text("# Home\n\nSee `widget/core.py`.\n")
    config = SimpleNamespace(
        github_wiki=False,
        github_wiki_path=str(clone),
        data_dir=str(tmp_path),
        # The app reads these at its first request, which may be this one.
        cors_origins=[],
    )
    monkeypatch.setattr(web_app, "load_config", lambda *args, **kwargs: config)
    monkeypatch.setattr(web_app, "_github_wikis", {})

    tree = grounded_client.get("/api/repos/widget/wiki").json()
    page = grounded_client.get("/api/repos/widget/wiki/doc--wiki--home").json()

    wiki = [doc for doc in tree["docs"] if doc["source"] == "github_wiki"]
    assert [(doc["id"], doc["path"]) for doc in wiki] == [
        ("doc--wiki--home", "Home.md")
    ]
    assert page["generation"]["source"] == "github_wiki"
    assert [c["file"] for c in page["citations"]] == ["Home.md", "widget/core.py"]


def test_the_page_tree_never_waits_for_a_first_graph_load(grounded_client, monkeypatch):
    calls = []
    bundle = web_app.app.state.registry.pin
    with bundle("widget") as pinned:
        pinned.code_graph = lambda: calls.append("load")
        pinned.loaded_code_graph = lambda: None
    web_app._doc_placement_cache.clear()

    grounded_client.get("/api/repos/widget/wiki")
    assert calls == []
    grounded_client.get("/api/repos/widget/wiki/doc--readme")
    assert calls == ["load"]
