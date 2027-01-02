# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Hand memories to an agent where it already is: its prompt and the files it opens.

- **SessionStart**: refresh the index if sessions or commits were added.
- **UserPromptSubmit**, first prompt of a session: the records about the code
  the task names, through its files and what they import.
- **PostToolUse** on a tool that reads or changes files, a shell command
  included: the records about the code in those files that this session has
  not been given yet.

Each record is given once per session. The session's own transcript is never
recalled to it. Nothing here calls a model.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from ..work.git import apart_from, toplevel
from . import DEFAULT_COMMITS
from .index import (
    MemoryIndex,
    build_index,
    index_dir,
    is_stale,
    load_index,
    nearest_index,
    save_index,
)
from .recall import file_anchors, recall, render, task_anchors
from .sessions import tool_paths
from .symbols import Anchors

#: Tools whose input names files an agent is looking at or changing.
FILE_TOOLS = ("Read", "Edit", "Write", "MultiEdit", "NotebookEdit", "Grep", "Glob")
SHELL_TOOLS = ("Bash", "shell", "exec_command")
#: Above this, a tool output's records would crowd out the work itself.
FILE_BUDGET = 6_000
_LOCK_TIMEOUT = 120
#: Set to 1 by a program that keeps the repository's index itself: hooks then
#: read the nearest index and never build one.
READ_ONLY_ENV = "CODENIB_MEMORY_READ_ONLY"


def _state_path(root: Path, session: str) -> Optional[Path]:
    """Where a session's state is kept: whether it was prompted, what it was told."""

    target = index_dir(root)
    if target is None or not session:
        return None
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", session)[:120]
    return target / "sessions" / f"{safe}.json"


def _told(root: Path, session: str) -> dict:
    path = _state_path(root, session)
    if path is None:
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_told(root: Path, session: str, state: dict) -> None:
    path = _state_path(root, session)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)


def ensure_index(cwd: Path | str, *, refresh: bool = True) -> Optional[MemoryIndex]:
    """The index, rebuilt first when ``refresh`` and sessions or commits were added."""

    root = toplevel(cwd)
    if root is None:
        return None
    index = load_index(root)
    if index is not None and (not refresh or not is_stale(index)):
        return index
    target = index_dir(root)
    if target is None:
        return index
    target.mkdir(parents=True, exist_ok=True)
    try:
        from filelock import FileLock, Timeout

        lock = FileLock(str(target / "build.lock"), timeout=_LOCK_TIMEOUT)
        with lock:
            index = load_index(root)  # another hook may have just built it
            if index is not None and not is_stale(index):
                return index
            previous = index or nearest_index(root)
            sources = previous.sources if previous is not None else {}
            commits = sources.get("commits")
            index = build_index(
                root,
                extra_sessions=sources.get("extra") or [],
                commits=DEFAULT_COMMITS if commits is None else commits,
                previous=previous,
            )
            save_index(index)
            return index
    except Timeout:
        return load_index(root)


def _own(session: str, index: Optional[MemoryIndex] = None, cwd: str = "") -> set[str]:
    """What is never recalled to a session: its own records, its subagents'
    included, and those of the worktrees kept apart from its own, ``cwd``."""

    own = {f"s:{session}"} if session else set()
    if index is None:
        return own
    if session:
        own |= {entry.key for entry in index.sessions if entry.parent == session}
    apart = [path.resolve() for path in apart_from(cwd)] if cwd else []
    if apart:
        for entry in index.sessions:
            at = Path(entry.cwd).resolve() if entry.cwd else None
            if at and any(at == path or path in at.parents for path in apart):
                own.add(entry.key)
    return own


def _read_only() -> bool:
    return os.environ.get(READ_ONLY_ENV, "").strip() == "1"


def session_start(payload: dict[str, Any]) -> tuple[str, str]:
    if _read_only():
        return "", "memory: index kept elsewhere"
    index = ensure_index(str(payload.get("cwd") or os.getcwd()))
    if index is None:
        return "", "memory: no repository"
    return "", f"memory: {len(index.sessions)} sessions, {len(index.commits)} commits"


def prompt(payload: dict[str, Any]) -> tuple[str, str]:
    cwd = str(payload.get("cwd") or os.getcwd())
    # SessionStart refreshed it; build it here only if it was never built
    index = nearest_index(cwd)
    if index is None and not _read_only():
        index = ensure_index(cwd)
    if index is None:
        return "", "memory: no index"
    session = str(payload.get("session_id") or "")
    state = _told(index.root, session)
    if state.get("prompted"):
        return "", "memory: not the first prompt"
    text = str(payload.get("prompt") or "")
    told = set(state.get("told") or ()) | _own(session, index, cwd)
    anchors = task_anchors(index, text)
    found = recall(index, text, anchors, told=told)
    block = render(index, found, about=text)
    state["prompted"] = True
    state["focus"] = sorted(anchors.symbols)
    state["told"] = sorted(told | set(found.keys))
    _save_told(index.root, session, state)
    if not block:
        return "", "memory: nothing about this task"
    return block, f"memory: {len(found.keys)} records"


def _tool_files(index: MemoryIndex, tool: str, tool_input: dict) -> list[str]:
    """The tracked files a tool call names, relative to the checkout, at most 8."""

    table = index.table()
    found: list[str] = []
    for item in tool_paths(tool_input, shell=tool in SHELL_TOOLS):
        path = Path(item)
        if path.is_absolute():
            try:
                item = path.resolve().relative_to(index.root.resolve()).as_posix()
            except (ValueError, OSError):
                continue
        rel = table.file_of(item)
        if rel and rel not in found:
            found.append(rel)
    return found[:8]


def post_tool(payload: dict[str, Any]) -> tuple[str, str]:
    tool = str(payload.get("tool_name") or "")
    if tool not in FILE_TOOLS + SHELL_TOOLS:
        return "", f"memory: skipped {tool or 'no tool'}"
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return "", "memory: no tool input"
    # Never built here: an agent waits for this after every tool call, and a
    # large repository takes longer than the hook is given.
    cwd = str(payload.get("cwd") or os.getcwd())
    index = nearest_index(cwd)
    if index is None:
        return "", "memory: no index"
    files = _tool_files(index, tool, tool_input)
    if not files:
        return "", "memory: no files"
    session = str(payload.get("session_id") or "")
    state = _told(index.root, session)
    told = set(state.get("told") or ()) | _own(session, index, cwd)
    anchors = file_anchors(index, files)
    focus = set(state.get("focus") or ()) & anchors.symbols
    if focus:
        # The task named code in this file and was told about it then; the rest of a
        # large file is other people's decisions, which would only blur that focus.
        anchors = Anchors(set(), focus)
    found = recall(index, "", anchors, told=told)
    # only records tied to this code: words alone say nothing about a file
    found.sessions = [h for h in found.sessions if h.shared.symbols or h.shared.files]
    found.related = found.related if found.sessions else []
    block = render(index, found, about=" ".join(files), budget=FILE_BUDGET)
    if not block:
        return "", "memory: nothing new about these files"
    state["told"] = sorted(told | set(found.keys))
    _save_told(index.root, session, state)
    return block, f"memory: {len(found.keys)} records for {len(files)} files"


__all__ = [
    "FILE_TOOLS",
    "SHELL_TOOLS",
    "ensure_index",
    "post_tool",
    "prompt",
    "session_start",
]
