# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Messages that reach an agent while it works."""

from __future__ import annotations

import io
import json
import os
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from codenib.annotations import live_input, runner
from codenib.annotations.agents import STOPPED, ClaudeCode, agent_for, stop_agent
from codenib.annotations.events import EVENTS_FILE, EventLog
from codenib.annotations.model import AnnotationStore
from codenib.annotations.runner import (
    dispatch,
    follow_up,
    own_worktree,
    run_task,
    start_follow_up,
    steer_task,
    stop_task,
    take_back,
)
from codenib.annotations.tasks import TaskStore

ONE = "11111111-1111-4111-8111-111111111111"
TWO = "22222222-2222-4222-8222-222222222222"

# Claude Code reading its stdin as it works. It takes a step for each file
# ``step-<n>`` that appears, printing back what came meanwhile, and answers
# once ``answer`` is there; what comes after that is a turn of its own.
FAKE = textwrap.dedent("""
    import json, os, queue, re, sys, threading, time
    from pathlib import Path
    argv = sys.argv[1:]
    gate = Path(os.environ["FAKE_GATE"])
    session = argv[argv.index("--resume" if "--resume" in argv else "--session-id") + 1]
    def emit(record):
        print(json.dumps({**record, "session_id": session}), flush=True)
    if "--input-format" not in argv:
        sys.stdin.read()
        emit({"type": "result", "subtype": "success", "result": "a plain turn"})
        sys.exit()
    inbox, ended = [], threading.Event()
    prompt = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
    with open(gate / "started", "a") as log:
        log.write(json.dumps({"new": "--session-id" in argv, "prompt": prompt}) + "\\n")
    def listen():
        for line in sys.stdin:
            record = json.loads(line)
            if record["type"] == "user":
                inbox.append(record)
                continue
            ident = record["request"]["message_uuid"]
            found = [r for r in inbox if r["uuid"] == ident]
            for r in found:
                inbox.remove(r)
            emit({"type": "control_response", "response": {
                  "request_id": record["request_id"],
                  "response": {"cancelled": bool(found)}}})
        ended.set()
    threading.Thread(target=listen, daemon=True).start()
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    def hear():
        said = []
        while inbox:
            record = inbox.pop(0)
            said.append(record["message"]["content"][0]["text"])
            emit({**record, "isReplay": True})
        return said
    def answer(text, cost):
        emit({"type": "result", "subtype": "success", "result": text,
              **({"structured_output": {"results": [
                  {"annotation": i, "answer": text} for i in ids]}} if ids else {}),
              "usage": {"input_tokens": 1, "output_tokens": 1},
              "total_cost_usd": cost, "num_turns": 1})
    def words(text):
        emit({"type": "assistant", "message": {"content": [
              {"type": "text", "text": text}]}})
    words("working")
    (gate / "working").touch()
    heard, step = [], 1
    while not (gate / "answer").exists():
        if (gate / f"step-{step}").exists():
            heard += hear()
            words(f"step {step}")
            step += 1
        time.sleep(0.01)
    answer(("Heard: " + ", ".join(heard)).strip(), 0.5)
    (gate / "answered").touch()
    while not ended.wait(0.01):
        if (gate / "more").exists() and inbox:
            answer("And: " + ", ".join(hear()), 0.75)
    """)


class Gate:
    def __init__(self, path: Path):
        self.path = path
        path.mkdir()

    def open(self, name: str) -> None:
        (self.path / name).touch()


def _until(check, seconds: float = 60.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.01)
    raise AssertionError("it did not happen in time")


@pytest.fixture
def gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Gate:
    monkeypatch.setenv("FAKE_GATE", str(tmp_path / "gate"))
    monkeypatch.setenv("CODENIB_TASK_WORK_HOOKS", "0")
    return Gate(tmp_path / "gate")


@pytest.fixture
def claude(tmp_path: Path) -> ClaudeCode:
    script = tmp_path / "claude.py"
    script.write_text(FAKE)
    launcher = tmp_path / "claude"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    return ClaudeCode(str(launcher), change_timeout=120)


class Working:
    """A change whose agent is at work in another thread, or about to be."""

    def __init__(self, repo: Path, agent: ClaudeCode, gate: Gate, up: bool = True):
        self.repo, self.tasks = repo, TaskStore(repo)
        note = AnnotationStore(repo).create(kind="request", text="Go.", on={})
        self.note, self.id = note.id, dispatch(repo, [note.id]).id
        self.thread = threading.Thread(
            target=lambda: run_task(
                repo, self.id, agent=agent, page_lookup=lambda _: None
            ),
            daemon=True,
        )
        self.thread.start()
        if up:
            _until(lambda: (gate.path / "working").exists())

    def said(self, kind: str) -> list:
        log = EventLog(self.tasks.run_dir(self.id) / EVENTS_FILE)
        return [e.get("text") for e in log.read() if e["kind"] == kind]

    def end(self):
        self.thread.join(60)
        assert not self.thread.is_alive()
        return self.tasks.get(self.id)


def test_a_working_agent_hears_a_message_at_its_next_step(git_repo, claude, gate):
    work = Working(git_repo, claude, gate)

    assert steer_task(git_repo, work.id, ONE, "Mind the tests") == "sent"
    assert steer_task(git_repo, work.id, ONE, "Mind the tests") == "sent"
    assert work.tasks.get(work.id).heard == [] and not work.said("you")

    gate.open("step-1")
    _until(lambda: work.tasks.get(work.id).heard == [ONE])
    assert work.tasks.get(work.id).status == "running"
    assert work.said("you") == ["Mind the tests"]
    assert not take_back(git_repo, work.id, ONE)

    gate.open("answer")
    task = work.end()
    assert task.status == "done" and not task.error
    assert work.said("result") == ["Heard: Mind the tests"]
    # Done, it hears nothing more: the message starts the next turn.
    assert steer_task(git_repo, work.id, TWO, "One more thing") == "later"


def test_a_message_can_be_taken_back_until_it_is_heard(git_repo, claude, gate):
    work = Working(git_repo, claude, gate)
    steer_task(git_repo, work.id, ONE, "Not this")
    steer_task(git_repo, work.id, TWO, "But this")

    assert take_back(git_repo, work.id, ONE)

    gate.open("step-1")
    _until(lambda: work.said("you"))
    gate.open("answer")
    assert work.end().heard == [TWO]
    assert work.said("result") == ["Heard: But this"]


def test_what_comes_as_it_ends_is_answered_beside_the_first(git_repo, claude, gate):
    work = Working(git_repo, claude, gate)
    steer_task(git_repo, work.id, ONE, "Why?")

    gate.open("answer")
    _until(lambda: (gate.path / "answered").exists())
    gate.open("more")

    task = work.end()
    assert task.status == "done" and task.heard == [ONE]
    assert work.said("result") == ["Heard:", "And: Why?"]
    replies = [a for a in AnnotationStore(git_repo).list() if a.reply_to == work.note]
    assert [r.text for r in replies] == ["Heard:\n\nAnd: Why?"]
    # Tokens are counted by turn, the cost for the whole run.
    assert task.usage["input_tokens"] == 2 and task.usage["cost_usd"] == 0.75


def test_taking_back_the_last_message_lets_the_agent_end(git_repo, claude, gate):
    work = Working(git_repo, claude, gate)
    steer_task(git_repo, work.id, ONE, "Never mind")
    gate.open("answer")
    _until(lambda: work.said("result"))

    assert take_back(git_repo, work.id, ONE)

    assert work.end().status == "done"


def test_a_stopped_agent_leaves_the_message_to_its_sender(git_repo, claude, gate):
    work = Working(git_repo, claude, gate)
    steer_task(git_repo, work.id, ONE, "Too late")

    assert stop_agent(own_worktree(git_repo, work.tasks.get(work.id)))

    assert work.end().heard == []
    assert not work.said("you")
    assert take_back(git_repo, work.id, ONE)


class Held:
    """Holds a turn just before its agent is started."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch):
        self.there, self.go = threading.Event(), threading.Event()
        usual = runner.test_hint

        def hint(*args):
            self.there.set()
            assert self.go.wait(60)
            return usual(*args)

        monkeypatch.setattr(runner, "test_hint", hint)

    def stop(self, repo: Path, task: str) -> None:
        assert self.there.wait(60)
        assert stop_task(repo, task)
        self.go.set()


def _turns(gate: Gate) -> list:
    """Each start of the agent: whether in a new session, and its prompt."""

    log = gate.path / "started"
    return [json.loads(line) for line in log.read_text().splitlines()]


def _say(repo: Path, work: Working, agent: ClaudeCode, text: str):
    start_follow_up(repo, work.id, text)
    return follow_up(repo, work.id, text, agent=agent)


def test_a_stop_before_the_agent_is_up_keeps_it_from_starting(
    git_repo, claude, gate, monkeypatch
):
    held = Held(monkeypatch)
    work = Working(git_repo, claude, gate, up=False)
    held.stop(git_repo, work.id)

    task = work.end()
    assert (task.status, task.error) == ("failed", STOPPED)
    assert work.said("error") == [STOPPED]
    assert not (gate.path / "started").exists()
    assert not stop_task(git_repo, work.id)  # it is over: nothing to stop

    # The next message starts it, and it is told what it was asked before.
    gate.open("answer")
    assert _say(git_repo, work, claude, "Rather this").status == "done"
    assert _say(git_repo, work, claude, "And then?").status == "done"
    first, second = _turns(gate)
    assert first["new"] and "**The person:** Go." in first["prompt"]
    assert first["prompt"].index("Go.") < first["prompt"].index("Rather this")
    assert not second["new"] and "Rather this" not in second["prompt"]


def test_a_message_stopped_before_the_agent_is_up_goes_with_the_next(
    git_repo, claude, gate, monkeypatch
):
    gate.open("answer")
    work = Working(git_repo, claude, gate)
    assert work.end().status == "done"

    held = Held(monkeypatch)
    turn = threading.Thread(target=_say, args=(git_repo, work, claude, "Mind this"))
    turn.start()
    held.stop(git_repo, work.id)
    turn.join(60)
    assert work.tasks.get(work.id).error == STOPPED

    assert _say(git_repo, work, claude, "And that").status == "done"
    assert _say(git_repo, work, claude, "Good").status == "done"
    _, told, last = _turns(gate)
    assert not told["new"] and "**The person:** Mind this" in told["prompt"]
    assert "Go." not in told["prompt"] and "Mind this" not in last["prompt"]


def test_a_follow_up_turn_listens_too(git_repo, claude, gate):
    work = Working(git_repo, claude, gate)
    (own_worktree(git_repo, work.tasks.get(work.id)) / "calc.py").write_text("x = 1\n")
    gate.open("answer")
    assert work.end().status == "needs_review"

    (gate.path / "answer").unlink()
    start_follow_up(git_repo, work.id, "Go on")
    # Nobody listens before the agent runs; the sender tries again.
    assert steer_task(git_repo, work.id, ONE, "Hm") == "soon"
    thread = threading.Thread(
        target=lambda: follow_up(git_repo, work.id, "Go on", agent=claude)
    )
    thread.start()
    _until(lambda: steer_task(git_repo, work.id, ONE, "Hm") == "sent")
    gate.open("step-1")
    _until(lambda: work.tasks.get(work.id).heard == [ONE])
    gate.open("answer")
    thread.join(60)
    assert work.said("you") == ["Go on", "Hm"]


@pytest.mark.parametrize(
    "changes, text",
    [
        ({}, "/context"),
        ({"mode": "plan"}, "Go ahead"),
        ({"kind": "question"}, "Hello"),
    ],
)
def test_some_messages_wait_for_the_end(git_repo, changes, text):
    tasks = TaskStore(git_repo)
    note = AnnotationStore(git_repo).create(kind="request", text="Go.", on={})
    task = dispatch(git_repo, [note.id])
    tasks.update(task.id, status="running", **changes)

    assert steer_task(git_repo, task.id, ONE, text) == "later"


def test_a_lost_connection_keeps_what_was_not_heard(tmp_path):
    class Pipe(list):
        closed = False

        def write(self, line):
            self.append(line)

        def flush(self):
            pass

        def close(self):
            self.closed = True

    talk, first, second = live_input.Talk(), Pipe(), Pipe()
    talk.open(first, "the request")
    assert talk.say(ONE, "Hello")
    talk.close()
    assert first.closed and not talk.say(TWO, "Anyone?")

    talk.open(second, "go on")

    assert len(second) == 2 and ONE in second[1] and "Hello" in second[1]


def test_a_long_message_does_not_keep_the_agents_output_waiting():
    # A picture is longer than a pipe holds, and an agent that is printing
    # reads the rest only once what it prints was read.
    read, write = os.pipe()
    talk = live_input.Talk()
    talk.open(os.fdopen(write, "w", encoding="utf-8"), "the request")
    said, seen = [], []
    picture = "x" * 1_000_000
    sender = threading.Thread(
        target=lambda: said.append(talk.say(ONE, picture)), daemon=True
    )
    sender.start()
    got = b""
    while b"xxxx" not in got:  # it is being written
        got += os.read(read, 1000)

    reader = threading.Thread(
        target=lambda: seen.append(talk.follow({"type": "result"}, "Done")),
        daemon=True,
    )
    reader.start()
    reader.join(5)

    # The answer is there, and the input stays open for the message.
    assert seen == [[{"kind": "result", "text": "Done"}]]
    while got.count(b"\n") < 2:
        got += os.read(read, 100_000)
    sender.join(5)
    assert said == [True]
    message = json.loads(got.splitlines()[1])
    assert message["message"]["content"][0]["text"] == picture
    (event,) = talk.follow({"type": "user", "isReplay": True, "uuid": ONE})
    assert event["kind"] == "you"

    # One that reaches nobody is its sender's again.
    os.close(read)
    assert not talk.say(TWO, "Anyone?")
    assert talk.take_back(TWO)


def _quiet_talk():
    written = io.StringIO()
    closed = []
    written.close = lambda: closed.append(True)  # type: ignore[method-assign]
    talk = live_input.Talk()
    talk.open(written, "Go")
    return talk, closed


def _beside(*kinds: str):
    tasks = [{"task_id": k, "task_type": k, "description": k} for k in kinds]
    return {"type": "system", "subtype": "background_tasks_changed", "tasks": tasks}


INIT = {"type": "system", "subtype": "init"}


@pytest.mark.parametrize("kind", ["local_agent", "local_workflow"])
def test_the_input_stays_open_while_agents_work_beside_it(kind, monkeypatch):
    """One of them may ask for a permission, and the agent goes on by itself."""

    monkeypatch.setattr(live_input, "GOES_ON_SECONDS", 60)
    talk, closed = _quiet_talk()
    talk.follow(_beside(kind))
    talk.follow({"type": "result"}, "Started.")
    assert not closed

    talk.follow(_beside())
    assert not closed
    talk.follow(INIT)
    talk.follow({"type": "result"}, "Both are done.")
    assert closed


def test_an_agent_that_does_not_go_on_is_let_go(monkeypatch):
    monkeypatch.setattr(live_input, "GOES_ON_SECONDS", 0.01)
    talk, closed = _quiet_talk()
    talk.follow(_beside("local_agent"))
    talk.follow({"type": "result"}, "Started.")
    talk.follow(_beside())
    _until(lambda: closed)


def test_a_server_left_running_does_not_hold_the_run_open():
    talk, closed = _quiet_talk()
    talk.follow(_beside("local_bash"))
    talk.follow({"type": "result"}, "It runs on port 8000.")
    assert closed


def test_a_workflow_is_asked_for_in_its_own_words():
    script = "export const meta = { name: 'x', description: 'Check both files' }"
    request = {"tool_name": "Workflow", "input": {"script": script}}
    asked = live_input.ask_event("r", request)
    assert asked["command"] == "workflow: Check both files"
    assert asked["text"] == script


def test_a_permission_waits_for_the_person() -> None:
    written = io.StringIO()
    written.close = lambda: None  # type: ignore[method-assign]
    talk = live_input.Talk()
    talk.open(written, "Go")
    asked = {
        "type": "control_request",
        "request_id": "r1",
        "request": {
            "subtype": "can_use_tool",
            "tool_name": "Edit",
            "input": {
                "file_path": "a.py",
                "old_string": "x = 1",
                "new_string": "x = 2",
            },
            "permission_suggestions": [
                {"type": "setMode", "mode": "acceptEdits", "destination": "local"}
            ],
        },
    }

    (event,) = talk.follow(asked)

    assert event["kind"] == "ask" and event["path"] == "a.py"
    assert event["diff"].splitlines()[1:] == ["-x = 1", "+x = 2"]
    assert talk.answer("r1", True, always=True)
    said = json.loads(written.getvalue().splitlines()[-1])["response"]
    assert said["request_id"] == "r1"
    assert said["response"]["behavior"] == "allow"
    assert said["response"]["updatedInput"] == asked["request"]["input"]
    # For this run only: nothing is written to the person's settings.
    (rule,) = said["response"]["updatedPermissions"]
    assert rule["destination"] == "session"
    # One answer each.
    assert not talk.answer("r1", False)

    talk.follow({**asked, "request_id": "r2"})
    assert talk.answer("r2", False)
    said = json.loads(written.getvalue().splitlines()[-1])["response"]["response"]
    assert said["behavior"] == "deny" and said["message"]

    # It gave up waiting by itself.
    talk.follow({**asked, "request_id": "r3"})
    (gone,) = talk.follow({"type": "control_cancel_request", "request_id": "r3"})
    assert gone == {"kind": "asked", "call": "r3", "text": "withdrawn"}
    assert not talk.answer("r3", True)


@pytest.mark.parametrize(
    "mode, flag",
    [
        ("", "auto"),
        ("manual", "default"),
        ("acceptEdits", "acceptEdits"),
        ("bypassPermissions", "bypassPermissions"),
    ],
)
def test_the_mode_the_person_chose_is_the_agent_s(
    mode: str, flag: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    monkeypatch.delenv("CODENIB_TASK_PERMISSION_MODE", raising=False)
    argv = agent_for(mode=mode)._argv(system="", schema=None, edit=True)
    assert argv[argv.index("--permission-mode") + 1] == flag


def test_codex_has_no_mode_that_asks() -> None:
    with pytest.raises(ValueError, match="no mode"):
        agent_for("codex", mode="manual")
