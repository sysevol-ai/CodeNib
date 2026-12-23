# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Give back the disk space of threads nobody has touched for a while.

A thread that waits for review keeps a worktree, and with it whatever its agent
installed and built. After ``IDLE_DAYS`` the folder is taken away and the task
says when (``parked``); its branch, conversation and change stay. The folder is
made again, at the same path, when the thread is opened or goes on.

Only a worktree that holds nothing of its own is parked: all of it is on the
branch, or the same in the checkout, or was installed, built or cached and can
be made again. One file that is none of these keeps it. What was installed or
built and does not come back from the checkout is told to the agent.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from . import runner, sharing, workspace
from .model import AnnotationError, utc_now
from .tasks import Task, TaskStore

log = logging.getLogger(__name__)

IDLE_DAYS = 7
#: In the run's folder: what a parked worktree had installed and built.
GONE = "parked.json"


def _own_files(worktree: Path, checkout: Path, run_dir: Path) -> List[str]:
    """Ignored files that are nowhere else, by the names git gives them."""

    try:
        record = json.loads((run_dir / workspace.CARRIED).read_text("utf-8"))
        brought = record.get("files") or {}
    except (OSError, ValueError, AttributeError):
        brought = {}

    def elsewhere(name: str) -> bool:
        path, theirs = worktree / name, checkout / name
        if not (theirs.is_file() or theirs.is_symlink()):
            return False
        mine = workspace._hash(path)
        return bool(mine) and mine in (brought.get(name), workspace._hash(theirs))

    found = []
    for name in workspace._ignored(worktree):
        if _made(name) or name.endswith(".pyc"):
            continue
        path = worktree / name
        if path.is_symlink() or not path.is_dir():
            names = [name]
        else:
            names = []
            for folder, folders, files in os.walk(path):
                here = Path(folder).relative_to(worktree)
                links = [f for f in folders if os.path.islink(os.path.join(folder, f))]
                folders[:] = [
                    f for f in folders if f not in links and not _made(str(here / f))
                ]
                names += [str(here / f) for f in files + links]
        found += [each for each in names if not elsewhere(each)]
        if found:
            break
    return found


#: Of the folders ``workspace`` counts as made: a person may keep things here.
_KEPT = {"coverage", "htmlcov", "out", "vendor"}


def _made(name: str) -> bool:
    parts = set(Path(name).parts)
    return bool(parts & (workspace._MADE - _KEPT)) or name.endswith(".egg-info")


def _modules(worktree: Path) -> List[str]:
    return workspace._submodules(worktree)


def _same_there(checkout: Path, worktree: Path, path: str) -> bool:
    """Whether a submodule is as the checkout's is, and so comes back."""

    def ask(root: Path, *args: str) -> str:
        done = runner._git_run(root / path, *args)
        return done.stdout.strip() if done.returncode == 0 else "?"

    every = ("status", "--porcelain", "--untracked-files=all", "--ignored")
    return (
        ask(worktree, *every) == ""
        and not _modules(worktree / path)
        and ask(worktree, "rev-parse", "HEAD") == ask(checkout, "rev-parse", "HEAD")
    )


def _nothing_to_lose(
    repo: Path, checkout: Path, worktree: Path, task: Task, run_dir: Path
) -> bool:
    def ask(*args: str) -> Optional[str]:
        done = runner._git_run(worktree, *args)
        return done.stdout.strip() if done.returncode == 0 else None

    return (
        ask("symbolic-ref", "HEAD") == f"refs/heads/{runner.branch_name(task.id)}"
        and ask("status", "--porcelain", "--untracked-files=all") == ""
        and ask("rev-parse", "-q", "--verify", "MERGE_HEAD") is None
        and ask("rev-parse", "-q", "--verify", runner._turn_ref(task.id)) is None
        and all(_same_there(checkout, worktree, p) for p in _modules(worktree))
        and not (run_dir / runner.OUTSIDE_PATCH).exists()
        and not _own_files(worktree, checkout, run_dir)
    )


def _may_rest(task: Task) -> bool:
    return (
        task.kind == "change"
        and bool(task.worktree)
        and not task.parked
        and not task.crew
        and not task.joining
        and task.status in ("needs_review", "done", "failed")
    )


def park(repo: Path, task_id: str, state: Optional[Path] = None) -> bool:
    """Take the worktree of a thread that rests away; False when it is in use
    or holds something that is nowhere else."""

    tasks = TaskStore(repo, state)
    task = tasks.get(task_id)
    worktree = runner.own_worktree(repo, task)
    if not _may_rest(task) or worktree is None or not worktree.is_dir():
        return False
    run_dir = tasks.run_dir(task.id)
    checkout = runner._checkout_of(repo, task, state)
    if not _nothing_to_lose(repo, checkout, worktree, task, run_dir):
        return False
    aside = worktree.with_name(f".parked-{worktree.name}")
    with tasks.lock, runner._WORKTREES:
        now = tasks.get(task_id)
        clean = runner._git_run(worktree, "status", "--porcelain")
        if now != task or clean.returncode != 0 or clean.stdout.strip():
            return False  # it went on, or was edited, meanwhile
        made = [name for name in workspace._ignored(worktree) if _made(name)]
        made = [n for n in made if not workspace._JUNK & set(Path(n).parts)]
        (run_dir / GONE).write_text(json.dumps(made), encoding="utf-8")
        shutil.rmtree(aside, ignore_errors=True)
        try:
            worktree.rename(aside)
        except OSError as exc:
            log.warning("could not put %s away: %s", worktree, exc)
            return False
        runner._git(repo, "worktree", "prune", check=False)
        tasks.update(task.id, parked=utc_now())
    # Large, and nobody needs to wait for it.
    shutil.rmtree(aside, ignore_errors=True)
    return True


def wake(repo: Path, task_id: str, state: Optional[Path] = None) -> Task:
    """Make a parked thread's worktree again; the task as it then is."""

    tasks = TaskStore(repo, state)
    with tasks.lock, runner._WORKTREES:
        task = tasks.get(task_id)
        if not task.parked or not task.worktree:
            return task
        worktree = runner.own_worktree(repo, task)
        branch = runner.branch_name(task.id)
        if worktree is None or not runner._branch_exists(repo, branch):
            raise AnnotationError("this thread's branch is gone")
        run_dir = tasks.run_dir(task.id)
        checkout = runner._checkout_of(repo, task, state)
        if not worktree.exists():
            worktree.parent.mkdir(parents=True, exist_ok=True)
            clones = sharing.can_clone(repo, worktree.parent)
            how = ["--no-checkout"] if clones else []
            runner._git(repo, "worktree", "add", "-q", *how, str(worktree), branch)
            if clones:
                sharing.lay_out([checkout], worktree)
                runner._checked_out(worktree)
            if task.base and runner._snapshot_parent(repo, task.base):
                workspace.start_at(worktree, task.base)
            workspace.carry(checkout, worktree, run_dir)
        return tasks.update(task.id, parked="", opened=utc_now())


def lost_note(worktree: Path, run_dir: Path) -> str:
    """Told once to an agent whose worktree was made again: what it had
    installed or built there and does not find any more."""

    path = run_dir / GONE
    try:
        had = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
    except (OSError, ValueError):
        return ""
    lost = [f"`{name}`" for name in had if not (worktree / name).exists()]
    if not lost:
        return ""
    return (
        "This worktree was put away while the thread was idle, and made again. "
        f"What was installed or built in {', '.join(lost[:8])} is gone; make it "
        "again if you need it.\n\n"
    )


def _when(stamp: str) -> datetime:
    try:
        found = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)
    return found if found.tzinfo else found.replace(tzinfo=timezone.utc)


def park_idle(repo: Path, state: Optional[Path] = None) -> List[str]:
    """Park every thread that nobody touched for ``IDLE_DAYS``."""

    before = datetime.now(timezone.utc) - timedelta(days=IDLE_DAYS)
    parked = []
    for task in TaskStore(repo, state).list():
        last = max(_when(t) for t in (task.finished or task.created, task.opened) if t)
        if not _may_rest(task) or last > before:
            continue
        try:
            if park(repo, task.id, state):
                parked.append(task.id)
        except (AnnotationError, OSError) as exc:
            log.warning("could not put thread %s away: %s", task.id, exc)
    return parked
