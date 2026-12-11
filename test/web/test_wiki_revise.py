# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A comment can ask the agent for a better paragraph, reviewed before saving."""

from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.web import annotations as routes
from codenib.web import app as web_app
from codenib.web import wiki_revise

TOKEN = "revise-session-key"
MARKDOWN = (
    "# Sending\n\n"
    "Sessions send requests. [E1](#evidence-E1)\n\n"
    "The adapter is chosen by prefix and does the work. [E1](#evidence-E1)\n"
)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    path = tmp_path / "repo"
    path.mkdir()
    git = ["git", "-C", str(path), "-c", "maintenance.auto=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    (path / "session.py").write_text("def get_adapter(url):\n    return pick(url)\n")
    page = {
        "id": "sending",
        "title": "Sending",
        "markdown": MARKDOWN,
        "evidence": {
            "items": [
                {"id": "E1", "file": "session.py", "start_line": 1, "end_line": 2}
            ]
        },
    }
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (path, "t/x"),
            page=lambda repo_id, page_id: page if page_id == "sending" else None,
            pages=lambda repo_id: [page],
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    return path


@pytest.fixture
def client(repo: Path) -> TestClient:
    return TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> list:
    prompts: list = []

    def complete(agent_id: str, prompt: str) -> dict:
        prompts.append(prompt)
        return {
            "replacement": (
                "`get_adapter()` picks the adapter whose prefix matches the URL."
                " [E1](#evidence-E1)"
            ),
            "summary": "Named the function and what it matches on.",
        }

    monkeypatch.setattr(wiki_revise, "_complete", complete)
    return prompts


def _wait(client: TestClient, revision_id: str) -> dict:
    deadline = time.time() + 10
    while time.time() < deadline:
        found = client.get("/api/repos/x/revisions").json()["revisions"]
        mine = next(p for p in found if p["id"] == revision_id)
        if mine["status"] != "working":
            return mine
        time.sleep(0.05)
    raise AssertionError("the proposal never finished")


def test_a_comment_proposes_a_paragraph_that_is_saved_only_when_accepted(
    client: TestClient, agent: list, repo: Path
) -> None:
    started = client.post(
        "/api/repos/x/revisions",
        json={
            "page": "sending",
            "quote": "chosen by prefix",
            "comment": "Which function?",
        },
    )
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "working"
    assert started.json()["original"].startswith("The adapter is chosen by prefix")

    ready = _wait(client, started.json()["id"])
    assert ready["status"] == "needs_review"
    assert "get_adapter()" in ready["replacement"]
    # The agent saw the paragraph, the comment and the cited code.
    assert "Which function?" in agent[0] and "def get_adapter(url):" in agent[0]
    # Nothing changes before the person accepts.
    assert not (repo / ".codenib" / "wiki" / "sending.md").exists()

    applied = client.post(f"/api/repos/x/revisions/{ready['id']}/accept")
    assert applied.status_code == 200, applied.text
    assert applied.json()["status"] == "applied"
    saved = (repo / ".codenib" / "wiki" / "sending.md").read_text()
    assert "picks the adapter whose prefix matches" in saved
    assert "Sessions send requests." in saved
    assert "chosen by prefix" not in saved


def test_a_rejected_proposal_changes_nothing(
    client: TestClient, agent: list, repo: Path
) -> None:
    started = client.post(
        "/api/repos/x/revisions",
        json={"page": "sending", "quote": "Sessions send", "comment": "Say more"},
    ).json()
    _wait(client, started["id"])
    rejected = client.post(f"/api/repos/x/revisions/{started['id']}/reject").json()
    assert rejected["status"] == "rejected"
    assert not (repo / ".codenib" / "wiki" / "sending.md").exists()
    again = client.post(f"/api/repos/x/revisions/{started['id']}/accept")
    assert again.status_code == 409


def test_words_no_longer_on_the_page_are_refused(
    client: TestClient, agent: list
) -> None:
    response = client.post(
        "/api/repos/x/revisions",
        json={"page": "sending", "quote": "not on the page", "comment": "?"},
    )
    assert response.status_code == 409
    assert agent == []


def test_it_needs_the_session_key(repo: Path, agent: list) -> None:
    bare = TestClient(web_app.app, base_url="http://127.0.0.1:8000")
    response = bare.post(
        "/api/repos/x/revisions",
        json={"page": "sending", "quote": "Sessions send", "comment": "?"},
    )
    assert response.status_code == 403
    assert agent == []


def test_finds_the_paragraph_through_markup() -> None:
    assert (
        wiki_revise.paragraph_with(MARKDOWN, "the adapter is CHOSEN by prefix")
        == "The adapter is chosen by prefix and does the work. [E1](#evidence-E1)"
    )
    assert wiki_revise.paragraph_with(MARKDOWN, "missing words") is None


README = (
    "# Agents\n\n"
    "## Layout\n\n"
    "```text\n"
    "agent/\n"
    "  errors.py       typed errors\n"
    "\n"
    "  ext/\n"
    "    agents/       subagents, swarms, handoffs, teams\n"
    "```\n\n"
    "Each layer imports only from the layers before it, and "
    "[test_layers.py](tests/test_layers.py) checks this.\n\n"
    "- Run `uv run pytest`.\n"
    "- Tests need *no* key.\n"
)


def _window_plain(block: str) -> str:
    """The quote the window sends for a whole block (WikiView's plain())."""

    text = re.sub(r"(?m)^```.*$", "", block)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^#+\s*", "", text)
    text = re.sub(r"(?m)^\s*([-*+]|\d+\.)\s+", "", text)
    text = re.sub(r"[`*_|>]", "", text)
    return re.sub(r"\s+", " ", text).strip()[:300]


@pytest.mark.parametrize(
    "quote, starts",
    [
        # Words selected in a fenced code block, with or without line breaks.
        ("subagents, swarms, handoffs, teams", "```text\nagent/"),
        ("typed errors ext/ agents/", "```text\nagent/"),
        ("typed errorsext/", "```text\nagent/"),
        # A selection keeps the underscore the page's Markdown has in a link.
        ("and test_layers.py checks this", "Each layer"),
        # The window's own quote of a whole block drops list markers.
        (_window_plain(README.split("\n\n")[-1]), "- Run"),
        (_window_plain("```text\nagent/\n  errors.py       typed errors"), "```text"),
    ],
)
def test_finds_the_block_a_reader_quoted(quote: str, starts: str) -> None:
    found = wiki_revise.paragraph_with(README, quote)
    assert found is not None and found.startswith(starts)
    # Accepting replaces exactly this text in the page.
    assert found in README
    if found.startswith("```"):
        assert found.endswith("```") and "\n\n" in found


def test_word_breaks_pick_the_quoted_paragraph_first() -> None:
    markdown = "Use async functions for I/O.\n\nA sync function blocks the caller.\n"
    assert (
        wiki_revise.paragraph_with(markdown, "A sync function")
        == "A sync function blocks the caller."
    )


def test_a_code_block_proposal_asks_for_a_code_block(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    prompts: list = []

    def complete(agent: str, prompt: str) -> dict:
        prompts.append(prompt)
        return {"replacement": "```text\nmulti_agents/\n```", "summary": "Renamed"}

    monkeypatch.setattr(wiki_revise, "_complete", complete)
    monkeypatch.setattr(wiki_revise, "_save", lambda repo, proposal: None)
    original = wiki_revise.paragraph_with(README, "swarms, handoffs")
    wiki_revise._work(
        tmp_path,
        {"title": "README", "markdown": README},
        {
            "page": "doc--readme",
            "original": original,
            "quote": "swarms",
            "comment": "?",
            "agent": "claude-code",
        },
    )
    assert "fences included" in prompts[0]


def test_a_paragraph_without_citations_gets_the_pages_code(repo: Path) -> None:
    page = {
        "evidence": {
            "items": [
                {"id": "E1", "file": "session.py", "start_line": 1, "end_line": 2}
            ]
        }
    }
    code = wiki_revise._cited_code(repo, page, "Sessions send requests.")
    assert "def get_adapter(url):" in code
    bare = {"citations": [{"file": "session.py", "start_line": 1, "end_line": 1}]}
    assert "def get_adapter(url):" in wiki_revise._cited_code(
        repo, bare, "No cites here."
    )


SECTIONS = (
    "# Overview\n\nWhat it is.\n\n"
    "## From `parse()` to `connect()`\n\n"
    "1. **`parse()`** reads the date.\n2. **`run()`** loads sources.\n\n"
    "```python\n# not a heading\nrun()\n```\n\n"
    "### A detail\n\nStill inside.\n\n"
    "## Next part\n\nOutside.\n"
)


def test_a_comment_on_a_heading_takes_its_whole_section() -> None:
    section = wiki_revise.paragraph_with(SECTIONS, "From parse() to connect()")

    assert section is not None
    assert section.startswith("## From `parse()` to `connect()`")
    assert "2. **`run()`** loads sources." in section
    assert "# not a heading" in section and "Still inside." in section
    assert "Next part" not in section and "Outside." not in section
    # Accepting replaces it as one piece of the page.
    assert SECTIONS.count(section) == 1


def test_the_rewriter_is_told_the_wikis_other_pages(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen = {}

    def complete(agent, prompt):
        seen["prompt"] = prompt
        return {"replacement": "New.", "summary": "s"}

    monkeypatch.setattr(wiki_revise, "_complete", complete)
    proposal = {
        "id": "a" * 20,
        "page": "sending",
        "original": "Old.",
        "quote": "Old",
        "comment": "Link the adapters page.",
        "agent": "claude-code",
    }
    pages = [
        {"id": "sending", "title": "Sending"},
        {"id": "adapters", "title": "Adapters"},
    ]

    wiki_revise._work(repo, {"title": "Sending"}, proposal, pages)

    assert "- [Adapters](?p=adapters)" in seen["prompt"]
    assert "(?p=sending)" not in seen["prompt"]
