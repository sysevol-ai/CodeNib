# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A lead agent: a change whose agent hands parts of the work to others.

A change whose task is a ``lead`` runs like any change, in a worktree of its
own, with a few more tools (``lead_server.py``): it starts tasks, waits for them,
reads their diffs, sends them back with a message and merges them into its
own worktree. Each of its tasks is an ordinary fork of the lead's change, so
the person can open, stop or take over any of them, and reviews one change
at the end: the lead's.

``LeadDesk`` carries out the tool calls on the stored tasks and git. Starting
and stopping agents is left to the caller, which owns the running ones.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .acp import HARNESSES, WORKERS
from .agents import MODEL_NAME, STOPPED
from .model import AnnotationError, AnnotationStore
from .runner import (
    _EXCLUDE,
    _IDENTITY,
    _branch_exists,
    _commit_all,
    _git,
    _git_run,
    _last_line,
    _ready_to_finish,
    _title,
    asked_by_lead,
    branch_name,
    close_merged_fork,
    dispatch,
    own_worktree,
    start_follow_up,
    task_patch,
)
from .tasks import ACTIVE, Task, TaskStore

#: The most tasks one lead may start (``CODENIB_LEAD_MAX_TASKS``).
DEFAULT_MAX_TASKS = 8
#: The most messages a lead may send one task (``CODENIB_LEAD_MAX_MESSAGES``).
DEFAULT_MAX_MESSAGES = 4
#: How much of a task's diff ``read_task`` returns.
MAX_DIFF = 60_000
MAX_ANSWER = 8_000
_MARKER = re.compile(rb"^(<{7} |>{7} )", re.MULTILINE)


def _limit(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name, "") or default))
    except ValueError:
        return default


def children(tasks: TaskStore, lead_id: str) -> List[Task]:
    """The tasks this lead started, oldest first; a fork the person made of
    its change is theirs."""

    store = AnnotationStore(tasks.repo, tasks.state)
    return [t for t in tasks.list() if t.parent == lead_id and asked_by_lead(store, t)]


def merging(worktree: Path) -> str:
    """The commit a merge left unfinished in this worktree brings; "" if none."""

    found = _git_run(worktree, "rev-parse", "-q", "--verify", "MERGE_HEAD")
    return found.stdout.strip() if found.returncode == 0 else ""


def _marked(worktree: Path, spec: str) -> bool:
    """Whether the file ``spec`` names (``HEAD:path``) holds conflict markers."""

    shown = subprocess.run(
        ["git", "-C", str(worktree), "show", spec], capture_output=True, check=False
    )
    return shown.returncode == 0 and bool(_MARKER.search(shown.stdout))


def conflicted(worktree: Path) -> List[str]:
    """Files of an unfinished merge that are not settled yet.

    One holds conflict markers that neither side had, staged or not. Git
    writes none into a binary file or one that a side deleted: those wait for
    ``git add`` or ``git rm`` to say which to keep.
    """

    sides: Dict[str, set] = {}
    for entry in filter(None, _git(worktree, "ls-files", "-u", "-z").split("\0")):
        meta, _, name = entry.partition("\t")
        sides.setdefault(name, set()).add(meta.split()[2])
    changed = _git(worktree, "diff", "--name-only", "-z", "HEAD").split("\0")
    left = []
    for name in sorted(set(sides) | set(filter(None, changed))):
        unmerged = sides.get(name)
        if unmerged is not None and not {"2", "3"} <= unmerged:
            left.append(name)  # one side deleted it
            continue
        try:
            data = (worktree / name).read_bytes()
        except OSError:
            continue  # deleted, which settles it
        if unmerged is not None and b"\0" in data[:8192]:
            left.append(name)
        elif _MARKER.search(data) and not any(
            _marked(worktree, f"{side}:{name}") for side in ("HEAD", "MERGE_HEAD")
        ):
            left.append(name)
    return left


def _finish_merge(worktree: Path, message: str) -> None:
    """Commit a merge whose conflicts are settled.

    Also when that changes no file: a merge settled by keeping the lead's
    side everywhere still has to end.
    """

    _git(worktree, "add", "-A", "--", ".", _EXCLUDE)
    done = _git_run(worktree, *_IDENTITY, "commit", "-q", "--no-verify", "-m", message)
    if done.returncode != 0 or merging(worktree):
        raise AnnotationError(f"git could not complete the merge: {_last_line(done)}")


def _has(repo: Path, branch: str, commit: str) -> bool:
    """Whether ``commit`` already contains everything on ``branch``."""

    return _git_run(repo, "merge-base", "--is-ancestor", branch, commit).returncode == 0


def settle(repo: Path, lead_id: str, state: Optional[Path] = None) -> None:
    """Leave a lead's worktree whole once its agent's turn ends.

    A merge whose conflicts it fixed is completed and one it left half done is
    undone, and a task whose work is in the lead's change is closed, also
    when the agent merged its branch itself with git.
    """

    tasks = TaskStore(repo, state)
    with tasks.lock:
        lead = tasks.get(lead_id)
        worktree = own_worktree(repo, lead)
        if worktree is None or not worktree.is_dir():
            return
        if merging(worktree):
            try:
                if conflicted(worktree):
                    raise AnnotationError("its conflicts are not settled")
                _finish_merge(worktree, _title(repo, lead, state))
            except AnnotationError:
                _git_run(worktree, "merge", "--abort")
        head = _git(worktree, "rev-parse", "HEAD").strip()
        for task in children(tasks, lead_id):
            if task.status != "needs_review" or not task.diff.get("files"):
                continue
            branch = branch_name(task.id)
            if _branch_exists(repo, branch) and _has(repo, branch, head):
                try:
                    every = _ready_to_finish(repo, task, state)
                except AnnotationError:
                    continue  # the person is deciding its hunks: theirs to end
                close_merged_fork(repo, task, lead, every, state)


@dataclass
class LeadDesk:
    """The tools of one lead, carried out on its repository."""

    repo: Path
    lead_id: str
    #: Run a task just made, now or once there is room; True when now.
    launch: Callable[[Task], bool]
    #: Continue a task, already marked running, with this message.
    resume: Callable[[Task, str], bool]
    #: Stop a running task, or drop it from the queue.
    stop: Callable[[Task], bool]
    state: Optional[Path] = None

    def __post_init__(self) -> None:
        self.tasks = TaskStore(self.repo, self.state)
        self.store = AnnotationStore(self.repo, self.state)

    # --- What each call needs ---------------------------------------------

    def _lead(self) -> Task:
        lead = self.tasks.get(self.lead_id)
        if not lead.lead:
            raise AnnotationError("this task does not lead others")
        if lead.status != "running":
            raise AnnotationError("this task is not running")
        if lead.planning:
            raise AnnotationError("write the plan first; tasks wait for a go-ahead")
        return lead

    def _worktree(self, lead: Task) -> Path:
        worktree = own_worktree(self.repo, lead)
        if worktree is None or not worktree.is_dir():
            raise AnnotationError("your worktree is gone")
        return worktree

    def _child(self, arguments: Dict[str, Any]) -> Task:
        task_id = str(arguments.get("task") or "").strip().upper()
        # Any other task of the repository is the person's, not this lead's.
        for task in children(self.tasks, self.lead_id):
            if task.id == task_id:
                return task
        raise AnnotationError(f"you started no task {task_id or '(none named)'}")

    def call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        run = {
            "start_task": self.start_task,
            "list_tasks": self.list_tasks,
            "read_task": self.read_task,
            "message_task": self.message_task,
            "merge_task": self.merge_task,
            "stop_task": self.stop_task,
        }.get(tool)
        if run is None:
            raise AnnotationError(f"no tool {tool!r}")
        self._lead()
        if tool == "list_tasks":
            # One reading for both: a task that ends between two would be
            # listed as working and yet not waited for.
            mine = children(self.tasks, self.lead_id)
            return {
                "text": self._listed(mine),
                "working": [t.id for t in mine if t.status in ACTIVE],
            }
        text = run(arguments)
        working = [
            t.id for t in children(self.tasks, self.lead_id) if t.status in ACTIVE
        ]
        return {"text": text, "working": working}

    # --- The tools ---------------------------------------------------------

    def start_task(self, arguments: Dict[str, Any]) -> str:
        title = " ".join(str(arguments.get("title") or "").split())
        instructions = str(arguments.get("instructions") or "").strip()
        if not title or not instructions:
            raise AnnotationError("a task needs a title and instructions")
        with self.tasks.lock:
            lead = self._lead()
            most = _limit("CODENIB_LEAD_MAX_TASKS", DEFAULT_MAX_TASKS)
            if len(children(self.tasks, lead.id)) >= most:
                raise AnnotationError(
                    f"you have started {most} tasks, the most one lead may; send "
                    "one of them a message, or do the rest yourself"
                )
            agent = str(arguments.get("agent") or lead.agent)
            if agent not in WORKERS:
                raise AnnotationError(f"agent must be one of {', '.join(WORKERS)}")
            harness = HARNESSES.get(agent)
            if harness and shutil.which(harness.executable) is None:
                raise AnnotationError(f"{harness.label} is not installed here")
            model = str(
                arguments.get("model") or (lead.model if agent == lead.agent else "")
            )
            if model and not MODEL_NAME.match(model):
                raise AnnotationError(f"not a model name: {model!r}")
            worktree = self._worktree(lead)
            if merging(worktree):
                raise AnnotationError("finish the merge in your worktree first")
            # It starts from the lead's branch: what the lead wrote so far has
            # to be on it.
            _commit_all(worktree, _title(self.repo, lead, self.state))
            # Asked in the same worktree or branch as the lead was.
            at = (self.store.get(lead.inputs[0]).on or {}).get("at")
            note = self.store.create(
                kind="request",
                text=f"{title}\n\n{instructions}",
                on={"at": at} if at else {},
                author="agent",
                status="draft",
            )
            task = dispatch(
                self.repo,
                [note.id],
                agent=agent,
                model=model,
                effort=lead.effort if agent == lead.agent else "",
                parent=lead.id,
                state=self.state,
                wait=True,
                by_lead=True,
            )
        now = self.launch(task)
        return f"Task {task.id} “{title}” " + (
            "has started." if now else "waits for a free place."
        )

    def _line(self, task: Task) -> str:
        files = task.diff.get("files") or []
        state = {
            "queued": "waiting for a free place",
            "running": "working",
            "needs_review": "finished with a change, not merged yet",
            "done": "finished",
            "failed": "failed",
            "rejected": "discarded by the person",
        }.get(task.status, task.status)
        if task.status == "done":
            if self._merged(task):
                state = "merged into your worktree"
            elif task.diff.get("merged_into") or task.diff.get("accepted"):
                state = "taken by the person themselves; it is not in your worktree"
            else:
                state = "finished, with an answer and no change"
        said = [f"- {task.id} “{_title(self.repo, task, self.state)}”: {state}"]
        if task.status in ACTIVE and task.progress:
            said.append(task.progress)
        if files and task.status not in ACTIVE:
            said.append(f"{len(files)} file{'' if len(files) == 1 else 's'} changed")
        tests = str(task.checks.get("status") or "")
        if tests and tests != "none" and task.status not in ACTIVE:
            summary = str(task.checks.get("summary") or "")
            said.append(f"tests {tests}" + (f" ({summary})" if summary else ""))
        if task.error:
            said.append(
                "stopped by the person" if task.error == STOPPED else task.error
            )
        return "; ".join(said)

    def _merged(self, task: Task) -> bool:
        """Whether the task's change is in this lead's worktree: the person
        may have merged it into a branch of their own instead."""

        return task.diff.get("merged_into") == branch_name(self.lead_id)

    def list_tasks(self, arguments: Optional[Dict[str, Any]] = None) -> str:
        return self._listed(children(self.tasks, self.lead_id))

    def _listed(self, mine: List[Task]) -> str:
        if not mine:
            return "You have started no task yet."
        return "\n".join(self._line(task) for task in mine)

    def read_task(self, arguments: Dict[str, Any]) -> str:
        task = self._child(arguments)
        parts = [self._line(task)]
        if task.status in ACTIVE:
            return parts[0] + "\n\nIts answer and diff come once it ends."
        answer = self._answer(task)
        if answer:
            parts.append("## What its agent says\n\n" + answer[:MAX_ANSWER])
        if task.checks.get("status") in ("failed", "error", "timeout"):
            output = str(task.checks.get("output") or "")
            if output:
                parts.append("## Test output\n\n```\n" + output + "\n```")
        if task.status == "needs_review":
            patch = task_patch(self.repo, task.id, self.state)
            cut = len(patch) - MAX_DIFF
            more = (
                f"\n… {cut} more characters; read the rest with "
                f"`git diff HEAD...{branch_name(task.id)}`"
                if cut > 0
                else ""
            )
            parts.append(
                "## Its change\n\n```diff\n" + patch[:MAX_DIFF] + "\n```" + more
            )
        return "\n\n".join(parts)

    def _answer(self, task: Task) -> str:
        """The agent's last words: a follow-up's, or its first answer."""

        from .events import EVENTS_FILE, EventLog

        for event in reversed(
            EventLog(self.tasks.run_dir(task.id) / EVENTS_FILE)._records()
        ):
            if event.get("kind") == "result" and event.get("text"):
                return str(event["text"])
        for result_id in task.results:
            try:
                return self.store.get(result_id).text
            except AnnotationError:
                continue
        return ""

    def message_task(self, arguments: Dict[str, Any]) -> str:
        from .events import EVENTS_FILE, EventLog

        text = str(arguments.get("text") or "").strip()
        if not text:
            raise AnnotationError("write a message for the agent")
        with self.tasks.lock:
            task = self._child(arguments)
            if task.diff.get("merged_into"):
                raise AnnotationError(
                    "that task is merged and closed; start a new one for more work"
                )
            if task.diff.get("accepted") or task.diff.get("rejected"):
                # Another turn would make its diff anew and lose what they chose.
                raise AnnotationError(
                    "the person is deciding that task's change hunk by hunk; "
                    "leave it to them"
                )
            most = _limit("CODENIB_LEAD_MAX_MESSAGES", DEFAULT_MAX_MESSAGES)
            log = EventLog(self.tasks.run_dir(task.id) / EVENTS_FILE)
            sent = sum(r.get("kind") == "lead" for r in log._records())
            if sent >= most:
                raise AnnotationError(
                    f"that task has had {most} messages, the most it may; finish "
                    "its part yourself, or say in your answer what is left"
                )
            task = start_follow_up(
                self.repo, task.id, text, state=self.state, by="lead"
            )
        now = self.resume(task, text)
        return f"Task {task.id} " + (
            "goes on with your message." if now else "waits for a free place."
        )

    def merge_task(self, arguments: Dict[str, Any]) -> str:
        with self.tasks.lock:
            lead, task = self._lead(), self._child(arguments)
            worktree = self._worktree(lead)
            branch = branch_name(task.id)
            if self._merged(task):
                return f"Task {task.id} is merged already."
            if task.diff.get("merged_into"):
                raise AnnotationError(
                    f"the person merged it into {task.diff['merged_into']} "
                    "themselves; it is not in your worktree"
                )
            every = _ready_to_finish(self.repo, task, self.state)
            # Only a plain ``true`` lifts a check: ``"false"`` is not one.
            if task.checks.get("status") in ("failed", "error", "timeout") and (
                arguments.get("despite_failed_tests") is not True
            ):
                raise AnnotationError(
                    f"its tests did not pass ({task.checks.get('summary') or 'failed'}); "
                    "send it back with message_task, or merge it with "
                    "despite_failed_tests if they failed before this change too"
                )
            tip = _git(self.repo, "rev-parse", f"refs/heads/{branch}").strip()
            pending = merging(worktree)
            if pending:
                if pending != tip:
                    raise AnnotationError(
                        "another merge is unfinished in your worktree; complete "
                        "that one first"
                    )
                left = conflicted(worktree)
                if left:
                    raise AnnotationError(
                        "not settled yet: "
                        + ", ".join(left)
                        + ". Take the conflict markers out; run `git add` or "
                        "`git rm` on a binary file or one that a side deleted"
                    )
                _finish_merge(worktree, f"Merge {_title(self.repo, task, self.state)}")
            else:
                _commit_all(worktree, _title(self.repo, lead, self.state))
                own = own_worktree(self.repo, task)
                if own is not None and own.is_dir():
                    _commit_all(own, _title(self.repo, task, self.state))
                merged = _git_run(
                    worktree, *_IDENTITY, "merge", "--no-edit", "--no-verify", branch
                )
                if merged.returncode != 0:
                    return self._conflict(
                        worktree, task, merged, arguments.get("keep_conflicts") is True
                    )
            close_merged_fork(self.repo, task, lead, every, self.state)
        return f"Task {task.id} is merged into your worktree and closed."

    def _conflict(self, worktree: Path, task: Task, merged: Any, keep: bool) -> str:
        files = [
            f
            for f in _git(
                worktree, "diff", "--name-only", "-z", "--diff-filter=U"
            ).split("\0")
            if f
        ]
        if not files:
            # Not a conflict: git refused before it began.
            _git_run(worktree, "merge", "--abort")
            raise AnnotationError(f"git could not merge it: {_last_line(merged)}")
        where = ", ".join(files)
        if keep:
            return (
                f"It conflicts in {where}. The conflict markers are in those files "
                "in your worktree: fix them. A binary file, or one that a side "
                "deleted, has none: run `git add` or `git rm` on it. Then call "
                f"merge_task for {task.id} again to complete the merge."
            )
        _git_run(worktree, "merge", "--abort")
        raise AnnotationError(
            f"it conflicts with your worktree in {where}; nothing was changed. "
            "Call merge_task with keep_conflicts to fix them yourself."
        )

    def stop_task(self, arguments: Dict[str, Any]) -> str:
        task = self._child(arguments)
        if task.status not in ACTIVE:
            return f"Task {task.id} was not working."
        if self.stop(task):
            return f"Task {task.id} was told to stop."
        return (
            f"Task {task.id} has no agent to stop right now: it is between two "
            "steps or running its tests, and ends by itself."
        )
