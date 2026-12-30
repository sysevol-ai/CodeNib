# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a task's agent works with: its model, how full its context is, its
MCP servers, skills and memory, and which of them it used.

Claude Code says all of it in its ``stream-json`` records: ``init`` lists
what the session started with, each reply carries the size of its context,
and each tool call names its tool. A run keeps the sum in
``session-<attempt>.json`` as it goes; a task from before that is read from
the output its runs saved. Nothing here is asked of the agent, and nothing
costs a token.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_MCP_TOOL = re.compile(r"\Amcp__(.+?)__(.+)\Z")
_KEPT = re.compile(r"\Asession-(\d+)\.json\Z")
_OUTPUT = re.compile(r"\A(?:output|codex-events)-(\d+)\.jsonl\Z")
#: What an instructions file is called, for the agent that reads it.
_INSTRUCTIONS = {
    "claude-code": ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"),
    "codex": ("AGENTS.md",),
    "antigravity": ("AGENTS.md", "GEMINI.md"),
}


_SESSION = re.compile(r"\A[0-9a-f-]{36}\Z")
#: Goals read from a conversation, until it grows: path -> (state, goal).
_GOALS: Dict[str, Tuple[Tuple[int, int], Optional[Dict[str, Any]]]] = {}


def _goal_in(conversation: Path) -> Optional[Dict[str, Any]]:
    """The last ``/goal`` set in a saved conversation, how often Claude Code
    checked it, and what the last check said."""

    found = conversation.stat()
    state = (found.st_mtime_ns, found.st_size)
    known = _GOALS.get(str(conversation))
    if known and known[0] == state:
        return known[1]
    goal: Optional[Dict[str, Any]] = None
    with conversation.open(encoding="utf-8", errors="replace") as lines:
        for line in lines:
            if '"goal_status"' not in line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            status = record.get("attachment") if isinstance(record, dict) else None
            if not isinstance(status, dict) or status.get("type") != "goal_status":
                continue
            condition = str(status.get("condition") or "")
            if status.get("sentinel") or goal is None or goal["text"] != condition:
                goal = {"text": condition, "met": False, "checks": 0, "said": ""}
            if not status.get("sentinel"):
                goal["met"] = bool(status.get("met"))
                goal["checks"] += 1
                goal["said"] = str(status.get("reason") or "")
    _GOALS[str(conversation)] = (state, goal)
    return goal


def _goal(session: str, on: Optional[bool]) -> Optional[Dict[str, Any]]:
    """The goal a task's conversation works towards, or reached; None without
    one, or once it was cleared (``on`` is what Claude Code last said)."""

    if not _SESSION.match(session):
        return None
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    for found in (home / "projects").glob(f"*/{session}.jsonl"):
        try:
            goal = _goal_in(found)
        except OSError:
            continue
        if goal and (goal["met"] or on is not False):
            return goal
    return None


def _count(calls: Dict[str, int], name: str) -> None:
    calls[name] = calls.get(name, 0) + 1


class SessionInfo:
    """One run's records, summed up."""

    def __init__(self) -> None:
        self.data: Dict[str, Any] = {"calls": {}, "skills_used": {}}

    def take(self, record: Dict[str, Any]) -> bool:
        """Read one record; True when it said something new."""

        kind = record.get("type")
        data = self.data
        if kind == "autocompact_state":
            value = record.get("value")
            window = value.get("effective_window") if isinstance(value, dict) else None
            if isinstance(window, int) and window > 0:
                data["window"] = window
                return True
            return False
        if kind == "active_goal":
            data["goal_on"] = bool(record.get("value"))
            return True
        if kind == "system" and record.get("subtype") == "init":
            return self._start(record)
        if kind == "system" and record.get("subtype") == "compact_boundary":
            data["compacted"] = data.get("compacted", 0) + 1
            return True
        if kind == "assistant":
            return self._reply(record)
        if kind == "result":
            return self._end(record)
        return False

    def _start(self, record: Dict[str, Any]) -> bool:
        data = self.data
        for name, key in (
            ("model", "model"),
            ("cwd", "cwd"),
            ("claude_code_version", "version"),
        ):
            if isinstance(record.get(name), str):
                data[key] = record[name]
        data["mcp"] = [
            {"name": str(s.get("name")), "status": str(s.get("status") or "")}
            for s in record.get("mcp_servers") or []
            if isinstance(s, dict) and s.get("name")
        ]
        for name in ("skills", "agents"):
            data[name] = [str(x) for x in record.get(name) or []][:400]
        memory = record.get("memory_paths")
        if isinstance(memory, dict):
            data["memory"] = [str(p) for p in memory.values() if isinstance(p, str)]
        return True

    def _reply(self, record: Dict[str, Any]) -> bool:
        message = record.get("message")
        if not isinstance(message, dict):
            return False
        news = False
        usage = message.get("usage")
        # A subagent has a context of its own.
        if isinstance(usage, dict) and not record.get("parent_tool_use_id"):
            size = sum(
                int(usage.get(key) or 0)
                for key in (
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                    "output_tokens",
                )
            )
            if size:
                self.data["context"] = size
                news = True
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            name = str(block.get("name") or "")
            if not name or name == "StructuredOutput":
                continue
            _count(self.data["calls"], name)
            asked = block.get("input")
            skill = asked.get("skill") if isinstance(asked, dict) else None
            if name == "Skill" and skill:
                _count(self.data["skills_used"], str(skill))
            news = True
        return news

    def _end(self, record: Dict[str, Any]) -> bool:
        used = record.get("modelUsage")
        used = used if isinstance(used, dict) else {}
        mine = used.get(self.data.get("model")) or next(iter(used.values()), None)
        window = mine.get("contextWindow") if isinstance(mine, dict) else None
        if "window" not in self.data and isinstance(window, int) and window > 0:
            self.data["window"] = window
            return True
        return False

    def save(self, log_dir: Path, attempt: int) -> None:
        kept = log_dir / f"session-{attempt}.json"
        part = kept.with_suffix(".part")
        part.write_text(json.dumps(self.data), encoding="utf-8")
        part.replace(kept)


def _runs(run_dir: Path) -> List[Dict[str, Any]]:
    """Each run's sum, oldest first; one with only its output is read once."""

    runs: Dict[int, Dict[str, Any]] = {}
    outputs: Dict[int, Path] = {}
    for path in run_dir.iterdir() if run_dir.is_dir() else []:
        kept, output = _KEPT.match(path.name), _OUTPUT.match(path.name)
        if kept:
            try:
                found = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(found, dict):
                runs[int(kept.group(1))] = found
        elif output and path.name.startswith("output-"):
            outputs[int(output.group(1))] = path
    for attempt, path in outputs.items():
        if attempt in runs or attempt == 0:  # 0 only carries a fork's cost
            continue
        info = SessionInfo()
        with path.open(encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if '"stream_event"' in line[:40]:
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    info.take(record)
        try:
            info.save(run_dir, attempt)
        except OSError:
            pass
        runs[attempt] = info.data
    return [runs[attempt] for attempt in sorted(runs)]


def _instructions(agent: str, folder: Optional[Path]) -> List[Dict[str, str]]:
    """The instruction files the agent starts with: the repository's, and the
    person's own."""

    found: List[Dict[str, str]] = []
    names = _INSTRUCTIONS.get(agent, ())
    for name in names:
        if folder is not None and (folder / name).is_file():
            found.append({"name": name, "path": name, "of": "repository"})
    own = {
        "claude-code": Path.home() / ".claude" / "CLAUDE.md",
        "codex": Path.home() / ".codex" / "AGENTS.md",
        "antigravity": Path.home() / ".gemini" / "GEMINI.md",
    }.get(agent)
    if own is not None and own.is_file():
        found.append(
            {"name": f"~/{own.parent.name}/{own.name}", "path": "", "of": "you"}
        )
    return found


def session_view(
    run_dir: Path, agent: str, folder: Optional[Path], session: str = ""
) -> Dict[str, Any]:
    """The task's session for the person: what the latest run started with and
    how full it is, and what all its runs used."""

    runs = _runs(run_dir)
    view: Dict[str, Any] = {}
    calls: Dict[str, int] = {}
    skills_used: Dict[str, int] = {}
    for run in runs:
        for key, value in run.items():
            if key not in ("calls", "skills_used") and value not in (None, "", []):
                view[key] = value
        for name, n in (run.get("calls") or {}).items():
            calls[name] = calls.get(name, 0) + n
        for name, n in (run.get("skills_used") or {}).items():
            skills_used[name] = skills_used.get(name, 0) + n
    servers = {s["name"]: {**s, "calls": 0} for s in view.pop("mcp", [])}
    tools: Dict[str, int] = {}
    for name, n in calls.items():
        of = _MCP_TOOL.match(name)
        if not of:
            tools[name] = n
            continue
        # A tool's name spells its server with "_" for what is no letter.
        plain = of.group(1)
        server = next(
            (s for s in servers if re.sub(r"[^A-Za-z0-9_-]", "_", s) == plain), plain
        )
        entry = servers.setdefault(server, {"name": server, "status": "", "calls": 0})
        entry["calls"] += n
    remembered = []
    for place in view.pop("memory", []):
        path = Path(place)
        # Only the agent's own folder: a path in a run's file is not trusted.
        if not path.resolve().is_relative_to((Path.home() / ".claude").resolve()):
            continue
        try:
            notes = sorted(p.name for p in path.glob("*.md")) if path.is_dir() else []
        except OSError:
            notes = []
        remembered.append({"path": str(path), "notes": notes})
    return {
        **{k: view.get(k) for k in ("model", "version", "cwd", "context", "window")},
        "compacted": view.get("compacted", 0),
        "mcp": sorted(servers.values(), key=lambda s: (-s["calls"], s["name"])),
        "skills": view.get("skills", []),
        "skills_used": skills_used,
        "agents": view.get("agents", []),
        "tools": dict(sorted(tools.items(), key=lambda t: -t[1])),
        "instructions": _instructions(agent, folder),
        "memory": remembered,
        "goal": _goal(session, view.get("goal_on")),
        "known": bool(runs),
    }
