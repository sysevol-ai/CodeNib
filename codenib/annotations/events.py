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
- ``run``: it ran a command (``command``), or handed work to a subagent
  (``command`` is ``subagent: <what for>``);
- ``text``: it said something on the way (``text``), or wrote or updated its
  to-do list (``text`` is the whole list as a Markdown checklist);
- ``result``: a run ended with this answer (``text``);
- ``error``: a run ended with this error (``text``);
- ``you``: the person sent this follow-up message (``text``);
- ``given``: what CodeNib sent the agent along with the request (``text``).

Paths are relative to the repository. Events are appended while the agent
streams, so a running task can be followed live by asking for the events
after the last ``seq`` seen.

The agents' own streams are turned into events here: Claude Code's
``--output-format stream-json`` records (``ClaudeStream``) and Codex's
``exec --json`` events (``CodexStream``). Both only read records and keep the
session id they report; neither writes anything.
"""

from __future__ import annotations

import json
import os
import shlex
import threading
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from .model import utc_now

EVENTS_FILE = "events.jsonl"
#: The first line of a ``text`` event that is the agent's to-do list.
PLAN_PREFIX = "To do:"
EVENT_KINDS = ("read", "edit", "run", "text", "result", "error", "you", "given")
MAX_TEXT = 20_000
MAX_COMMAND = 2_000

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
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
                handle.flush()
                size = handle.tell()
            _NEXT[str(self.path)] = (size, seq + 1)
        return record

    def read(self, after: int = 0, limit: int = 500) -> List[Dict[str, Any]]:
        """Events with ``seq`` greater than ``after``, oldest first."""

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
        for root in roots:
            for prefix in _prefixes(root):
                command = command.replace(prefix + "/", "")
        event["command"] = command
    return event


# --- Claude Code -----------------------------------------------------------

_CLAUDE_READ = {"Read": "file_path", "NotebookRead": "notebook_path"}
_CLAUDE_EDIT = {
    "Edit": "file_path",
    "MultiEdit": "file_path",
    "Write": "file_path",
    "NotebookEdit": "notebook_path",
}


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
        return {"kind": "run", "command": f"subagent: {what.splitlines()[0][:200]}"}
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


class ClaudeStream:
    """Claude Code ``stream-json`` records -> events, and the session id."""

    def __init__(self) -> None:
        self.session = ""
        self.plan = _Plan()

    def __call__(self, record: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not isinstance(record, dict):
            return []
        session = record.get("session_id")
        if isinstance(session, str) and session:
            self.session = session
        # A subagent's own steps come with the id of the call that started
        # it; they are its business, the call itself is shown.
        if record.get("parent_tool_use_id"):
            return []
        if record.get("type") != "assistant":
            return []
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
                if self.plan.take(name, data):
                    planned = True
                    continue
                event = _claude_tool(name, data)
                if event:
                    events.append(event)
        if planned and self.plan.checklist():
            # One list for all the to-do calls of a message.
            events.append({"kind": "text", "text": self.plan.checklist()})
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

    def __init__(self) -> None:
        self.session = ""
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
            if ident is not None and ident in self._shown:
                return []
            self._shown.add(ident)
            return [command_event(item["command"])]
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
            return [{"kind": "error", "text": str(item["message"])}]
        return []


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
