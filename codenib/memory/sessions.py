# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Past agent sessions, read from the files agents already write.

Claude Code keeps each session as JSON lines under
``~/.claude/projects/<the checkout's path, dashed>/``; Codex keeps every
session, of every folder, under ``~/.codex/sessions/<date>/rollout-*.jsonl``,
whose first line names the folder it ran in. A directory of
Markdown transcripts (``**Developer:** ...`` / ``**Assistant:** ...``) or of
such JSON lines files can be added as well. What the people and the agent said
is kept word for word; tool output is dropped, since it repeats the code and
crowds out the decisions, but the files a tool call named are kept as anchors.
No model reads the sessions.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional

from .symbols import FILE_MENTION

MAX_SESSIONS = 2000
MAX_TURN_CHARS = 6000
_ROLE_LINE = re.compile(
    r"^\s*(?:\*\*|##+\s*)?(Developer|User|Human|Assistant|Agent|Claude)\s*:?\s*(?:\*\*)?\s*:?\s*(.*)$",
    re.I,
)
_USER_ROLES = {"developer", "user", "human"}
_PATH_KEYS = ("file_path", "path", "notebook_path")


@dataclass
class Turn:
    role: str  # "user" or "assistant"
    text: str
    files: list[str] = field(default_factory=list)

    def to_json(self) -> dict:
        data: dict[str, Any] = {"role": self.role, "text": self.text}
        if self.files:
            data["files"] = self.files
        return data

    @classmethod
    def from_json(cls, data: dict) -> "Turn":
        return cls(
            data.get("role", "user"),
            data.get("text", ""),
            list(data.get("files") or ()),
        )


@dataclass
class Session:
    id: str
    source: str
    started: str  # ISO time, or "" when unknown
    turns: list[Turn]
    title: str = ""
    #: The folder the agent ran in, when the transcript says.
    cwd: str = ""
    #: For a subagent's transcript, the session that started the subagent.
    parent: str = ""

    @property
    def text(self) -> str:
        return "\n".join(turn.text for turn in self.turns)


def claude_project_dir(root: Path | str, home: Optional[Path] = None) -> Path:
    """Where Claude Code keeps the sessions it ran in ``root``."""

    if home is None:
        configured = os.environ.get("CLAUDE_CONFIG_DIR")
        home = Path(configured) if configured else Path.home() / ".claude"
    dashed = re.sub(r"[^A-Za-z0-9]", "-", str(Path(root).resolve()))
    return home / "projects" / dashed


def _blocks(content: Any) -> Iterable[dict]:
    if isinstance(content, str):
        yield {"type": "text", "text": content}
    elif isinstance(content, list):
        for block in content:
            if isinstance(block, dict):
                yield block
            elif isinstance(block, str):
                yield {"type": "text", "text": block}


def tool_paths(tool_input: Any, *, shell: bool = True) -> list[str]:
    """The paths a tool call names, as written.

    Its path arguments, and with ``shell`` the file names in its ``command``
    (a string, or a list of arguments as Codex writes it).
    """

    if not isinstance(tool_input, dict):
        return []
    paths = [
        value
        for value in map(tool_input.get, _PATH_KEYS)
        if isinstance(value, str) and value
    ]
    command = tool_input.get("command") if shell else None
    if isinstance(command, list):
        command = " ".join(str(part) for part in command)
    if isinstance(command, str):
        paths.extend(FILE_MENTION.findall(command)[:12])
    return paths


def read_jsonl(path: Path) -> Optional[Session]:
    """A Claude Code session file, or JSON lines of ``{"role", "text"}`` turns."""

    turns: list[Turn] = []
    started = cwd = agent = ""
    session_id = path.stem
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        if record.get("isSidechain") and record.get("agentId"):
            agent = agent or str(record["agentId"])
        if record.get("isMeta") or record.get("type") in ("summary", "system"):
            continue
        message = record.get("message")
        if isinstance(message, dict):
            role = message.get("role") or record.get("type") or ""
            content = message.get("content")
        else:
            role = record.get("role") or ""
            content = record.get("text", record.get("content"))
        role = "user" if str(role).lower() in _USER_ROLES else "assistant"
        texts, files = [], []
        for block in _blocks(content):
            kind = block.get("type")
            if kind == "text" and block.get("text"):
                texts.append(str(block["text"]))
            elif kind == "tool_use":
                files.extend(tool_paths(block.get("input")))
        text = "\n".join(texts).strip()
        if not text and not files:
            continue
        if text.startswith(("<command-", "<local-command", "<system-reminder")):
            continue
        started = started or str(record.get("timestamp") or "")
        cwd = cwd or str(record.get("cwd") or "")
        session_id = str(record.get("sessionId") or session_id)
        if turns and turns[-1].role == role:
            last = turns[-1]
            last.text = (last.text + "\n" + text).strip()[: MAX_TURN_CHARS * 2]
            last.files.extend(files)
        else:
            turns.append(Turn(role, text[:MAX_TURN_CHARS], files))
    if not turns:
        return None
    parent = ""
    if agent:
        # A subagent's transcript carries its parent's session id; the person
        # spoke to the parent, and the subagent's "user" is the parent agent.
        parent, session_id = session_id, f"{session_id}.{agent}"
    return Session(
        session_id, str(path), started or _mtime(path), turns, cwd=cwd, parent=parent
    )


def read_markdown(path: Path) -> Optional[Session]:
    """A Markdown transcript: lines that start with a speaker label open a turn."""

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    title, started = "", ""
    turns: list[Turn] = []
    for line in text.splitlines():
        if not turns and line.startswith("# "):
            title = line[2:].strip()
            continue
        meta = re.match(r"^(?:date|started)\s*:\s*(\S+)", line, re.I)
        if meta and not turns:
            started = meta.group(1)
            continue
        match = _ROLE_LINE.match(line)
        if match and (line.lstrip().startswith(("**", "#")) or ":" in line[:20]):
            role = "user" if match.group(1).lower() in _USER_ROLES else "assistant"
            turns.append(Turn(role, match.group(2).strip()))
        elif turns:
            turns[-1].text = (turns[-1].text + "\n" + line).rstrip()
    turns = [t for t in turns if t.text.strip()]
    for turn in turns:
        turn.text = turn.text.strip()[:MAX_TURN_CHARS]
    if not turns:
        return None
    return Session(path.stem, str(path), started or _mtime(path), turns, title)


# -- Codex ---------------------------------------------------------------------

#: What Codex adds to a user turn on its own; nobody typed it.
_CODEX_CONTEXT = (
    "<environment_context>",
    "<user_instructions>",
    "<codex_internal_context",
    "<recommended_plugins>",
    "<turn_aborted>",
    "<send_user_message",
    "<permissions",
    "# AGENTS.md instructions",
)
_IDE_REQUEST = re.compile(r"^## My request for Codex:\s*", re.M)
_PATCH_FILE = re.compile(r"^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$", re.M)


def codex_home() -> Path:
    configured = os.environ.get("CODEX_HOME")
    return Path(configured) if configured else Path.home() / ".codex"


def is_codex_rollout(path: Path) -> bool:
    return path.name.startswith("rollout-") and path.suffix == ".jsonl"


def codex_cwd(path: Path) -> str:
    """The folder a Codex session ran in, from its first line."""

    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            first = json.loads(handle.readline() or "{}")
    except (OSError, ValueError):
        return ""
    payload = first.get("payload") if isinstance(first, dict) else None
    if first.get("type") != "session_meta" or not isinstance(payload, dict):
        return ""
    return str(payload.get("cwd") or "")


def codex_user_text(text: str) -> str:
    """A user turn's own words, without what Codex put around them."""

    text = text.strip()
    if text.startswith("# Context from my IDE setup"):
        match = _IDE_REQUEST.search(text)
        return text[match.end() :].strip() if match else ""
    if text.startswith(_CODEX_CONTEXT):
        return ""
    return text


def _codex_tool_paths(payload: dict) -> list[str]:
    """The paths a Codex tool call names: patch headers, path arguments, commands."""

    raw = payload.get("arguments")
    if raw is None:
        raw = payload.get("input")
    if raw is None:
        raw = payload.get("action")
    blob = raw if isinstance(raw, str) else json.dumps(raw or {})
    try:
        args = raw if isinstance(raw, dict) else json.loads(blob)
    except ValueError:
        args = None
    paths = _PATCH_FILE.findall(blob)
    if isinstance(args, dict):
        paths.extend(tool_paths(args))
        cmd = args.get("cmd")
        if isinstance(cmd, str):
            paths.extend(FILE_MENTION.findall(cmd)[:12])
    elif not paths:
        paths.extend(FILE_MENTION.findall(blob)[:12])
    return paths


def read_codex(path: Path) -> Optional[Session]:
    """A Codex session (``rollout-*.jsonl``): its messages and the files its tools named.

    The file's first ``session_meta`` is its own. A subagent's rollout then
    repeats its parent's metadata and history, up to the task the lead agent
    addressed to it (whose text Codex stores encrypted); only what follows is
    the subagent's, and its "user" messages are not the person's, so they are
    left out.
    """

    turns: list[Turn] = []
    started = cwd = parent = agent_path = ""
    session_id = path.stem
    meta = False
    own = True  # False while reading the parent's history in a subagent's file
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict):
            continue
        if record.get("type") == "session_meta":
            if meta:
                continue  # the parent's, repeated in a subagent's file
            meta = True
            session_id = str(payload.get("id") or session_id)
            started = str(payload.get("timestamp") or record.get("timestamp") or "")
            cwd = str(payload.get("cwd") or "")
            if payload.get("thread_source") == "subagent" or payload.get(
                "parent_thread_id"
            ):
                parent = str(
                    payload.get("parent_thread_id")
                    or payload.get("forked_from_id")
                    or ""
                )
                agent_path = str(payload.get("agent_path") or "")
                own = not payload.get("forked_from_id")
            continue
        if record.get("type") != "response_item":
            continue
        kind = payload.get("type")
        files: list[str] = []
        if kind == "agent_message":
            if parent and payload.get("recipient") in (agent_path, None, ""):
                own = True  # the lead agent's task: the subagent's own work starts
            continue
        if not own:
            continue
        if kind == "message":
            role = payload.get("role")
            if role not in ("user", "assistant") or (parent and role == "user"):
                continue
            text = "\n".join(
                str(block.get("text") or "")
                for block in _blocks(payload.get("content"))
                if block.get("type") in ("input_text", "output_text", "text")
            ).strip()
            if role == "user":
                text = codex_user_text(text)
        elif str(kind or "").endswith("call"):
            role, text = "assistant", ""
            files = _codex_tool_paths(payload)
        else:
            continue
        if not text and not files:
            continue
        if turns and turns[-1].role == role:
            last = turns[-1]
            last.text = (last.text + "\n" + text).strip()[: MAX_TURN_CHARS * 2]
            last.files.extend(files)
        else:
            turns.append(Turn(role, text[:MAX_TURN_CHARS], files))
    turns = [t for t in turns if t.text or t.role == "assistant"]
    if parent:
        if not any(t.text or t.files for t in turns):
            return None
    elif not any(t.role == "user" and t.text for t in turns):
        return None
    return Session(
        session_id, str(path), started or _mtime(path), turns, cwd=cwd, parent=parent
    )


def codex_sessions(
    roots: Iterable[Path | str], state: Optional[dict] = None
) -> tuple[list[Path], dict]:
    """The Codex sessions that ran in one of ``roots`` or a folder inside one.

    Every Codex session of every folder shares one store, so each file's first
    line is read once: ``state`` (returned, and passed back next time) keeps
    the newest file looked at and the ones that matched. Codex names files by
    their start time, so a later name is a later session. A session resumed
    later grows its old file, which keeps its place in ``matched``.
    """

    prefixes = sorted({str(Path(r).resolve()) for r in roots})
    base = codex_home() / "sessions"
    previous = state or {}
    if previous.get("roots") != prefixes:
        previous = {}
    seen = str(previous.get("seen") or "")
    matched = {p for p in previous.get("matched") or () if Path(p).is_file()}
    newest = seen
    if base.is_dir():
        for found in sorted(str(p) for p in base.rglob("rollout-*.jsonl")):
            if found <= seen:
                continue
            newest = max(newest, found)
            cwd = codex_cwd(Path(found))
            if cwd and any(
                cwd == root or cwd.startswith(root.rstrip("/") + "/")
                for root in prefixes
            ):
                matched.add(found)
    kept = sorted(matched)[-MAX_SESSIONS:]
    return [Path(p) for p in kept], {"roots": prefixes, "seen": newest, "matched": kept}


def _mtime(path: Path) -> str:
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return ""
    return _dt.datetime.fromtimestamp(stamp, _dt.timezone.utc).isoformat(
        timespec="seconds"
    )


def session_files(directory: Path) -> list[Path]:
    """The transcripts under ``directory``, by path, at most ``MAX_SESSIONS``."""

    if not directory.is_dir():
        return []
    # Claude Code keeps its own notes for a project in `memory/` beside the
    # sessions; they are not transcripts.
    claude = directory.parent.name == "projects"
    found = [
        p
        for p in directory.rglob("*")
        if p.is_file()
        and p.suffix in (".jsonl", ".md", ".markdown")
        and not (claude and p.relative_to(directory).parts[0] == "memory")
    ]
    return sorted(found)[:MAX_SESSIONS]


def read_session(path: Path) -> Optional[Session]:
    if is_codex_rollout(path):
        return read_codex(path)
    if path.suffix == ".jsonl":
        return read_jsonl(path)
    return read_markdown(path)


def load_sessions(
    directories: Iterable[Path], *, skip: Iterable[str] = ()
) -> list[Session]:
    """Every readable session under ``directories``, oldest first."""

    skipped = set(skip)
    sessions = []
    for directory in directories:
        for path in session_files(Path(directory)):
            session = read_session(path)
            if session is not None and session.id not in skipped:
                sessions.append(session)
    sessions.sort(key=lambda s: (s.started, s.source))
    return sessions


__all__ = [
    "Session",
    "Turn",
    "claude_project_dir",
    "codex_cwd",
    "codex_home",
    "codex_sessions",
    "codex_user_text",
    "read_codex",
    "load_sessions",
    "read_jsonl",
    "read_markdown",
    "session_files",
    "tool_paths",
]
