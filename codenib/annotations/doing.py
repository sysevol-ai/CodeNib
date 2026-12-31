# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a task's agent is doing at this moment, for the person who waits.

The event log tells what an agent *did*. Between two steps it thinks, writes a
long edit or waits for a command, and the log is silent. The readers here follow
the same records as ``events.ClaudeStream`` and ``events.CodexStream`` and tell
of each change as one passing event, which is never logged::

    {"kind": "doing", "what": "running", "command": "make test", "tokens": 1200}

``what`` is one of ``KINDS``; ``path``, ``command`` or ``text`` says on what.
``tokens`` is about how much the agent has written since the turn began.
"""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from .events import SUBAGENT, WORKFLOW, _claude_tool, beside, command_event, passes

#: - ``waiting``: the model was asked and has not begun to answer;
#: - ``thinking``: it reasons (``text``: about what, when the agent says so);
#: - ``writing``: it writes its answer, or a note on the way;
#: - ``command``: it writes the command it is about to run;
#: - ``reading``, ``editing``: a file (``path``); an edit is also being written;
#: - ``searching``: the code (``text``: for what);
#: - ``running``: a command (``command``);
#: - ``subagent``: work it handed on (``text``: what for);
#: - ``workflow``: a script that starts subagents in phases (``text``: what for);
#: - ``tool``: another tool (``text``: which);
#: - ``compacting``: it shortens a long conversation to go on with;
#: - ``retrying``: the model could not be reached, and it asks again.
KINDS = (
    "waiting",
    "thinking",
    "writing",
    "command",
    "reading",
    "editing",
    "searching",
    "running",
    "subagent",
    "workflow",
    "tool",
    "compacting",
    "retrying",
)
#: The file of an edit still being written, from the start of its JSON.
_FILE = re.compile(r'"(?:file|notebook)_path"\s*:\s*"((?:[^"\\]|\\.)+)"')
_HEAD = 4_000
#: Characters to a token, near enough for a number that only shows life.
_CHARS = 4
#: The tools whose input is worth telling of while it is written.
_WRITES = {
    "Edit": "editing",
    "MultiEdit": "editing",
    "Write": "editing",
    "NotebookEdit": "editing",
    "Bash": "command",
    "PowerShell": "command",
}
_TITLE = re.compile(r"\*\*(.+?)\*\*")

_DOING: Dict[str, Dict[str, Any]] = {}


def set_doing(task_id: str, event: Optional[Dict[str, Any]]) -> None:
    """Keep what the agent does now; None or no ``what`` when it stopped."""

    if not event or not event.get("what"):
        _DOING.pop(task_id, None)
        return
    now = {k: v for k, v in event.items() if k != "kind" and v}
    before = _DOING.get(task_id)
    same = before is not None and _same(before, now)
    now["since"] = before["since"] if same and before else time.monotonic()
    _DOING[task_id] = now


def _same(one: Dict[str, Any], other: Dict[str, Any]) -> bool:
    """Whether it is one stretch: an edit's file becomes known as it is written."""

    if one.get("what") != other.get("what"):
        return False
    if one["what"] in ("thinking", "editing"):
        return one.get("path", other.get("path")) == other.get("path")
    return all(one.get(k) == other.get(k) for k in ("path", "command", "text"))


def doing(task_id: str) -> Optional[Dict[str, Any]]:
    """What the agent does now, and for how many seconds it has."""

    now = _DOING.get(task_id)
    if now is None:
        return None
    since = now["since"]
    told = {k: v for k, v in now.items() if k != "since"}
    return {**told, "seconds": round(max(time.monotonic() - since, 0.0), 1)}


def stamp(task_id: str) -> str:
    """Differs whenever ``doing`` tells of something else, tokens aside."""

    now = _DOING.get(task_id)
    if now is None:
        return ""
    return "\0".join(str(now.get(k) or "") for k in ("what", "path", "command", "text"))


def _step(event: Optional[Dict[str, Any]], name: str = "") -> Dict[str, Any]:
    """A logged step (``events``) as what goes on until it is over."""

    if event is None:
        return {"what": "tool", "text": name} if name else {}
    kind, text = event.get("kind"), str(event.get("text") or "")
    if kind == "read" and text and text != "list":
        # "grep needle": what is looked for says enough.
        return {"what": "searching", "text": text.partition(" ")[2] or text}
    if kind == "read":
        return {"what": "reading", "path": event.get("path")}
    if kind == "edit":
        return {"what": "editing", "path": event.get("path")}
    command = str(event.get("command") or "")
    if kind == "run" and command.startswith(SUBAGENT):
        return {"what": "subagent", "text": command[len(SUBAGENT) :]}
    if kind == "run" and command.startswith(WORKFLOW):
        return {"what": "workflow", "text": command[len(WORKFLOW) :]}
    if kind == "run":
        return {"what": "running", "command": command}
    return {"what": "tool", "text": name} if name else {}


class _Doing:
    """What both readers keep: the calls under way and the tokens written."""

    def __init__(self) -> None:
        self._open: Dict[str, Dict[str, Any]] = {}
        self._told: Dict[str, Any] = {}
        self._shown = 0
        self.tokens = 0

    def _tell(self, now: Dict[str, Any]) -> List[Dict[str, Any]]:
        now = {k: v for k, v in now.items() if v}
        # Every word brings a new count: tell of it now and then.
        if now == self._told and 0 <= self.tokens - self._shown < 25:
            return []
        self._told, self._shown = now, self.tokens
        return [{"kind": "doing", **now, "tokens": self.tokens}]

    def _again(self) -> List[Dict[str, Any]]:
        return self._tell(self._told) if self._told else []

    def _next(self) -> List[Dict[str, Any]]:
        """After a step: the latest one still under way, or the model's turn."""

        still = list(self._open.values())
        return self._tell(still[-1] if still else {"what": "waiting"})


class ClaudeDoing(_Doing):
    """Claude Code ``stream-json`` records -> ``doing`` events."""

    def __init__(self) -> None:
        super().__init__()
        self._before = 0  # tokens of the messages that are whole
        self._chars = 0
        self._thought = 0
        self._name = ""
        self._input = ""
        #: What works on beside it after its answer.
        self._beside: List[Dict[str, Any]] = []

    def _count(self, exact: int = 0) -> None:
        about = self._chars // _CHARS + self._thought
        self.tokens = self._before + max(exact, about)

    def __call__(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not isinstance(record, dict) or record.get("parent_tool_use_id"):
            return []  # a subagent's: the call that started it is told of
        kind, subtype = record.get("type"), record.get("subtype")
        if kind == "stream_event":
            event = record.get("event")
            return self._partial(event) if isinstance(event, dict) else []
        if kind == "system" and subtype == "init":
            return self._next()
        if kind == "system" and subtype == "api_retry":
            return [] if passes(record) else self._tell({"what": "retrying"})
        if kind == "system" and subtype == "status":
            if record.get("status") == "compacting":
                return self._tell({"what": "compacting"})
            if record.get("status") != "requesting":
                return []
            # The model is asked once every call has its result. A subagent
            # may be the one that asks, though, while its call goes on.
            if not any(c["what"] == "subagent" for c in self._open.values()):
                self._open.clear()
            return self._next()
        if kind == "system" and subtype == "background_tasks_changed":
            self._beside = [
                {"what": what, "text": str(task.get("description") or "")}
                for what, task in beside(record)
            ]
            return []
        if kind == "system" and subtype == "thinking_tokens":
            self._thought += int(record.get("estimated_tokens_delta") or 0)
            self._count()
            return self._tell({"what": "thinking"})
        if kind == "assistant":
            return self._called(_blocks(record))
        if kind == "user":
            results = [b for b in _blocks(record) if b.get("type") == "tool_result"]
            for block in results:
                self._open.pop(str(block.get("tool_use_id") or ""), None)
            return self._next() if results else []
        if kind == "result":
            self._open.clear()
            self._told = {}
            self._before = self._chars = self._thought = self.tokens = 0
            if self._beside:
                return self._tell(self._beside[-1])
            return [{"kind": "doing", "what": ""}]
        return []

    def _called(self, blocks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        last: Dict[str, Any] = {}
        for block in blocks:
            if block.get("type") != "tool_use":
                continue
            name, data = str(block.get("name") or ""), block.get("input")
            step = _step(_claude_tool(name, data if isinstance(data, dict) else {}))
            if not step and name.startswith("mcp__"):
                step = {"what": "tool", "text": name.rsplit("__", 1)[-1]}
            if step:
                self._open[str(block.get("id") or "")] = last = step
        return self._tell(last) if last else []

    def _partial(self, event: Dict[str, Any]) -> List[Dict[str, Any]]:
        kind = event.get("type")
        if kind == "message_start":
            self._open.clear()
            self._chars = self._thought = 0
            return self._next()
        if kind == "message_delta":
            usage = event.get("usage")
            told = usage.get("output_tokens") if isinstance(usage, dict) else 0
            self._count(int(told or 0))
            return self._again()
        if kind == "message_stop":
            self._before, self._chars, self._thought = self.tokens, 0, 0
            return []
        if kind == "content_block_start":
            block = event.get("content_block")
            block = block if isinstance(block, dict) else {}
            self._name, self._input = str(block.get("name") or ""), ""
            if block.get("type") in ("thinking", "redacted_thinking"):
                return self._tell({"what": "thinking"})
            if block.get("type") == "text":
                return self._tell({"what": "writing"})
            if block.get("type") == "tool_use" and self._name in _WRITES:
                return self._tell({"what": _WRITES[self._name]})
            return []
        delta = event.get("delta")
        if kind != "content_block_delta" or not isinstance(delta, dict):
            return []
        part = next(
            (str(delta[k]) for k in ("text", "thinking", "partial_json") if k in delta),
            "",
        )
        self._chars += len(part)
        self._count()
        if delta.get("type") == "input_json_delta" and len(self._input) < _HEAD:
            self._input += part
            named = _FILE.search(self._input)
            if named and _WRITES.get(self._name) == "editing":
                path = re.sub(r"\\(.)", r"\1", named.group(1))
                return self._tell({"what": "editing", "path": path})
        return self._again()


def _blocks(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    return [b for b in content if isinstance(b, dict)] if type(content) is list else []


class CodexDoing(_Doing):
    """Codex records, of its app server or of ``exec --json`` -> ``doing``."""

    def __init__(self) -> None:
        super().__init__()
        self._title = ""
        self._before: Optional[int] = None

    def __call__(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        """One record of the thread itself, not of a subagent's."""

        if not isinstance(record, dict):
            return []
        kind = str(record.get("method") or record.get("type") or "").replace("/", ".")
        params = record.get("params")
        params = params if isinstance(params, dict) else record
        if kind == "turn.started":
            return self._next()
        if kind in ("turn.completed", "turn.failed"):
            self._open.clear()
            self._told = {}
            return [{"kind": "doing", "what": ""}]
        if kind == "error" and params.get("willRetry"):
            return self._tell({"what": "retrying"})
        if kind == "thread.tokenUsage.updated":
            self._spent(params.get("tokenUsage"))
            return self._again()
        if kind == "item.agentMessage.delta":
            return self._tell({"what": "writing"})
        if kind.startswith("item.reasoning."):
            return self._thinks(str(params.get("delta") or ""))
        item = params.get("item")
        if kind in ("item.started", "item.completed") and isinstance(item, dict):
            return self._item(item, kind == "item.started")
        return []

    def _thinks(self, delta: str) -> List[Dict[str, Any]]:
        # Codex heads each part of its reasoning with what it is about.
        self._title += delta
        titles = _TITLE.findall(self._title)
        if titles:
            self._title = self._title[self._title.rfind("**") :]
        about = titles[-1].strip() if titles else self._told.get("text")
        thinks = self._told.get("what") == "thinking"
        return self._tell(
            {"what": "thinking", "text": about if titles or thinks else ""}
        )

    def _spent(self, told: Any) -> None:
        told = told if isinstance(told, dict) else {}
        total = int((told.get("total") or {}).get("outputTokens") or 0)
        last = int((told.get("last") or {}).get("outputTokens") or 0)
        if self._before is None:
            self._before = total - last
        self.tokens = total - self._before

    def _item(self, item: Dict[str, Any], begins: bool) -> List[Dict[str, Any]]:
        kind = str(item.get("type") or item.get("item_type") or "")
        kind = re.sub(r"(?<!^)([A-Z])", r"_\1", kind).lower()
        ident = str(item.get("id") or "")
        if kind == "reasoning" and begins:
            self._title = ""
            return self._tell({"what": "thinking"})
        if not begins:
            known = self._open.pop(ident, None) is not None
            return self._next() if known or kind == "reasoning" else []
        step: Dict[str, Any] = {}
        if kind == "command_execution" and item.get("command"):
            step = _step(command_event(item["command"]))
        elif kind == "file_change":
            paths = [
                str(change["path"])
                for change in item.get("changes") or []
                if isinstance(change, dict) and change.get("path")
            ]
            step = {"what": "editing", "path": paths[0] if paths else ""}
        elif kind == "mcp_tool_call" and item.get("tool"):
            step = {"what": "tool", "text": str(item["tool"])}
        elif kind == "web_search":
            step = {"what": "searching", "text": str(item.get("query") or "the web")}
        elif kind == "context_compaction":
            step = {"what": "compacting"}
        if not step:
            return []
        self._open[ident] = step
        return self._tell(step)
