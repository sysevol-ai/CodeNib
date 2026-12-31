# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A dropped connection is waited out and told as one, and an agent gets the
person's environment. The records are those Claude Code 2.1.355 prints when a
local server cuts its replies."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from codenib.annotations import agents, checks, events, person_env
from codenib.annotations.agents import (
    STOPPED,
    ClaudeCode,
    CommandAgent,
    parse_claude_stream,
    stop_agent,
)
from codenib.annotations.doing import ClaudeDoing
from codenib.annotations.events import (
    ASLEEP,
    MAX_OUTPUT,
    ClaudeStream,
    CodexStream,
    EventLog,
)

LOST = "API Error: Connection lost mid-response. The response above may be incomplete."
ANSWER = "It is 42."


def _said(text: str, **extra) -> dict:
    content = [{"type": "text", "text": text}]
    return {"type": "assistant", "message": {"content": content}, **extra}


API_ERROR = _said(LOST, is_api_error_message=True, api_error="connection_failed")
RETRY = {
    "type": "system",
    "subtype": "api_retry",
    "attempt": 2,
    "max_retries": 10,
    "error_status": None,
}
FAILED = {
    "type": "result",
    "subtype": "success",
    "is_error": True,
    "api_error": "connection_failed",
    "terminal_reason": "api_error",
    "result": LOST,
}


def _lines(*records: dict) -> str:
    return "\n".join(json.dumps(r) for r in records)


def test_retries_are_told_and_api_errors_are_not_the_agents_words():
    stream = ClaudeStream()
    cut = "Your response above was cut off mid-stream. Resume directly."
    resumed = {**_said(cut), "type": "user", "isSynthetic": True}

    assert stream(RETRY) == [
        {"kind": "wait", "text": "Connection lost; trying again (2 of 10)"}
    ]
    assert stream({**RETRY, "error_status": 529})[0]["text"].startswith(
        "Claude is not answering (529)"
    )
    assert stream(resumed) == []  # it goes on in the same breath
    assert stream(API_ERROR) == []
    assert stream(_said(ANSWER)) == [{"kind": "text", "text": ANSWER}]


def test_a_drop_that_the_first_new_try_mends_is_not_told():
    first = {**RETRY, "attempt": 1, "retry_delay_ms": 598.2}

    assert ClaudeStream()(first) == ClaudeDoing()(first) == []
    # What takes longer, or was refused, is.
    for longer in (
        {**first, "attempt": 2, "retry_delay_ms": 1_200},
        {**first, "retry_delay_ms": 60_000},
        {**first, "error_status": 529},
    ):
        assert [e["kind"] for e in ClaudeStream()(longer)] == ["wait"]
        assert ClaudeDoing()(longer)[0]["what"] == "retrying"
    # The window leaves out "(1 of 10)" once it is over, but not a long wait.
    assert ClaudeStream()({**first, "retry_delay_ms": 60_000}) == [
        {"kind": "wait", "text": "Connection lost; trying again in 60s (1 of 10)"}
    ]


def test_a_computer_that_slept_did_not_lose_its_network(monkeypatch):
    clocks = {"time": 1_000.0, "monotonic": 50.0}
    for name in clocks:
        monkeypatch.setattr(events.time, name, lambda name=name: clocks[name])
    stream = ClaudeStream()
    stream(_said("I look first."))
    first = {**RETRY, "attempt": 1, "retry_delay_ms": 598.2}

    # A quarter of an hour on the wall, of which it was awake for ten seconds.
    clocks.update(time=1_910.0, monotonic=60.0)
    assert stream(first) == [{"kind": "wait", "text": ASLEEP}]
    # A long wait while awake is none.
    clocks.update(time=2_510.0, monotonic=660.0)
    assert stream(first) == []


def test_a_sleep_is_told_whatever_is_heard_first_after_it(monkeypatch):
    clocks = {"time": 1_000.0, "monotonic": 50.0}
    for name in clocks:
        monkeypatch.setattr(events.time, name, lambda name=name: clocks[name])
    first = {**RETRY, "attempt": 1, "retry_delay_ms": 598.2}
    notice = {"type": "system", "subtype": "task_progress", "tool_use_id": "t1"}
    beside = {**_said("Still reading."), "parent_tool_use_id": "t1"}
    words = {"type": "stream_event", "event": {"type": "message_start"}}

    def after_a_sleep(*heard: dict) -> list:
        stream = ClaudeStream()
        clocks["time"] += 900
        for record in heard:
            stream(record)
        return stream(first)

    slept = [{"kind": "wait", "text": ASLEEP}]
    assert after_a_sleep(notice) == after_a_sleep(beside, notice) == slept
    # What the model said just before the sleep may be read just after it.
    assert after_a_sleep(words) == slept
    # Once the model has answered since, a drop has another cause.
    assert after_a_sleep(notice, words) == []
    assert after_a_sleep(notice, _said("I go on.")) == []


@pytest.mark.parametrize("kept", [True, False])
def test_an_agent_at_work_keeps_a_mac_awake(tmp_path, monkeypatch, kept):
    caffeinate = tmp_path / "caffeinate"
    caffeinate.write_text("#!/bin/sh\nexec sleep 60\n", encoding="utf-8")
    caffeinate.chmod(0o755)
    monkeypatch.setattr(agents, "CAFFEINATE", str(caffeinate))
    monkeypatch.setattr(agents.sys, "platform", "darwin")
    monkeypatch.setenv(agents.KEEP_AWAKE, "" if kept else "0")
    held = []
    keep = agents._keep_awake

    def keep_awake(pid):
        held.append((pid, keep(pid)))
        return held[-1][1]

    monkeypatch.setattr(agents, "_keep_awake", keep_awake)
    assert _run(_agent(tmp_path, failures=0), tmp_path, []).text == ANSWER

    ((pid, process),) = held
    if not kept:
        assert process is None
        return
    assert process.args == [str(caffeinate), "-i", "-w", str(pid)]
    assert process.returncode is not None  # it sleeps again once the work is done


def test_an_answer_marked_as_an_error_is_still_the_answer():
    marked = {**FAILED, "result": ANSWER}
    structured = {"results": [{"annotation": "A", "answer": ANSWER}]}

    run = parse_claude_stream(_lines(_said(ANSWER), API_ERROR, marked))
    assert (run.text, run.error, run.lost) == (ANSWER, "", False)

    run = parse_claude_stream(_lines({**marked, "structured_output": structured}))
    assert run.structured == structured and not run.error


def test_only_an_unreachable_model_counts_as_lost():
    run = parse_claude_stream(_lines(_said("Half an ans"), API_ERROR, FAILED))
    assert run.error == LOST and run.lost

    for text in ("Not logged in · Please run /login", "Credit balance is too low"):
        refused = {**FAILED, "api_error": "other", "result": text}
        run = parse_claude_stream(_lines(refused))
        assert run.error == text and not run.lost


def _agent(tmp_path: Path, failures: int) -> CommandAgent:
    """Loses its connection ``failures`` times, then answers."""

    script = tmp_path / "agent.py"
    script.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "calls = Path(__file__).with_name('calls.jsonl')\n"
        "before = calls.read_text().splitlines() if calls.exists() else []\n"
        "with calls.open('a') as f:\n"
        "    f.write(json.dumps([sys.argv[1:], sys.stdin.read()]) + '\\n')\n"
        f"records = {[API_ERROR, FAILED]!r} if len(before) < {failures} else "
        f"[{{'type': 'result', 'subtype': 'success', 'result': {ANSWER!r}}}]\n"
        "for r in records:\n    print(json.dumps(r))\n"
        "sys.exit(1 if len(records) > 1 else 0)\n"
    )
    return CommandAgent([sys.executable, str(script)], timeout=60)


def _run(agent: CommandAgent, tmp_path: Path, events: list):
    return agent.run(
        "the request",
        cwd=tmp_path,
        system="s",
        schema=None,
        edit=True,
        log_dir=tmp_path / "log",
        session="",
        on_event=events.append,
    )


def test_a_lost_run_goes_on_in_its_session(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "RECONNECT_DELAYS", (0.01, 0.01, 0.01))
    events: list = []

    run = _run(_agent(tmp_path, 2), tmp_path, events)

    assert (run.text, run.error) == (ANSWER, "")
    # What it does meanwhile ("doing") is told too, and is no step.
    assert [e["kind"] for e in events if e["kind"] != "doing"] == ["wait", "wait"]
    calls = [json.loads(x) for x in (tmp_path / "calls.jsonl").open()]
    assert [c[1] for c in calls] == ["the request"] + [agents.RECONNECTED] * 2


def test_a_connection_that_stays_down_ends_as_that(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "RECONNECT_DELAYS", (0.01,))
    run = _run(_agent(tmp_path, 9), tmp_path, [])
    assert run.error == LOST and run.lost
    assert len((tmp_path / "calls.jsonl").read_text().splitlines()) == 2


def test_waiting_for_the_connection_can_be_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(agents, "RECONNECT_DELAYS", (120.0,))
    result = {}
    worker = threading.Thread(
        target=lambda: result.update(run=_run(_agent(tmp_path, 9), tmp_path, []))
    )
    worker.start()
    key = str(tmp_path.resolve())
    until = time.monotonic() + 60
    while key not in agents._WAITING and time.monotonic() < until:
        time.sleep(0.02)
    assert stop_agent(tmp_path)
    worker.join(timeout=60)
    assert result["run"].error == STOPPED and not result["run"].lost


# --- The environment ---------------------------------------------------------


def _venv(folder: Path) -> Path:
    python = folder / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    return folder


def _git(repo: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(["git", *who, *args], cwd=repo, check=True, capture_output=True)


def test_a_worktree_uses_the_projects_python_not_the_apps(tmp_path, monkeypatch):
    app = tmp_path / "CodeNib.app" / "Contents" / "Resources" / "python" / "bin"
    app.mkdir(parents=True)
    repo, tree = tmp_path / "repo", tmp_path / "tree"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    _git(repo, "worktree", "add", "-q", str(tree))
    monkeypatch.setattr(person_env.sys, "executable", str(app / "python3.12"))
    monkeypatch.setenv("PATH", f"{app}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONNOUSERSITE", "1")

    env = agents.agent_env(tree)
    assert str(app) not in env["PATH"].split(os.pathsep)
    assert "PYTHONNOUSERSITE" not in env
    assert "PYTHONNOUSERSITE=1" in (agents.work_hooks_settings() or "")

    venv = _venv(repo / ".venv")
    env = agents.agent_env(tree)
    assert env["PATH"].split(os.pathsep)[0] == str(venv.resolve() / "bin")
    assert env["VIRTUAL_ENV"] == str(venv.resolve())

    own = _venv(tree / ".venv")
    assert agents.agent_env(tree)["VIRTUAL_ENV"] == str(own.resolve())


def test_a_project_without_python_is_not_offered_one(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "package.json").write_text("{}")
    assert person_env.describe(repo)["uses_python"] is False
    (repo / "src" / "tool.py").write_text("")
    assert person_env.describe(repo)["uses_python"] is True


def test_the_person_chooses_the_python_a_task_runs_on(tmp_path, monkeypatch):
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("HOME", str(tmp_path))
    repo, tree = (tmp_path / "repo").resolve(), tmp_path / "tree"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    _git(repo, "worktree", "add", "-q", str(tree))
    venv = _venv(repo / ".venv")
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\nversion = 3.12.4\n")
    conda = _venv((tmp_path / "envs" / "ml").resolve())
    (conda / "conda-meta").mkdir()
    (conda / "conda-meta" / "python-3.11.9-h1.json").write_text("{}")
    (tmp_path / ".conda").mkdir()
    (tmp_path / ".conda" / "environments.txt").write_text(f"{conda}\n/gone\n")

    shown = person_env.describe(repo)
    assert [(p["name"], p["version"]) for p in shown["pythons"][:2]] == [
        (".venv", "3.12.4"),
        ("conda: ml", "3.11.9"),
    ]
    assert shown["python"] == str(venv) and shown["chosen"] == ""

    person_env.choose_python(repo, str(conda))
    env = agents.agent_env(tree)
    assert env["PATH"].split(os.pathsep)[0] == str(conda / "bin")
    assert env["CONDA_PREFIX"] == str(conda) and "VIRTUAL_ENV" not in env
    assert checks._python(tree, repo) == str(conda / "bin" / "python")

    person_env.choose_python(repo, person_env.SYSTEM)
    assert person_env.project_venv(tree) is None
    assert checks._python(tree, repo) != str(venv / "bin" / "python")

    # The worktree's own copy of the chosen environment is the one that runs.
    person_env.choose_python(repo, str(venv))
    own = _venv(tree / ".venv")
    assert person_env.project_venv(tree) == own.resolve()

    with pytest.raises(ValueError):
        person_env.choose_python(repo, str(tmp_path / "gone"))
    person_env.choose_python(repo, "")
    assert person_env.describe(repo)["chosen"] == ""


def test_the_proxy_in_claude_settings_is_kept_but_no_key(tmp_path, monkeypatch):
    proxy = "http://127.0.0.1:7890"
    env = {"HTTPS_PROXY": proxy, "NO_PROXY": "a", "ANTHROPIC_API_KEY": "k"}
    (tmp_path / "settings.json").write_text(json.dumps({"env": env}))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("HTTPS_PROXY", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("NO_PROXY", "mine")

    found = agents.agent_env()

    assert found["HTTPS_PROXY"] == proxy
    assert found["NO_PROXY"] == "mine"  # what is set already wins
    assert "ANTHROPIC_API_KEY" not in found


@pytest.mark.parametrize("text", ["{", "[]", '{"env": 3}'])
def test_unreadable_settings_change_nothing(tmp_path, monkeypatch, text):
    (tmp_path / "settings.json").write_text(text)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert ClaudeCode().name and person_env._claude_network() == {}


# --- What commands print and edits change --------------------------------------


def _call(ident: str, name: str, **data) -> dict:
    block = {"type": "tool_use", "id": ident, "name": name, "input": data}
    return {"type": "assistant", "message": {"content": [block]}}


def _came(ident: str, content, result=None, failed: bool = False) -> dict:
    block = {
        "type": "tool_result",
        "tool_use_id": ident,
        "content": content,
        "is_error": failed,
    }
    message = {"content": [block]}
    return {"type": "user", "message": message, "tool_use_result": result}


def test_a_commands_output_and_status_follow_it():
    stream = ClaudeStream(outputs=True)
    assert stream(_call("a", "Bash", command="make"))[0]["call"] == "a"
    failed = _came("a", "Exit code 3\nhi\n\x1b[31mbad\x1b[0m", failed=True)
    assert stream(failed) == [
        {"kind": "out", "call": "a", "exit": 3, "output": "hi\nbad"}
    ]
    assert stream(failed) == []  # told once
    stream(_call("b", "Read", file_path="/x/a.py"))
    assert stream(_came("b", "a file's text")) == []


def test_an_edits_diff_follows_it():
    stream = ClaudeStream(outputs=True)
    stream(_call("a", "Edit", file_path="/x/a.py"))
    hunk = {"oldStart": 1, "oldLines": 2, "newStart": 1, "newLines": 2}
    patch = {"structuredPatch": [{**hunk, "lines": [" x = 1", "-y = 2", "+y = 3"]}]}
    out = stream(_came("a", "updated", patch))
    assert out[0]["diff"] == "@@ -1,2 +1,2 @@\n x = 1\n-y = 2\n+y = 3"

    stream(_call("b", "Write", file_path="/x/b.py"))
    made = {"type": "create", "content": "x = 1\n", "structuredPatch": []}
    assert stream(_came("b", "created", made))[0]["diff"] == "@@ -0,0 +1,1 @@\n+x = 1"


def test_outputs_are_told_only_where_asked():
    stream = ClaudeStream()
    assert "call" not in stream(_call("a", "Bash", command="env"))[0]
    assert stream(_came("a", "SECRET=1")) == []


def test_codex_commands_come_with_their_output():
    stream = CodexStream(outputs=True)
    item = {"type": "command_execution", "id": "i1", "command": "make"}
    assert stream({"type": "item.started", "item": item})[0]["call"] == "i1"
    done = {**item, "aggregated_output": "no\n", "exit_code": 2}
    assert stream({"type": "item.completed", "item": done}) == [
        {"kind": "out", "call": "i1", "output": "no", "exit": 2}
    ]


def test_a_long_output_keeps_its_start_and_its_end(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    text = "\n".join(f"line {i}" for i in range(5000))
    kept = log.append("out", call="a", output=text, exit=0)["output"]
    assert kept.startswith("line 0\n") and kept.endswith("\nline 4999")
    assert "lines left out" in kept and len(kept) < MAX_OUTPUT + 100
