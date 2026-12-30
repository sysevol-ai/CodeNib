# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The person's pick among the versions of a kernel (see ``codenib.tune``).

The version's files go into the change, and CodeNib measures it once more
before it says so: the agent chose what to try, and has no part in this. What
was tried and not picked stays on the task's record.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from ..tune import build, judge, launch
from ..tune.loop import Tune, alone, leave
from .model import AnnotationError
from .runner import (
    _awake,
    _change,
    _checkout_of,
    _commit_staged,
    _index_of,
    _leave,
    _left,
    branch_name,
    own_worktree,
    write_patch,
)
from .tasks import Task, TaskStore

log = logging.getLogger(__name__)


def keep(repo: Path, task_id: str, version: str, state: Optional[Path] = None) -> Task:
    """Make ``version`` what the change holds; "0" is the code before."""

    tasks = TaskStore(repo, state)
    task = tasks.get(task_id)
    if task.status in ("queued", "running"):
        raise AnnotationError("The agent is working: stop it, or wait until it ends")
    if task.diff.get("accepted") or task.diff.get("rejected"):
        raise AnnotationError("Part of this change was already applied or discarded")
    task = _awake(repo, task, state)
    worktree = own_worktree(repo, task)
    if worktree is None or not worktree.is_dir():
        raise AnnotationError("this task's worktree is gone")
    tune = Tune(tasks, task.id)
    if not (tune.folder / "launch.json").is_file():
        raise AnnotationError("The versions of this change are not kept any more")
    with alone():
        now, was = task.trials.get("now"), tune.files(worktree)

        def back() -> None:
            """As it was, also where that is code nobody measured."""

            for name, data in was.items():
                leave(worktree, name, data)
            tasks.update(task.id, trials={**tune.trials, "now": now})

        tune.put(worktree, version)
        if version != "0":
            try:
                verdict = tune.check(worktree, version)
                if verdict.state == "wrong":
                    raise AnnotationError(
                        f"Measured again, it is wrong: {verdict.note}"
                    )
            except (build.BuildError, judge.RunError, launch.LaunchError) as exc:
                back()
                raise AnnotationError(
                    f"It could not be measured again: {exc}"
                ) from None
            except AnnotationError:
                back()
                raise
    task = tasks.get(task_id)
    title = next(
        (v["title"] for v in task.trials["versions"] if v["id"] == version),
        "Back to the code before",
    )
    return _commit(repo, tasks, task, worktree, title, state)


def _commit(
    repo: Path,
    tasks: TaskStore,
    task: Task,
    worktree: Path,
    title: str,
    state: Optional[Path],
) -> Task:
    """The change as it is now, for review: as at the end of a turn."""

    run_dir = tasks.run_dir(task.id)
    base = task.base or str(task.diff.get("base") or "")
    left = _index_of(worktree)
    found = _change(_checkout_of(repo, task, state), worktree, base, run_dir)
    left = _left(worktree, left)
    diff: Dict[str, Any] = {}
    if found:
        patch = found.pop("patch")
        found.pop("ranges")
        write_patch(run_dir / "diff.patch", patch)
        same = {k: v for k, v in task.diff.items() if k in ("commits", "on_edits")}
        diff = {**same, "branch": branch_name(task.id), "base": base, **found}
    _commit_staged(worktree, f"{title}\n\nCodeNib task {task.id}")
    _leave(worktree, task.id, run_dir, left)
    status = "needs_review" if diff else "done"
    return tasks.update(task.id, diff=diff, status=status, error="")
