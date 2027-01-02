# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Finished work threads on a repository, read from where agents keep them.

A thread is one piece of work: what a person asked, what their coding agent
said and did, and the files it changed. Three kinds are found on this machine,
all read-only:

- ``codenib``: a task the app ran (``.codenib/tasks/`` and its event log);
- ``claude-code``: a Claude Code session, ``<config>/projects/<slug>/<id>.jsonl``
  (``<config>`` is ``$CLAUDE_CONFIG_DIR`` or ``~/.claude``; ``<slug>`` is the
  working folder with every character that is not a letter or digit turned
  into ``-``);
- ``codex``: a Codex rollout, ``<home>/sessions/**/rollout-*.jsonl``
  (``<home>`` is ``$CODEX_HOME`` or ``~/.codex``) whose working folder is the
  repository or inside it.

Where those files are, what in them the person did not type, and which Codex
rollouts belong to a subagent are decided as CodeNib's session memory
(``codenib.memory.sessions``) decides them, so the two read the same
sessions. Every worktree of the repository counts as the repository.

``list_threads`` is cheap enough to call on every Inbox poll: session files
are append-only, so each is read once and then only from where the last read
stopped, and Codex's shared store is scanned only for rollouts newer than the
last scan. ``condense`` turns a thread into the text a model reads, within a
character budget, keeping what the person said whole and the agent's last
answer of each turn over its asides.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from ..memory import sessions as memory_sessions
from ..work.git import worktrees

SOURCES = ("codenib", "claude-code", "codex")

#: Sessions not touched for this long are not listed.
MAX_AGE_DAYS = 45
MAX_LISTED = 60
DEFAULT_BUDGET = 60_000

_EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
_READ_TOOLS = {"Read"}
_PATCH_FILE = re.compile(r"^\*\*\* (?:Update|Add|Delete) File: (.+)$", re.M)
#: Text a client wraps around a turn that the person did not type.
_NOT_TYPED = ("<", "Caveat:", "[Request interrupted")


@dataclass
class Turn:
    who: str  # "person" | "agent" | "summary"
    text: str
    #: The agent's last words before the person spoke again (or the end).
    final: bool = False


@dataclass
class Thread:
    source: str
    id: str
    title: str = ""
    started: str = ""
    updated: str = ""
    branch: str = ""
    turns: List[Turn] = field(default_factory=list)
    edited: List[str] = field(default_factory=list)
    read: List[str] = field(default_factory=list)
    commands: List[str] = field(default_factory=list)
    #: The outcome, for a CodeNib task ("done", "rejected", ...).
    outcome: str = ""
    #: The session file it was read from ("" for a CodeNib task).
    path: str = ""
    #: The agent session a CodeNib task ran as, when it recorded one.
    session: str = ""
    #: For a Codex subagent's rollout, the session that started it: its
    #: work belongs to that thread, so it is not listed on its own.
    parent: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}:{self.id}"

    @property
    def requests(self) -> int:
        return sum(1 for t in self.turns if t.who == "person")


def _iso(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _parse_time(value: str) -> float:
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def _rel(path: Any, roots: List[Path]) -> str:
    """``path`` relative to the first root holding it; "" when none does."""

    if not isinstance(path, str) or not path:
        return ""
    candidate = Path(path)
    if not candidate.is_absolute():
        return candidate.as_posix()
    for root in roots:
        try:
            return candidate.relative_to(root).as_posix()
        except ValueError:
            continue
    return ""


def _add(items: List[str], value: str) -> None:
    if value and value not in items:
        items.append(value)


def _mark_finals(turns: List[Turn]) -> None:
    last_agent = None
    for i, turn in enumerate(turns):
        if turn.who == "agent":
            last_agent = i
        elif turn.who == "person" and last_agent is not None:
            turns[last_agent].final = True
            last_agent = None
    if last_agent is not None:
        turns[last_agent].final = True


def is_typed(text: str) -> bool:
    """Whether a person's turn is what they typed, not what a client added."""

    stripped = text.lstrip()
    return bool(stripped) and not stripped.startswith(_NOT_TYPED)


_typed = is_typed


# --- Claude Code ------------------------------------------------------------


def claude_slug(folder: Path | str) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(folder))


def claude_session_dirs(repo: Path) -> List[Path]:
    """The project folders Claude Code keeps for the repository: its own,
    every worktree's, and those of worktrees made inside it
    (``.claude/worktrees/<name>``) that are gone now."""

    dirs = [memory_sessions.claude_project_dir(root) for root in checkouts(repo)]
    projects = dirs[0].parent
    removed = f"{dirs[0].name}--claude-worktrees-"
    if projects.is_dir():
        dirs.extend(
            folder
            for folder in sorted(projects.iterdir())
            if folder.name.startswith(removed)
        )
    unique = {str(d): d for d in dirs if d.is_dir()}
    return list(unique.values())


def _claude_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text") or "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


def _claude_person(record: Dict[str, Any]) -> Optional[str]:
    """What the person typed, or None for a record they did not write."""

    if record.get("isMeta") or record.get("isSidechain"):
        return None
    message = record.get("message") or {}
    content = message.get("content")
    if isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content
    ):
        return None
    origin = record.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else origin
    if kind not in (None, "human"):
        return None
    text = _claude_text(content).strip()
    return text if _typed(text) else None


def read_claude_lines(
    lines: Iterable[str], thread: Thread, roots: List[Path], light: bool = False
) -> None:
    """Fold Claude Code session records into ``thread``; ``light`` keeps only
    the title, the times and the person's requests (for the list)."""

    for line in lines:
        # The list needs titles and requests only: skip the agent's records
        # and tool output without parsing them (most of a long session).
        if light and (
            not ('"user"' in line or 'itle"' in line) or '"tool_result"' in line
        ):
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        kind = record.get("type")
        stamp = record.get("timestamp")
        if isinstance(stamp, str) and stamp:
            thread.started = thread.started or stamp
            thread.updated = max(thread.updated, stamp)
        if isinstance(record.get("gitBranch"), str) and record["gitBranch"]:
            thread.branch = record["gitBranch"]
        if kind in ("custom-title", "ai-title", "summary"):
            title = record.get("customTitle") or record.get("aiTitle")
            if isinstance(title, str) and title.strip():
                thread.title = title.strip()
            continue
        if kind == "user":
            if record.get("isCompactSummary"):
                if not light:
                    text = _claude_text((record.get("message") or {}).get("content"))
                    thread.turns.append(Turn("summary", text.strip()))
                continue
            text = _claude_person(record)
            if text is not None:
                thread.turns.append(Turn("person", "" if light else text))
                if not thread.title:
                    thread.title = text.splitlines()[0][:120]
            continue
        if light or kind != "assistant" or record.get("isSidechain"):
            continue
        for block in (record.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text" and str(block.get("text") or "").strip():
                # Each message its own turn: the last before the person
                # speaks again is the answer, kept whole when space is short.
                thread.turns.append(Turn("agent", str(block["text"]).strip()))
            elif block.get("type") == "tool_use":
                name = block.get("name")
                args = block.get("input") or {}
                if not isinstance(args, dict):
                    continue
                path = _rel(args.get("file_path") or args.get("notebook_path"), roots)
                if name in _EDIT_TOOLS:
                    _add(thread.edited, path)
                elif name in _READ_TOOLS:
                    _add(thread.read, path)
                elif name == "Bash" and isinstance(args.get("command"), str):
                    thread.commands.append(args["command"].strip()[:300])


# --- Codex ------------------------------------------------------------------


def read_codex_lines(
    lines: Iterable[str], thread: Thread, roots: List[Path], light: bool = False
) -> None:
    meta = bool(thread.started)
    for line in lines:
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        stamp = record.get("timestamp")
        if isinstance(stamp, str) and stamp:
            thread.started = thread.started or stamp
            thread.updated = max(thread.updated, stamp)
        payload = record.get("payload")
        if record.get("type") == "session_meta" and isinstance(payload, dict):
            # A subagent's rollout repeats its parent's metadata after its own.
            if not meta and (
                payload.get("thread_source") == "subagent"
                or payload.get("parent_thread_id")
            ):
                thread.parent = str(
                    payload.get("parent_thread_id")
                    or payload.get("forked_from_id")
                    or "subagent"
                )
            meta = True
            continue
        if record.get("type") != "response_item":
            continue
        item = payload if isinstance(payload, dict) else {}
        kind = item.get("type")
        if kind == "message" and item.get("role") in ("user", "assistant"):
            text = "\n".join(
                str(b.get("text") or "")
                for b in item.get("content") or []
                if isinstance(b, dict)
                and b.get("type") in ("input_text", "output_text")
            ).strip()
            if item["role"] == "user":
                text = memory_sessions.codex_user_text(text)
                if not _typed(text):
                    continue
                thread.turns.append(Turn("person", "" if light else text))
                if not thread.title:
                    thread.title = text.splitlines()[0][:120]
            elif text and not light:
                thread.turns.append(Turn("agent", text))
        elif (
            kind in ("function_call", "custom_tool_call", "local_shell_call")
            and not light
        ):
            raw = item.get("arguments") or item.get("input") or item.get("action") or ""
            raw = raw if isinstance(raw, str) else json.dumps(raw)
            for path in _PATCH_FILE.findall(raw.replace("\\n", "\n")):
                _add(thread.edited, _rel(path.strip(), roots) or path.strip())
            thread.commands.append(raw.strip()[:300])


# --- Incremental reading of session files ----------------------------------


@dataclass
class _Scan:
    offset: int = 0
    size: int = 0
    mtime: float = 0.0
    thread: Optional[Thread] = None


_scans: Dict[str, _Scan] = {}
_scans_lock = threading.Lock()


def _complete_lines(path: Path, offset: int) -> Tuple[List[str], int]:
    """The whole lines written after ``offset``, and where they end."""

    with path.open("rb") as handle:
        handle.seek(offset)
        data = handle.read()
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    chunk = data[: end + 1].decode("utf-8", errors="replace")
    return chunk.splitlines(), offset + end + 1


def _light(path: Path, source: str, roots: List[Path]) -> Optional[Thread]:
    """The session's title, times and request count, read incrementally."""

    try:
        stat = path.stat()
    except OSError:
        return None
    key = str(path)
    with _scans_lock:
        scan = _scans.get(key)
        if scan is None or stat.st_size < scan.offset:
            scan = _scans[key] = _Scan(thread=Thread(source, path.stem, path=str(path)))
        if stat.st_size != scan.size or stat.st_mtime != scan.mtime:
            lines, scan.offset = _complete_lines(path, scan.offset)
            reader = read_claude_lines if source == "claude-code" else read_codex_lines
            reader(lines, scan.thread, roots, light=True)
            scan.size, scan.mtime = stat.st_size, stat.st_mtime
        thread = scan.thread
    # The agent's records were skipped: the file's own time is the last word.
    thread.updated = max(thread.updated, _iso(stat.st_mtime))
    return thread


def session_title(repo: Path, path: Path, source: str) -> str:
    """A Claude Code or Codex session file's title, as the thread list gives it."""

    thread = _light(path, source, _roots(repo))
    return thread.title if thread is not None else ""


def _read_whole(path: Path, source: str, roots: List[Path]) -> Thread:
    thread = Thread(source, path.stem, path=str(path))
    reader = read_claude_lines if source == "claude-code" else read_codex_lines
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        reader(handle, thread, roots)
    _mark_finals(thread.turns)
    return thread


def _claude_files(repo: Path) -> Iterator[Path]:
    for folder in claude_session_dirs(repo):
        yield from folder.glob("*.jsonl")


#: repository folder -> what the last scan of Codex's store found there.
_codex_scans: Dict[str, dict] = {}


def _codex_files(repo: Path) -> Iterator[Path]:
    """The Codex rollouts that ran in the repository or one of its worktrees.

    Codex keeps every folder's sessions in one store; only rollouts newer than
    the last scan have their first line read again."""

    key = str(repo.resolve())
    with _scans_lock:
        state = _codex_scans.get(key)
    found, state = memory_sessions.codex_sessions(checkouts(repo), state)
    with _scans_lock:
        _codex_scans[key] = state
    yield from found


def checkouts(repo: Path) -> List[Path]:
    """The repository's folder and every worktree of it (git's list)."""

    roots = [repo.resolve()]
    roots.extend(Path(w.path) for w in worktrees(repo) if not w.bare)
    return list({str(r): r for r in roots}.values())


def _roots(repo: Path) -> List[Path]:
    """Folders a recorded absolute path is made relative to."""

    roots = checkouts(repo)
    if repo.absolute() not in roots:
        roots.append(repo.absolute())
    return roots


# --- CodeNib tasks ----------------------------------------------------------


def _task_thread(repo: Path, task: Any, light: bool) -> Thread:
    from ..annotations.events import EVENTS_FILE
    from ..annotations.model import AnnotationError, AnnotationStore
    from ..annotations.tasks import TaskStore

    thread = Thread(
        "codenib",
        task.id,
        started=task.created,
        updated=task.finished or task.started or task.created,
        branch=task.branch,
        # A version of a card put away when another was picked says nothing the
        # picked one does not: no document is read against it.
        outcome="not picked" if task.take.get("picked") is False else task.status,
        session=str(getattr(task, "session", "") or ""),
        title=task.title,
    )
    store = AnnotationStore(repo)
    for annotation_id in task.inputs:
        try:
            annotation = store.get(annotation_id)
        except AnnotationError:
            continue
        where = annotation.on.get("page") or annotation.on.get("path") or ""
        quote = annotation.on.get("quote") or ""
        text = annotation.text
        if not light:
            if quote:
                text = f"On {where!r}, about {quote!r}:\n{text}"
            elif where:
                text = f"On {where!r}:\n{text}"
        thread.turns.append(Turn("person", text))
        if not thread.title:
            thread.title = (
                annotation.text.splitlines()[0][:120] if annotation.text else ""
            )
    thread.title = thread.title or f"Task {task.id}"
    for path in task.diff.get("files") or []:
        name = path.get("path") if isinstance(path, dict) else path
        _add(thread.edited, str(name or ""))
    if light:
        return thread
    events = TaskStore(repo).run_dir(task.id) / EVENTS_FILE
    try:
        lines = events.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        kind = event.get("kind")
        if kind in ("text", "result"):
            text = str(event.get("text") or "").strip()
            if text:
                thread.turns.append(Turn("agent", text))
        elif kind == "you":
            thread.turns.append(Turn("person", str(event.get("text") or "")))
        elif kind == "edit":
            _add(thread.edited, str(event.get("path") or ""))
        elif kind == "read":
            _add(thread.read, str(event.get("path") or ""))
        elif kind == "run":
            thread.commands.append(str(event.get("command") or "")[:300])
        elif kind == "error":
            thread.turns.append(Turn("agent", f"(error) {event.get('text') or ''}"))
    _mark_finals(thread.turns)
    return thread


def _tasks(repo: Path) -> List[Any]:
    from ..annotations.tasks import TaskStore

    try:
        return TaskStore(repo).list()
    except Exception:  # noqa: BLE001 - a repository without tasks lists none
        return []


def task_names(repo: Path | str) -> Dict[str, str]:
    """What CodeNib's threads are called now, by thread key: those with a name
    of their own, whatever their age and also while one runs."""

    return {f"codenib:{t.id}": t.title for t in _tasks(Path(repo)) if t.title}


def is_own_prompt(title: str) -> bool:
    """Whether a session opens with CodeNib's instructions to an agent, which
    Codex keeps as the first request, and so is no session of the person's."""

    from ..annotations.prompt import OWN_SYSTEM_PROMPT, SYSTEM_PROMPT

    return title.startswith((SYSTEM_PROMPT[:60], OWN_SYSTEM_PROMPT[:60]))


# --- Public API -------------------------------------------------------------


def list_threads(repo: Path | str, *, now: Optional[float] = None) -> List[Thread]:
    """Recent threads on the repository, newest first (titles and times only:
    ``load`` reads one in full)."""

    repo = Path(repo)
    roots = _roots(repo)
    cutoff = (now if now is not None else datetime.now(timezone.utc).timestamp()) - (
        MAX_AGE_DAYS * 86400
    )
    found: List[Thread] = []
    tasks = _tasks(repo)
    # A question the app asked Claude Code in the repository is also a
    # session there: it is listed once, as the task.
    task_sessions = {t.session for t in tasks if getattr(t, "session", "")}
    for task in tasks:
        for left in (getattr(task, "others", None) or {}).values():
            if isinstance(left, dict) and left.get("session"):
                task_sessions.add(left["session"])
    for task in tasks:
        if task.status in ("queued", "running"):
            continue
        thread = _task_thread(repo, task, light=True)
        if _parse_time(thread.updated) >= cutoff:
            found.append(thread)
    for source, files in (
        ("claude-code", _claude_files(repo)),
        ("codex", _codex_files(repo)),
    ):
        for path in files:
            # Codex names a file by its start time, then the session's id.
            session = path.stem[-36:] if source == "codex" else path.stem
            if session in task_sessions:
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    continue
            except OSError:
                continue
            thread = _light(path, source, roots)
            if thread is None or is_own_prompt(thread.title):
                continue  # a task's session whose task was deleted since
            if thread.requests and not thread.parent:
                found.append(thread)
    found.sort(key=lambda t: t.updated, reverse=True)
    return found[:MAX_LISTED]


def session_file(repo: Path, source: str, thread_id: str) -> Optional[Path]:
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z_.-]{0,200}", thread_id):
        return None
    files = _claude_files(repo) if source == "claude-code" else _codex_files(repo)
    for path in files:
        if path.stem == thread_id:
            return path
    return None


def load(repo: Path | str, key: str) -> Optional[Thread]:
    """One thread in full, by its ``source:id`` key."""

    repo = Path(repo)
    source, _, thread_id = key.partition(":")
    if source == "codenib":
        for task in _tasks(repo):
            if task.id == thread_id:
                return _task_thread(repo, task, light=False)
        return None
    if source not in SOURCES:
        return None
    path = session_file(repo, source, thread_id)
    if path is None:
        return None
    roots = _roots(repo)
    try:
        thread = _read_whole(path, source, roots)
    except OSError:
        return None
    light = _light(path, source, roots)
    if light is not None:
        thread.title = light.title or thread.title
    return thread


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return (
        text[: limit - 40].rstrip() + f"\n[… {len(text) - limit + 40} more characters]"
    )


def condense(
    thread: Thread, *, budget: int = DEFAULT_BUDGET, from_request: int = 0
) -> str:
    """The thread as text for a model, at most about ``budget`` characters.

    ``from_request`` skips the turns before that request (0-based) when the
    earlier part was already read; the skipped requests are still listed in a
    line each so the rest has its context.
    """

    turns = thread.turns
    earlier: List[str] = []
    if from_request > 0:
        seen = 0
        for i, turn in enumerate(turns):
            if turn.who == "person":
                if seen == from_request:
                    turns = turns[i:]
                    break
                earlier.append(turn.text.splitlines()[0][:200] if turn.text else "")
                seen += 1
        else:
            turns = []

    def render(person: int, final: int, aside: int, summary: int) -> str:
        out = []
        for turn in turns:
            if turn.who == "person":
                out.append(f"[person]\n{_clip(turn.text, person)}")
            elif turn.who == "summary":
                if summary:
                    out.append(
                        f"[summary of the earlier conversation]\n{_clip(turn.text, summary)}"
                    )
            elif turn.final:
                out.append(f"[agent]\n{_clip(turn.text, final)}")
            elif aside:
                out.append(f"[agent, on the way]\n{_clip(turn.text, aside)}")
        return "\n\n".join(out)

    head = [f"Thread: {thread.title or thread.id}"]
    head.append(
        f"Source: {thread.source} {thread.id}"
        + (f", branch {thread.branch}" if thread.branch else "")
        + (f", {thread.started} to {thread.updated}" if thread.started else "")
        + (f", outcome {thread.outcome}" if thread.outcome else "")
    )
    if thread.edited:
        head.append("Files the agent edited: " + ", ".join(thread.edited[:60]))
    if thread.commands:
        tail = [
            c.strip().splitlines()[0][:200] for c in thread.commands[-25:] if c.strip()
        ]
        head.append("Last commands it ran:\n" + "\n".join(f"- {c}" for c in tail))
    if earlier:
        head.append(
            "Earlier requests in this thread (already read):\n"
            + "\n".join(f"- {e}" for e in earlier)
        )
    header = "\n".join(head)
    room = max(4000, budget - len(header))
    body = ""
    for limits in (
        (4000, 4000, 800, 6000),
        (3000, 3000, 0, 4000),
        (2000, 1500, 0, 2500),
        (1200, 800, 0, 1500),
    ):
        body = render(*limits)
        if len(body) <= room:
            break
    if len(body) > room:
        keep_head = room // 4
        keep_tail = room - keep_head
        body = (
            body[:keep_head]
            + f"\n\n[… {len(body) - room} characters of the middle left out …]\n\n"
            + body[-keep_tail:]
        )
    return f"{header}\n\nConversation:\n\n{body}"


def updated_seconds(thread: Thread) -> float:
    return _parse_time(thread.updated)


def thread_json(thread: Thread) -> Dict[str, Any]:
    return {
        "key": thread.key,
        "source": thread.source,
        "id": thread.id,
        "title": thread.title or thread.id,
        "started": thread.started,
        "updated": thread.updated,
        "requests": thread.requests,
        "outcome": thread.outcome,
    }
