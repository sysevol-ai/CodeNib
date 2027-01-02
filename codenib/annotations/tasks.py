# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A task: the annotations a person sent to their agent, and what came back.

One JSON file per task under ``.codenib/tasks/``. The prompt, the agent's raw
output, its event log and the diff are logs, kept in the user's state
directory instead.

A change on the person's machine works in a git worktree of its own that
stays until the change is finished: ``worktree`` is its folder, ``branch``
its branch and ``base`` the commit it started from. Both are empty once
removed. ``session`` is the agent's saved session, which a follow-up message
continues. Tasks written before these fields existed load with them empty.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..paths import repo_state_dir
from .model import AnnotationError, _atomic_write, is_id, new_id, repo_lock, utc_now

TASKS_DIR = Path(".codenib") / "tasks"

TASK_STATUSES = (
    "queued",
    "running",
    "needs_review",  # a diff waits for the person
    "done",
    "rejected",  # the person rejected the diff
    "failed",
)
TASK_KINDS = ("question", "change")


@dataclass
class Task:
    id: str
    inputs: List[str]
    kind: str  # "question": read only; "change": may edit code in a worktree
    agent: str = "claude-code"
    #: The model the agent runs with, as its ``--model`` takes it (``opus``,
    #: ``sonnet``…); "" for the agent's own default.
    model: str = ""
    #: How hard the agent thinks (``low`` … ``max``); "" for its default.
    effort: str = ""
    #: ``plan``: the agent only plans, and changes nothing until the person
    #: tells it to go ahead; "" to change the code at once.
    mode: str = ""
    #: The person told the agent to carry out its plan.
    approved: bool = False
    status: str = "queued"
    created: str = ""
    started: str = ""
    finished: str = ""
    error: str = ""
    results: List[str] = field(default_factory=list)
    attempts: int = 0
    #: For a change: ``{"branch", "base", "files", "stat", "pages"}``.
    diff: Dict[str, Any] = field(default_factory=dict)
    #: Tokens in and out, cost, turns and wall time, summed over attempts.
    usage: Dict[str, Any] = field(default_factory=dict)
    #: What the run is doing now, for the person watching it.
    progress: str = ""
    #: A local change's own worktree (absolute path); "" when it has none.
    worktree: str = ""
    #: When its idle worktree was taken away, to be made again at the same path
    #: (see ``parking``); "" while the folder is there.
    parked: str = ""
    #: When it was last made again.
    opened: str = ""
    #: The worktree's branch, ``codenib/task-<id>``; "" once deleted.
    branch: str = ""
    #: The commit the change started from.
    base: str = ""
    #: The agent session a follow-up message continues; "" when none was saved.
    session: str = ""
    #: What started it, where the person did not in the window.
    by: str = ""
    #: What each other agent of this thread left: ``{agent: {"session",
    #: "heard", "model", "effort", "mode"}}``, its own session, the last event
    #: it knows, and what the person had it run with.
    others: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    #: The last event the agent knows, when another one worked after it; -1
    #: once it has been told the rest.
    heard_to: int = -1
    #: The changes it had merged before the one it works on now, oldest first:
    #: ``{"commit", "into", "base", "agent", "at"}``, and ``left``: the file
    #: in its run's folder with the ignored files that did not fit. A thread
    #: goes on after a merge, with a new change (see ``runner._reopen``).
    landed: List[Dict[str, str]] = field(default_factory=list)
    #: The pull request (or GitHub compare page) the change was sent to.
    pull_request: str = ""
    #: The change this one was forked from: it starts on that change's branch.
    parent: str = ""
    #: Where in that change it starts: the ``message`` of one of its turns;
    #: "" for its end.
    parent_turn: str = ""
    #: A fork on its way into its parent: ``settling`` while its agent settles
    #: a conflict, ``waiting`` for the parent's own turn to end; else "".
    joining: str = ""
    #: A short name its agent gave it, when its first words are too long for
    #: a list or the same as another thread's (see ``titles.py``); "" else.
    title: str = ""
    #: Of one that came from another machine: ``{"machine", "id", "title"}``.
    away: Dict[str, str] = field(default_factory=dict)
    #: How each turn ended, oldest first, for a fork to start there:
    #: ``{"seq", "message", "session", "commit"}``.
    turns: List[Dict[str, Any]] = field(default_factory=list)
    #: The repository's tests, run by CodeNib in a change's worktree after the
    #: agent: ``{"command", "status", "summary", "output", "seconds"}``.
    checks: Dict[str, Any] = field(default_factory=dict)
    #: What the person lets it touch and has it pass, and the files it touched
    #: besides: ``{"only", "command", "outside"}`` (see ``limits``).
    limits: Dict[str, Any] = field(default_factory=dict)
    #: Which of several tries at one card this is: ``{"card", "n", "of"}``, and
    #: once the person picked one, ``picked`` (see ``takes``); {} for a card
    #: done once.
    take: Dict[str, Any] = field(default_factory=dict)
    #: Of a thread that reads several takes of one card against each other:
    #: ``{"card", "versions"}``, the ids of those it was given (see ``takes``).
    compares: Dict[str, Any] = field(default_factory=dict)
    #: What the agent of a take said last when it was asked more, which is
    #: shared with the task as its first answer is: ``results`` are of its first
    #: turn. "" until then; what a command printed stays in the log.
    said: str = ""
    #: How many seconds its agent worked and its checks ran, over all turns.
    worked: float = 0.0
    #: The versions it tried of code that has to be fast, and what was measured
    #: of each: ``{"chips", "versions", "now"}``.
    trials: Dict[str, Any] = field(default_factory=dict)
    #: Ids of the messages its agent heard while it worked, newest last.
    heard: List[str] = field(default_factory=list)
    #: The permissions its agent waits for (``ask`` events), by request id.
    asking: List[str] = field(default_factory=list)
    #: The subagents of its last run, in the order they were started:
    #: ``{"call", "name", "at"}``, ``within`` for one that another started, and
    #: once it answered ``ended`` and whether it ``failed``. A workflow is one,
    #: with how many ``agents`` it started and how many of them are ``over``.
    subagents: List[Dict[str, Any]] = field(default_factory=list)
    #: The name the person gave it; "" to go by its first request's words.
    title: str = ""
    #: The name ``titles.py`` gave it; ``title`` is the person's when it differs.
    auto_title: str = ""
    #: What its agent calls the whole change, and says of it, for a pull request.
    change_title: str = ""
    change_body: str = ""

    @property
    def planning(self) -> bool:
        """Whether the agent may only read and plan: no go-ahead came yet."""

        return self.mode == "plan" and not self.approved

    def to_json(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> "Task":
        if "approved" not in data and (data.get("diff") or {}).get("files"):
            data = {**data, "approved": True}  # any message used to be a go-ahead
        known = {name for name in cls.__dataclass_fields__}
        task = cls(**{k: v for k, v in data.items() if k in known})
        if not is_id(task.id):
            raise AnnotationError(f"bad task id {task.id!r}")
        return task


class TaskStore:
    def __init__(self, repo: Path | str, state: Path | str | None = None):
        self.repo = Path(repo)
        # See AnnotationStore: a visitor's tasks live in their own folder.
        self.state = Path(state) if state is not None else None
        self.directory = (
            self.state / "tasks" if self.state is not None else self.repo / TASKS_DIR
        )
        self.lock = repo_lock(self.state if self.state is not None else self.repo)

    def _path(self, task_id: str) -> Path:
        if not is_id(task_id):
            raise AnnotationError(f"bad task id {task_id!r}")
        return self.directory / f"{task_id}.json"

    def path(self, task_id: str) -> Path:
        """The file that holds one task."""

        return self._path(task_id)

    def run_dir(self, task_id: str) -> Path:
        """Logs and the worktree of one task, outside the repository."""

        if not is_id(task_id):
            raise AnnotationError(f"bad task id {task_id!r}")
        if self.state is not None:
            return self.state / "runs" / task_id
        return repo_state_dir(self.repo) / "tasks" / task_id

    def get(self, task_id: str) -> Task:
        path = self._path(task_id)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise AnnotationError(f"no task {task_id}") from None
        return Task.from_json(data)

    def list(self) -> List[Task]:
        tasks: List[Task] = []
        if not self.directory.is_dir():
            return tasks
        # A file replaced while the folder is read can be listed twice.
        for path in sorted(set(self.directory.glob("*.json"))):
            try:
                tasks.append(Task.from_json(json.loads(path.read_text("utf-8"))))
            except (OSError, ValueError, TypeError, AnnotationError):
                continue
        return tasks

    def save(self, task: Task) -> Task:
        with self.lock:
            _atomic_write(
                self._path(task.id),
                json.dumps(task.to_json(), indent=2, ensure_ascii=False) + "\n",
            )
        return task

    def create(self, *args: Any, **how: Any) -> Task:
        """A new task, queued. Whoever makes one starts it, or the next look
        for tasks that a restart cut off does."""

        return self.save(self.draft(*args, **how))

    def draft(
        self,
        inputs: List[str],
        kind: str,
        agent: str = "claude-code",
        model: str = "",
        effort: str = "",
        mode: str = "",
    ) -> Task:
        """A new task that nobody sees until it is saved."""

        if kind not in TASK_KINDS:
            raise AnnotationError(f"task kind must be one of {', '.join(TASK_KINDS)}")
        return Task(
            id=new_id(),
            inputs=list(inputs),
            kind=kind,
            agent=agent,
            model=model,
            effort=effort,
            mode=mode if kind == "change" else "",
            created=utc_now(),
        )

    def update(self, task_id: str, **changes: Any) -> Task:
        with self.lock:
            task = self.get(task_id)
            for key, value in changes.items():
                if key not in Task.__dataclass_fields__ or key == "id":
                    raise AnnotationError(f"cannot change {key!r}")
                setattr(task, key, value)
            return self.save(task)

    def active(self) -> Optional[Task]:
        for task in reversed(self.list()):
            if task.status in ("queued", "running"):
                return task
        return None
