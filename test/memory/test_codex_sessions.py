# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Codex sessions: read from Codex's shared store, matched by the folder they ran in."""

import json
from pathlib import Path

import pytest

from codenib.memory.index import build_index, is_stale, load_index, save_index
from codenib.memory.recall import recall, task_anchors
from codenib.memory.sessions import codex_sessions, read_codex, read_jsonl

from .conftest import git


def write_rollout(home: Path, name: str, cwd: str, items: list, start: str) -> Path:
    """A Codex rollout: the session's metadata, then its response items."""

    folder = home / "sessions" / "2026" / "10" / start[8:10]
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"rollout-{start[:19].replace(':', '-')}-{name}.jsonl"
    rows = [
        {
            "timestamp": start,
            "type": "session_meta",
            "payload": {
                "id": name,
                "timestamp": start,
                "cwd": cwd,
                "originator": "codex_cli",
            },
        }
    ]
    rows += [{"timestamp": start, "type": "response_item", "payload": p} for p in items]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def user(text: str) -> dict:
    return {
        "type": "message",
        "role": "user",
        "content": [{"type": "input_text", "text": text}],
    }


def assistant(text: str) -> dict:
    return {
        "type": "message",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text}],
    }


def developer(text: str) -> dict:
    return {
        "type": "message",
        "role": "developer",
        "content": [{"type": "input_text", "text": text}],
    }


@pytest.fixture()
def codex_home(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "codex-home"
    monkeypatch.setenv("CODEX_HOME", str(home))
    return home


def test_a_rollout_keeps_what_people_and_codex_said_and_the_files_tools_named(
    codex_home,
):
    path = write_rollout(
        codex_home,
        "s1",
        "/work/shop",
        [
            developer("You are Codex. Follow the rules."),
            user(
                "<environment_context>\n  <cwd>/work/shop</cwd>\n</environment_context>"
            ),
            user("# AGENTS.md instructions for /work/shop\n\nUse black."),
            user(
                "# Context from my IDE setup:\n\n## Active file: shop/pricing.py\n\n"
                "## My request for Codex:\nWhy does discount() halve the total?"
            ),
            {
                "type": "function_call",
                "name": "exec_command",
                "arguments": json.dumps({"cmd": "sed -n 1,40p shop/pricing.py"}),
            },
            {
                "type": "function_call_output",
                "output": "def discount(total, code): ...",
            },
            {
                "type": "custom_tool_call",
                "name": "apply_patch",
                "input": (
                    "*** Begin Patch\n*** Update File: shop/checkout.py\n"
                    "@@\n-x\n+y\n*** End Patch"
                ),
            },
            {
                "type": "function_call",
                "name": "shell",
                "arguments": json.dumps(
                    {"command": ["bash", "-lc", "cat docs/pricing.md"]}
                ),
            },
            assistant("HALF means half: support settled it."),
        ],
        "2026-10-05T09:00:00Z",
    )

    session = read_codex(path)

    assert session is not None
    assert (session.id, session.started, session.cwd) == (
        "s1",
        "2026-10-05T09:00:00Z",
        "/work/shop",
    )
    assert [(t.role, t.text) for t in session.turns] == [
        ("user", "Why does discount() halve the total?"),
        ("assistant", "HALF means half: support settled it."),
    ]
    assert session.turns[1].files == [
        "shop/pricing.py",
        "shop/checkout.py",
        "docs/pricing.md",
    ]
    assert "def discount" not in json.dumps([t.to_json() for t in session.turns])


def test_a_rollout_with_only_codex_context_is_not_a_session(codex_home):
    path = write_rollout(
        codex_home,
        "empty",
        "/work/shop",
        [user("<environment_context>\n</environment_context>"), assistant("Ready.")],
        "2026-10-05T10:00:00Z",
    )
    assert read_codex(path) is None


def test_only_sessions_in_the_checkouts_or_folders_inside_them_match(
    codex_home, tmp_path
):
    shop, trial = tmp_path / "shop", tmp_path / "shop-trial"
    for folder in (shop / "sub", trial, tmp_path / "shop-other"):
        folder.mkdir(parents=True)
    inside = write_rollout(
        codex_home, "a", str(shop / "sub"), [user("hi")], "2026-10-01T00:00:00Z"
    )
    tree = write_rollout(
        codex_home, "b", str(trial), [user("hi")], "2026-10-02T00:00:00Z"
    )
    write_rollout(
        codex_home,
        "c",
        str(tmp_path / "shop-other"),
        [user("hi")],
        "2026-10-03T00:00:00Z",
    )

    found, state = codex_sessions([shop])
    assert found == [inside]

    # Later sessions are found from the state; the old ones are not read again.
    later = write_rollout(
        codex_home, "d", str(shop), [user("hi")], "2026-10-04T00:00:00Z"
    )
    inside.unlink()
    found, state = codex_sessions([shop], state)
    assert found == [later]

    # Another set of checkouts reads every file again.
    found, _ = codex_sessions([shop, trial], state)
    assert found == [tree, later]


def test_claude_sessions_keep_the_folder_they_ran_in(tmp_path):
    path = tmp_path / "s.jsonl"
    path.write_text(
        json.dumps(
            {
                "type": "user",
                "sessionId": "abc",
                "cwd": "/work/shop",
                "timestamp": "2026-10-01T00:00:00Z",
                "message": {"role": "user", "content": "Fix it."},
            }
        )
        + "\n"
    )
    assert read_jsonl(path).cwd == "/work/shop"


def test_a_codex_decision_is_recalled_and_a_new_codex_session_makes_the_index_stale(
    memory_repo, codex_home
):
    repo = memory_repo.repo
    write_rollout(
        codex_home,
        "codex-decision",
        str(repo),
        [
            user("Look at backoff_jitter() in retryx/retry.py: why is it linear?"),
            assistant(
                "We keep backoff_jitter() linear so the dashboards stay readable."
            ),
        ],
        "2026-10-21T09:00:00Z",
    )
    index = build_index(repo)
    save_index(index)
    index = load_index(repo)

    entry = index.entry("s:codex-decision")
    assert entry is not None and entry.cwd == str(repo)
    assert "retryx/retry.py:backoff_jitter()" in entry.anchors.symbols
    prompt = "backoff_jitter() in retryx/retry.py looks wrong; make it exponential."
    found = recall(index, prompt, task_anchors(index, prompt))
    assert "s:codex-decision" in found.keys
    assert not is_stale(index)

    write_rollout(
        codex_home,
        "elsewhere",
        "/somewhere/else",
        [user("Unrelated.")],
        "2026-10-22T09:00:00Z",
    )
    assert not is_stale(index)
    write_rollout(
        codex_home,
        "codex-later",
        str(repo),
        [user("And retryx/retry.py: GaveUp?")],
        "2026-10-23T09:00:00Z",
    )
    assert is_stale(index)
    git(repo, "status")  # the repository itself is untouched
