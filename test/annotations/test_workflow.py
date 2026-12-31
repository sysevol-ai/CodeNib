# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What the agents of a Claude Code workflow do is shown as theirs.

The records are those of a real run (Claude Code 2.1.358), cut to what is read.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

import pytest

from codenib.annotations import runner, workflow
from codenib.annotations.agents import ClaudeCode
from codenib.annotations.doing import ClaudeDoing
from codenib.annotations.events import ClaudeStream, EventLog
from codenib.annotations.live_input import ask_event
from codenib.annotations.tasks import TaskStore

SCRIPT = """export const meta = {
  name: 'check-and-fix',
  description: 'Check both files',
  phases: [{ title: 'Review' }, { title: 'Verify' }],
}
const seen = await parallel(['one', 'two'].map((n) => () => agent(n)))
"""
FLOW = {"type": "system", "tool_use_id": "w"}


def _started(folder: Path) -> List[Dict[str, Any]]:
    call = {"type": "tool_use", "id": "w", "name": "Workflow"}
    message = {"content": [{**call, "input": {"script": SCRIPT}}]}
    told = {
        "status": "async_launched",
        "taskType": "local_workflow",
        "transcriptDir": str(folder),
    }
    came = {"type": "tool_result", "tool_use_id": "w", "content": "launched"}
    return [
        {"type": "assistant", "message": message},
        {"type": "user", "message": {"content": [came]}, "tool_use_result": told},
    ]


def _part(index: int, state: str, **more: Any) -> Dict[str, Any]:
    name = ("one", "two", "three")[index - 1]
    return {
        "type": "workflow_agent",
        "index": index,
        "label": f"review:{name}",
        "phaseTitle": "Review",
        "agentId": f"a{index}",
        "promptPreview": f"Review {name}",
        "state": state,
        "startedAt": 1,
        **more,
    }


def _progress(*parts: Dict[str, Any]) -> Dict[str, Any]:
    phase = {"type": "workflow_phase", "index": 1, "title": "Review"}
    return {**FLOW, "subtype": "task_progress", "workflow_progress": [phase, *parts]}


def _wrote(folder: Path, agent: str, *records: Dict[str, Any]) -> None:
    with (folder / f"agent-{agent}.jsonl").open("a", encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record) + "\n")


def _ran(ident: str, command: str) -> Dict[str, Any]:
    block = {"type": "tool_use", "id": ident, "name": "Bash"}
    message = {"content": [{**block, "input": {"command": command}}]}
    return {"type": "assistant", "message": message}


def _came(ident: str, output: str) -> Dict[str, Any]:
    block = {"type": "tool_result", "tool_use_id": ident, "content": output}
    return {"type": "user", "message": {"content": [block]}, "toolUseResult": {}}


def _said(words: str) -> Dict[str, Any]:
    message = {"content": [{"type": "text", "text": words}]}
    return {"type": "assistant", "message": message}


@pytest.fixture
def stream(tmp_path: Path) -> ClaudeStream:
    reader = ClaudeStream(outputs=True)
    events = [e for record in _started(tmp_path) for e in reader(record)]
    assert events == [
        {
            "kind": "run",
            "command": "workflow: Check both files",
            "text": SCRIPT.strip(),
            "call": "w",
        }
    ]
    return reader


def test_each_agent_shows_with_its_phase_and_steps(stream, tmp_path: Path) -> None:
    waits = _part(2, "start", startedAt=None)
    (one,) = stream(_progress(_part(1, "start"), waits))
    assert one == {
        "kind": "run",
        "command": "subagent: review:one",
        "text": "Review one",
        "call": "w/1",
        "phase": "Review",
        "within": "w",
    }

    # What it was asked, framed by Claude Code, is not a step.
    asked = {"type": "user", "message": {"content": "[Workflow harness] Review one"}}
    _wrote(tmp_path, "a1", asked, _ran("b", "wc -l one"))
    (step,) = stream(_progress(_part(1, "progress")))
    assert (step["command"], step["within"]) == ("wc -l one", "w/1")

    answer = "It is fine. " + "word " * 100
    _wrote(tmp_path, "a1", _came("b", "2 one"), _said(answer))
    done = _part(1, "done", resultPreview=answer[:90] + "…")
    out, said, over = stream(_progress(done))
    assert (out["output"], out["within"]) == ("2 one", "w/1")
    assert said["text"] == answer.strip() or said["text"] == answer
    # The stream cuts a long answer; its file does not.
    assert over["output"] == said["text"] and over["exit"] == 0
    assert (over["call"], over["within"]) == ("w/1", "w")
    assert stream(_progress(done)) == []


def test_a_line_half_written_is_read_once_it_is_whole(stream, tmp_path: Path) -> None:
    stream(_progress(_part(1, "start")))
    line = json.dumps(_ran("b", "ls"))
    file = tmp_path / "agent-a1.jsonl"
    file.write_text(line[:20])
    assert stream(_progress(_part(1, "progress"))) == []
    file.write_text(line + "\n")
    (step,) = stream(_progress(_part(1, "progress")))
    assert step["command"] == "ls"


def test_one_that_fails_says_why_and_the_rest_ends_with_it(stream) -> None:
    stream(_progress(_part(1, "start"), _part(2, "start")))
    failed = _part(1, "error", error="API Error: 400 no such model")
    (over,) = stream(_progress(failed))
    assert (over["exit"], over["output"]) == (1, "API Error: 400 no such model")

    notice = {**FLOW, "subtype": "task_notification", "status": "stopped"}
    left, whole = stream({**notice, "summary": "It was stopped"})
    assert (left["call"], left["exit"]) == ("w/2", 1)
    assert whole == {"kind": "out", "call": "w", "output": "It was stopped", "exit": 1}


def test_a_workflow_ends_when_its_notice_comes(stream) -> None:
    stream(_progress(_part(1, "done", resultPreview="Fine.")))
    notice = {**FLOW, "subtype": "task_notification", "status": "completed"}
    (over,) = stream({**notice, "summary": "Dynamic workflow completed"})
    assert over == {"kind": "out", "call": "w", "output": "", "exit": 0}


def test_what_an_agent_asks_is_tied_to_it(stream, tmp_path: Path) -> None:
    """It may ask before the stream has told that it is at work."""

    about = {"description": "review:one", "workflowPhase": "Review"}
    (tmp_path / "agent-a1.meta.json").write_text(json.dumps(about))
    request = {
        "subtype": "can_use_tool",
        "tool_name": "Bash",
        "input": {"command": "touch x"},
        "agent_id": "a1",
        "tool_use_id": "b",
    }
    record = {"type": "control_request", "request_id": "r", "request": request}
    (one,) = stream(record)
    assert one["command"] == "subagent: review:one" and one["phase"] == "Review"
    assert stream.inside(ask_event("r", request)["step"]) == one["call"]

    # Told of now, it is not another one.
    assert stream(_progress(_part(1, "progress"))) == []
    (over,) = stream(_progress(_part(1, "done", resultPreview="Fine.")))
    assert over["call"] == one["call"]


def test_an_agents_name_cannot_lead_out_of_its_folder(stream, tmp_path: Path) -> None:
    (tmp_path.parent / "agent-x.jsonl").write_text(json.dumps(_ran("b", "ls")) + "\n")
    (one,) = stream(_progress(_part(1, "start", agentId="/../../agent-x")))
    assert one["call"] == "w/1"


@pytest.mark.parametrize(
    "data, name",
    [
        ({"script": SCRIPT}, "Check both files"),
        ({"script": "export const meta = {name: `it\\'s`}"}, "it's"),
        ({"script": "agent('x')", "name": "review"}, "review"),
        ({"scriptPath": "/w/check-all.js"}, "check-all"),
        ({}, "A workflow"),
    ],
)
def test_a_workflow_is_called_what_its_script_says(data, name: str) -> None:
    assert workflow.named(data) == name


def test_a_thread_lists_the_workflow_and_counts_its_agents(git_repo: Path) -> None:
    tasks = TaskStore(git_repo)
    task = tasks.create([], "change", agent="claude-code")
    log = EventLog(tasks.run_dir(task.id) / runner.EVENTS_FILE)
    emit = runner._Emitter(tasks, task.id, log, [git_repo], "Claude Code")

    def listed() -> List[Dict[str, Any]]:
        return [
            {k: v for k, v in each.items() if k not in ("at", "ended")}
            for each in tasks.get(task.id).subagents
        ]

    reader = ClaudeStream(outputs=True)
    records = [
        *_started(git_repo),
        _progress(_part(1, "start"), _part(2, "start")),
        _progress(_part(1, "done", resultPreview="Fine.")),
    ]
    for event in [e for record in records for e in reader(record)]:
        emit(event)
    whole = {"call": "w", "name": "Check both files", "agents": 2, "over": 1}
    assert listed() == [whole]
    assert [e.get("phase") for e in log.read()] == [None, "Review", "Review", None]

    notice = {**FLOW, "subtype": "task_notification", "status": "completed"}
    for event in reader(notice):
        emit(event)
    assert listed() == [{**whole, "over": 2, "failed": False}]


def test_what_goes_on_beside_the_answer_is_said() -> None:
    now = ClaudeDoing()
    task = {"task_type": "local_workflow", "description": "Check both files"}
    changed = {"type": "system", "subtype": "background_tasks_changed"}
    now({**changed, "tasks": [task]})
    (doing,) = now({"type": "result"})
    assert (doing["what"], doing["text"]) == ("workflow", "Check both files")
    now({**changed, "tasks": []})
    assert now({"type": "result"}) == [{"kind": "doing", "what": ""}]


def test_only_a_change_on_the_persons_machine_may_start_one() -> None:
    agent = ClaudeCode()
    agent.trusted = True
    assert "Workflow" in agent._tools(True).split(",")
    assert "Workflow" not in agent._tools(False).split(",")
    agent.trusted = False
    assert "Workflow" not in agent._tools(True).split(",")
