# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a subagent does is recorded as its own, not as the agent's."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from codenib.annotations import runner
from codenib.annotations.codex_live import CodexTalk
from codenib.annotations.events import ClaudeStream, EventLog
from codenib.annotations.live_input import ask_event
from codenib.annotations.tasks import TaskStore


def _call(ident: str, name: str, within: Optional[str] = None, **data: Any):
    block = {"type": "tool_use", "id": ident, "name": name, "input": data}
    message = {"content": [block]}
    return {"type": "assistant", "message": message, "parent_tool_use_id": within}


def _came(ident: str, content: Any, within: Optional[str] = None, **more: Any):
    block = {"type": "tool_result", "tool_use_id": ident, "content": content}
    message = {"content": [block]}
    return {"type": "user", "message": message, "parent_tool_use_id": within, **more}


def _says(words: str, within: Optional[str] = None):
    message = {"content": [{"type": "text", "text": words}]}
    return {"type": "assistant", "message": message, "parent_tool_use_id": within}


def _read(*records: Dict[str, Any], outputs: bool = True) -> List[Dict[str, Any]]:
    stream = ClaudeStream(outputs=outputs)
    return [event for record in records for event in stream(record)]


def test_a_subagents_steps_are_marked_with_the_call_that_started_it() -> None:
    report = [{"type": "text", "text": "It doubles."}]
    framed = [
        {"type": "text", "text": "[Subagent hand-back] …\nIt doubles.\nagentId: x"}
    ]
    events = _read(
        _call("s", "Agent", description="Explain", prompt="Read a.py.\nSay what."),
        _says("Reading it.", "s"),
        _call("b", "Bash", "s", command="wc -l a.py"),
        _came("b", "2 a.py", "s"),
        _came("s", framed, tool_use_result={"status": "completed", "content": report}),
    )

    asked = {"text": "Read a.py.\nSay what.", "call": "s"}
    assert events == [
        {"kind": "run", "command": "subagent: Explain", **asked},
        {"kind": "text", "text": "Reading it.", "within": "s"},
        {"kind": "run", "command": "wc -l a.py", "call": "b", "within": "s"},
        {"kind": "out", "call": "b", "exit": 0, "output": "2 a.py", "within": "s"},
        # The answer, without what Claude Code tells its model around it.
        {"kind": "out", "call": "s", "exit": 0, "output": "It doubles."},
    ]


def test_a_subagent_beside_the_agent_ends_when_its_notice_comes() -> None:
    notice = {"type": "system", "subtype": "task_notification", "tool_use_id": "s"}
    events = _read(
        _call("s", "Agent", description="Explain", prompt="p"),
        _came("s", "launched", tool_use_result={"status": "async_launched"}),
        _says("It is under way."),
        {**notice, "status": "completed", "summary": "It doubles."},
        {**notice, "status": "completed", "summary": "Again."},
    )

    assert [e["kind"] for e in events] == ["run", "text", "out"]
    assert events[-1]["output"] == "It doubles." and events[-1]["exit"] == 0


def test_an_answer_handed_back_by_a_call_is_the_answer() -> None:
    note = "This agent's report was delivered to you as a message."
    events = _read(
        _call("s", "Agent", description="Explain", prompt="p"),
        _call("h", "SubagentHandback", "s", message="It doubles."),
        _came("s", note, tool_use_result={"status": "completed"}),
    )

    assert events[1] == {"kind": "text", "text": "It doubles.", "within": "s"}
    assert events[2]["output"] == "It doubles."


def test_a_subagent_may_start_another() -> None:
    events = _read(
        _call("s", "Agent", description="Outer", prompt="p"),
        _call("t", "Agent", "s", description="Inner", prompt="p"),
        _call("r", "Read", "t", file_path="a.py"),
        _came("t", "done", "s"),
    )

    marks = [(e["kind"], e.get("within")) for e in events]
    assert marks == [("run", None), ("run", "s"), ("read", "t"), ("out", "s")]


def test_what_a_subagent_asks_is_tied_to_it() -> None:
    """Claude Code names only the step it waits with, not whose it is."""

    stream = ClaudeStream(outputs=True)
    stream(_call("s", "Agent", description="Explain", prompt="p"))
    stream(_call("b", "Bash", "s", command="touch made.txt"))
    request = {"tool_name": "Bash", "input": {"command": "touch made.txt"}}

    asked = ask_event("r", {**request, "tool_use_id": "b"})
    assert stream.inside(asked["step"]) == "s"
    # The agent's own, or an older Claude Code's, which names no step.
    assert stream.inside("s") is None
    assert stream.inside(ask_event("r", request)["step"]) is None


def test_a_question_ends_with_the_run_that_asked_it(git_repo: Path) -> None:
    tasks = TaskStore(git_repo)
    task = tasks.create([], "change", agent="claude-code")
    log = EventLog(tasks.run_dir(task.id) / runner.EVENTS_FILE)
    emit = runner._Emitter(tasks, task.id, log, [git_repo], "Claude Code")
    emit({"kind": "ask", "call": "r", "command": "touch a", "within": "s"})
    assert tasks.get(task.id).asking == ["r"]

    emit.end()

    ask, asked = log.read()
    assert ask["within"] == "s"
    assert (asked["kind"], asked["call"], asked["text"]) == ("asked", "r", "withdrawn")
    assert tasks.get(task.id).asking == []


def test_a_subagents_edit_shows_its_lines(tmp_path: Path) -> None:
    """Claude Code sends none for it, only what was asked for."""

    file = tmp_path / "a.py"
    file.write_text("one\ntwo\nthree\n")
    edit = {"file_path": str(file), "old_string": "two", "new_string": "2\n2b"}
    stream = ClaudeStream(outputs=True)
    stream(_call("e", "Edit", "s", **edit))
    file.write_text("one\n2\n2b\nthree\n")
    (event,) = stream(_came("e", "The file has been updated", "s"))
    assert event["diff"] == "@@ -1,3 +1,4 @@\n one\n-two\n+2\n+2b\n three"

    stream(_call("w", "Write", "s", file_path=str(tmp_path / "n.py"), content="x\n"))
    (event,) = stream(_came("w", "File created successfully at: n.py", "s"))
    assert event["diff"] == "@@ -0,0 +1,1 @@\n+x"


def test_a_visitor_is_told_nothing_of_subagents() -> None:
    assert _read(_call("b", "Bash", "s", command="ls"), outputs=False) == []


def test_the_agents_last_words_wait_while_a_subagent_works(git_repo: Path) -> None:
    tasks = TaskStore(git_repo)
    task = tasks.create([], "question", agent="claude-code")
    log = EventLog(tasks.run_dir(task.id) / runner.EVENTS_FILE)
    emit = runner._Emitter(tasks, task.id, log, [git_repo], "Claude Code")

    emit({"kind": "text", "text": "All done."})
    emit({"kind": "read", "path": str(git_repo / "a.py"), "within": "s"})
    emit({"kind": "result", "text": "All done."})
    emit.end()

    kept = [(e["kind"], e.get("within")) for e in log.read()]
    assert kept == [("read", "s"), ("result", None)]


def test_a_task_lists_the_subagents_of_its_run(git_repo: Path) -> None:
    tasks = TaskStore(git_repo)
    task = tasks.create([], "question", agent="claude-code")
    log = EventLog(tasks.run_dir(task.id) / runner.EVENTS_FILE)
    emit = runner._Emitter(tasks, task.id, log, [git_repo], "Claude Code")

    def listed() -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in each.items() if k not in ("at", "ended")}
            for each in tasks.get(task.id).subagents
        ]

    for event in _read(
        _call("s", "Agent", description="Find where prices round", prompt="…"),
        _call("n", "Agent", "s", description="Read the tests", prompt="…"),
        _call("b", "Bash", "s", command="ls"),
        _came("b", "a.py", "s"),
    ):
        emit(event)
    first = {"call": "s", "name": "Find where prices round"}
    nested = {"call": "n", "name": "Read the tests", "within": "s"}
    assert listed() == [first, nested]

    for event in _read(
        _call("n", "Agent", "s", description="Read the tests", prompt="…"),
        _came("n", "There are none.", "s", is_error=False),
    )[1:]:
        emit(event)
    emit({"kind": "out", "call": "s", "exit": 1, "output": "It broke."})
    assert listed() == [{**first, "failed": True}, {**nested, "failed": False}]
    assert all(each["ended"] for each in tasks.get(task.id).subagents)


# --- Codex: each subagent is a thread of its own -------------------------------


def _codex() -> CodexTalk:
    return CodexTalk({"cwd": "/w"}, {}, "main")


def _tell(talk: CodexTalk, thread: str, method: str, **params: Any):
    return talk.follow({"method": method, "params": {"threadId": thread, **params}})


def _started(way: str, thread: str) -> Dict[str, Any]:
    if way == "spawn":
        return {
            "type": "collabAgentToolCall",
            "tool": "spawnAgent",
            "id": f"call-{thread}",
            "receiverThreadIds": [thread],
            "prompt": "Read the prices.\nThen say.",
        }
    path = "/root/read_the_prices"
    item = {"type": "subAgentActivity", "kind": "started", "id": f"call-{thread}"}
    return {**item, "agentThreadId": thread, "agentPath": path}


def test_codex_subagents_are_told_apart_in_both_its_ways() -> None:
    for way, name in (("spawn", "Read the prices."), ("activity", "Read the prices")):
        talk = _codex()
        (step,) = _tell(talk, "main", "item/completed", item=_started(way, "one"))
        assert step["command"] == f"subagent: {name}" and step["call"] == "call-one"
        assert talk.within({"threadId": "main"}) == ""
        assert talk.within({"threadId": "one"}) == "call-one"
        assert talk.within({"threadId": "unknown"}) is None

        change = {"path": "a.py", "kind": {"type": "update"}, "diff": "@@ -1 +1 @@\n+b"}
        item = {"type": "fileChange", "status": "completed", "changes": [change]}
        (edit,) = _tell(talk, "one", "item/completed", item=item)
        assert edit["within"] == "call-one" and edit["path"] == "a.py"

        said = {"type": "agentMessage", "text": "It doubles."}
        assert _tell(talk, "one", "item/completed", item=said) == []
        (ended,) = _tell(talk, "one", "turn/completed", turn={"status": "completed"})
        assert ended == {
            "kind": "out",
            "call": "call-one",
            "output": "It doubles.",
            "exit": 0,
        }
        # Its words are not the agent's answer.
        assert talk.answers == []


def test_a_codex_subagent_may_start_another_and_fail() -> None:
    talk = _codex()
    _tell(talk, "main", "item/completed", item=_started("spawn", "one"))
    (step,) = _tell(talk, "one", "item/completed", item=_started("spawn", "two"))
    assert step["within"] == "call-one"
    turn = {"status": "failed", "error": {"message": "No model"}}
    (ended,) = _tell(talk, "two", "turn/completed", turn=turn)
    assert ended["within"] == "call-one"
    assert ended["exit"] == 1 and ended["output"] == "No model"
