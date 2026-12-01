# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Sections of the repository's documents as D# evidence for the page writer."""

from __future__ import annotations

import json
from types import SimpleNamespace

import codenib.wiki.agent_wiki as agent_wiki_module
from codenib.annotations.prompt import cited_code
from codenib.wiki.agent_wiki import AgentWiki
from codenib.wiki.evidence import EvidenceItem, grounding_report

ROUTER = (
    "class Router:\n"
    "    def dispatch(self, repository_request):\n"
    "        return handle(repository_request)"
)
GUIDE = (
    "# Guide\n"
    "\n"
    "## Routing\n"
    "\n"
    "Every request goes through `Router.dispatch` so that one place decides\n"
    "where repository requests are handled.\n"
    "\n"
    "```python\n"
    "router.dispatch(request)\n"
    "```\n"
    "\n"
    "## Unrelated\n"
    "\n"
    "Release notes live elsewhere.\n"
)


def _grounding():
    link = {
        "kind": "symbol",
        "file": "src/core.py",
        "start_line": 2,
        "end_line": 3,
        "symbol": "Router.dispatch",
    }
    return {
        "sections": [
            {"id": "guide", "title": "Guide", "start_line": 1, "end_line": 2},
            {
                "id": "routing",
                "title": "Routing",
                "start_line": 3,
                "end_line": 11,
                "links": [link],
            },
            {"id": "unrelated", "title": "Unrelated", "start_line": 12, "end_line": 14},
        ]
    }


DOCS = [
    (
        {"id": "doc--docs-guide", "title": "Guide", "path": "docs/guide.md"},
        GUIDE,
        _grounding(),
    )
]


class _VectorStore:
    def __init__(self, nodes):
        self.nodes = nodes

    def search_with_content(self, query, top_k):
        return self.nodes[:top_k]


class _LLM:
    cache_identity = "fake"

    def __init__(self, plan):
        self.plan = plan
        self.prompts = []

    def complete(self, messages, **_kwargs):
        self.prompts.append(messages[0]["content"])
        return json.dumps(self.plan)


PLAN = {
    "thesis": {
        "statement": "The `Router` owns repository request dispatch",
        "evidence": ["E1", "D1"],
    },
    "sections": [
        {
            "title": "Flow",
            "claims": [
                {
                    "role": "responsibility",
                    "statement": (
                        "`dispatch` invokes `handle` for source-backed "
                        "repository requests"
                    ),
                    "evidence": ["E1", "D1"],
                }
            ],
        }
    ],
}


def _wiki(tmp_path, monkeypatch, *, doc_evidence: bool):
    report = agent_wiki_module._page_quality_report
    monkeypatch.setattr(
        agent_wiki_module,
        "_page_quality_report",
        lambda markdown, plan, **options: report(
            markdown, plan, **{**options, "require_readability": False}
        ),
    )
    node = {
        "file": "src/core.py",
        "node_name": "Router",
        "type": "class",
        "start_line": 0,
        "end_line": 6,
        "content": ROUTER,
    }
    bundle = SimpleNamespace(
        entry=SimpleNamespace(
            repo="owner/repo",
            repo_dir=str(tmp_path),
            instance_id="owner__repo-1",
            commit_short="abc123",
            language="python",
        ),
        vector_store=_VectorStore([node]),
        bm25=None,
        manifest=SimpleNamespace(languages=["python"], indexes={}),
        code_graph=lambda: None,
    )
    llm = _LLM(PLAN)
    wiki = AgentWiki(
        bundle, "fake-model", llm=llm, doc_evidence=doc_evidence, repo_docs=lambda: DOCS
    )
    meta = {
        "id": "routing",
        "title": "Request Routing",
        "summary": "How requests move through the repository",
        "keywords": ["dispatch"],
        "files": ["src/core.py"],
    }
    wiki._outline = {"pages": [meta]}
    return wiki, llm, meta


def test_a_page_may_cite_the_document_section_about_its_code(
    tmp_path, monkeypatch
) -> None:
    wiki, llm, meta = _wiki(tmp_path, monkeypatch, doc_evidence=True)

    page = wiki._generate_page(meta)

    prompt = llm.prompts[0]
    assert "Items labelled [D#] are sections of this repository's own" in prompt
    assert "[D1] `Guide § Routing`" in prompt
    assert "Source: `docs/guide.md:3-11` | kind: document" in prompt
    assert "~~~python" in prompt and "Release notes" not in prompt
    assert "disagree" in prompt

    items = page["evidence"]["items"]
    assert [item["id"] for item in items] == ["E1", "D1"]
    document = page["citations"][1]
    assert (document["file"], document["start_line"], document["end_line"]) == (
        "docs/guide.md",
        3,
        11,
    )
    assert document["type"] == "document"
    assert "[D1](#evidence-D1)" in page["markdown"]
    assert page["grounding"]["unknown_citations"] == []
    assert page["generation"]["documents"] == ["D1"]
    assert cited_code(page, page["markdown"])[-1]["file"] == "docs/guide.md"


def test_without_the_flag_the_writer_sees_no_documents(tmp_path, monkeypatch) -> None:
    wiki, llm, meta = _wiki(tmp_path, monkeypatch, doc_evidence=False)

    page = wiki._generate_page(meta)

    assert "[D1]" not in llm.prompts[0] and "[D#]" not in llm.prompts[0]
    assert [item["id"] for item in page["evidence"]["items"]] == ["E1"]
    assert "documents" not in page["generation"]
    assert not wiki._cache_identity("page_x").endswith("/doc-evidence-v1")


def test_doc_evidence_keys_its_own_cache_entries(tmp_path, monkeypatch) -> None:
    off, _, _ = _wiki(tmp_path, monkeypatch, doc_evidence=False)
    on, _, _ = _wiki(tmp_path, monkeypatch, doc_evidence=True)

    assert on._cache_identity("page_x") != off._cache_identity("page_x")


def test_a_document_already_cited_as_code_evidence_is_not_repeated(
    tmp_path, monkeypatch
) -> None:
    wiki, _, _ = _wiki(tmp_path, monkeypatch, doc_evidence=True)
    evidence = [
        EvidenceItem("E1", "docs/guide.md", 1, 14, "guide", "document", GUIDE),
        EvidenceItem("E2", "src/core.py", 1, 3, "Router", "class", ROUTER),
    ]

    assert wiki._document_evidence(evidence) == []


def test_grounding_counts_a_document_marker_as_a_citation() -> None:
    evidence = [
        EvidenceItem("E1", "src/core.py", 1, 3, "Router", "class", ROUTER),
        EvidenceItem("D1", "docs/guide.md", 3, 11, "Guide § Routing", "document", "x"),
    ]
    markdown = (
        "Every repository request reaches the dispatcher before a handler "
        "takes it over. [E1] [D1]"
    )

    report = grounding_report(markdown, evidence, [])

    assert report["unknown_citations"] == []
    assert report["citation_coverage"] == 1.0
    assert report["cited_evidence"] == 2
