# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Doc updates without the app: the reader a session's hooks start, and
``codenib docs`` to review what it proposed."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codenib.wiki import doc_cli
from codenib.wiki import doc_updates as core
from codenib.wiki import doc_watch, trajectories

RULES = "# Rules\n\n- Run `make test` before you push.\n"
SOURCE = str(Path(doc_watch.__file__).resolve().parents[2])


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.delenv(doc_watch.READER_ENV, raising=False)
    monkeypatch.delenv(doc_watch.OFF_ENV, raising=False)
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(
        ["git", "-C", str(path), "-c", "maintenance.auto=false", "init", "-q"],
        check=True,
    )
    (path / "CLAUDE.md").write_text(RULES)
    monkeypatch.setattr(core, "default_agent", lambda: "claude-code")
    return path.resolve()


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
                    "anchors": [],
                },
                {
                    "path": "CLAUDE.md",
                    "kind": "gotcha",
                    "why": "A stale venv hides the change.",
                    "evidence": "person: the old venv ran",
                    "old": "",
                    "new": "- Make the venv again after a dependency bump.",
                    "anchors": [],
                },
            ],
            "summary": "Rules about tests.",
            "hit_again": [],
        }

    monkeypatch.setattr(core, "ask_agent", ask)
    return prompts


def _session(repo: Path, name: str, ended: float) -> None:
    folder = (
        Path(os.environ["CLAUDE_CONFIG_DIR"])
        / "projects"
        / trajectories.claude_slug(repo.resolve())
    )
    folder.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ended))
    record = {
        "type": "user",
        "timestamp": stamp,
        "origin": {"kind": "human"},
        "message": {"content": "always run make test first"},
    }
    path = folder / f"{name}.jsonl"
    path.write_text(json.dumps(record) + "\n")
    os.utime(path, (ended, ended))


def _watch(repo: Path) -> core.ProposalStore:
    store = core.ProposalStore(repo)
    ledger = store.ledger()
    ledger["since"] = 0
    store.save_ledger(ledger)
    return store


def _child(code: str, *args: str) -> int:
    env = {**os.environ, "PYTHONPATH": SOURCE}
    return subprocess.run([sys.executable, "-c", code, *args], env=env).returncode


def test_the_store_lives_where_the_reader_looks() -> None:
    assert doc_watch.STORE_DIR == core.STORE_DIR


def test_a_session_that_ended_is_read_without_waiting_for_it_to_be_quiet(
    repo: Path, agent: list
) -> None:
    _watch(repo)
    _session(repo, "fresh", time.time() - 30)
    assert doc_watch.read_finished(repo) == []

    [made] = doc_watch.read_finished(repo, ended=["claude-code:fresh"])
    assert made["thread"]["key"] == "claude-code:fresh"
    assert made["status"] == "needs_review" and len(made["edits"]) == 2
    # Read once: it ended, but nothing more happened in it.
    assert doc_watch.read_finished(repo, ended=["claude-code:fresh"]) == []


def test_nothing_is_read_where_doc_updates_are_off(repo: Path, agent: list) -> None:
    store = _watch(repo)
    ledger = store.ledger()
    ledger["watching"] = False
    store.save_ledger(ledger)
    _session(repo, "quiet", time.time() - doc_watch.IDLE_SECONDS - 60)
    assert doc_watch.read_finished(repo) == [] and agent == []


def test_one_reader_at_a_time_across_processes(repo: Path, agent: list) -> None:
    _watch(repo)
    _session(repo, "quiet", time.time() - doc_watch.IDLE_SECONDS - 60)
    held = doc_watch.reader_lock(repo)
    assert held is not None
    assert doc_watch.reader_lock(repo) is None
    busy = (
        "import sys; from codenib.wiki import doc_watch; "
        "sys.exit(0 if doc_watch.reader_busy(sys.argv[1]) else 3)"
    )
    assert _child(busy, str(repo)) == 0
    assert doc_watch.read_finished(repo) == [] and agent == []

    held.close()
    assert _child(busy, str(repo)) == 3
    assert len(doc_watch.read_finished(repo)) == 1


def test_the_ledger_is_locked_across_processes(repo: Path) -> None:
    store = core.ProposalStore(repo)
    take = (
        "import fcntl, sys\n"
        "handle = open(sys.argv[1], 'a+')\n"
        "try:\n"
        "    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "except OSError:\n"
        "    sys.exit(3)\n"
    )
    lock = str(repo / core.STORE_DIR / ".lock")
    with store.lock:
        with store.lock:  # the thread that holds it may take it again
            assert _child(take, lock) == 3
    assert _child(take, lock) == 0


def test_a_hook_starts_a_reader_only_where_doc_updates_are_on(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list = []
    monkeypatch.setattr(
        doc_watch.subprocess, "Popen", lambda argv, **kw: started.append((argv, kw))
    )
    assert doc_watch.spawn(repo) == "doc updates not on here"
    assert not (repo / core.STORE_DIR / "ledger.json").exists()  # not made by asking

    _watch(repo)
    assert doc_watch.spawn(repo) == "reader started"
    [(argv, kw)] = started
    assert argv[1:] == ["-m", "codenib", "docs", "read", "--repo", str(repo)]
    assert kw["env"][doc_watch.READER_ENV] == "1" and kw["start_new_session"]

    assert doc_watch.spawn(repo) == "reader started lately"
    assert doc_watch.spawn(repo, ["claude-code:s1"]) == (
        "reader started for claude-code:s1"
    )
    assert started[-1][0][-2:] == ["--ended", "claude-code:s1"]

    held = doc_watch.reader_lock(repo)
    assert doc_watch.spawn(repo, ["claude-code:s2"]) == "reader at work"
    held.close()
    monkeypatch.setenv(doc_watch.OFF_ENV, "0")
    assert doc_watch.spawn(repo, ["claude-code:s2"]) == "doc updates off"
    assert len(started) == 2


def test_each_waiting_proposal_is_told_once(repo: Path, agent: list) -> None:
    store = _watch(repo)
    _session(repo, "one", time.time() - doc_watch.IDLE_SECONDS - 60)
    [made] = doc_watch.read_finished(repo)
    assert [p["id"] for p in doc_watch.untold(store)] == [made["id"]]
    assert doc_watch.untold(store) == []
    assert [p["id"] for p in doc_watch.waiting(store)] == [made["id"]]


def _docs(repo: Path, *argv: str) -> int:
    parser = argparse.ArgumentParser()
    doc_cli.add_docs_parser(parser.add_subparsers(), argparse.HelpFormatter)
    args = parser.parse_args(["docs", *argv, "--repo", str(repo)])
    return args.handler(args)


def test_review_in_a_terminal(repo: Path, agent: list, capsys) -> None:
    assert _docs(repo, "watch") == 0
    assert "off here" in capsys.readouterr().out
    assert _docs(repo, "watch", "on") == 0
    assert "on here" in capsys.readouterr().out
    store = core.ProposalStore(repo)
    ledger = store.ledger()
    ledger["since"] = 0
    store.save_ledger(ledger)
    _session(repo, "one", time.time() - doc_watch.IDLE_SECONDS - 60)
    [made] = doc_watch.read_finished(repo)

    _docs(repo, "list")
    listed = capsys.readouterr().out
    assert made["id"] in listed and "2 edits to CLAUDE.md" in listed
    _docs(repo, "show", made["id"])
    shown = capsys.readouterr().out
    assert "[1] convention in CLAUDE.md" in shown
    assert "  - - Run `make test` before you push." in shown
    assert "[2] gotcha in CLAUDE.md (added at the end)" in shown

    with pytest.raises(SystemExit, match="from 1 to 2"):
        _docs(repo, "apply", made["id"], "--keep", "3")
    assert _docs(repo, "apply", made["id"], "--keep", "2") == 0
    assert "Wrote CLAUDE.md" in capsys.readouterr().out
    text = (repo / "CLAUDE.md").read_text()
    assert "venv again" in text and "CI runs it too" not in text
    with pytest.raises(SystemExit, match="not waiting"):
        _docs(repo, "reject", made["id"])
    _docs(repo, "list")
    assert "No doc updates waiting" in capsys.readouterr().out


def test_a_proposal_can_be_dropped_from_a_terminal(
    repo: Path, agent: list, capsys
) -> None:
    _watch(repo)
    _session(repo, "one", time.time() - doc_watch.IDLE_SECONDS - 60)
    [made] = doc_watch.read_finished(repo)
    assert _docs(repo, "reject", made["id"]) == 0
    assert core.ProposalStore(repo).get(made["id"])["status"] == "rejected"
    assert (repo / "CLAUDE.md").read_text() == RULES
    with pytest.raises(SystemExit, match="no proposal"):
        _docs(repo, "show", "0" * 20)


def test_a_reader_started_on_its_own_fixes_no_document(
    repo: Path, agent: list, monkeypatch: pytest.MonkeyPatch
) -> None:
    core.ProposalStore(repo).ledger()
    monkeypatch.setattr(
        core,
        "broken_docs",
        lambda where: [{"path": "CLAUDE.md", "hash": "h", "broken": []}],
    )
    monkeypatch.setenv(doc_watch.READER_ENV, "1")
    assert doc_watch.read_one(repo, "claude-code") is None and agent == []
    monkeypatch.delenv(doc_watch.READER_ENV)
    made = doc_watch.read_one(repo, "claude-code")  # the person asked for it
    assert made["thread"]["key"] == "docs:CLAUDE.md"
