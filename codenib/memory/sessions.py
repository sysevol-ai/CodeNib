# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Past agent sessions, read from the files agents already write.

Claude Code keeps each session as JSON lines under
``~/.claude/projects/<the checkout's path, dashed>/``. A directory of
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
    started = ""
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
        session_id = str(record.get("sessionId") or session_id)
        if turns and turns[-1].role == role:
            last = turns[-1]
            last.text = (last.text + "\n" + text).strip()[: MAX_TURN_CHARS * 2]
            last.files.extend(files)
        else:
            turns.append(Turn(role, text[:MAX_TURN_CHARS], files))
    if not turns:
        return None
    return Session(session_id, str(path), started or _mtime(path), turns)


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
    found = [
        p
        for p in directory.rglob("*")
        if p.is_file() and p.suffix in (".jsonl", ".md", ".markdown")
    ]
    return sorted(found)[:MAX_SESSIONS]


def read_session(path: Path) -> Optional[Session]:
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
    "load_sessions",
    "read_jsonl",
    "read_markdown",
    "session_files",
    "tool_paths",
]
