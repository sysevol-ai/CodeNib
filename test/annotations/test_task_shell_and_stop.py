# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change's agent works as in a terminal: it runs commands, and can be stopped."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import pytest

from codenib.annotations import agents
from codenib.annotations.agents import (
    CODE_TOOLS,
    EDIT_TOOLS,
    READ_TOOLS,
    STOPPED,
    ClaudeCode,
    CommandAgent,
    stop_agent,
)
from codenib.annotations.events import EventLog
from codenib.annotations.runner import _Emitter
from codenib.annotations.tasks import TaskStore


def _flag(argv: list[str], name: str) -> str:
    return argv[argv.index(name) + 1]


def test_a_change_may_run_commands_in_auto_mode(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("CODENIB_TASK_SHELL", raising=False)
    monkeypatch.delenv("CODENIB_TASK_PERMISSION_MODE", raising=False)
    agent = ClaudeCode()

    change = agent._argv(system="s", schema=None, edit=True)
    question = agent._argv(system="s", schema=None, edit=False)

    assert _flag(change, "--tools") == CODE_TOOLS and "Bash" in CODE_TOOLS
    assert _flag(change, "--permission-mode") == "auto"
    # Nobody is there to approve a prompt: what would ask is refused.
    assert _flag(change, "--permission-prompts") == "none"
    assert "--restricted" in change
    assert _flag(question, "--tools") == READ_TOOLS
    assert "--permission-mode" not in question


def test_the_shell_can_be_taken_away(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("CODENIB_TASK_SHELL", "0")
    monkeypatch.delenv("CODENIB_TASK_PERMISSION_MODE", raising=False)

    change = ClaudeCode()._argv(system="s", schema=None, edit=True)

    assert _flag(change, "--tools") == EDIT_TOOLS
    assert _flag(change, "--permission-mode") == "acceptEdits"


def test_a_running_agent_stops_when_asked(tmp_path: Path):
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    script = tmp_path / "slow.py"
    script.write_text("import sys, time\nsys.stdin.read()\ntime.sleep(600)\n")
    agent = CommandAgent([sys.executable, str(script)], timeout=600)
    result = {}

    def run() -> None:
        result["run"] = agent.run(
            "prompt",
            cwd=worktree,
            system="s",
            schema=None,
            edit=True,
            log_dir=tmp_path / "log",
        )

    thread = threading.Thread(target=run)
    thread.start()
    until = time.monotonic() + 60
    while not stop_agent(worktree) and time.monotonic() < until:
        time.sleep(0.05)
    thread.join(timeout=60)

    assert not thread.is_alive()  # long before it would have ended by itself
    assert result["run"].error == STOPPED
    # Nothing runs there any more.
    assert stop_agent(worktree) is False


def _stopped_run(script: Path, worktree: Path, ready: Path) -> str:
    """Run ``script`` as the agent, stop it once ``ready`` exists; its error."""

    agent = CommandAgent([sys.executable, str(script)], timeout=120)
    result = {}

    def run() -> None:
        result["run"] = agent.run(
            "prompt",
            cwd=worktree,
            system="s",
            schema=None,
            edit=True,
            log_dir=worktree.parent / "log",
        )

    thread = threading.Thread(target=run)
    thread.start()
    until = time.monotonic() + 60
    while not ready.exists() and time.monotonic() < until:
        time.sleep(0.05)
    assert ready.exists() and stop_agent(worktree)
    thread.join(timeout=20)
    assert not thread.is_alive()
    return result["run"].error


def test_a_stopped_agent_ends_the_command_it_runs(tmp_path: Path):
    # Like Claude Code: its command has a process group of its own, so only
    # the agent can end it, when it is asked to end rather than killed.
    worktree, ready = tmp_path / "worktree", tmp_path / "ready"
    worktree.mkdir()
    ended = tmp_path / "ended"
    script = tmp_path / "agent.py"
    script.write_text(
        "import signal, subprocess, sys, time\n"
        "command = subprocess.Popen([sys.executable, '-c', 'import time; "
        "time.sleep(60)'], start_new_session=True, stdout=subprocess.DEVNULL)\n"
        "def end(*_):\n"
        "    command.kill()\n"
        f"    open({str(ended)!r}, 'w').close(); sys.exit(143)\n"
        "signal.signal(signal.SIGTERM, end)\n"
        f"open({str(ready)!r}, 'w').close()\n"
        "time.sleep(60)\n"
    )

    assert _stopped_run(script, worktree, ready) == STOPPED
    assert ended.exists()


@pytest.mark.parametrize("stopped, exit", [(False, 1), (True, None)])
def test_a_command_the_stop_cut_off_did_not_fail(git_repo, tmp_path, stopped, exit):
    tasks = TaskStore(git_repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change")
    log = EventLog(tmp_path / "events.jsonl")
    emit = _Emitter(tasks, task.id, log, [git_repo], "Claude Code")
    told = threading.Event()
    if stopped:
        told.set()
    key = str(git_repo.resolve())
    agents._LIVE_RUNS[key] = (None, told, None)
    try:
        emit({"kind": "run", "call": "c1", "command": "make"})
        emit({"kind": "out", "call": "c1", "output": "killed", "exit": 1})
        emit.flush()
    finally:
        del agents._LIVE_RUNS[key]
    assert [e.get("exit") for e in log.read() if e["kind"] == "out"] == [exit]


def test_an_agent_that_will_not_end_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("codenib.annotations.agents.STOP_GRACE_SECONDS", 0.3)
    worktree, ready = tmp_path / "worktree", tmp_path / "ready"
    worktree.mkdir()
    script = tmp_path / "agent.py"
    script.write_text(
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        f"open({str(ready)!r}, 'w').close()\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()

    assert _stopped_run(script, worktree, ready) == STOPPED
    assert time.monotonic() - started < 20


def test_a_change_gets_the_parallel_agent_hooks(monkeypatch: pytest.MonkeyPatch):
    import json

    monkeypatch.delenv("CODENIB_TASK_WORK_HOOKS", raising=False)
    agent = ClaudeCode()

    settings = json.loads(
        _flag(agent._argv(system="s", schema=None, edit=True), "--settings")
    )
    question = agent._argv(system="s", schema=None, edit=False)

    hooks = settings["hooks"]
    assert set(hooks) == {
        "SessionStart",
        "UserPromptSubmit",
        "PreToolUse",
        "PostToolUse",
        "Stop",
    }
    command = hooks["PostToolUse"][0]["hooks"][0]["command"]
    assert "-m codenib work hook post-tool --agent claude" in command
    assert "CODENIB_MEMORY_READ_ONLY=1" in command  # the Wiki keeps the index
    assert "Read" in hooks["PostToolUse"][0]["matcher"]
    assert "--settings" not in question

    monkeypatch.setenv("CODENIB_TASK_WORK_HOOKS", "0")
    assert "--settings" not in agent._argv(system="s", schema=None, edit=True)
