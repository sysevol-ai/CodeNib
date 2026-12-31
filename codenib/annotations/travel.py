# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Threads of one repository on several machines.

Each machine has its own service, checkout, agents and sign-ins, and a thread
works where its worktree is. The desktop app, which is connected to every one
of them, carries what passes between them, so the machines need no way to
reach each other and no credential of one is ever on another:

- *Who is there.* The app tells each service the threads of the others
  (``set_elsewhere``); an agent then sees them as ``<machine>--<thread>``.
- *Messages.* One to such a thread goes to the outbox. The app takes it to
  the other machine, and drops it here once it is there. While the app is
  closed it waits; brought twice, it is told once.
- *Work.* ``pack`` makes a parcel of a thread: its commits, as a git bundle
  of what the other side lacks, and its conversation. ``arrive`` makes a
  thread of one there. With ``parent`` it comes home: a fork of that thread,
  to be merged into it like any other.

A parcel is data from another machine of the same person. It names no path
here: its commits only become objects and one branch with a name made here.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from codenib.paths import repo_state_dir

from . import workspace
from .events import EVENTS_FILE, EventLog
from .model import AnnotationError, AnnotationStore, utc_now
from .tasks import Task, TaskStore

#: A bundle larger than this is history to push and pull, not a change.
MAX_BUNDLE = 48 * 1024 * 1024
#: Commits named to the other side as already here.
MAX_KNOWN = 400
MAX_REPLAYED = 200
MAX_ELSEWHERE = 40
_SHA = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")
_MACHINE = re.compile(r"[^a-z0-9.]+")
#: In a run's folder: what was said before the thread came here.
BROUGHT = "brought.md"


def machine_name(label: str) -> str:
    """``This Mac`` as an address takes it: ``this-mac``."""

    return _MACHINE.sub("-", label.lower()).strip("-.")[:40] or "elsewhere"


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _store(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    spare = path.with_suffix(".new")
    spare.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(spare, path)


# --- Who is there ----------------------------------------------------------------


def set_elsewhere(repo: Path, here: str, threads: List[Dict[str, Any]]) -> None:
    kept = [
        {
            "machine": machine_name(str(t.get("machine") or "")),
            "id": str(t.get("id") or ""),
            "title": " ".join(str(t.get("title") or "").split())[:120],
            "agent": str(t.get("agent") or "")[:40],
            "working": bool(t.get("working")),
        }
        for t in threads[:MAX_ELSEWHERE]
        if re.fullmatch(r"[0-9A-Z]{26}", str(t.get("id") or ""))
    ]
    data = {"here": machine_name(here), "threads": kept}
    path = repo_state_dir(repo) / "elsewhere.json"
    if _load(path) != data:
        _store(path, data)


def elsewhere(repo: Path) -> Dict[str, Any]:
    data = _load(repo_state_dir(repo) / "elsewhere.json")
    return data if isinstance(data, dict) else {"here": "", "threads": []}


# --- Messages --------------------------------------------------------------------


def _outbox(repo: Path) -> Path:
    return repo_state_dir(repo) / "outbox.json"


def send(repo: Path, letter: Dict[str, Any]) -> None:
    with TaskStore(repo).lock:
        _store(_outbox(repo), [*outbox(repo), letter])


def outbox(repo: Path) -> List[Dict[str, Any]]:
    data = _load(_outbox(repo))
    return data if isinstance(data, list) else []


def sent(repo: Path, letter_id: str) -> None:
    with TaskStore(repo).lock:
        _store(_outbox(repo), [e for e in outbox(repo) if e.get("id") != letter_id])


# --- Work ------------------------------------------------------------------------


def _git(repo: Path, *args: str, stdin: bytes = b"") -> bytes:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "maintenance.auto=false", *args],
        input=stdin,
        capture_output=True,
        check=False,
    )
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", "replace").strip().splitlines()
        raise AnnotationError(f"git {args[0]}: {said[-1] if said else 'failed'}")
    return done.stdout


def known(repo: Path) -> List[str]:
    """Commits this repository has, for the other side to leave out."""

    refs = _git(
        repo,
        "for-each-ref",
        f"--count={MAX_KNOWN}",
        "--sort=-creatordate",
        "--format=%(if)%(*objectname)%(then)%(*objectname)%(else)%(objectname)%(end)",
        "refs/heads",
        "refs/remotes",
        "refs/tags",
        "refs/codenib",
    )
    return list(dict.fromkeys(refs.decode().split()))


def _present(repo: Path, shas: List[str]) -> List[str]:
    asked = "\n".join(s for s in shas if _SHA.fullmatch(s))
    said = _git(repo, "cat-file", "--batch-check", stdin=asked.encode() + b"\n")
    return [
        line.split()[0]
        for line in said.decode().splitlines()
        if line.split()[1:2] == ["commit"]
    ]


def pack(repo: Path, task_id: str, have: List[str]) -> Dict[str, Any]:
    """The parcel of a thread that rests, for a repository with ``have``."""

    from .runner import LEFT_FILE, _commit_all, _title, branch_name, own_worktree

    tasks = TaskStore(repo)
    with tasks.lock:
        task = tasks.get(task_id)
        if task.kind != "change" or not task.base:
            raise AnnotationError("only a thread with a worktree can go elsewhere")
        if task.status in ("queued", "running"):
            raise AnnotationError("wait until its agent has finished this turn")
        worktree = own_worktree(repo, task)
        if worktree is not None and worktree.is_dir():
            _commit_all(worktree, _title(repo, task, None))
        found = _git(repo, "rev-parse", f"refs/heads/{branch_name(task.id)}")
        # Another thread builds on these commits now, so the next turn here
        # keeps them (see ``runner._resume``): else, coming home, what both
        # have from them would look like a conflict.
        (tasks.run_dir(task.id) / LEFT_FILE).unlink(missing_ok=True)
    tip = found.decode().strip()
    store = AnnotationStore(repo)
    log = EventLog(tasks.run_dir(task.id) / EVENTS_FILE).read(limit=100_000)
    said = [
        {k: e[k] for k in ("kind", "text", "name") if e.get(k)}
        for e in log
        if e.get("kind") in ("you", "result", "letter") and e.get("text")
    ]
    return {
        "id": task.id,
        "title": _title(repo, task, None),
        "agent": task.agent,
        "asked": [store.get(i).text for i in task.inputs],
        "machine": elsewhere(repo)["here"],
        "base": task.base,
        "tip": tip,
        "said": said[-MAX_REPLAYED:],
        "bundle": _bundle(repo, [task.base, tip], _present(repo, have)),
    }


def _bundle(repo: Path, wanted: List[str], have: List[str]) -> str:
    not_there = [f"^{sha}" for sha in have]
    if not _git(repo, "rev-list", "--max-count=1", *wanted, *not_there).strip():
        return ""
    names = [f"refs/codenib/leaving/{sha}" for sha in dict.fromkeys(wanted)]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "bundle"
        try:
            for name in names:
                _git(repo, "update-ref", name, name.rsplit("/", 1)[1])
            _git(repo, "bundle", "create", "-q", str(path), *names, *not_there)
        finally:
            for name in names:
                _git(repo, "update-ref", "-d", name)
        if path.stat().st_size > MAX_BUNDLE:
            raise AnnotationError(
                "the other machine lacks too much of this history; pull there first"
            )
        return base64.b64encode(path.read_bytes()).decode("ascii")


def _unpack(repo: Path, parcel: Dict[str, Any]) -> None:
    if parcel.get("bundle"):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bundle"
            path.write_bytes(base64.b64decode(parcel["bundle"]))
            _git(repo, "bundle", "unbundle", str(path))
    for name in ("base", "tip"):
        sha = str(parcel.get(name) or "")
        if not _SHA.fullmatch(sha) or not _present(repo, [sha]):
            raise AnnotationError("the thread's commits did not arrive")


def arrive(
    repo: Path,
    parcel: Dict[str, Any],
    *,
    agent: str = "",
    model: str = "",
    effort: str = "",
    mode: str = "",
    parent: str = "",
) -> Task:
    """Make a thread here of one that worked elsewhere. It waits for the
    person's words; its agent starts a session of its own, told what was
    said there."""

    from . import runner

    store, tasks = AnnotationStore(repo), TaskStore(repo)
    machine = machine_name(str(parcel.get("machine") or ""))
    title = " ".join(str(parcel.get("title") or "").split())[:120]
    if parent and tasks.get(parent).kind != "change":
        raise AnnotationError("only a change takes another one in")
    _unpack(repo, parcel)
    asked = "\n\n".join(str(t) for t in parcel.get("asked") or []) or title
    note = store.create(kind="change", text=asked, on={})
    # Saved once its files are here: a queued task that nothing runs would be
    # taken for one that a restart cut off, and its agent started.
    task = tasks.draft(
        [note.id],
        "change",
        agent=agent or str(parcel.get("agent") or "claude-code"),
        model=model,
        effort=effort,
        mode=mode,
    )
    base, tip = parcel["base"], parcel["tip"]
    run_dir = tasks.run_dir(task.id)
    worktree = runner.task_worktree(repo, task.id)
    try:
        # The base may be edits that no branch holds.
        _git(repo, "update-ref", runner._end_ref(task.id, "base"), base)
        runner._make_workspace(repo, worktree, tip, task.id, False)
        workspace.carry(repo, worktree, run_dir)
        found = runner._change(repo, worktree, base, run_dir)
        diff: Dict[str, Any] = {}
        if found:
            runner.write_patch(run_dir / "diff.patch", found.pop("patch"))
            found.pop("ranges", None)
            diff = {"branch": runner.branch_name(task.id), "base": base, **found}
    except Exception as exc:
        runner._remove_worktree(repo, worktree)
        runner._drop_branch(repo, task.id, False)
        store.update(note.id, status="failed")
        tasks.save(replace(task, status="failed", error=str(exc), finished=utc_now()))
        raise
    log = EventLog(run_dir / EVENTS_FILE)
    for event in parcel.get("said") or []:
        kind, text = event.get("kind"), str(event.get("text") or "")
        if kind not in ("you", "result", "letter") or not text:
            continue
        name = str(event.get("name") or "")
        log.append(kind, text=text, **({"name": name} if name else {}))
    log.append("given", text=f"What was said and done on {machine}")
    said = runner._said_so_far(repo, task.id, None, "")
    said = "\n\n".join(t for t in (f"**The person:** {asked}", said) if t)
    (run_dir / BROUGHT).write_text(said, encoding="utf-8")
    store.update(note.id, status="needs_review")
    return tasks.save(
        replace(
            task,
            status="needs_review",
            started=utc_now(),
            finished=utc_now(),
            worktree=str(worktree),
            branch=runner.branch_name(task.id),
            base=base,
            diff=diff,
            approved=True,
            parent=parent,
            away={
                "machine": machine,
                "id": str(parcel.get("id") or ""),
                "title": title,
            },
        )
    )


def brought_note(repo: Path, task: Task) -> str:
    """What the first agent session of a thread from elsewhere is told."""

    try:
        path = TaskStore(repo).run_dir(task.id) / BROUGHT
        said = path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return (
        f"You take over a thread that began on another machine "
        f"({task.away.get('machine')}). Its work is committed in this worktree "
        "(see `git log`); nothing else came along, so install or build what you "
        "need here. What was said there, oldest first:\n\n"
        f"{said}\n\n---\n\n"
    )


def went(repo: Path, task_id: str, to: str) -> Task:
    """A thread whose work is now on another machine ends here."""

    from .runner import _close_change

    tasks = TaskStore(repo)
    with tasks.lock:
        task = tasks.get(task_id)
        if task.status in ("queued", "running"):
            raise AnnotationError("its agent is working again")
        EventLog(tasks.run_dir(task.id) / EVENTS_FILE).append(
            "given", text=f"Its work went back to {machine_name(to)}"
        )
        changes = _close_change(repo, task, "applied", None, drop_branch=True)
        return tasks.update(task.id, status="done", finished=utc_now(), **changes)


def address(repo: Path, name: str) -> Optional[Dict[str, Any]]:
    """The thread elsewhere that ``<machine>--<thread>`` names."""

    machine, _, thread = name.lower().rpartition("--")
    if len(thread) < 4:
        return None
    for each in elsewhere(repo)["threads"]:
        if each["machine"] == machine and each["id"].lower().endswith(thread):
            return dict(each)
    return None
