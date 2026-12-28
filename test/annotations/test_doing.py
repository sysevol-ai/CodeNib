# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What an agent does at this moment, read from what it prints."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import pytest

from codenib.annotations import doing as live
from codenib.annotations.doing import ClaudeDoing, CodexDoing, doing, set_doing, stamp


def _told(reader, records: List[Dict[str, Any]]) -> List[str]:
    """Each change, as ``what on``; a count alone is left out."""

    seen: List[str] = []
    for record in records:
        for event in reader(record):
            assert event["kind"] == "doing"
            assert not event["what"] or event["what"] in live.KINDS
            on = event.get("path") or event.get("command") or event.get("text") or ""
            line = f"{event['what']} {on}".strip()
            if not seen or seen[-1] != line:
                seen.append(line)
    return seen


def _part(**event) -> Dict[str, Any]:
    return {"type": "stream_event", "event": event}


def _starts(kind: str, **more) -> Dict[str, Any]:
    return _part(type="content_block_start", content_block={"type": kind, **more})


def _delta(kind: str, **more) -> Dict[str, Any]:
    return _part(type="content_block_delta", delta={"type": kind, **more})


def _calls(ident: str, name: str, **data) -> Dict[str, Any]:
    block = {"type": "tool_use", "id": ident, "name": name, "input": data}
    return {"type": "assistant", "message": {"content": [block]}}


def _result(ident: str) -> Dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": ident, "content": "ok"}
    return {"type": "user", "message": {"content": [block]}}


ASKED = {"type": "system", "subtype": "status", "status": "requesting"}


def test_claude_is_followed_from_thought_to_command() -> None:
    told = _told(
        ClaudeDoing(),
        [
            {"type": "system", "subtype": "init"},
            ASKED,
            _part(type="message_start"),
            _starts("thinking"),
            _delta("thinking_delta", thinking="The total is off by one."),
            _starts("text"),
            _delta("text_delta", text="I look first."),
            _starts("tool_use", name="Bash"),
            _calls("a", "Bash", command="make test"),
            _part(type="message_stop"),
            _result("a"),
            ASKED,
            _starts("tool_use", name="Read"),
            _calls("b", "Read", file_path="calc.py"),
            _calls("c", "Grep", pattern="total"),
            _result("c"),
            _result("b"),
            _calls("d", "Agent", description="Look at the tests", prompt="…"),
            _result("d"),
            {"type": "system", "subtype": "status", "status": "compacting"},
            {"type": "result"},
        ],
    )
    assert told == [
        "waiting",
        "thinking",
        "writing",
        "command",
        "running make test",
        "waiting",
        "reading calc.py",
        "searching total",
        "reading calc.py",  # still under way when the search is over
        "waiting",
        "subagent Look at the tests",
        "waiting",
        "compacting",
        "",
    ]


def test_an_edit_names_its_file_while_it_is_written() -> None:
    told = _told(
        ClaudeDoing(),
        [
            _starts("tool_use", name="Write"),
            _delta("input_json_delta", partial_json='{"file_pa'),
            _delta("input_json_delta", partial_json='th": "/w/a \\"b\\".py", "con'),
            _delta("input_json_delta", partial_json='tent": "x = 1'),
        ],
    )
    assert told == ["editing", 'editing /w/a "b".py']


def test_thought_that_is_kept_back_still_counts() -> None:
    reader = ClaudeDoing()
    (first,) = reader(
        {"type": "system", "subtype": "thinking_tokens", "estimated_tokens_delta": 50}
    )
    assert (first["what"], first["tokens"]) == ("thinking", 50)
    (exact,) = reader(_part(type="message_delta", usage={"output_tokens": 300}))
    assert (exact["what"], exact["tokens"]) == ("thinking", 300)
    reader(_part(type="message_stop"))
    reader(_part(type="message_start"))
    reader(_starts("text"))
    (more,) = reader(_delta("text_delta", text="word " * 80))
    assert (more["what"], more["tokens"]) == ("writing", 400)


def test_calls_made_together_are_each_waited_for() -> None:
    both = _calls("a", "Read", file_path="a.py")
    both["message"]["content"] += _calls("b", "Bash", command="make")["message"][
        "content"
    ]
    told = _told(ClaudeDoing(), [both, _result("b"), _result("a")])
    assert told == ["running make", "reading a.py", "waiting"]


def test_what_a_subagent_does_is_not_told_as_the_agents_own() -> None:
    reader = ClaudeDoing()
    reader(_calls("d", "Agent", description="Look", prompt="…"))
    assert (
        reader({**_calls("x", "Read", file_path="a"), "parent_tool_use_id": "d"}) == []
    )


@pytest.mark.parametrize("app_server", [True, False])
def test_codex_is_followed_in_both_its_forms(app_server: bool) -> None:
    def item(when: str, kind: str, ident: str, **more) -> Dict[str, Any]:
        if app_server:
            head, *rest = kind.split("_")
            camel = head + "".join(word.title() for word in rest)
            said = {"item": {"type": camel, "id": ident, **more}}
            return {"method": f"item/{when}", "params": said}
        return {"type": f"item.{when}", "item": {"type": kind, "id": ident, **more}}

    begins = {"method": "turn/started"} if app_server else {"type": "turn.started"}
    ends = {"method": "turn/completed"} if app_server else {"type": "turn.completed"}
    told = _told(
        CodexDoing(),
        [
            begins,
            item("started", "reasoning", "r"),
            item("completed", "reasoning", "r"),
            item("started", "command_execution", "1", command="bash -lc 'make test'"),
            item("completed", "command_execution", "1", command="make test"),
            item("started", "command_execution", "2", command="cat calc.py"),
            item("started", "file_change", "3", changes=[{"path": "calc.py"}]),
            item("completed", "file_change", "3"),
            item("completed", "command_execution", "2"),
            ends,
        ],
    )
    assert told == [
        "waiting",
        "thinking",
        "waiting",
        "running make test",
        "waiting",
        "reading calc.py",
        "editing calc.py",
        "reading calc.py",
        "waiting",
        "",
    ]


def test_a_call_whose_result_is_not_told_ends_with_the_next_request() -> None:
    reader = ClaudeDoing()
    told = _told(reader, [_calls("a", "Read", file_path="a.py"), ASKED])
    assert told == ["reading a.py", "waiting"]
    # A subagent asks the model while the call that started it goes on.
    told = _told(
        reader,
        [
            _calls("s", "Agent", description="Look", prompt="…"),
            ASKED,
            _part(type="message_start"),
        ],
    )
    assert told == ["subagent Look", "waiting"]


def test_codex_says_that_it_tries_again() -> None:
    lost = {"error": {"message": "Reconnecting... 2/5"}, "willRetry": True}
    records = [
        {"method": "turn/started"},
        {"method": "error", "params": lost},
        {"method": "item/agentMessage/delta", "params": {"delta": "Half"}},
    ]
    assert _told(CodexDoing(), records) == ["waiting", "retrying", "writing"]


def test_codex_says_what_it_thinks_about() -> None:
    def thinks(delta: str) -> Dict[str, Any]:
        params = {"delta": delta}
        return {"method": "item/reasoning/summaryTextDelta", "params": params}

    reader = CodexDoing()
    told = _told(
        reader,
        [
            {"method": "item/started", "params": {"item": {"type": "reasoning"}}},
            thinks("**Checking the "),
            thinks("total**\n\nIt adds"),
            thinks(" one too many.**Planning the fix**"),
            {"method": "item/agentMessage/delta", "params": {"delta": "Fixed"}},
        ],
    )
    assert told == [
        "thinking",
        "thinking Checking the total",
        "thinking Planning the fix",
        "writing",
    ]
    usage = {"total": {"outputTokens": 900}, "last": {"outputTokens": 200}}
    (spent,) = reader(
        {"method": "thread/tokenUsage/updated", "params": {"tokenUsage": usage}}
    )
    assert spent["tokens"] == 200  # of this turn, not of the thread


def test_a_stretch_keeps_its_time_until_something_else_is_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [100.0]
    monkeypatch.setattr(live.time, "monotonic", lambda: clock[0])
    set_doing("t", {"kind": "doing", "what": "editing", "tokens": 5})
    before = stamp("t")
    clock[0] = 104.0
    set_doing("t", {"kind": "doing", "what": "editing", "path": "a.py", "tokens": 9})
    assert doing("t") == {"what": "editing", "path": "a.py", "tokens": 9, "seconds": 4}
    assert stamp("t") != before
    before = stamp("t")
    set_doing("t", {"kind": "doing", "what": "editing", "path": "a.py", "tokens": 50})
    assert stamp("t") == before  # a count alone is not worth waking a reader for
    set_doing("t", {"kind": "doing", "what": "running", "command": "make"})
    assert doing("t") == {"what": "running", "command": "make", "seconds": 0}
    set_doing("t", {"kind": "doing", "what": ""})
    assert doing("t") is None and stamp("t") == ""


def test_the_log_never_holds_it(git_repo: Path) -> None:
    from codenib.annotations import AnnotationStore
    from codenib.annotations.events import EVENTS_FILE, EventLog
    from codenib.annotations.runner import _Emitter, dispatch
    from codenib.annotations.tasks import TaskStore

    note = AnnotationStore(git_repo).create(kind="change", text="x", on={})
    task = dispatch(git_repo, [note.id])
    log = EventLog(TaskStore(git_repo).run_dir(task.id) / EVENTS_FILE)
    emit = _Emitter(TaskStore(git_repo), task.id, log, [git_repo], "Claude Code")
    emit({"kind": "text", "text": "Held back."})
    path = str(git_repo / "calc.py")
    emit({"kind": "doing", "what": "reading", "path": path})
    assert doing(task.id)["path"] == "calc.py"
    assert log.read() == [] and emit.held is not None
    emit.end()
    assert doing(task.id) is None


def test_a_tasks_state_tells_of_a_lost_connection_only_while_it_is(
    git_repo: Path,
) -> None:
    from codenib.annotations import AnnotationStore
    from codenib.annotations.events import EVENTS_FILE, EventLog
    from codenib.annotations.runner import _Emitter, dispatch
    from codenib.annotations.tasks import TaskStore

    note = AnnotationStore(git_repo).create(kind="change", text="x", on={})
    task, tasks = dispatch(git_repo, [note.id]), TaskStore(git_repo)
    log = EventLog(tasks.run_dir(task.id) / EVENTS_FILE)
    emit = _Emitter(tasks, task.id, log, [git_repo], "Claude Code")
    lost = "Connection lost; trying again (2 of 10)"
    emit({"kind": "wait", "text": lost})
    for what in ("retrying", "waiting"):  # the model has not answered yet
        emit({"kind": "doing", "what": what})
        assert tasks.get(task.id).progress == lost
    # It thinks again: that is no step, and may take minutes.
    emit({"kind": "doing", "what": "thinking"})
    assert tasks.get(task.id).progress == "Claude Code is working"
    emit.end()
