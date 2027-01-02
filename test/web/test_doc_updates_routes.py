# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The Inbox reads finished threads and writes the doc edits a person keeps."""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.annotations.model import AnnotationStore
from codenib.annotations.tasks import TaskStore
from codenib.web import annotations as routes
from codenib.web import app as web_app
from codenib.web import doc_updates as web_docs
from codenib.wiki import doc_updates as core
from codenib.wiki import trajectories

TOKEN = "doc-updates-session-key"
RULES = "# Rules\n\n- Run `make test` before you push.\n"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(
        ["git", "-C", str(path), "-c", "maintenance.auto=false", "init", "-q"],
        check=True,
    )
    (path / "CLAUDE.md").write_text(RULES)
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (path, "t/x"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [],
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    monkeypatch.setattr(core, "default_agent", lambda: "claude-code")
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

    def ask(agent_id, system, prompt, where):
        prompts.append(prompt)
        return {
            "updates": [
                {
                    "path": "CLAUDE.md",
                    "kind": "convention",
                    "why": "CI runs the same target.",
                    "evidence": "person: run make test first",
                    "old": "- Run `make test` before you push.",
                    "new": "- Run `make test` before you push; CI runs it too.",
                    "anchors": ["Makefile"],
                }
            ],
            "summary": "A rule about tests.",
        }

    monkeypatch.setattr(core, "ask_agent", ask)
    return prompts


def _session(repo: Path, name: str, ended: float, requests: int = 1) -> None:
    folder = (
        Path(os.environ["CLAUDE_CONFIG_DIR"])
        / "projects"
        / trajectories.claude_slug(repo.resolve())
    )
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ended))
    lines = [
        {
            "type": "user",
            "timestamp": stamp,
            "origin": {"kind": "human"},
            "message": {"content": f"request {n}: always run make test first"},
        }
        for n in range(requests)
    ]
    path = folder / f"{name}.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in lines))
    os.utime(path, (ended, ended))


def _settle(client: TestClient) -> dict:
    deadline = time.time() + 60
    while time.time() < deadline:
        body = client.get("/api/repos/r/doc-updates", params={"watch": 0}).json()
        if not any(p["status"] == "working" for p in body["proposals"]):
            return body
        time.sleep(0.02)
    raise AssertionError("the thread was never read")


def test_threads_that_ended_before_watching_began_wait_for_the_person(
    client: TestClient, repo: Path, agent: list
) -> None:
    _session(repo, "old", time.time() - 3 * 3600)
    body = client.get("/api/repos/r/doc-updates").json()
    assert body["watching"] is True
    assert body["proposals"] == []
    assert [t["state"] for t in body["threads"]] == ["new"]
    assert agent == []

    started = client.post(
        "/api/repos/r/doc-updates", json={"thread": "claude-code:old"}
    )
    assert started.status_code == 200
    body = _settle(client)
    [proposal] = body["proposals"]
    assert proposal["status"] == "needs_review"
    assert "always run make test first" in agent[0]

    accepted = client.post(
        f"/api/repos/r/doc-updates/{proposal['id']}/accept", json={"edits": [0]}
    )
    assert accepted.status_code == 200
    assert "CI runs it too" in (repo / "CLAUDE.md").read_text()
    assert _settle(client)["threads"][0]["state"] == "applied"


def test_a_quiet_session_is_read_on_its_own_once(
    client: TestClient, repo: Path, agent: list
) -> None:
    client.get("/api/repos/r/doc-updates")  # watching begins
    store = core.ProposalStore(repo)
    ledger = store.ledger()
    ledger["since"] = time.time() - 4 * 3600
    store.save_ledger(ledger)

    _session(repo, "busy", time.time())  # still going
    _session(repo, "quiet", time.time() - web_docs.IDLE_SECONDS - 60)
    client.get("/api/repos/r/doc-updates")
    body = _settle(client)
    assert [p["thread"]["key"] for p in body["proposals"]] == ["claude-code:quiet"]
    states = {t["key"]: t["state"] for t in body["threads"]}
    assert states == {"claude-code:busy": "new", "claude-code:quiet": "needs_review"}

    client.get("/api/repos/r/doc-updates")
    assert len(_settle(client)["proposals"]) == 1  # not read twice

    # It went on for two more requests and fell quiet again: read the rest.
    _session(repo, "quiet", time.time() - web_docs.IDLE_SECONDS - 30, requests=3)
    client.get("/api/repos/r/doc-updates")
    body = _settle(client)
    assert len(body["proposals"]) == 2
    assert body["proposals"][0]["thread"]["from_request"] == 1
    assert "Earlier requests in this thread (already read)" in agent[-1]


def test_watching_can_be_turned_off(
    client: TestClient, repo: Path, agent: list
) -> None:
    client.get("/api/repos/r/doc-updates")
    assert client.post("/api/repos/r/doc-updates/watch", json={"on": False}).json() == {
        "watching": False
    }
    store = core.ProposalStore(repo)
    ledger = store.ledger()
    ledger["since"] = 0
    store.save_ledger(ledger)
    _session(repo, "quiet", time.time() - web_docs.IDLE_SECONDS - 60)
    body = client.get("/api/repos/r/doc-updates").json()
    assert body["watching"] is False and body["proposals"] == []


def test_doc_updates_need_the_session_key(repo: Path) -> None:
    bare = TestClient(web_app.app, base_url="http://127.0.0.1:8000")
    assert bare.get("/api/repos/r/doc-updates").status_code == 403


def test_a_reader_finishing_during_a_poll_keeps_its_proposal(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = core.ProposalStore(repo)
    thread = trajectories.Thread(
        "claude-code", "s1", title="Push", turns=[trajectories.Turn("person", "x")]
    )
    key = str(repo.resolve())
    monkeypatch.setitem(web_docs._reading, key, thread.key)
    proposal = core.begin(store, thread, "claude-code")
    seen = store.list()  # a poll reads the proposals: still working

    # The reader finishes and lets go before the poll looks for it.
    core.finish(
        store, dict(proposal), thread, ask=lambda *a: {"updates": [], "summary": "-"}
    )
    web_docs._reading.pop(key)

    [kept] = web_docs._settle_interrupted(repo, store, seen)
    assert kept["status"] == "nothing"
    assert store.get(proposal["id"])["status"] == "nothing"

    # One with no reader at all was cut off by a restart.
    orphan = core.begin(store, thread, "claude-code")
    [failed, _] = web_docs._settle_interrupted(repo, store, store.list())
    assert failed["id"] == orphan["id"] and failed["status"] == "failed"
    assert store.get(orphan["id"])["status"] == "failed"


def test_a_failed_read_can_be_tried_again_from_where_it_began(
    client: TestClient, repo: Path, agent: list
) -> None:
    _session(repo, "s1", time.time() - 3600, requests=3)

    made = client.post(
        "/api/repos/r/doc-updates",
        json={"thread": "claude-code:s1", "from_request": 1},
    )

    assert made.status_code == 200, made.text
    assert made.json()["thread"]["from_request"] == 1
    _settle(client)
    assert "Earlier requests in this thread (already read)" in agent[-1]


def _broken_readme(repo: Path) -> None:
    (repo / "pkg").mkdir()
    (repo / "pkg" / "caches.py").write_text("def warm():\n    return 1\n")
    (repo / "README.md").write_text("# Demo\n\nThe cache lives in `pkg/cache.py`.\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)


def _fixing_agent(monkeypatch: pytest.MonkeyPatch) -> list:
    asked: list = []

    def ask(agent_id, system, prompt, where):
        asked.append(prompt)
        return {
            "summary": "The cache moved.",
            "updates": [
                {
                    "path": "README.md",
                    "kind": "convention",
                    "why": "The path moved.",
                    "evidence": "pkg/cache.py",
                    "old": "`pkg/cache.py`",
                    "new": "`pkg/caches.py`",
                    "anchors": ["pkg/caches.py"],
                    "seen_in": [],
                }
            ],
        }

    monkeypatch.setattr(core, "ask_agent", ask)
    return asked


def test_a_broken_document_is_listed_and_fixed_only_when_asked(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _fixing_agent(monkeypatch)
    _broken_readme(repo)
    body = client.get("/api/repos/r/doc-updates").json()
    deadline = time.time() + 60  # the check runs in the background
    while not body["broken"] and time.time() < deadline:
        time.sleep(0.02)
        body = client.get("/api/repos/r/doc-updates").json()
    assert body["broken"] == [{"path": "README.md", "title": "Demo", "references": 1}]
    assert body["proposals"] == [] and asked == []  # finding it asks no agent

    client.post("/api/repos/r/doc-updates", json={"thread": "docs:README.md"})
    body = _settle(client)
    [fix] = body["proposals"]
    assert body["broken"] == []
    assert fix["thread"]["source"] == "docs"
    assert fix["thread"]["key"] == "docs:README.md"
    assert fix["status"] == "needs_review"
    assert [b["text"] for b in fix["broken"]] == ["pkg/cache.py"]
    assert "`pkg/cache.py` (path)" in asked[0]
    # Checked again later, the same document as it reads now is not listed.
    monkeypatch.setattr(web_docs, "_docs_checked", {})
    client.get("/api/repos/r/doc-updates")
    time.sleep(0.3)
    body = _settle(client)
    assert body["broken"] == [] and len(body["proposals"]) == 1


def test_a_document_can_be_fixed_on_request(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fixing_agent(monkeypatch)
    client.post("/api/repos/r/doc-updates/watch", json={"on": False})
    missing = client.post("/api/repos/r/doc-updates", json={"thread": "docs:README.md"})
    assert missing.status_code == 404  # nothing broken yet
    _broken_readme(repo)
    started = client.post("/api/repos/r/doc-updates", json={"thread": "docs:README.md"})
    assert started.status_code == 200
    [fix] = _settle(client)["proposals"]
    assert fix["edits"][0]["new"] == "`pkg/caches.py`"


def test_the_overview_counts_what_each_written_lesson_did(
    client: TestClient, repo: Path
) -> None:
    store = core.ProposalStore(repo)

    def thread(name: str, started: str) -> trajectories.Thread:
        return trajectories.Thread(
            "claude-code",
            name,
            title=name,
            started=started,
            updated=started,
            edited=["Makefile"],
            turns=[trajectories.Turn("person", "the push failed on CI again today")],
        )

    update = {
        "path": "CLAUDE.md",
        "kind": "gotcha",
        "why": "CI runs it.",
        "evidence": "-",
        "old": "- Run `make test` before you push.",
        "new": "- Run `make test` before you push; CI runs it too.",
        "anchors": ["Makefile"],
        "seen_in": [],
    }
    first = thread("first", "2026-12-01T00:00:00Z")
    written = core.finish(
        store,
        core.begin(store, first, "claude-code"),
        first,
        ask=lambda *a: {"updates": [update], "summary": "-", "hit_again": []},
    )
    core.decide(store, written["id"], "accept")
    lesson = core.lesson_id(written["id"], 0)
    later = thread("later", "2099-01-01T00:00:00Z")
    core.finish(
        store,
        core.begin(store, later, "claude-code"),
        later,
        ask=lambda *a: {
            "updates": [],
            "summary": "-",
            "hit_again": [{"id": lesson, "evidence": "push failed on CI again"}],
        },
    )
    [outcome] = _settle(client)["lessons"]
    assert outcome["id"] == lesson
    assert outcome["threads"] == 1
    assert [h["title"] for h in outcome["hit_again"]] == ["later"]


def test_a_doc_update_goes_by_the_name_its_thread_has_now(
    repo: Path, client: TestClient, agent: list
) -> None:
    note = AnnotationStore(repo).create(
        kind="request", on={}, text="Add a way to rename a thread"
    )
    tasks = TaskStore(repo)
    task = tasks.create([note.id], "question")
    tasks.update(task.id, status="done")
    key = f"codenib:{task.id}"
    client.post("/api/repos/r/doc-updates", json={"thread": key})
    [shown] = _settle(client)["proposals"]
    assert shown["thread"]["title"] == "Add a way to rename a thread"

    tasks.update(task.id, title="Thread names")
    [shown] = _settle(client)["proposals"]
    assert shown["thread"]["title"] == "Thread names"
    # Also while it works on the next message, when it is not listed.
    tasks.update(task.id, status="running")
    body = _settle(client)
    assert not body["threads"]
    assert body["proposals"][0]["thread"]["title"] == "Thread names"


def test_a_reader_in_another_process_is_left_to_finish(
    client: TestClient, repo: Path, agent: list
) -> None:
    from codenib.wiki import doc_watch

    store = core.ProposalStore(repo)
    ledger = store.ledger()
    ledger["since"] = 0
    store.save_ledger(ledger)
    thread = trajectories.Thread(
        "claude-code", "s1", title="Push", turns=[trajectories.Turn("person", "x")]
    )
    proposal = core.begin(store, thread, "claude-code")
    _session(repo, "quiet", time.time() - web_docs.IDLE_SECONDS - 60)
    held = doc_watch.reader_lock(repo)  # as a hook's reader holds it
    try:
        body = client.get("/api/repos/r/doc-updates").json()
        assert [p["status"] for p in body["proposals"]] == ["working"]
        assert agent == []  # nor is a second reader started
        reply = client.post(
            "/api/repos/r/doc-updates", json={"thread": "claude-code:quiet"}
        )
        assert reply.status_code == 409
    finally:
        held.close()
    body = client.get("/api/repos/r/doc-updates").json()
    assert store.get(proposal["id"])["status"] == "failed"
