# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Past agent sessions and commits about a file or a checkout, for a local Wiki.

Repository memory (``codenib.memory``) indexes the Claude Code sessions run in
a repository's checkouts and its recent commits, each anchored to the code it
names. The hooks hand those records to agents; these routes show them to the
person reading the code, so a file can say which conversations discussed it
and which commits wrote it, and a worktree can say which sessions ran there.

Session transcripts hold whatever was said in them, so these routes exist only
for the Wiki on the person's own machine, behind the same session key and
loopback check as the annotation routes. Nothing here calls a model.

The index lives in the repository's git directory. When there is none yet, the
first request starts building it in the background and answers ``building``;
when sessions or commits were added since, the request is answered from the
index as it is and a refresh starts behind it.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
import re
import threading
from pathlib import Path
from typing import Annotated, Any, Dict, Iterable, List, Optional

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import annotations as wiki_annotations

logger = logging.getLogger(__name__)

router = APIRouter()

#: How much of one turn an excerpt or a summary line keeps.
_EXCERPT_CHARS = 700
_TITLE_CHARS = 240
#: The most records of each kind one answer lists.
_MAX_SESSIONS = 30
_MAX_COMMITS = 30
_MAX_EXCERPTS = 3

_lock = threading.Lock()
#: Checkouts whose index is being built or refreshed right now.
_building: set[str] = set()
#: The last build failure per checkout, shown until a build succeeds.
_failed: Dict[str, str] = {}
#: Parsed indexes by checkout, with the index file's modification time.
_loaded: Dict[str, tuple] = {}

#: Blocks a harness adds to a turn, which nobody in the session wrote.
_NOISE = re.compile(
    r"<(system-reminder|task-notification|codenib_memory|user-prompt-submit-hook"
    r"|command-[\w-]+|local-command-[\w-]+)>.*?</\1>",
    re.S,
)
_TAG = re.compile(r"</?pasted_content[^>]*>")
_KEY = re.compile(r"\A(s:[\w.-]{1,120}|c:[0-9a-f]{7,40})\Z")


def _off() -> bool:
    return os.environ.get("CODENIB_MEMORY", "1").strip().lower() in (
        "0",
        "false",
        "no",
        "off",
    )


#: How a turn begins that a harness wrote in the person's place.
NOT_SAID = (
    "[Request interrupted",
    "[Continuing from a previous session]",
    "This session is being continued from a previous conversation",
    "Caveat: The messages below were generated",
    "<agent-message",
    "<task-notification",
)


def _clean(text: str) -> str:
    """A turn's words without the wrappers a harness put around them."""

    return _TAG.sub("", _NOISE.sub("", text or "")).strip()


def _line(text: str, limit: int = _TITLE_CHARS) -> str:
    flat = " ".join(_clean(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def _clip(text: str, limit: int = _EXCERPT_CHARS) -> str:
    body = _clean(text)
    return body if len(body) <= limit else body[: limit - 1].rstrip() + "…"


def _checkout(repo_id: str) -> Path:
    """The Wiki source's checkout, which must be a git work tree."""

    from ..work.git import toplevel

    access = wiki_annotations._access
    if access is None:
        raise HTTPException(status_code=404, detail="Not Found")
    path, _name = access.repo(repo_id)
    top = toplevel(Path(path)) if path else None
    if top is None:
        raise HTTPException(
            status_code=409, detail="History needs the repository to be a git checkout"
        )
    return top


def _build(root: Path) -> None:
    from ..memory.hooks import ensure_index

    key = str(root)
    try:
        ensure_index(root)
        with _lock:
            _failed.pop(key, None)
    except Exception as exc:  # noqa: BLE001 - reported to the window, never raised
        logger.warning("Could not index the history of %s: %s", root, exc)
        with _lock:
            _failed[key] = str(exc) or type(exc).__name__
    finally:
        with _lock:
            _building.discard(key)


def _start(root: Path) -> None:
    key = str(root)
    with _lock:
        if key in _building:
            return
        _building.add(key)
    threading.Thread(
        target=_build, args=(root,), name="codenib-memory", daemon=True
    ).start()


def _index(root: Path):
    """``(index or None, status)``; starts a build or refresh when one is due."""

    from ..memory.index import index_path, is_stale, load_index

    key = str(root)
    path = index_path(root)
    try:
        stamp = path.stat().st_mtime if path is not None else None
    except OSError:
        stamp = None
    index = None
    if stamp is not None:
        cached = _loaded.get(key)
        if cached is not None and cached[0] == stamp:
            index = cached[1]
        else:
            index = load_index(root)
            if index is not None:
                _loaded[key] = (stamp, index)
    if index is None:
        with _lock:
            failed = _failed.get(key)
        if failed and key not in _building:
            return None, "failed"
        _start(root)
        return None, "building"
    try:
        stale = is_stale(index)
    except Exception:  # noqa: BLE001 - an unreadable folder is not stale
        stale = False
    if stale:
        _start(root)
    return index, "ready"


def warm(repo: Path) -> None:
    """Build or refresh a checkout's index on the side, for the agents that are
    about to read it; never waits, never raises."""

    from ..work.git import toplevel

    if _off():
        return
    try:
        root = toplevel(repo)
        if root is not None:
            _index(root)
    except Exception:  # noqa: BLE001 - an agent works without it
        logger.debug("could not warm the memory of %s", repo, exc_info=True)


def _status(root: Path) -> Dict[str, Any]:
    with _lock:
        return {
            "refreshing": str(root) in _building,
            "error": _failed.get(str(root), ""),
        }


def _session_dirs_by_checkout(root: Path) -> Dict[str, str]:
    """Claude Code's session folder of each worktree, mapped to the worktree."""

    from ..memory.sessions import claude_project_dir
    from ..work.git import worktrees

    found = {str(claude_project_dir(root)): _real(root)}
    for tree in worktrees(root):
        if not tree.bare:
            found[str(claude_project_dir(tree.path))] = _real(tree.path)
    return found


def _real(path: Path | str) -> str:
    try:
        return str(Path(path).resolve())
    except (OSError, RuntimeError):
        return str(path)


def _subagent(entry) -> bool:
    """A subagent's transcript: the lead agent spoke to it, not the person."""

    return bool(getattr(entry, "parent", "")) or "subagents" in Path(entry.source).parts


def _agent(source: str) -> str:
    name = Path(source).name
    if name.startswith("rollout-") and name.endswith(".jsonl"):
        return "Codex"
    return "Claude Code" if name.endswith(".jsonl") else "Transcript"


def _where_ran(entry, where: Dict[str, str]) -> Optional[str]:
    """The worktree a session ran in: from its working folder when the index
    kept one, else from the Claude Code session folder it was read from."""

    cwd = getattr(entry, "cwd", "") or ""
    if cwd:
        real = _real(cwd)
        trees = sorted(set(where.values()), key=len, reverse=True)
        for tree in trees:
            if real == tree or real.startswith(tree.rstrip("/") + "/"):
                return tree
        return None
    return where.get(str(Path(entry.source).parent))


_TASK_ASK = re.compile(
    r"^(?:The change they ask for|Their question|Their message):\n(.+)", re.MULTILINE
)


def _asked(prompt: str) -> str:
    """The person's own request in a prompt CodeNib wrote for a task, which
    opens with context (the page, a note about a fork) rather than it."""

    found = _TASK_ASK.search(prompt or "")
    return found.group(1) if found else prompt


def _session_summary(entry, where: Dict[str, str], source: str) -> Dict[str, Any]:
    turns = entry.turns
    asks = [t.text for t in turns if t.role == "user" and _clean(t.text)]
    said = (text for text in asks if not _clean(text).startswith(NOT_SAID))
    prompt = next(said, asks[0] if asks else "")
    last = next(
        (t.text for t in reversed(turns) if t.role == "assistant" and _clean(t.text)),
        "",
    )
    ran = _where_ran(entry, where)
    return {
        "key": entry.key,
        "id": entry.id,
        "started": entry.started,
        "agent": _agent(entry.source),
        "title": _line(entry.title or _asked(prompt)),
        "outcome": _clip(last, 500),
        "turns": len(turns),
        "checkout": ran,
        #: It ran in the Wiki source itself, not in another worktree.
        "in_source": ran == source,
        "files": sorted(entry.anchors.files)[:200],
    }


def _excerpts(entry, path: str) -> List[Dict[str, Any]]:
    """The exchanges that name ``path``: each question with the reply to it."""

    turns = entry.turns
    picked: List[int] = []
    for i, anchors in enumerate(entry.turn_anchors[: len(turns)]):
        if not (
            path in anchors.files
            or any(s.rpartition(":")[0] == path for s in anchors.symbols)
        ):
            continue
        if turns[i].role == "user":
            picked += [i, i + 1]
        else:
            picked += [i - 1, i]
    out: List[Dict[str, Any]] = []
    seen: set[int] = set()
    for i in picked:
        if i < 0 or i >= len(turns) or i in seen:
            continue
        seen.add(i)
        text = _clip(turns[i].text)
        if text:
            out.append({"role": turns[i].role, "text": text, "turn": i})
        if len(out) >= _MAX_EXCERPTS * 2:
            break
    return out


def _qualified(node: str) -> str:
    name = node.rpartition(":")[2]
    return name[:-2] if name.endswith("()") else name


def _commit_summary(commit, by_sha: Dict[str, Any], path: Optional[str]) -> dict:
    def mine(node: str) -> bool:
        return path is None or node.rpartition(":")[0] == path

    wrote = sorted(
        (_qualified(n) for n, added in commit.symbols.items() if added and mine(n)),
    )
    rewritten = []
    for node, later in commit.replaced.items():
        if not mine(node):
            continue
        kept, added = (commit.kept.get(node) or [0, 0])[:2]
        rewritten.append(
            {
                "symbol": _qualified(node),
                "kept": kept,
                "added": added,
                "by": [
                    {
                        "sha": sha,
                        "subject": by_sha[sha].subject if sha in by_sha else "",
                    }
                    for sha in later
                ],
            }
        )
    rewritten.sort(key=lambda r: r["symbol"])
    return {
        "key": f"c:{commit.sha[:12]}",
        "sha": commit.sha,
        "date": commit.date,
        "author": commit.author,
        "subject": commit.subject,
        "body": _clip(commit.body, 1200),
        "wrote": wrote[:40],
        "rewritten": rewritten[:20],
    }


def commits_at(root: Path, ref: str, path: str, limit: int) -> tuple:
    """``(commits, total)``: the newest ``limit`` commits reachable from ``ref``
    that changed ``path``, newest first, and how many changed it in all.

    Asked of git by the path, so a file last changed long ago still has its
    commits: the memory index holds only the newest commits of the repository.
    """

    from ..memory.history import CommitMemory
    from ..work.git import git

    log = git(
        root,
        "-c",
        "core.quotepath=off",
        "log",
        f"-n{limit + 1}",
        "--no-merges",
        "--format=%x1e%H%x1f%aI%x1f%an%x1f%s%x1f%b",
        ref,
        "--",
        path,
        timeout=60,
    )
    found = []
    for entry in (log or "").split("\x1e")[1:]:
        fields = entry.split("\x1f")
        if len(fields) != 5:
            continue
        sha, date, author, subject, body = fields
        found.append(
            CommitMemory(sha, date, author, subject, body.strip()[:4000], [path])
        )
    total = len(found)
    if total > limit:
        counted = git(
            root, "rev-list", "--count", "--no-merges", ref, "--", path, timeout=60
        )
        total = int(counted) if counted and counted.strip().isdigit() else total
    return found[:limit], total


def file_history(index, path: str, where: Dict[str, str], place=None) -> Dict[str, Any]:
    """Sessions that discussed or opened ``path`` and the commits that changed
    it, in the Wiki source or the worktree or branch ``place``. The sessions
    stay the repository's: a conversation is about a file wherever it ran.
    What later commits rewrote is known of the indexed commits only."""

    source = _real(index.root)

    sessions = [
        entry
        for entry in index.sessions
        if not _subagent(entry)
        and (
            path in entry.anchors.files
            or any(s.rpartition(":")[0] == path for s in entry.anchors.symbols)
        )
    ]
    sessions.sort(key=lambda e: e.started, reverse=True)
    root = (place.folder or place.repo) if place is not None else index.root
    ref = (place.commit or "HEAD") if place is not None else "HEAD"
    commits, total = commits_at(Path(root), ref, path, _MAX_COMMITS)
    known = {c.sha: c for c in index.commits}
    return {
        "sessions": [
            {**_session_summary(e, where, source), "excerpts": _excerpts(e, path)}
            for e in sessions[:_MAX_SESSIONS]
        ],
        "more_sessions": max(0, len(sessions) - _MAX_SESSIONS),
        "commits": [_commit_summary(known.get(c.sha, c), known, path) for c in commits],
        "more_commits": max(0, total - len(commits)),
        # Every commit of the file was looked at, however old.
        "window": None,
    }


def checkout_sessions(
    index, checkout: str, changed: Iterable[str], where: Dict[str, str]
) -> Dict[str, Any]:
    """Sessions run in ``checkout``, newest first, with the changed files each named."""

    source = _real(index.root)

    changed = set(changed)
    known = checkout in where.values()
    sessions = [
        entry
        for entry in index.sessions
        if not _subagent(entry) and _where_ran(entry, where) == checkout
    ]
    sessions.sort(key=lambda e: e.started, reverse=True)
    out = []
    for entry in sessions[:_MAX_SESSIONS]:
        summary = _session_summary(entry, where, source)
        summary["touched"] = sorted(changed & entry.anchors.files)
        out.append(summary)
    return {
        "sessions": out,
        "more_sessions": max(0, len(sessions) - _MAX_SESSIONS),
        "known": known,
    }


def record(index, key: str, where: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """One session whole, or one commit, for reading."""

    from ..memory.history import CommitMemory
    from ..memory.index import SessionEntry

    if not _KEY.match(key):
        return None
    source = _real(index.root)
    entry = index.entry(key)
    if isinstance(entry, SessionEntry):
        return {
            "kind": "session",
            **_session_summary(entry, where, source),
            "conversation": [
                {"role": t.role, "text": _clean(t.text)}
                for t in entry.turns
                if _clean(t.text)
            ],
        }
    if isinstance(entry, CommitMemory):
        by_sha = {c.sha: c for c in index.commits}
        return {
            "kind": "commit",
            **_commit_summary(entry, by_sha, None),
            "body": entry.body,
            "files": entry.files,
        }
    return None


def _answer(root: Path, make) -> Dict[str, Any]:
    if _off():
        return {"status": "off", "refreshing": False, "error": ""}
    index, status = _index(root)
    if index is None:
        return {"status": status, **_status(root)}
    where = _session_dirs_by_checkout(root)
    return {
        "status": "ready",
        "built": index.built,
        **_status(root),
        **make(index, where),
    }


@router.get("/api/repos/{repo_id}/memory/file")
async def memory_of_file(
    repo_id: str,
    request: Request,
    path: Annotated[str, Query(max_length=4096)],
    at: Annotated[str, Query(max_length=4096)] = "",
) -> dict:
    """The agent sessions and commits about one file of the Wiki source, or
    of the worktree or branch ``at`` (see ``annotations.places``)."""

    from ..annotations.places import PlaceError, resolve

    wiki_annotations._authorize(request)
    root = _checkout(repo_id)
    try:
        place = await asyncio.to_thread(resolve, root, at)
    except PlaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    rel = path.strip()
    while rel.startswith("./"):
        rel = rel[2:]
    return await asyncio.to_thread(
        _answer,
        root,
        lambda index, where: file_history(
            index, rel, where, None if place.is_source else place
        ),
    )


_BLAME_TIMEOUT = 30.0
_UNCOMMITTED = "0" * 40


#: Agents that sign the commits they make, by what the trailer says.
_SIGNED = (
    ("Claude Code", re.compile(r"^co-authored-by:.*(claude|anthropic)", re.I | re.M)),
    ("Codex", re.compile(r"^co-authored-by:.*(codex|openai)", re.I | re.M)),
    ("Copilot", re.compile(r"^co-authored-by:.*copilot", re.I | re.M)),
    ("Cursor", re.compile(r"^co-authored-by:.*cursor", re.I | re.M)),
)
_AGENTS = {
    "claude-code": "Claude Code",
    "codex": "Codex",
    "antigravity": "Antigravity",
}


@functools.lru_cache(maxsize=2048)
def _commits_of(root: str, tip: str, *without: str) -> frozenset:
    """The commits of *tip* that none of *without* has."""

    import subprocess

    done = subprocess.run(
        ["git", "-C", root, "rev-list", "--max-count=500", tip, "--not", *without],
        capture_output=True,
        text=True,
        timeout=_BLAME_TIMEOUT,
    )
    return frozenset(done.stdout.split()) if done.returncode == 0 else frozenset()


def _credit(root: Path, commits: Dict[str, Dict[str, Any]]) -> None:
    """Say which commits an agent made, and in which thread when it was one of
    this repository's. A line in a thread's own worktree that is not committed
    yet is that thread's."""

    import subprocess

    from ..annotations.runner import _title
    from ..annotations.tasks import TaskStore

    def git(*args: str, said: str = "") -> str:
        done = subprocess.run(
            ["git", "-C", str(root), *args],
            input=said,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_BLAME_TIMEOUT,
        )
        return done.stdout if done.returncode == 0 else ""

    try:
        shas = [sha for sha in commits if sha != _UNCOMMITTED]
        said = (
            git(
                "log",
                "--no-walk",
                "--stdin",
                "--format=%H%x1f%B%x1e",
                said="\n".join(shas),
            )
            if shas
            else ""
        )
        for entry in said.split("\x1e"):
            sha, _, body = entry.strip().partition("\x1f")
            agent = next((name for name, sign in _SIGNED if sign.search(body)), "")
            if agent and sha in commits:
                commits[sha]["agent"] = agent
        common = git("rev-parse", "--path-format=absolute", "--git-common-dir").strip()
        repo = Path(common).parent if common.endswith("/.git") else root
        for task in TaskStore(repo).list():
            own = bool(task.worktree) and _real(task.worktree) == str(root)
            made: Dict[str, str] = {}  # each commit, and the agent it is of
            # What it merged before it went on with another change, by the
            # agent it had then; what it merged last; what it works on now.
            merges = [
                (m.get("commit"), m.get("base"), m.get("agent")) for m in task.landed
            ]
            merges.append(
                (task.diff.get("merged"), task.base, task.diff.get("merged_by"))
            )
            for merged, base, agent in merges:
                if merged:
                    before = [f"{merged}^1", *([str(base)] if base else [])]
                    for sha in _commits_of(str(root), str(merged), *before):
                        made[sha] = str(agent or task.agent)
            if own and task.base:
                head = git("rev-parse", "HEAD").strip()
                for sha in (*_commits_of(str(root), head, task.base), _UNCOMMITTED):
                    made[sha] = task.agent
            for sha in made.keys() & commits.keys():
                commits[sha]["agent"] = _AGENTS.get(made[sha], made[sha])
                commits[sha]["task"] = task.id
                commits[sha]["title"] = _title(repo, task, None)
    except (OSError, ValueError, subprocess.SubprocessError):
        logger.debug("Could not tell which thread wrote a line", exc_info=True)


def file_blame(root: Path, rel: str, commit: str = "") -> Dict[str, Any]:
    """Who last changed each line of ``rel`` in the working tree, or as it is
    in ``commit``: ``git blame``.

    Lines run together while one commit last changed them: ``runs`` are
    ``{start, end, sha}`` (1-based, inclusive), ``commits`` describe each sha.
    Lines changed since the last commit carry the all-zero sha.
    """

    import subprocess

    parts = Path(rel).parts
    if not rel or Path(rel).is_absolute() or ".." in parts:
        raise HTTPException(status_code=400, detail="Not a file of the repository")
    target = (root / rel).resolve()
    if not commit and (root not in target.parents or not target.is_file()):
        raise HTTPException(status_code=404, detail="No such file")
    at = [commit] if commit else []
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "blame", "--porcelain", *at, "--", rel],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=_BLAME_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"status": "failed", "error": str(exc), "runs": [], "commits": {}}
    if done.returncode != 0:
        # A file git does not track yet has no history to show.
        return {
            "status": "untracked",
            "error": done.stderr.strip()[:300],
            "runs": [],
            "commits": {},
        }
    commits: Dict[str, Dict[str, Any]] = {}
    runs: List[Dict[str, Any]] = []
    current: Optional[str] = None
    header = re.compile(r"\A([0-9a-f]{40}) \d+ (\d+)(?: \d+)?\Z")
    for line in done.stdout.splitlines():
        found = header.match(line)
        if found:
            current = found.group(1)
            number = int(found.group(2))
            commits.setdefault(current, {"sha": current})
            last = runs[-1] if runs else None
            if last and last["sha"] == current and last["end"] == number - 1:
                last["end"] = number
            else:
                runs.append({"start": number, "end": number, "sha": current})
            continue
        if current is None or line.startswith("\t"):
            continue
        key, _, value = line.partition(" ")
        meta = commits[current]
        if key == "author":
            meta["author"] = value
        elif key == "author-time" and value.isdigit():
            from datetime import datetime, timezone

            meta["date"] = datetime.fromtimestamp(int(value), timezone.utc).isoformat()
        elif key == "summary":
            meta["subject"] = value
    _credit(root, commits)
    for sha, meta in commits.items():
        meta["uncommitted"] = sha == _UNCOMMITTED
        meta.setdefault("author", "")
        meta.setdefault("date", "")
        meta.setdefault("subject", "")
    return {"status": "ready", "runs": runs, "commits": commits}


@router.get("/api/repos/{repo_id}/blame")
async def blame_of_file(
    repo_id: str,
    request: Request,
    path: Annotated[str, Query(max_length=4096)],
    at: Annotated[str, Query(max_length=4096)] = "",
) -> dict:
    """Who last changed each line of one file of the Wiki source, or of the
    worktree or branch ``at`` (see ``annotations.places``)."""

    from ..annotations.places import PlaceError, resolve

    wiki_annotations._authorize(request)
    try:
        place = await asyncio.to_thread(resolve, _checkout(repo_id), at)
    except PlaceError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    root = _real(str(place.folder or place.repo))
    rel = path.strip()
    while rel.startswith("./"):
        rel = rel[2:]
    return await asyncio.to_thread(file_blame, Path(root), rel, place.commit)


class CheckoutIn(BaseModel):
    #: The checkout's folder, on the machine this Wiki runs on.
    path: str = Field(max_length=4096)
    #: The files it changed, to say which of them each session named.
    files: List[str] = Field(default_factory=list, max_length=20_000)


@router.post("/api/repos/{repo_id}/memory/checkout")
async def memory_of_checkout(repo_id: str, body: CheckoutIn, request: Request) -> dict:
    """The agent sessions run in one worktree of the repository."""

    wiki_annotations._authorize(request)
    root = _checkout(repo_id)
    target = _real(body.path)
    return await asyncio.to_thread(
        _answer,
        root,
        lambda index, where: checkout_sessions(index, target, body.files, where),
    )


@router.get("/api/repos/{repo_id}/memory/record")
async def memory_record(
    repo_id: str, request: Request, key: Annotated[str, Query(max_length=200)]
) -> dict:
    """One past session, whole, or one commit."""

    wiki_annotations._authorize(request)
    root = _checkout(repo_id)

    def look() -> Dict[str, Any]:
        if _off():
            raise HTTPException(status_code=404, detail="Repository memory is off")
        index, _status_ = _index(root)
        if index is None:
            raise HTTPException(status_code=404, detail="No such record")
        found = record(index, key, _session_dirs_by_checkout(root))
        if found is None:
            raise HTTPException(status_code=404, detail="No such record")
        return found

    return await asyncio.to_thread(look)
