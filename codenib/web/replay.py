# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""How a repository came to be what it is, commit by commit, line by line.

The window plays the newest commits of the checkout back: every line of every
file they changed, when it was written, and when it went. Git alone says it,
along the first parents, so a merge is one step that brings its whole change.

A line is told by its shape, not its text: two characters for how far it is
indented and how long it is. What a commit wrote is asked for by itself.
"""

from __future__ import annotations

import asyncio
import re
import subprocess
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Lock
from typing import Annotated, Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, Request

from . import annotations as wiki_annotations
from .repo_memory import _checkout, _clip, _credit

router = APIRouter()

MAX_STEPS = 400
#: Files drawn, the most often changed first, and lines of one file.
MAX_FILES = 600
MAX_LINES = 20_000
#: Lines written in all the steps; older steps than that are left out.
MAX_WRITTEN = 400_000
#: Lines of a commit's own change the window is given to read.
MAX_READ = 6_000
#: And of one file asked for alone.
MAX_READ_ONE = 20_000
_TIMEOUT = 60.0
_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_SHA = re.compile(r"[0-9a-f]{7,40}")
#: Written by a tool, not by anyone: a lock file is thousands of lines a step.
_MADE = re.compile(
    r"(^|/)(package-lock\.json|npm-shrinkwrap\.json|yarn\.lock|pnpm-lock\.yaml"
    r"|uv\.lock|poetry\.lock|Cargo\.lock|Gemfile\.lock|composer\.lock|go\.sum)$"
    r"|\.(min\.js|min\.css|map|snap)$"
)


def _digit(value: int) -> str:
    """0 to 88 as one character that JSON leaves alone."""

    code = 35 + value
    return chr(code if code < 92 else code + 1)


_DIGITS = [_digit(value) for value in range(89)]


def shape(line: str) -> str:
    """A line's indent and length, each up to 88 columns."""

    text = line.rstrip()
    if "\t" in text:
        text = text.expandtabs(4)
    indent = len(text) - len(text.lstrip())
    return _DIGITS[min(indent, 88)] + _DIGITS[min(len(text), 88)]


#: More of a person's git settings that would change what is read here: hunks
#: joined over the lines between them, and a first commit without its change.
_PLAIN_LOG = ("-c", "diff.interHunkContext=0", "-c", "log.showRoot=true")


def _git(root: Path, *args: str) -> bytes:
    from ..annotations.runner import _PLAIN

    try:
        done = subprocess.run(
            ["git", "-C", str(root), *_PLAIN, *_PLAIN_LOG, *args],
            capture_output=True,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise HTTPException(status_code=409, detail="Git did not answer") from exc
    if done.returncode:
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise HTTPException(
            status_code=409, detail=said[-1] if said else "Git could not read this"
        )
    return done.stdout


def _named(line: str) -> str:
    """The path of a ``---`` or ``+++`` line; empty for no file."""

    path = line[4:].rstrip("\t")
    if path == "/dev/null":
        return ""
    if path.startswith('"') and path.endswith('"'):
        path = path[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return path[2:]


def changes(patch: str) -> List[Tuple[str, List[list]]]:
    """The files of a patch made with no context, each with its hunks:
    ``[line, lines gone, the shapes of the lines written there]``, the line
    counted from 0 in the file as it was before the patch."""

    found: List[Tuple[str, List[list]]] = []
    lines = patch.split("\n")
    old = ""
    at = 0
    while at < len(lines):
        line = lines[at]
        at += 1
        if line.startswith("--- "):
            old = _named(line)
        elif line.startswith("+++ "):
            found.append((_named(line) or old, []))
        elif found and (hunk := _HUNK.match(line)):
            start, gone, wrote = (
                int(hunk[1]),
                int(hunk[2] or 1),
                int(hunk[4] or 1),
            )
            at += gone
            if at < len(lines) and lines[at].startswith("\\"):
                at += 1
            shapes = "".join(shape(text[1:]) for text in lines[at : at + wrote])
            at += wrote
            # With nothing gone, git names the line the new ones come after.
            found[-1][1].append([start - 1 if gone else start, gone, shapes])
    return found


def _words(repo: Path, steps: List[Dict[str, Any]]) -> None:
    """Give each step of a thread what the person had last asked of it."""

    from ..annotations.events import EventLog
    from ..annotations.model import AnnotationError, AnnotationStore
    from ..annotations.runner import EVENTS_FILE
    from ..annotations.tasks import TaskStore

    tasks, notes = TaskStore(repo), AnnotationStore(repo)
    asked: Dict[str, List[Tuple[datetime, str]]] = {}
    for step in steps:
        thread = step.get("task")
        if not thread:
            continue
        if thread not in asked:
            asked[thread] = []
            try:
                texts = [notes.get(note).text for note in tasks.get(thread).inputs]
                log = EventLog(tasks.run_dir(thread) / EVENTS_FILE)
                said = [e for e in log.read(limit=100_000) if e.get("kind") == "you"]
                first = datetime.min.replace(tzinfo=timezone.utc)
                asked[thread] = [(first, "\n\n".join(t for t in texts if t))] + [
                    (_when(str(e.get("at"))), str(e.get("text") or "")) for e in said
                ]
            except (AnnotationError, OSError, ValueError):
                pass
        before = [words for at, words in asked[thread] if at <= _when(step["date"])]
        if before and before[-1].strip():
            step["said"] = _clip(before[-1], 600)


def _when(date: str) -> datetime:
    at = datetime.fromisoformat(date.replace("Z", "+00:00"))
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def story(root: Path, count: int) -> Dict[str, Any]:
    """The newest *count* steps of the checkout, oldest first."""

    log = _git(
        root,
        "log",
        "--first-parent",
        "-m",
        f"-n{count}",
        "--no-renames",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "-U0",
        "-p",
        "--format=%x1e%H%x1f%P%x1f%aI%x1f%an%x1f%s%x1f%b%x1f",
        "HEAD",
        "--",
    ).decode("utf-8", "replace")
    steps: List[Dict[str, Any]] = []
    patches: List[List[Tuple[str, List[list]]]] = []
    written = 0
    # A separator that is not followed by a commit is a file's own.
    for entry in re.split(r"\x1e(?=[0-9a-f]{40}\x1f)", log)[1:]:
        fields = entry.split("\x1f", 6)
        if len(fields) != 7:
            continue
        sha, parents, date, author, subject, body, patch = fields
        files = [f for f in changes(patch) if f[1] and not _MADE.search(f[0])]
        written += sum(len(h[2]) // 2 for _, hunks in files for h in hunks)
        if steps and written > MAX_WRITTEN:
            break
        steps.append(
            {
                "sha": sha,
                "date": date,
                "author": author,
                "subject": subject,
                "body": _clip(body, 600),
                "parent": parents.split(" ")[0],
            }
        )
        patches.append(files)
    steps.reverse()
    patches.reverse()

    credited = {step["sha"]: {} for step in steps}
    _credit(root, credited)
    for step in steps:
        who = credited[step["sha"]]
        step.update({k: who[k] for k in ("agent", "task", "title") if who.get(k)})
    if any("task" in step for step in steps):
        common = _git(
            root, "rev-parse", "--path-format=absolute", "--git-common-dir"
        ).decode("utf-8", "replace")
        _words(Path(common.strip()).parent, steps)

    often: Dict[str, int] = {}
    for files in patches:
        for path, _ in files:
            often[path] = often.get(path, 0) + 1
    drawn = sorted(sorted(often, key=lambda p: -often[p])[:MAX_FILES])
    first = steps[0]["parent"] if steps else ""
    before = _before(root, first, drawn)
    drawn = [path for path in drawn if before.get(path) is not None]
    place = {path: n for n, path in enumerate(drawn)}
    for step, files in zip(steps, patches, strict=True):
        del step["parent"]
        step["changes"] = [[place[p], hunks] for p, hunks in files if p in place]
        step["wrote"] = sum(len(h[2]) // 2 for _, hunks in files for h in hunks)
        step["gone"] = sum(h[1] for _, hunks in files for h in hunks)
        step["files"] = len(files)
    return {
        "files": [{"path": path, "before": before[path]} for path in drawn],
        "left_out": len(often) - len(drawn),
        "steps": steps,
    }


def _before(root: Path, ref: str, paths: List[str]) -> Dict[str, Optional[str]]:
    """The shapes of each file's lines at ``ref``: none where it was not there
    yet, None for one too long to draw."""

    from ..memory.history import _Files

    if not ref:
        return {path: "" for path in paths}
    shapes: Dict[str, Optional[str]] = {}
    with _Files(root) as files:
        for path in paths:
            lines = (files.read(ref, path) or "").split("\n")
            if lines[-1] == "":
                lines.pop()
            shapes[path] = (
                None if len(lines) > MAX_LINES else "".join(map(shape, lines))
            )
    return shapes


def written(root: Path, sha: str, path: str = "") -> Dict[str, Any]:
    """The change of one commit, to be read: every file it touched, with how
    much came and went, and its hunks. ``left`` says why a file has none here:
    ``made`` by a tool, ``binary``, or ``long``; asked for alone, only a binary
    one has none."""

    def show(*how: str) -> str:
        return _git(
            root,
            "show",
            "-m",
            "--first-parent",
            "--no-renames",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            *how,
            "--format=",
            sha,
            "--",
            *([f":(literal){path}"] if path else []),
        ).decode("utf-8", "replace")

    files: List[Dict[str, Any]] = []
    by: Dict[str, Dict[str, Any]] = {}
    for row in show("--numstat", "-z").split("\0"):
        came, _, rest = row.strip("\n").partition("\t")
        went, _, name = rest.partition("\t")
        if not name:
            continue
        file: Dict[str, Any] = {"path": name, "wrote": 0, "gone": 0, "hunks": []}
        if came == "-":
            file["left"] = "binary"
        else:
            file.update(wrote=int(came), gone=int(went))
            if _MADE.search(name) and not path:
                file["left"] = "made"
        files.append(file)
        by[name] = file

    limit = MAX_READ_ONE if path else MAX_READ
    old = ""
    into: Optional[Dict[str, Any]] = None
    lines = show("-U2", "-p").split("\n")
    at = 0
    while at < len(lines):
        line = lines[at]
        at += 1
        if line.startswith("--- "):
            old = _named(line)
        elif line.startswith("+++ "):
            into = by.get(_named(line) or old)
        elif hunk := _HUNK.match(line):
            gone, wrote = int(hunk[2] or 1), int(hunk[4] or 1)
            body: List[str] = []
            while at < len(lines) and (gone or wrote):
                text = lines[at]
                at += 1
                if text.startswith("\\"):
                    continue
                gone -= text[:1] != "+"
                wrote -= text[:1] != "-"
                body.append(text)
            if into is not None and "left" not in into:
                into["hunks"].append(
                    {"line": int(hunk[3]), "was": int(hunk[1]), "lines": body}
                )
    # The smaller changes are sent whole before a long one takes the room.
    for file in sorted(files, key=lambda f: sum(len(h["lines"]) for h in f["hunks"])):
        size = sum(len(h["lines"]) for h in file["hunks"])
        if size > limit:
            file.update(hunks=[], left="long")
        limit -= min(size, limit)
    return {"files": files}


def _added(root: Path, count: int) -> List[Tuple[str, Any, Any]]:
    """The newest commits, oldest first, as ``(sha, when, lines added)``."""

    from .replay_talks import line_keys, when

    log = _git(
        root,
        "log",
        "--first-parent",
        "-m",
        f"-n{count}",
        "--no-renames",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "-U0",
        "-p",
        "--format=%x1e%H%x1f%cI%x1f",
        "HEAD",
        "--",
    ).decode("utf-8", "replace")
    found = []
    for entry in re.split(r"\x1e(?=[0-9a-f]{40}\x1f)", log)[1:]:
        sha, date, patch = entry.split("\x1f", 2)
        wrote, made = [], False
        for line in patch.split("\n"):
            if line.startswith("+++ "):
                made = bool(_MADE.search(_named(line)))
            elif line[:1] == "+" and not made:
                wrote.append(line[1:])
        found.append((sha, when(date), line_keys("\n".join(wrote))))
    return found[::-1]


def _placed(of: dict, listed: List[dict], place: Dict[int, int]) -> dict:
    """What led to a commit, by the numbers of the talks and asks sent along."""

    asks = [
        [place[t], a - listed[t]["earlier"], lines]
        for t, a, lines in of["asks"]
        if t in place and 0 <= a - listed[t]["earlier"] < len(listed[t]["asks"])
    ]
    return {**of, "asks": asks}


def talked(root: Path, count: int) -> Dict[str, Any]:
    """What the person said to their agents while those commits were made, and
    which words led to which commit (see ``replay_talks``)."""

    from ..annotations.tasks import TaskStore
    from . import replay_talks
    from .repo_memory import _off

    steps = _added(root, count)
    if _off() or not steps:
        return {"talks": [], "steps": {}}
    common = _git(
        root, "rev-parse", "--path-format=absolute", "--git-common-dir"
    ).decode("utf-8", "replace")
    tasks = TaskStore(Path(common.strip()).parent).list()
    # What led to the first commit was said before it.
    since = steps[0][1] - timedelta(days=2)
    told = replay_talks.talks(root, [t.worktree for t in tasks if t.worktree], since)
    ledger = replay_talks.led(steps, told)
    threads = {task.session: task for task in tasks if task.session}
    listed = [replay_talks.shown(t, threads.get(t.id), since) for t in told]
    keep = [n for n, talk in enumerate(listed) if talk["asks"]]
    place = {n: at for at, n in enumerate(keep)}
    return {
        "talks": [listed[n] for n in keep],
        "steps": {sha: _placed(of, listed, place) for sha, of in ledger.items()},
    }


_kept: "OrderedDict[Tuple[str, str, int], Dict[str, Any]]" = OrderedDict()
_kept_lock = Lock()


def _story(root: Path, count: int) -> Dict[str, Any]:
    head = _git(root, "rev-parse", "HEAD").decode().strip()
    key = (str(root), head, count)
    with _kept_lock:
        if key in _kept:
            _kept.move_to_end(key)
            return _kept[key]
    told = {"head": head, **story(root, count)}
    with _kept_lock:
        _kept[key] = told
        while len(_kept) > 2:
            _kept.popitem(last=False)
    return told


@router.get("/api/repos/{repo_id}/replay")
async def replay(
    repo_id: str,
    request: Request,
    steps: Annotated[int, Query(ge=1, le=MAX_STEPS)] = 120,
) -> dict:
    """The newest commits of the Wiki source, for the window to play back."""

    wiki_annotations._authorize(request)
    return await asyncio.to_thread(_story, _checkout(repo_id), steps)


@router.get("/api/repos/{repo_id}/replay/talks")
async def replay_talks_route(
    repo_id: str,
    request: Request,
    steps: Annotated[int, Query(ge=1, le=MAX_STEPS)] = 120,
) -> dict:
    """The person's own conversations with their agents beside those commits."""

    wiki_annotations._authorize(request)
    return await asyncio.to_thread(talked, _checkout(repo_id), steps)


@router.get("/api/repos/{repo_id}/replay/commit")
async def replay_commit(
    repo_id: str,
    request: Request,
    sha: Annotated[str, Query(max_length=40)],
    path: Annotated[str, Query(max_length=4096)] = "",
) -> dict:
    """What one of those commits changed, as text."""

    wiki_annotations._authorize(request)
    if not _SHA.fullmatch(sha):
        raise HTTPException(status_code=404, detail="No such commit")
    return await asyncio.to_thread(written, _checkout(repo_id), sha, path)
