# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The repository's documents as the skeleton the outline plans around."""

from __future__ import annotations

from types import SimpleNamespace

from codenib.wiki.agent_wiki import AgentWiki
from codenib.wiki.doc_grounding import doc_outline_context
from codenib.wiki.outline import generate_outline


def _doc(title, path, *files):
    links = [{"kind": "file", "file": file} for file in files]
    return (
        {"id": f"doc--{title.lower()}", "title": title, "path": path},
        f"# {title}\n",
        {"sections": [{"id": "s", "links": links, "broken": []}]},
    )


SOURCE = [
    "src/app/server.py",
    "src/app/routes.py",
    "src/store/db.py",
    "src/store/cache.py",
    "src/store/disk.py",
    "cli.py",
]


def test_outline_context_lists_documents_and_what_they_leave_out() -> None:
    docs = [
        _doc("Serving", "docs/serving.md", "src/app/server.py", "src/app/routes.py"),
        _doc("README", "README.md", "README.md", "cli.py"),
        _doc("Changelog", "CHANGELOG.md"),
    ]

    assert doc_outline_context(docs, SOURCE) == (
        "- Serving (docs/serving.md): src/app\n"
        "- README (README.md): cli.py\n"
        "- Changelog (CHANGELOG.md): no code links\n"
        "Areas the documents link to: cli.py, src/app\n"
        "Areas no document links to: src/store (3 files)"
    )
    assert doc_outline_context([], SOURCE) == ""


def _bundle(tmp_path):
    return SimpleNamespace(
        entry=SimpleNamespace(
            repo="owner/repo",
            repo_dir=str(tmp_path),
            instance_id="owner__repo",
            language="python",
            commit_short="abc123",
        ),
        manifest=SimpleNamespace(languages=["python"], indexes={}, file_count=0),
        vector_store=None,
        bm25=SimpleNamespace(documents=[]),
    )


class _CapturingLLM:
    cache_identity = "fake"

    def __init__(self):
        self.prompts = []

    def complete(self, messages, **_kwargs):
        self.prompts.append(messages[0]["content"])
        raise RuntimeError("stop after the prompt")


def test_outline_prompt_names_the_documents_only_when_given(tmp_path) -> None:
    llm = _CapturingLLM()
    generate_outline(_bundle(tmp_path), "fake", llm=llm)
    generate_outline(
        _bundle(tmp_path), "fake", llm=llm, docs_context="- Serving (docs/s.md): x"
    )

    plain, with_docs = llm.prompts
    assert "REPOSITORY DOCUMENTATION" not in plain
    assert "REPOSITORY DOCUMENTATION" in with_docs
    assert "- Serving (docs/s.md): x" in with_docs
    assert with_docs.startswith(plain.rstrip())


def test_agent_wiki_passes_documents_to_the_outline_behind_its_flag(
    tmp_path, monkeypatch
) -> None:
    seen = []

    def fake_outline(bundle, model, llm=None, **options):
        seen.append(options)
        return {"pages": [], "error": "stub"}

    monkeypatch.setattr("codenib.wiki.agent_wiki.generate_outline", fake_outline)
    docs = [_doc("Serving", "docs/serving.md", "src/app/server.py")]
    bundle = _bundle(tmp_path)
    bundle.source_reader = SimpleNamespace(file_paths=frozenset(SOURCE))

    off = AgentWiki(bundle, "fake", llm=_CapturingLLM(), repo_docs=lambda: docs)
    on = AgentWiki(
        bundle, "fake", llm=_CapturingLLM(), doc_outline=True, repo_docs=lambda: docs
    )
    off.outline()
    on.outline()

    assert seen[0] == {}
    assert seen[1]["docs_context"].startswith("- Serving (docs/serving.md): src/app")
    assert "src/store (3 files)" in seen[1]["docs_context"]
    assert off._cache_identity("outline") != on._cache_identity("outline")
    assert on._cache_identity("outline").endswith("/doc-outline-v1")
