# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What the person is shown of a task's session."""

import json
from pathlib import Path

from codenib.annotations.session import SessionInfo, session_view


def _reply(*tools, context=0, parent=None):
    return {
        "type": "assistant",
        "parent_tool_use_id": parent,
        "message": {
            "usage": {"input_tokens": 2, "cache_read_input_tokens": context},
            "content": [
                {"type": "tool_use", "name": name, "input": given}
                for name, given in tools
            ],
        },
    }


def _records(memory):
    return [
        {"type": "autocompact_state", "value": {"effective_window": 200_000}},
        {
            "type": "system",
            "subtype": "init",
            "model": "claude-x",
            "cwd": "/work/shop",
            "mcp_servers": [
                {"name": "code index", "status": "connected"},
                {"name": "mail", "status": "failed"},
            ],
            "skills": ["review", "deploy"],
            "agents": ["Explore"],
            "memory_paths": {"auto": str(memory)},
        },
        _reply(("Read", {"file_path": "a.py"}), context=1_000),
        _reply(("mcp__code_index__find", {}), ("Skill", {"skill": "review"})),
        # A subagent's context is its own; its calls count.
        _reply(("Read", {}), context=90_000, parent="call-1"),
        _reply(("StructuredOutput", {}), context=50_000),
        {
            "type": "result",
            "modelUsage": {"claude-x": {"contextWindow": 1_000_000}},
        },
    ]


def test_a_session_from_its_saved_output(tmp_path, monkeypatch):
    home = tmp_path / "home"
    memory = home / ".claude/projects/shop/memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("- prices are in cents\n")
    (home / ".claude/CLAUDE.md").write_text("Be brief.\n")
    monkeypatch.setattr(Path, "home", lambda: home)
    repo = tmp_path / "shop"
    repo.mkdir()
    (repo / "CLAUDE.md").write_text("Run the tests.\n")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    lines = [json.dumps(r) for r in _records(memory)]
    (run_dir / "output-1.jsonl").write_text("\n".join(lines) + "\n{cut off")

    view = session_view(run_dir, "claude-code", repo)

    assert (view["model"], view["window"]) == ("claude-x", 200_000)
    assert view["context"] == 50_002
    assert view["mcp"] == [
        {"name": "code index", "status": "connected", "calls": 1},
        {"name": "mail", "status": "failed", "calls": 0},
    ]
    assert view["skills_used"] == {"review": 1}
    assert view["tools"] == {"Read": 2, "Skill": 1}
    assert [i["name"] for i in view["instructions"]] == [
        "CLAUDE.md",
        "~/.claude/CLAUDE.md",
    ]
    assert view["memory"] == [{"path": str(memory), "notes": ["MEMORY.md"]}]
    # Read once: the sum is kept beside the output.
    assert (run_dir / "session-1.json").is_file()
    assert session_view(run_dir, "claude-code", repo) == view


def test_runs_add_up_and_the_latest_says_how_full_it_is(tmp_path):
    for attempt, size in ((1, 80_000), (2, 20_000)):
        info = SessionInfo()
        info.take(_reply(("Bash", {"command": "ls"}), context=size))
        info.save(tmp_path, attempt)

    view = session_view(tmp_path, "claude-code", None)

    assert view["context"] == 20_002
    assert view["tools"] == {"Bash": 2}


def test_only_the_agents_own_folder_is_listed(tmp_path):
    info = SessionInfo()
    (tmp_path / "secret.md").write_text("x")
    info.take(
        {
            "type": "system",
            "subtype": "init",
            "memory_paths": {"auto": str(tmp_path)},
        }
    )
    info.save(tmp_path, 1)

    assert session_view(tmp_path, "claude-code", None)["memory"] == []


def test_a_task_that_never_ran_says_so(tmp_path):
    view = session_view(tmp_path / "none", "codex", None)
    assert view["known"] is False
    assert view["mcp"] == [] and view["context"] is None


def test_a_goal_and_what_its_last_check_said(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    session = "0f0e0d0c-0b0a-4908-8706-050403020100"
    saved = tmp_path / "claude/projects/shop" / f"{session}.jsonl"
    saved.parent.mkdir(parents=True)
    run = tmp_path / "run"
    run.mkdir()

    def write(*statuses):
        lines = [
            {"type": "attachment", "attachment": {"type": "goal_status", **status}}
            for status in statuses
        ]
        saved.write_text("".join(json.dumps(line) + "\n" for line in lines))

    def goal():
        return session_view(run, "claude-code", tmp_path, session)["goal"]

    old = {"condition": "old", "met": False}
    new = {"condition": "tests pass", "met": False}
    write({**old, "sentinel": True}, {**old, "reason": "no"}, {**new, "sentinel": True})
    assert goal() == {"text": "tests pass", "met": False, "checks": 0, "said": ""}
    write({**new, "sentinel": True}, {**new, "reason": "1 fails"})
    assert goal()["checks"] == 1 and goal()["said"] == "1 fails"
    info = SessionInfo()
    assert info.take({"type": "active_goal", "value": None})
    info.save(run, 1)
    assert goal() is None  # cleared before it was met
    # Longer than the last one: a conversation only grows, and one of the same
    # size written within a clock tick reads as unchanged.
    write({**new, "sentinel": True}, {**new, "met": True, "reason": "all of them pass"})
    assert goal()["met"] is True
    assert session_view(run, "claude-code", tmp_path, "../x")["goal"] is None
