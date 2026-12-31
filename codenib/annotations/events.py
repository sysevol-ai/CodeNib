# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a task's agent did, as a log the person can follow while it runs.

Each line of ``<run dir>/events.jsonl`` is one event::

    {"seq": 3, "at": "2026-11-30T10:00:00Z", "kind": "edit", "path": "calc.py"}

``kind`` is one of ``EVENT_KINDS``:

- ``read``: the agent read a file (``path``) or searched (``text`` holds the
  query, ``path`` the file or folder searched, when it named one);
- ``edit``: it changed or created a file (``path``);
- ``out``: what the ``run`` or ``edit`` with the same ``call`` came to:
  a command's ``output`` and ``exit`` status, or the ``diff`` an edit made
  (only for a change on the person's own machine);
- ``run``: it ran a command (``command``), or handed work to a subagent
  (``command`` is ``subagent: <what for>``, ``text`` all it was asked, and
  its ``out`` holds the answer), or started a workflow, whose script starts
  subagents in phases (``command`` is ``workflow: <what for>``, ``text`` the
  script; each of its subagents has its ``phase``);
- ``text``: it said something on the way (``text``), or wrote or updated its
  to-do list (``text`` is the whole list as a Markdown checklist);
- ``result``: a run ended with this answer (``text``);
- ``error``: a run ended with this error (``text``);
- ``you``: the person sent this message (``text``); with a ``call``, the id
  of a message the agent heard while it worked;
- ``agent``: another agent (``text``) goes on with the thread from here;
- ``wait``: the connection to the model stayed away or was refused, and the
  agent is trying again, or the computer was asleep meanwhile (``text`` says
  so). A drop that the first new try mends is not told of;
- ``ask``: it waits for the person to allow a tool (``text``): the
  ``command``, or the ``path`` and the ``diff``; ``call`` names the request;
- ``asked``: how the ``ask`` with the same ``call`` ended (``text``:
  ``allowed``, ``always``, ``denied`` or ``withdrawn``);
- ``image``: the agent looked at a picture: ``picture`` names it in the task's
  ``pictures`` folder, ``path`` the file it was read from, if any;
- ``given``: what CodeNib sent the agent along with the request (``text``).

A step a subagent took has ``within``: the ``call`` that started the subagent.

Paths are relative to the repository. Events are appended while the agent
streams, so a running task can be followed live by asking for the events
after the last ``seq`` seen.

The agents' own streams are turned into events here: Claude Code's
``--output-format stream-json`` records (``ClaudeStream``) and Codex's
``exec --json`` events (``CodexStream``). Both only read records and keep the
session id they report; neither writes anything.
"""

from __future__ import annotations

import difflib
import json
import os
import re
import shlex
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from . import workflow
from .model import utc_now

EVENTS_FILE = "events.jsonl"
#: The first line of a ``text`` event that is the agent's to-do list.
PLAN_PREFIX = "To do:"
EVENT_KINDS = (
    "agent",
    "read",
    "edit",
    "run",
    "text",
    "result",
    "error",
    "you",
    "image",
    "given",
    "wait",
    "out",
    "ask",
    "asked",
    "letter",
    "sent",
)
MAX_TEXT = 20_000
MAX_COMMAND = 2_000
#: Of a command's output or an edit's diff: its start and its end are kept.
MAX_OUTPUT = 12_000
#: A larger file is not read again to show an edit's lines.
MAX_EDITED_FILE = 1_000_000

#: Receives one normalised event (no ``seq`` or ``at`` yet).
OnEvent = Callable[[Dict[str, Any]], None]

_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
#: path -> (file size after our last write, the next seq): skips re-reading.
_NEXT: Dict[str, tuple] = {}


def _lock(path: Path) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(path), threading.Lock())


def _clip(value: Any, limit: int) -> str:
    text = str(value or "")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _middle_out(value: Any, limit: int) -> str:
    """``value`` with whole lines left out of its middle past ``limit``."""

    text = str(value or "")
    if len(text) <= limit:
        return text
    head = text[: limit // 3].rsplit("\n", 1)[0]
    tail = text[-(limit - limit // 3) :].split("\n", 1)[-1]
    left = text.count("\n") - head.count("\n") - tail.count("\n") - 1
    return f"{head}\n… {max(left, 1)} lines left out …\n{tail}"


class EventLog:
    """The append-only event log of one task run directory."""

    def __init__(self, path: Path | str):
        self.path = Path(path)

    def _records(self) -> List[Dict[str, Any]]:
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        records = []
        for line in lines:
            try:
                record = json.loads(line)
            except ValueError:
                continue  # a line cut off by a crash
            if isinstance(record, dict) and isinstance(record.get("seq"), int):
                records.append(record)
        return records

    def last(self) -> int:
        """The number of the latest event; 0 when there is none."""

        with _lock(self.path):
            return self._next_seq() - 1

    def _next_seq(self) -> int:
        key = str(self.path)
        try:
            size = self.path.stat().st_size
        except FileNotFoundError:
            size = -1
        cached = _NEXT.get(key)
        if cached and cached[0] == size:
            return cached[1]
        records = self._records()
        return (records[-1]["seq"] + 1) if records else 1

    def append(
        self,
        kind: str,
        *,
        path: Optional[str] = None,
        command: Optional[str] = None,
        text: Optional[str] = None,
        call: Optional[str] = None,
        output: Optional[str] = None,
        diff: Optional[str] = None,
        exit: Optional[int] = None,
        picture: Optional[str] = None,
        thread: Optional[str] = None,
        name: Optional[str] = None,
        within: Optional[str] = None,
        phase: Optional[str] = None,
    ) -> Dict[str, Any]:
        if kind not in EVENT_KINDS:
            raise ValueError(f"unknown event kind {kind!r}")
        with _lock(self.path):
            seq = self._next_seq()
            record: Dict[str, Any] = {"seq": seq, "at": utc_now(), "kind": kind}
            if path:
                record["path"] = _clip(path, 1000)
            if command:
                record["command"] = _clip(command, MAX_COMMAND)
            if text:
                record["text"] = _clip(text, MAX_TEXT)
            if call:
                record["call"] = _clip(call, 200)
            if output:
                record["output"] = _middle_out(output, MAX_OUTPUT)
            if diff:
                # Cut at its end: a hunk's line numbers count from its start.
                record["diff"] = _clip(diff, MAX_OUTPUT)
            if exit is not None:
                record["exit"] = exit
            if picture:
                record["picture"] = picture
            if thread:  # the one a message is from, or went to
                record["thread"] = _clip(thread, 200)
            if name:
                record["name"] = _clip(name, 200)
            if within:
                record["within"] = _clip(within, 200)
            if phase:
                record["phase"] = _clip(phase, 200)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                size = handle.tell()
            _NEXT[str(self.path)] = (size, seq + 1)
        return record

    def read(self, after: int = 0, limit: int = 500) -> List[Dict[str, Any]]:
        """Events with ``seq`` greater than ``after``, oldest first."""

        # A task is asked of many times a second, mostly with nothing new.
        known = _NEXT.get(str(self.path))
        if known is not None and after >= known[1] - 1:
            try:
                if self.path.stat().st_size == known[0]:
                    return []
            except FileNotFoundError:
                return []
        found = [r for r in self._records() if r["seq"] > after]
        return found[: max(limit, 0)]


def search_logs(
    logs: Dict[str, Path], query: str, limit: int = 20
) -> List[Dict[str, Any]]:
    """The tasks whose steps mention every word of ``query``, newest first.

    ``logs`` maps a task id to its event log. Each hit names the first
    matching step: ``{"task", "seq", "kind", "snippet"}``, the snippet a
    short piece of its text around the first word.
    """

    words = [w.lower() for w in query.split() if w.strip()]
    if not words:
        return []
    hits: List[Dict[str, Any]] = []
    for task_id, path in reversed(list(logs.items())):
        for record in EventLog(path)._records():
            body = " ".join(
                str(record.get(key) or "") for key in ("text", "command", "path")
            )
            low = body.lower()
            if not all(word in low for word in words):
                continue
            at = low.find(words[0])
            start = max(0, at - 60)
            snippet = " ".join(body[start : at + 140].split())
            hits.append(
                {
                    "task": task_id,
                    "seq": record["seq"],
                    "kind": record.get("kind", ""),
                    "snippet": ("…" if start else "") + snippet,
                }
            )
            break
        if len(hits) >= limit:
            break
    return hits


# --- Paths -----------------------------------------------------------------


def _prefixes(root: Path) -> List[str]:
    found = []
    for candidate in (str(root), os.path.realpath(root)):
        candidate = candidate.rstrip("/")
        if not candidate:
            continue
        found.append(candidate)
        # macOS reports /private/var/... for /var/... and the other way round.
        if candidate.startswith("/private/"):
            found.append(candidate[len("/private") :])
        else:
            found.append("/private" + candidate)
    return list(dict.fromkeys(found))


def relative_path(path: str, roots: Sequence[Path]) -> str:
    """``path`` relative to the first of ``roots`` it lies in, else as given."""

    text = str(path or "").strip()
    for root in roots:
        for prefix in _prefixes(root):
            if text == prefix:
                return "."
            if text.startswith(prefix + "/"):
                text = text[len(prefix) + 1 :]
                break
        else:
            continue
        break
    while text.startswith("./"):
        text = text[2:]
    return text


def relativize(event: Dict[str, Any], roots: Sequence[Path]) -> Dict[str, Any]:
    """The event with its path, and paths inside its command, made relative."""

    event = dict(event)
    if event.get("path"):
        event["path"] = relative_path(event["path"], roots)
    if event.get("command"):
        command = str(event["command"])
        # Going to the folder it is already in says nothing.
        for prefix in _prefixes(roots[0]) if roots else ():
            here = rf"\s*cd\s+(['\"]?){re.escape(prefix)}/?\1[ \t]*(?:&&|;|\n)\s*"
            command = re.sub(rf"\A{here}(?=\S)", "", command)
        for root in roots:
            for prefix in _prefixes(root):
                command = command.replace(prefix + "/", "")
        event["command"] = command
    # What a subagent says is also its answer, which the agent gets as output.
    said = event.get("text") and (event.get("within") or event["kind"] == "run")
    for name in ("output", "text") if said else ("output",):
        if event.get(name):
            words = str(event[name])
            for root in roots:
                for prefix in _prefixes(root):
                    words = words.replace(prefix + "/", "")
            event[name] = words
    return event


# --- Claude Code -----------------------------------------------------------

_CLAUDE_READ = {"Read": "file_path", "NotebookRead": "notebook_path"}
_CLAUDE_EDIT = {
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "Write": "file_path",
    "NotebookEdit": "notebook_path",
}


#: What the command of a step that hands work to a subagent starts with.
SUBAGENT = "subagent: "
#: And of one that starts a workflow.
WORKFLOW = "workflow: "


def subagent_event(what: str, prompt: str = "") -> Dict[str, Any]:
    """The step that hands work to a subagent."""

    line = (what.strip().splitlines() or [""])[0][:200]
    return {"kind": "run", "command": f"{SUBAGENT}{line}", "text": prompt.strip()}


def workflow_step(data: Dict[str, Any]) -> Dict[str, Any]:
    """The step that starts a workflow."""

    what = workflow.named(data).splitlines()[0][:200]
    script = str(data.get("script") or "").strip()
    return {"kind": "run", "command": f"{WORKFLOW}{what}", "text": script}


def connector_event(server: str, tool: str, data: Any) -> Dict[str, Any]:
    """The step that calls a tool of an MCP server."""

    data = data if isinstance(data, dict) else {}
    words = [
        f"{key}: {value if isinstance(value, str) else json.dumps(value)}"
        for key, value in data.items()
        if value not in ("", None, False)
    ]
    step = {"kind": "run", "command": f"{server}: {tool}"}
    return {**step, "text": "\n".join(words)} if words else step


def _report(result: Any, said: str) -> str:
    """What a subagent answered, without what Claude Code tells its model
    around it."""

    content = result.get("content") if isinstance(result, dict) else None
    return _result_text(content) if content else said


def _claude_tool(name: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if name in _CLAUDE_READ and data.get(_CLAUDE_READ[name]):
        return {"kind": "read", "path": str(data[_CLAUDE_READ[name]])}
    if name in _CLAUDE_EDIT and data.get(_CLAUDE_EDIT[name]):
        return {"kind": "edit", "path": str(data[_CLAUDE_EDIT[name]])}
    if name in ("Grep", "Glob") and data.get("pattern"):
        event: Dict[str, Any] = {
            "kind": "read",
            "text": f"{name.lower()} {data['pattern']}",
        }
        if data.get("path"):
            event["path"] = str(data["path"])
        return event
    if name == "LS" and data.get("path"):
        return {"kind": "read", "path": str(data["path"]), "text": "list"}
    if name in ("Bash", "PowerShell") and data.get("command"):
        return {"kind": "run", "command": str(data["command"])}
    if name in ("Agent", "Task") and (data.get("description") or data.get("prompt")):
        what = str(data.get("description") or data.get("prompt") or "").strip()
        return subagent_event(what, str(data.get("prompt") or ""))
    if name == "Workflow":
        return workflow_step(data)
    if name.startswith("mcp__") and name.count("__") >= 2:
        _, server, tool = name.split("__", 2)
        return connector_event(server, tool, data)
    # StructuredOutput carries the final result, which the runner records;
    # the to-do tools are turned into a checklist by ``ClaudeStream``.
    return None


class _Plan:
    """The agent's to-do list, from TodoWrite (the whole list each time) or
    TaskCreate/TaskUpdate (one item at a time, numbered as created)."""

    def __init__(self) -> None:
        self.items: List[Dict[str, str]] = []

    def take(self, name: str, data: Dict[str, Any]) -> bool:
        """Apply one to-do tool call; True when the list changed."""

        if name == "TodoWrite" and isinstance(data.get("todos"), list):
            self.items = [
                {
                    "id": str(index + 1),
                    "text": str(todo.get("content") or "").strip(),
                    "status": str(todo.get("status") or "pending"),
                }
                for index, todo in enumerate(data["todos"])
                if isinstance(todo, dict) and str(todo.get("content") or "").strip()
            ]
            return True
        if name == "TaskCreate" and str(data.get("subject") or "").strip():
            self.items.append(
                {
                    "id": str(len(self.items) + 1),
                    "text": str(data["subject"]).strip(),
                    "status": "pending",
                }
            )
            return True
        if name == "TaskUpdate":
            wanted = str(data.get("taskId") or data.get("id") or "")
            item = next((i for i in self.items if i["id"] == wanted), None)
            if item is None:
                return False
            status = data.get("status")
            if status == "deleted":
                self.items = [i for i in self.items if i is not item]
                return True
            changed = False
            if isinstance(status, str) and status != item["status"]:
                item["status"], changed = status, True
            if str(data.get("subject") or "").strip():
                item["text"], changed = str(data["subject"]).strip(), True
            return changed
        return False

    def checklist(self) -> str:
        lines = [
            (
                f"- [x] {item['text']}"
                if item["status"] == "completed"
                # The item being worked on stands out, as in Claude Code.
                else (
                    f"- [ ] **{item['text']}**"
                    if item["status"] == "in_progress"
                    else f"- [ ] {item['text']}"
                )
            )
            for item in self.items
        ]
        return PLAN_PREFIX + "\n" + "\n".join(lines) if lines else ""


def is_api_error(record: Dict[str, Any]) -> bool:
    """Whether an ``assistant`` record is Claude Code reporting a failed
    request, not words of the model's."""

    return bool(record.get("is_api_error_message") or record.get("isApiErrorMessage"))


#: What Claude Code calls the work of agents that goes on beside its own.
_BESIDE = {"local_agent": "subagent", "local_workflow": "workflow"}


def beside(record: Dict[str, Any]) -> List[Tuple[str, Dict[str, Any]]]:
    """The agents' work that goes on beside the agent's own, by what it is, as a
    ``background_tasks_changed`` tells it. Its answer is not its last word while
    there is some. A command left running, such as a server, does not count."""

    tasks = record.get("tasks")
    return [
        (_BESIDE[task["task_type"]], task)
        for task in (tasks if isinstance(tasks, list) else [])
        if isinstance(task, dict) and task.get("task_type") in _BESIDE
    ]


#: Seconds a computer sleeps before the person is told that it did.
_ASLEEP = 20.0
ASLEEP = "This computer was asleep; trying again"
#: Milliseconds before the first new try up to which a drop is a passing one.
_PASSING = 5_000


def passes(record: Dict[str, Any]) -> bool:
    """Whether an ``api_retry`` is the first after a drop, and comes at once.

    Connections drop now and then, mostly one left open between two requests,
    and the first new try nearly always gets through.
    """

    delay = record.get("retry_delay_ms")
    return (
        record.get("attempt") == 1
        and record.get("error_status") is None
        and isinstance(delay, (int, float))
        and delay <= _PASSING
    )


def _retry_text(record: Dict[str, Any]) -> str:
    """What an ``api_retry`` record says, for the person."""

    status = record.get("error_status")
    if status == 429:
        why = "Claude is limiting requests"
    elif isinstance(status, int) and status >= 500:
        why = f"Claude is not answering ({status})"
    elif isinstance(status, int):
        why = f"Claude refused the request ({status})"
    else:
        why = "Connection lost"
    attempt, most = record.get("attempt"), record.get("max_retries")
    count = f" ({attempt} of {most})" if attempt and most else ""
    # A long wait is named: the window leaves a first try out once it is over,
    # unless it says so.
    delay = record.get("retry_delay_ms")
    long = isinstance(delay, (int, float)) and delay > _PASSING
    return f"{why}; trying again{f' in {delay / 1000:.0f}s' if long else ''}{count}"


_EXIT = re.compile(r"\A(?:Error: )?Exit code (\d+)\n?")
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")


def _patch_text(result: Any) -> str:
    """The diff in an Edit's or Write's ``tool_use_result``."""

    if not isinstance(result, dict):
        return ""
    lines: List[str] = []
    for hunk in result.get("structuredPatch") or []:
        if isinstance(hunk, dict) and isinstance(hunk.get("lines"), list):
            lines.append(
                f"@@ -{hunk.get('oldStart')},{hunk.get('oldLines')} "
                f"+{hunk.get('newStart')},{hunk.get('newLines')} @@"
            )
            lines += [str(line) for line in hunk["lines"]]
    content = result.get("content")
    if not lines and result.get("type") == "create" and isinstance(content, str):
        made = content.splitlines()
        lines = [f"@@ -0,0 +1,{len(made)} @@"] + [f"+{line}" for line in made]
    return "\n".join(lines)


def _edit_lines(data: Dict[str, Any], said: str) -> str:
    """The diff of an edit just made, from what was asked for and the file as
    it is now: a subagent's edits come without one."""

    path = Path(str(data.get("file_path") or ""))
    if isinstance(data.get("content"), str):
        new = "created" in said[:200]
        return _patch_text({"type": "create", **data}) if new else ""
    try:
        if path.stat().st_size > MAX_EDITED_FILE:
            return ""
        now = before = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    for edit in reversed(data.get("edits") or [data]):
        old, new = str(edit.get("old_string") or ""), str(edit.get("new_string") or "")
        if not new or new not in before:
            return ""  # what was there cannot be told
        before = before.replace(new, old, -1 if edit.get("replace_all") else 1)
    lines = difflib.unified_diff(before.splitlines(), now.splitlines(), lineterm="")
    return "\n".join(list(lines)[2:])


def _result_text(content: Any) -> str:
    if isinstance(content, list):
        content = "\n".join(
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        )
    return _ANSI.sub("", str(content or ""))


def _pictures(content: Any) -> List[str]:
    """The pictures, in base64, a tool gave the agent."""

    found = []
    for part in content if isinstance(content, list) else []:
        source = part.get("source") if isinstance(part, dict) else None
        if isinstance(source, dict) and source.get("type") == "base64":
            found.append(str(source.get("data") or ""))
    return found


#: What each task's agent is in the middle of saying. Only the person watching
#: has a use for half a sentence, so it is kept here and never in the log.
_SAYING: Dict[str, str] = {}


def set_saying(task_id: str, text: str) -> None:
    if text:
        _SAYING[task_id] = text
    else:
        _SAYING.pop(task_id, None)


def saying(task_id: str) -> str:
    return _SAYING.get(task_id, "")


class ClaudeStream:
    """Claude Code ``stream-json`` records -> events, and the session id."""

    def __init__(self, outputs: bool = False) -> None:
        self.session = ""
        #: The id Claude Code saved the agent's latest message under.
        self.message = ""
        self.plan = _Plan()
        #: Whether to tell what commands print and edits change, too.
        self.outputs = outputs
        #: Calls shown whose result has not come yet: id -> kind.
        self._open: Dict[str, str] = {}
        #: Each subagent's to-do list, and the calls made by subagents.
        self._plans: Dict[str, _Plan] = {}
        self._inside: Dict[str, str] = {}
        #: The workflows under way, by the call that started each.
        self._flows: Dict[str, workflow.Flow] = {}
        #: What a subagent handed back as its answer, by the call it is for.
        self._reports: Dict[str, str] = {}
        #: What each edit under way was asked to do.
        self._edits: Dict[str, Dict[str, Any]] = {}
        #: Files being read: id -> path, to say where a picture is from.
        self._reads: Dict[str, str] = {}
        #: The words of the block being written, as they come.
        self._words: List[str] = []
        self._clocks = time.time(), time.monotonic()
        #: Seconds slept since the model was last heard, not told yet.
        self._asleep = 0.0

    def _slept(self) -> float:
        """Seconds this computer slept since the last record: only the clock on
        the wall goes on meanwhile."""

        wall, steady = self._clocks
        self._clocks = time.time(), time.monotonic()
        return (self._clocks[0] - wall) - (self._clocks[1] - steady)

    def _partial(self, event: Any) -> List[Dict[str, Any]]:
        """A ``saying`` event with the words so far of an unfinished block."""

        if not isinstance(event, dict):
            return []
        if event.get("type") in ("message_start", "content_block_start"):
            self._words = []
            return []
        delta = event.get("delta")
        if event.get("type") != "content_block_delta" or not isinstance(delta, dict):
            return []
        if delta.get("type") != "text_delta":
            return []
        self._words.append(str(delta.get("text") or ""))
        return [{"kind": "saying", "text": "".join(self._words)}]

    def _results(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        message = record.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        events: List[Dict[str, Any]] = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            call = str(block.get("tool_use_id") or "")
            source = self._reads.pop(call, "")
            events += [
                {"kind": "image", "path": source, "image": data}
                for data in _pictures(block.get("content"))
            ]
            kind = self._open.pop(call, "")
            asked = self._edits.pop(call, {})
            if not kind:
                continue
            event: Dict[str, Any] = {"kind": "out", "call": call}
            said = _result_text(block.get("content"))
            failed = bool(block.get("is_error"))
            if kind == "subagent":
                told = record.get("tool_use_result")
                if isinstance(told, dict) and told.get("status") == "async_launched":
                    # It works beside the agent; a notice tells its end.
                    self._open[call] = "beside"
                    if told.get("taskType") == "local_workflow":
                        folder = str(told.get("transcriptDir") or "")
                        flow = workflow.Flow(call, folder, self._subagent)
                        self._flows[call] = flow
                    continue
                said = self._reports.pop(call, "") or _report(told, said)
            if kind == "edit" and not failed:
                event["diff"] = _patch_text(record.get("tool_use_result"))
                if not event["diff"] and record.get("parent_tool_use_id"):
                    event["diff"] = _edit_lines(asked, said)
            else:
                code = _EXIT.match(said)
                event["exit"] = int(code.group(1)) if code else int(failed)
                event["output"] = (said[code.end() :] if code else said).rstrip()
            events.append(event)
        return events

    def __call__(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not isinstance(record, dict):
            return []
        slept = self._slept()
        # A subagent or a notice may be heard first after a sleep. Only the
        # model's own words end it; those that came with it may be older.
        heard = record.get("type") in ("assistant", "stream_event")
        if heard and not record.get("parent_tool_use_id") and not is_api_error(record):
            self._asleep = 0.0
        self._asleep += slept
        session = record.get("session_id")
        if isinstance(session, str) and session:
            self.session = session
        # A subagent's own steps come with the id of the call that started it.
        within = record.get("parent_tool_use_id")
        if within:
            return self._subagent(record, str(within)) if self.outputs else []
        within_flows = self._workflows(record) if self._flows else []
        if (
            record.get("subtype") == "task_notification"
            and self._open.get(str(record.get("tool_use_id"))) == "beside"
        ):
            call = str(record["tool_use_id"])
            del self._open[call]
            if self._flows.pop(call, None):
                # Its agents' answers are there, and its own is for the agent.
                failed = record.get("status") != "completed"
                said = str(record.get("summary") or "") if failed else ""
                over = {"kind": "out", "call": call, "output": said}
                return [*within_flows, {**over, "exit": int(failed)}]
            ended = {"kind": "out", "call": call, "within": self._inside.get(call)}
            told = str(record.get("summary") or "")
            ended["output"] = self._reports.pop(call, "") or told
            return [{**ended, "exit": int(record.get("status") != "completed")}]
        if within_flows:
            return within_flows
        if record.get("type") == "stream_event":
            return self._partial(record.get("event"))
        if record.get("type") == "system" and record.get("subtype") == "api_retry":
            if self._asleep > _ASLEEP:
                self._asleep = 0.0
                return [{"kind": "wait", "text": ASLEEP}]
            if passes(record):
                return []
            return [{"kind": "wait", "text": _retry_text(record)}]
        if (
            record.get("type") == "user"
            and record.get("isSynthetic")
            and "cut off mid-stream" in json.dumps(record.get("message"))
        ):
            # Claude Code asks the model to go on from where the reply broke.
            return []
        if record.get("type") == "user":
            return self._results(record)
        if record.get("type") != "assistant" or is_api_error(record):
            # A failed request ends the run with the same words, as its error;
            # one after the answer was given changes nothing.
            return []
        self.message = str(record.get("uuid") or "")
        return self._steps(record, self.plan)

    def _workflows(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        """What the agents of the workflows under way did, as this tells of one."""

        flow = self._flows.get(str(record.get("tool_use_id") or ""))
        if flow and record.get("subtype") == "task_progress":
            items = record.get("workflow_progress")
            return flow.progress(items) if isinstance(items, list) else flow.read()
        if flow and record.get("subtype") == "task_notification":
            return flow.end()
        request = record.get("request")
        if record.get("type") == "control_request" and isinstance(request, dict):
            events = []
            agent, step = str(request.get("agent_id")), str(request.get("tool_use_id"))
            for each in self._flows.values():
                events += each.heard(agent) + each.read()
                if whose := each.whose(agent):
                    self._inside.setdefault(step, whose)
            return events
        return []

    def inside(self, call: str) -> Optional[str]:
        """The call that started the subagent which made this one, if one did."""

        return self._inside.get(call)

    def _subagent(self, record: Dict[str, Any], within: str) -> List[Dict[str, Any]]:
        """What a subagent did or was told, marked as its own."""

        if record.get("type") == "user":
            events = self._results(record)
        elif record.get("type") == "assistant" and not is_api_error(record):
            events = self._steps(record, self._plans.setdefault(within, _Plan()))
        else:
            return []
        for event in events:
            if event.get("call"):  # one may start another
                self._inside[event["call"]] = within
        return [{**event, "within": within} for event in events]

    def _steps(self, record: Dict[str, Any], plan: _Plan) -> List[Dict[str, Any]]:
        message = record.get("message") or {}
        content = message.get("content") if isinstance(message, dict) else None
        events: List[Dict[str, Any]] = []
        planned = False
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and str(block.get("text") or "").strip():
                events.append({"kind": "text", "text": str(block["text"]).strip()})
            elif block.get("type") == "tool_use":
                name = str(block.get("name") or "")
                data = block.get("input")
                data = data if isinstance(data, dict) else {}
                if name == "SubagentHandback" and data.get("message"):
                    # Its answer, given by a call where it is not its last words.
                    report = str(data["message"]).strip()
                    self._reports[str(record.get("parent_tool_use_id"))] = report
                    events.append({"kind": "text", "text": report})
                    continue
                if plan.take(name, data):
                    planned = True
                    continue
                event = _claude_tool(name, data)
                if event:
                    call = str(block.get("id") or "")
                    if call and event["kind"] == "read":
                        self._reads[call] = str(event.get("path") or "")
                    if self.outputs and call and event["kind"] in ("run", "edit"):
                        event["call"] = call
                        if event["kind"] == "edit":
                            self._edits[call] = data
                        handed = name in ("Agent", "Task", "Workflow")
                        self._open[call] = "subagent" if handed else event["kind"]
                    events.append(event)
        if planned and plan.checklist():
            # One list for all the to-do calls of a message.
            events.append({"kind": "text", "text": plan.checklist()})
        return events


# --- Codex -----------------------------------------------------------------

_SHELLS = {"bash", "sh", "zsh", "dash"}
_READERS = {"cat", "head", "tail", "nl", "less", "more", "bat", "sed"}
_SHELL_SYNTAX = set("|;&<>`$(){}*?")


def unwrap_shell(command: Any) -> str:
    """``bash -lc 'cat x'`` -> ``cat x``; anything else as one string."""

    if isinstance(command, list):
        argv = [str(part) for part in command]
    else:
        try:
            argv = shlex.split(str(command or ""))
        except ValueError:
            return str(command or "")
    if (
        len(argv) == 3
        and os.path.basename(argv[0]) in _SHELLS
        and argv[1] in ("-c", "-lc", "-ic")
    ):
        return argv[2]
    if isinstance(command, str):
        return command
    return " ".join(shlex.quote(part) for part in argv)


def read_target(command: str) -> Optional[str]:
    """The one file a plain ``cat``/``sed -n``/``head`` command prints, if any."""

    if any(char in _SHELL_SYNTAX for char in command):
        return None
    try:
        argv = shlex.split(command)
    except ValueError:
        return None
    if not argv or os.path.basename(argv[0]) not in _READERS:
        return None
    program = os.path.basename(argv[0])
    args = argv[1:]
    if program == "sed":
        if "-n" not in args:
            return None
        rest = [a for a in args if not a.startswith("-")]
        rest = rest[1:]  # the sed script
    else:
        rest = [a for a in args if not a.startswith("-") and not a.isdigit()]
    return rest[0] if len(rest) == 1 else None


def command_event(command: Any) -> Dict[str, Any]:
    inner = unwrap_shell(command)
    target = read_target(inner)
    if target:
        return {"kind": "read", "path": target, "command": inner}
    return {"kind": "run", "command": inner}


def _is_json_object(text: str) -> bool:
    try:
        return isinstance(json.loads(text), dict)
    except ValueError:
        return False


class CodexStream:
    """Codex ``exec --json`` events -> events, and the session (thread) id."""

    def __init__(self, outputs: bool = False) -> None:
        self.session = ""
        self.outputs = outputs
        self._shown: set = set()

    def __call__(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not isinstance(record, dict):
            return []
        kind = record.get("type")
        if kind == "thread.started" and record.get("thread_id"):
            self.session = str(record["thread_id"])
            return []
        if kind not in ("item.started", "item.updated", "item.completed"):
            return []
        item = record.get("item") or {}
        if not isinstance(item, dict):
            return []
        item_type = item.get("type") or item.get("item_type")
        ident = item.get("id")
        if item_type == "command_execution" and item.get("command"):
            events: List[Dict[str, Any]] = []
            told = self.outputs and ident is not None
            if ident is None or ident not in self._shown:
                self._shown.add(ident)
                events.append(command_event(item["command"]))
                if told and events[0]["kind"] == "run":
                    events[0]["call"] = str(ident)
            if (
                told
                and kind == "item.completed"
                and command_event(item["command"])["kind"] == "run"
            ):
                code = item.get("exit_code")
                events.append(
                    {
                        "kind": "out",
                        "call": str(ident),
                        "output": _result_text(item.get("aggregated_output")).rstrip(),
                        "exit": code if isinstance(code, int) else 0,
                    }
                )
            return events
        if item_type in ("mcp_tool_call", "mcpToolCall") and item.get("tool"):
            return self._connector(kind, item)
        if kind != "item.completed":
            return []
        if item_type == "file_change":
            return [
                {"kind": "edit", "path": str(change["path"])}
                for change in item.get("changes") or []
                if isinstance(change, dict) and change.get("path")
            ]
        if item_type == "agent_message":
            text = str(item.get("text") or "").strip()
            # The final message is the structured result the runner records.
            if text and not _is_json_object(text):
                return [{"kind": "text", "text": text}]
        if item_type == "error" and item.get("message"):
            if item.get("severity") == "warning":
                return []  # about Codex's own set-up; its output file has it
            return [{"kind": "error", "text": str(item["message"])}]
        return []

    def _connector(self, kind: Any, item: Dict[str, Any]) -> List[Dict[str, Any]]:
        ident = str(item.get("id") or "")
        events: List[Dict[str, Any]] = []
        if ident not in self._shown:
            self._shown.add(ident)
            step = connector_event(
                str(item.get("server") or "tool"),
                str(item["tool"]),
                item.get("arguments"),
            )
            events.append({**step, "call": ident} if self.outputs else step)
        if self.outputs and kind == "item.completed":
            failed = bool(item.get("error")) or item.get("status") == "failed"
            events.append(
                {
                    "kind": "out",
                    "call": ident,
                    "output": _connector_said(item),
                    "exit": 1 if failed else 0,
                }
            )
        return events


def _connector_said(item: Dict[str, Any]) -> str:
    error = item.get("error")
    if error:
        return str(error.get("message") if isinstance(error, dict) else error)
    result = item.get("result")
    content = result.get("content") if isinstance(result, dict) else None
    return _result_text(content).rstrip() if content else ""


def parse_lines(lines: Iterable[str]) -> Iterable[Dict[str, Any]]:
    """The JSON object on each line; other lines are skipped."""

    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict):
            yield record
