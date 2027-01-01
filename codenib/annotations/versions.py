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
import time
from pathlib import Path
from typing import Any, Dict, Optional

from ..tune import build, judge, launch
from ..tune.loop import Tune, alone, leave
from . import takes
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
    stop_task,
    write_patch,
)
from .tasks import Task, TaskStore

log = logging.getLogger(__name__)

#: How long an agent that is stopped may take to leave its worktree, in seconds.
LEAVES_IN = 60.0


def _rested(repo: Path, tasks: TaskStore, version: str, task: Task) -> Task:
    """The task with its agent at rest. The person need not hear it out: once a
    version was measured it can be kept, which ends the agent's turn."""

    timed = any(
        one["id"] == version and on.get("state") == "timed"
        for one in task.trials.get("versions") or []
        for on in one["on"].values()
    )
    if not timed:
        raise AnnotationError("The agent is working: stop it, or wait until it ends")
    until = time.monotonic() + LEAVES_IN
    while task.status in ("queued", "running"):
        if time.monotonic() > until:
            raise AnnotationError("The agent could not be stopped: try again")
        # Again each time: between two rounds of a turn no agent is up to stop.
        stop_task(repo, task.id, tasks.state)
        time.sleep(0.2)
        task = tasks.get(task.id)
    return task


def keep(repo: Path, task_id: str, version: str, state: Optional[Path] = None) -> Task:
    """Make ``version`` what the change holds; "0" is the code before. An agent
    still at work is stopped for a version that was measured."""

    with takes.going_on(repo, task_id, state):
        return _keep(repo, task_id, version, state)


def _keep(repo: Path, task_id: str, version: str, state: Optional[Path]) -> Task:
    tasks = TaskStore(repo, state)
    task = tasks.get(task_id)
    source = task.trials.get("source")
    if source:
        # Said before an agent at work is stopped for it.
        raise AnnotationError(
            f"{source.get('service')} holds these versions: CodeNib cannot put "
            "one into this change yet"
        )
    if task.diff.get("accepted") or task.diff.get("rejected"):
        raise AnnotationError("Part of this change was already applied or discarded")
    if task.status in ("queued", "running"):
        task = _rested(repo, tasks, version, task)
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
    else:  # back at the code before: the review reads what is on disk
        (run_dir / "diff.patch").unlink(missing_ok=True)
    _commit_staged(worktree, f"{title}\n\nCodeNib task {task.id}")
    _leave(worktree, task.id, run_dir, left)
    status = "needs_review" if diff else "done"
    return tasks.update(task.id, diff=diff, status=status, error="")
