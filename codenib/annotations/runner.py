# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The task loop: dispatch annotations, run the agent, write its results back.

1. ``dispatch`` turns draft annotations into one task.
2. ``run_task`` starts the agent with every annotation and its context in the
   prompt. A question runs read-only in the repository. A change runs in a git
   worktree on a branch of its own, so the person's working tree is untouched.
3. Every annotation needs a result. Missing ones are asked for once more.
4. Results become agent annotations under the ones they answer. A change also
   leaves a short note on every other Wiki page that cites a file it edited.
5. ``accept`` finishes a change: it applies the diff's hunks to the person's
   working tree (``apply``), merges the task's branch into the checkout's
   current branch (``merge``), or pushes the branch and opens a pull request
   (``pull_request``). ``reject`` drops it.

On the person's machine a change's worktree is a visible folder,
``<worktrees root>/<owner>/<repo>/<task id>`` (``task_worktree``), and it
stays there until the change is finished: after the run, while it waits for
review, and while it is parked. ``follow_up`` sends the person's message to
the agent session that made the change, in the same worktree. What the agent
reads, edits and runs is appended to the run's event log as it happens (see
``events``).

The hosted Wiki serves one shared, read-only checkout. There each visitor's
annotations and tasks live in a ``state`` folder of their own, a change runs in
a private clone (``shared=True``) that is deleted once its diff is saved, and
accepting hunks only records them: the person takes the change away as a
patch. Merging, pushing and follow-ups need the Wiki on the person's machine.
"""

from __future__ import annotations

import difflib
import inspect
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import (
    Any,
    Callable,
    ContextManager,
    Dict,
    Iterator,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
)
from urllib.parse import quote

from ..control import home
from ..tune import loop as tuning
from . import (
    comments,
    context,
    letters,
    limits,
    pictures,
    previews,
    sharing,
    takes,
    travel,
    workspace,
)
from .agents import (
    NEW_SESSION,
    STOPPED,
    Agent,
    AgentRun,
    ClaudeCode,
    add_usage,
    answer_of,
    carry_cost,
    is_stopping,
    may_start,
    new_session_id,
    said_in,
    saved_conversation,
    session_cost,
    stop_agent,
    stop_before_start,
    work_for,
)
from .checks import run_checks, test_hint
from .commands import is_command
from .doing import set_doing
from .events import (
    EVENTS_FILE,
    PLAN_PREFIX,
    SUBAGENT,
    WORKFLOW,
    EventLog,
    OnEvent,
    relativize,
    set_saying,
)
from .hunks import all_hunks, parse_patch, patch_for
from .live_input import talk_in
from .model import Annotation, AnnotationError, AnnotationStore, utc_now
from .places import BRANCH, Place, PlaceError, branch_worktree, resolve
from .prompt import (
    COMMIT_NOTE,
    OWN_SYSTEM_PROMPT,
    RESULT_SCHEMA,
    SYSTEM_PROMPT,
    PageLookup,
    build_prompt,
    checks_failed_prompt,
    follow_up_prompt,
    page_tool,
    planning_prompt,
    says_go,
)
from .tasks import Task, TaskStore

log = logging.getLogger(__name__)

#: Changed line ranges by path (in the base commit) -> the pages whose
#: citations reach them: ``[{"id", "title", "files"}]``.
PagesCiting = Callable[[Dict[str, List[Tuple[int, int]]]], List[Dict[str, Any]]]
DISPATCHABLE = ("draft", "failed", "rejected")
#: How many times a change whose tests fail is sent back to its agent;
#: ``CODENIB_TASK_FIX_ROUNDS`` sets it (0: never).
FIX_ROUNDS = 1
#: How ``accept`` finishes a change; ``apply`` is the default.
#: How much of a conversation goes along to an agent of another kind.
MAX_HANDED_OVER = 12_000
#: Worktrees looked at for files a thread has too.
MAX_SHARED_WITH = 6
ACCEPT_MODES = ("apply", "merge", "pull_request", "parent")
WORKTREES_ENV = "CODENIB_TASK_WORKTREES"
#: Never part of a change: the notes, and what running Python leaves behind (a
#: young repository has no .gitignore to say so).
_EXCLUDE = (":(exclude).codenib", ":(exclude,glob)**/__pycache__/**")
_MAX_PATCH_BYTES = 2_000_000
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
_GITHUB = re.compile(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
#: What Claude Code says when it has no such session, or no such message in it.
_COPY_REFUSED = re.compile(r"No (conversation|message) found", re.I)
_SHA = re.compile(r"\A[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_PULL_URL = re.compile(r"https?://[^\s'\"]+/pull/\d+")
_IDENTITY = ("-c", "user.name=CodeNib", "-c", "user.email=codenib@localhost")
_NO_HOOKS = ("-c", "core.hooksPath=/dev/null")
_NETWORK_TIMEOUT_SECONDS = 180
_QUIET = {"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true", "GH_PROMPT_DISABLED": "1"}


def _unborn(repo: Path) -> bool:
    """True for a repository whose branch has no commits yet."""

    return _git_run(repo, "rev-parse", "-q", "--verify", "HEAD").returncode != 0


def _snapshot_tree(repo: Path, leave: Sequence[str] = ()) -> str:
    """The tree of the checkout's files as they are now, tracked or not
    (ignored files, ``.codenib/`` and those in ``leave`` left out), without
    touching its index."""

    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, **_QUIET, "GIT_INDEX_FILE": str(Path(tmp) / "index")}

        def run(*args: str) -> str:
            done = subprocess.run(
                ["git", "-C", str(repo), *args],
                capture_output=True,
                text=True,
                check=False,
                stdin=subprocess.DEVNULL,
                env=env,
            )
            if done.returncode != 0:
                raise AnnotationError(done.stderr.strip() or f"git {args[0]} failed")
            return done.stdout

        # From an empty index, "add" would skip the files git tracks although an
        # ignore rule matches them, and they would read as taken out.
        if not _unborn(repo):
            run("read-tree", "HEAD")
        run("add", "-A", "--", ".", *_EXCLUDE, *workspace.excluded(leave))
        return run("write-tree").strip()


def _fork_base(repo: Path, task: Task) -> str:
    """The commit a forked change starts from: its parent's branch as it is
    now (every turn of the parent ends in a commit there)."""

    if not task.parent:
        return ""
    if task.parent_turn:
        # Its other turns are not in this fork; without its commit, refuse.
        ref = _end_ref(task.parent, task.parent_turn)
        found = _git_run(repo, "rev-parse", "-q", "--verify", ref)
        if found.returncode != 0:
            raise AnnotationError("that part of the change is gone; fork its end")
        return found.stdout.strip()
    # While the parent works on a message, its last turn is under this ref.
    ref = _turn_ref(task.parent)
    if _git_run(repo, "rev-parse", "-q", "--verify", ref).returncode != 0:
        ref = f"refs/heads/{branch_name(task.parent)}"
    found = _git_run(repo, "rev-parse", "-q", "--verify", ref)
    return found.stdout.strip() if found.returncode == 0 else ""


def _turn_of(task: Task, message: str) -> Dict[str, Any]:
    """The turn of ``task`` that ended with this message; {} if none did."""

    return next((t for t in task.turns if message and t.get("message") == message), {})


def _copied_from(tasks: TaskStore, task: Task, agent: Any) -> Tuple[str, float]:
    """The conversation a fork goes on from, as ``new:<id>@`` takes it, and
    what that had cost. ("", 0) unless it is the same agent's, still kept by
    Claude Code and, for a fork of its end, not being added to."""

    if not task.parent or not isinstance(agent, ClaudeCode):
        return "", 0.0
    try:
        source = tasks.get(task.parent)
    except AnnotationError:
        return "", 0.0
    if source.agent != task.agent:
        return "", 0.0
    session, until = source.session, ""
    if task.parent_turn:
        turn = _turn_of(source, task.parent_turn)
        session, until = str(turn.get("session") or ""), f"@{task.parent_turn}"
    elif source.status in ("queued", "running"):
        return "", 0.0
    if not saved_conversation(session):
        return "", 0.0
    return f"{session}{until}", session_cost(tasks.run_dir(source.id), session)


def _copy_of_parent(tasks: TaskStore, task: Task, agent: Any, fresh: str) -> str:
    """What makes the new session ``fresh`` of a fork a copy of the one it
    came from, or ""; see ``NEW_SESSION``."""

    copied, spent = _copied_from(tasks, task, agent)
    if not copied:
        return ""
    carry_cost(tasks.run_dir(task.id), fresh, spent)
    return f"@{copied}"


def _keep_out_of_parent(tasks: TaskStore, task: Task, agent: Any) -> None:
    """A fork writes in its own worktree, never in the one it came from."""

    if not task.parent or not isinstance(agent, ClaudeCode):
        return
    try:
        folder = tasks.get(task.parent).worktree
    except AnnotationError:
        return
    if folder and not re.search(r"[()*?\[\]]", folder):
        agent.keep_out = folder


def _said_so_far(
    repo: Path,
    parent: str,
    state: Optional[Path],
    until: str,
    *,
    since: int = 0,
    before: Optional[int] = None,
) -> str:
    """The parent's conversation for an agent that cannot take it over, such
    as Codex after Claude Code: what the person said and the answers, without
    the steps between. The latest is kept whole for longest. With ``since``,
    only what came after that event."""

    tasks = TaskStore(repo, state)
    log_ = EventLog(tasks.run_dir(parent) / EVENTS_FILE)
    last = _turn_of(tasks.get(parent), until).get("seq") if until else None
    parts: List[str] = []
    room = MAX_HANDED_OVER
    for event in reversed(log_.read(limit=100_000)):
        kind, text = event.get("kind"), str(event.get("text") or "").strip()
        if event["seq"] <= since:
            break
        if last and event["seq"] > int(last) or not text:
            continue
        if before is not None and event["seq"] >= before:
            continue
        if kind not in ("you", "result", "letter"):
            continue
        who = {"you": "The person", "result": "The agent"}.get(
            kind, f"Another thread, {event.get('name') or 'an agent'}"
        )
        limit = min(room, 4_000 if len(parts) < 2 else 1_200)
        if limit < 200:
            parts.append("(What came before is left out.)")
            break
        text = text if len(text) <= limit else text[: limit - 1] + "…"
        room -= len(text)
        parts.append(f"**{who}:** {text}")
    return "\n\n".join(reversed(parts))


def _fork_note(
    repo: Path,
    parent: str,
    state: Optional[Path],
    here: Optional[Path] = None,
    whole: bool = True,
    until: str = "",
) -> str:
    """What a forked change's agent is told about the change it builds on;
    with ``here``, it has that change's conversation and now works there. It
    is told that it is a thread of its own: it took itself for its parent."""

    if here is not None:
        there = TaskStore(repo, state).get(parent).worktree
        return (
            "This conversation was copied to start a new change from here, in a "
            f"new thread. You are no longer the thread `{letters.short(parent)}`: "
            "that one goes on by itself, and what the person said above holds for "
            "you too. The work above is committed in a new worktree, "
            f"{here}, where you are now. Paths under {there or 'the old worktree'} "
            "belong to the original change: do not touch them, and read a file "
            "here before you edit it. Keep the earlier work; do only what is "
            "asked below.\n\n"
        )
    try:
        source = TaskStore(repo, state).get(parent)
        store = AnnotationStore(repo, state)
        asked = " / ".join(store.get(i).text.strip() for i in source.inputs)[:600]
    except AnnotationError:
        asked = ""
    files = (
        ", ".join(
            str(f.get("path") if isinstance(f, dict) else f)
            for f in (source.diff.get("files") or [])[:12]
        )
        # An earlier part of it may not have changed all of them.
        if asked and whole
        else ""
    )
    lines = [
        "This change builds on an earlier change, already committed in this "
        "worktree (see `git log`)."
    ]
    if asked:
        lines.append(f"The earlier change was asked for as: {asked}")
    if files:
        lines.append(f"It changed: {files}.")
    said = _said_so_far(repo, parent, state, until) if asked else ""
    if said:
        lines.append(
            "What was said there, which you cannot see otherwise. It is a record: "
            "what it asks for is done or dropped, and what it settled still "
            f"holds.\n\n{said}\n"
        )
    lines.append("Keep that work; do only what is asked below.\n\n")
    return "\n".join(lines)


def _asked_at(annotations: Sequence[Annotation]) -> str:
    """The worktree or branch these were asked in (see ``places``); "" for
    the Wiki's own checkout."""

    found = {str((a.on or {}).get("at") or "") for a in annotations}
    if len(found) > 1:
        raise AnnotationError(
            "these were asked in different worktrees or branches; send each "
            "one's on its own"
        )
    return found.pop() if found else ""


def _place_of(repo: Path, annotations: Sequence[Annotation]) -> Place:
    try:
        return resolve(repo, _asked_at(annotations))
    except PlaceError as exc:
        raise AnnotationError(str(exc)) from exc


def _inputs(repo: Path, task: Task, state: Optional[Path]) -> List[Annotation]:
    """The annotations a task was made of that are still there."""

    store = AnnotationStore(repo, state)
    found = []
    for annotation_id in task.inputs:
        try:
            found.append(store.get(annotation_id))
        except AnnotationError:
            continue
    return found


def _finish_in(repo: Path, task: Task, state: Optional[Path]) -> Path:
    """The checkout a change is applied or merged to: the one it was asked
    in, which for a branch is the worktree that has it checked out (for a
    remote branch, the worktree of a local branch that follows it)."""

    try:
        place = resolve(repo, _asked_at(_inputs(repo, task, state)))
    except PlaceError as exc:
        raise FinishConflict(f"{exc}, so this change has nowhere to go") from exc
    folder = place.folder or branch_worktree(repo, place.branch)
    if folder is None:
        raise FinishConflict(
            f"This change was asked on the branch {place.branch}, which no "
            "worktree has checked out; open a pull request, or make a worktree "
            "for it first"
        )
    base = str(task.diff.get("base") or task.base or "")
    if (
        place.folder is None
        and base
        and not _branch_exists(repo, place.branch)
        and _git_run(folder, "merge-base", "--is-ancestor", base, "HEAD").returncode
    ):
        # Merging would also bring in every commit the remote branch is ahead.
        raise FinishConflict(
            f"This change starts from a commit of {place.branch} that the worktree "
            f"{folder} does not have yet; pull there first, or open a pull request"
        )
    return folder


def _task_base(repo: Path, task_id: str) -> str:
    """The commit a change starts from: HEAD, or, when the checkout's files
    are not those of a commit (edits not committed, no commits yet), a commit
    of the files as they are, which no branch points to and which leaves HEAD
    and the index alone."""

    parent: Tuple[str, ...] = ()
    leave: List[str] = []
    if not _unborn(repo):
        head = _git(repo, "rev-parse", "HEAD").strip()
        if not _git(repo, "status", "--porcelain", "--", ".", *_EXCLUDE).strip():
            return head
        parent = ("-p", head)
        leave = workspace.large_untracked(repo)
    identity: Tuple[str, ...] = ()
    if not _git(repo, "config", "--get", "user.email", check=False).strip():
        identity = _IDENTITY
    tree = _snapshot_tree(repo, leave)
    if parent and tree == _tree_of(repo, parent[1]):
        return parent[1]
    message = f"{workspace.SNAPSHOT} {task_id}"
    return _git(repo, *identity, "commit-tree", *parent, "-m", message, tree).strip()


def _start_of(repo: Path, task: Task, place: Place) -> str:
    """The commit a change starts from. One of several tries at a card has it
    since the card was started; any other takes the files as they are now."""

    return (
        _fork_base(repo, task)
        or place.commit
        or (task.base if task.take or task.compares else "")
        or _task_base(place.folder or repo, task.id)
    )


def _tree_of(repo: Path, commit: str) -> str:
    return _git(repo, "rev-parse", f"{commit}^{{tree}}", check=False).strip()


def _snapshot_parent(repo: Path, base: str) -> str:
    """The commit a snapshot was made on top of; "" for any other commit."""

    said = _git(repo, "log", "-1", "--format=%P%n%s", base, check=False).split("\n")
    if len(said) > 1 and said[1].startswith(workspace.SNAPSHOT):
        return said[0].strip()
    return ""


class FinishConflict(AnnotationError):
    """The change could not be merged or pushed; nothing was changed."""


class MergeConflict(FinishConflict):
    """Two changes meet in these files; an agent that knows one can settle it."""

    def __init__(self, words: str, files: Sequence[str] = ()):
        super().__init__(words)
        self.files = list(files)


#: A person's git settings that would change what CodeNib reads from git.
_PLAIN = (
    "-c",
    "color.ui=false",
    "-c",
    "core.quotePath=false",
    "-c",
    "diff.noprefix=false",
    "-c",
    "diff.mnemonicPrefix=false",
)


def _git_argv(repo: Path, args: Sequence[str]) -> List[str]:
    if args and args[0] == "diff":
        args = ("diff", "--no-ext-diff", "--no-textconv", *args[1:])
    return ["git", "-C", str(repo), *_PLAIN, *args]


def _text(data: Optional[bytes]) -> str:
    """Git's output as it is: line ends kept, and bytes that are not UTF-8
    kept as surrogates, so a patch written back is the patch git made."""

    return (data or b"").decode("utf-8", "surrogateescape")


def shown(text: str) -> str:
    """Text of git's for people and JSON: bytes that are not UTF-8 marked."""

    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


def read_patch(path: Path) -> str:
    return _text(path.read_bytes())


def write_patch(path: Path, patch: str) -> None:
    path.write_bytes(patch.encode("utf-8", "surrogateescape"))


def _git(repo: Path, *args: str, check: bool = True) -> str:
    completed = subprocess.run(_git_argv(repo, args), capture_output=True, check=False)
    if check and completed.returncode != 0:
        raise AnnotationError(
            completed.stderr.decode("utf-8", "replace").strip()
            or f"git {args[0]} exited {completed.returncode}"
        )
    return _text(completed.stdout)


def _git_run(
    repo: Path, *args: str, timeout: Optional[float] = None
) -> "subprocess.CompletedProcess[str]":
    """Run git where nobody can answer a prompt; the caller reads the result."""

    try:
        done = subprocess.run(
            _git_argv(repo, args),
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={**os.environ, **_QUIET},
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise FinishConflict(
            f"git {args[0]} took longer than {int(timeout or 0)} s"
        ) from exc
    return subprocess.CompletedProcess(
        done.args,
        done.returncode,
        done.stdout.decode("utf-8", "replace"),
        done.stderr.decode("utf-8", "replace"),
    )


def _last_line(completed: subprocess.CompletedProcess) -> str:
    lines = [
        line.strip()
        for line in f"{completed.stderr}\n{completed.stdout}".splitlines()
        if line.strip() and not line.strip().startswith("hint:")
    ]
    return lines[-1] if lines else f"exit status {completed.returncode}"


def branch_name(task_id: str) -> str:
    return f"codenib/task-{task_id.lower()}"


# --- Where a change's worktree lives -----------------------------------------


def worktrees_root() -> Path:
    """``CODENIB_TASK_WORKTREES``, else ``~/CodeNib/worktrees``."""

    value = os.environ.get(WORKTREES_ENV, "").strip()
    if value:
        return Path(value).expanduser()
    return Path.home() / "CodeNib" / "worktrees"


def _safe_part(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", part).strip(".") or "repo"


def repo_slug(repo: Path) -> str:
    """``owner/name`` of the GitHub origin, else the checkout's folder name."""

    url = _git(repo, "remote", "get-url", "origin", check=False).strip()
    match = _GITHUB.search(url)
    if match:
        return f"{_safe_part(match.group(1))}/{_safe_part(match.group(2))}"
    return _safe_part(Path(repo).resolve().name)


def task_worktree(repo: Path, task_id: str) -> Path:
    """The folder a local change task works in."""

    return worktrees_root() / repo_slug(repo) / task_id.lower()


def _registered_worktrees(repo: Path) -> List[Path]:
    listed = _git(repo, "worktree", "list", "--porcelain", check=False)
    paths = [
        Path(line[len("worktree ") :])
        for line in listed.splitlines()
        if line.startswith("worktree ")
    ]
    return paths[1:]  # the first is the main checkout


def _same(a: Path, b: Path) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


def in_worktrees_root(path: Path) -> bool:
    root = Path(os.path.realpath(worktrees_root()))
    return Path(os.path.realpath(path)).is_relative_to(root)


def own_worktree(repo: Path, task: Task) -> Optional[Path]:
    """The task's worktree, only if the recorded folder is one made for it.

    Task files live in the repository and may come from someone else's
    machine, so a recorded path is used only when it is where this machine
    puts the task's worktree, or a worktree git has registered under the
    task's name. Nothing else is ever removed or given to an agent.
    """

    if not task.worktree:
        return None
    path = Path(task.worktree)
    if not path.is_absolute() or path.name != task.id.lower():
        return None
    if _same(path, task_worktree(repo, task.id)):
        return path
    if any(_same(path, known) for known in _registered_worktrees(repo)):
        return path
    if task.parked and in_worktrees_root(path):
        # Git forgot it, and the project may have got another name since.
        return path
    return None


def _awake(repo: Path, task: Task, state: Optional[Path]) -> Task:
    """The task with its worktree on disk again, if it was parked. Call it
    before taking ``tasks.lock``: it can take a while."""

    from . import parking

    return parking.look(repo, task.id, state)


def _branch_exists(repo: Path, branch: str) -> bool:
    found = _git_run(repo, "rev-parse", "-q", "--verify", f"refs/heads/{branch}")
    return found.returncode == 0


def _edited_since(worktree: Path, tree: str) -> bool:
    """Whether the checkout's files differ from ``tree`` (``_snapshot_tree``);
    False when that is not known."""

    try:
        return bool(tree) and _snapshot_tree(worktree) != tree
    except AnnotationError:
        log.exception("could not tell what the last turn changed in %s", worktree)
        return False


def _has_changes(worktree: Path, base: str) -> bool:
    """Whether anything was changed there, or git cannot tell."""

    if not worktree.is_dir():
        return False
    head = _git(worktree, "rev-parse", "HEAD", check=False).strip()
    if base and head and head not in (base, _snapshot_parent(worktree, base)):
        return True
    if not base or head == base:
        done = _git_run(worktree, "status", "--porcelain")
        return done.returncode != 0 or bool(done.stdout.strip())
    try:
        return _snapshot_tree(worktree) != _tree_of(worktree, base)
    except AnnotationError:
        return True


# --- Dispatch and the run ------------------------------------------------------


def dispatch(
    repo: Path,
    annotation_ids: Sequence[str],
    *,
    agent: str = "claude-code",
    state: Optional[Path] = None,
    wait: bool = False,
    parent: str = "",
    parent_turn: str = "",
    model: str = "",
    effort: str = "",
    mode: str = "",
    limits: Optional[Dict[str, Any]] = None,
    take: Optional[Dict[str, Any]] = None,
    compares: Optional[Dict[str, Any]] = None,
    base: str = "",
) -> Task:
    """Make one task of these annotations and mark them dispatched.

    With ``parent``, a change that builds on that change: it starts from the
    parent's branch, so it sees and keeps what the parent did; with
    ``parent_turn``, from where that turn of the parent ended.

    With another task queued or running, it is refused, unless ``wait``: then
    it is made ``queued`` all the same, for the caller to run when there is
    room (a local Wiki runs a few at once, each change in its own worktree).

    ``limits`` are what the change may touch and has to pass (see ``limits``).
    ``take`` marks one of several tries at a card, all of which start from the
    commit ``base`` (see ``takes``); ``compares`` one that reads such tries
    against each other, on those same files.
    """

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    ids = list(dict.fromkeys(annotation_ids))
    if not ids:
        raise AnnotationError("select at least one annotation to dispatch")
    with store.lock:
        if not wait and tasks.active() is not None:
            raise AnnotationError("a task is already running; wait for it to finish")
        annotations = [store.get(i) for i in ids]
        for annotation in annotations:
            if annotation.author != "human" or annotation.kind not in (
                "question",
                "change",
                "request",
            ):
                raise AnnotationError(
                    f"{annotation.id} is a {annotation.kind}; only questions and "
                    "change requests are dispatched"
                )
            if annotation.status not in DISPATCHABLE:
                raise AnnotationError(f"{annotation.id} is already {annotation.status}")
        _place_of(repo, annotations)  # refused now rather than once it runs
        # A request may need a change, so it gets a worktree to make one in.
        edits = any(a.kind in ("change", "request") for a in annotations)
        kind = "change" if edits else "question"
        if parent:
            source = tasks.get(parent)
            if source.kind != "change":
                raise AnnotationError("only a change can be forked")
            if parent_turn and not _turn_of(source, parent_turn):
                raise AnnotationError("that change has no such turn to fork from")
            if (
                _git_run(
                    repo,
                    "rev-parse",
                    "-q",
                    "--verify",
                    (
                        _end_ref(parent, parent_turn)
                        if parent_turn
                        else f"refs/heads/{branch_name(parent)}"
                    ),
                ).returncode
                != 0
            ):
                raise AnnotationError("that change's branch is gone; start a new task")
            kind = "change"
        task = tasks.create(
            ids, kind, agent=agent, model=model, effort=effort, mode=mode
        )
        if parent:
            task = tasks.update(task.id, parent=parent, parent_turn=parent_turn)
        if limits:
            task = tasks.update(task.id, limits=limits)
        if take:
            task = tasks.update(task.id, take=take, base=base)
        if compares:
            task = tasks.update(task.id, compares=compares, base=base)
        for annotation in annotations:
            store.update(annotation.id, status="dispatched", task=task.id)
    return task


def _near(annotation: Annotation, task: Task, inputs: Sequence[Annotation]) -> bool:
    """Whether a change request is about what an open change already touches:
    the same page or document, the same file, or (for code) the same folder."""

    on = annotation.on or {}
    page = str(on.get("page") or "")
    path = str(on.get("path") or "")
    if page and any(str((a.on or {}).get("page") or "") == page for a in inputs):
        return True
    if not path:
        return False
    touched = [
        str(item.get("path") if isinstance(item, dict) else item)
        for item in (task.diff or {}).get("files") or []
    ]
    if path in touched:
        return True
    folder = str(Path(path).parent)
    code = Path(path).suffix.lower() not in (".md", ".markdown", ".rst", ".mdx")
    return (
        code
        and folder not in ("", ".")
        and any(str(Path(other).parent) == folder for other in touched)
    )


def route_change(
    repo: Path, annotation_id: str, *, state: Optional[Path] = None
) -> Optional[Task]:
    """The open change a new change request belongs with, if any.

    Related requests go to one agent session in one worktree: no second
    worktree to make, and no two branches editing the same lines to merge.
    Only a change that finished and waits for review, whose worktree and
    agent session are still there, nothing of it applied and no pull request
    opened, takes another request; the most recent near one wins.
    """

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    annotation = store.get(annotation_id)
    if annotation.kind != "change" or annotation.author != "human":
        return None
    if annotation.status not in DISPATCHABLE:
        return None
    for task in reversed(tasks.list()):
        if task.kind != "change" or task.status != "needs_review":
            continue
        if not task.session or task.pull_request or (task.diff or {}).get("accepted"):
            continue
        worktree = own_worktree(repo, task)
        if worktree is None or not (task.parked or worktree.is_dir()):
            continue
        inputs = []
        for input_id in task.inputs:
            try:
                inputs.append(store.get(input_id))
            except AnnotationError:
                continue
        if {str((a.on or {}).get("at") or "") for a in [annotation, *inputs]} != {
            str((annotation.on or {}).get("at") or "")
        }:
            continue  # asked in another worktree or branch
        if _near(annotation, task, inputs):
            return task
    return None


def attach_change(
    repo: Path, task_id: str, annotation_id: str, *, state: Optional[Path] = None
) -> str:
    """Add a change request to an open change; the message for its agent."""

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    annotation = store.get(annotation_id)
    with store.lock:
        task = tasks.get(task_id)
        tasks.update(task.id, inputs=[*task.inputs, annotation.id])
        store.update(annotation.id, status="dispatched", task=task.id)
    on = annotation.on or {}
    where = str(on.get("section") or on.get("path") or on.get("page") or "")
    quote = str(on.get("quote") or "").strip()
    # The request comes first: its first line becomes the commit subject.
    lines = [annotation.text.strip()]
    if where:
        lines.append(f"(A further change request, on {where}.)")
    if quote:
        lines.append("> " + quote[:600].replace("\n", "\n> "))
    return "\n\n".join(lines)


def detach_change(
    repo: Path, task_id: str, annotation_id: str, *, state: Optional[Path] = None
) -> None:
    """Undo ``attach_change``: the request waits to be sent on its own."""

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    with store.lock:
        task = tasks.get(task_id)
        tasks.update(task.id, inputs=[i for i in task.inputs if i != annotation_id])
        store.update(annotation_id, status="draft", task="")


def _match_results(
    structured: Optional[Dict[str, Any]], inputs: Sequence[Annotation]
) -> Dict[str, Dict[str, Any]]:
    """Results by annotation id; an id the agent mangled is matched by content."""

    items = (structured or {}).get("results")
    if not isinstance(items, list):
        return {}
    wanted = {a.id for a in inputs}
    matched: Dict[str, Dict[str, Any]] = {}
    loose: List[Dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict) or not str(item.get("answer") or "").strip():
            continue
        key = str(item.get("annotation") or "").strip().upper()
        hit = key if key in wanted else next((i for i in wanted if i in key), None)
        if hit and hit not in matched:
            matched[hit] = item
        else:
            loose.append(item)
    # One input and one unmatched answer: the agent answered it under a bad id.
    rest = [a.id for a in inputs if a.id not in matched]
    if len(rest) == 1 and len(loose) == 1:
        matched[rest[0]] = loose[0]
    return matched


def _match_all(
    run: AgentRun, inputs: Sequence[Annotation]
) -> Dict[str, Dict[str, Any]]:
    """The results of a run by annotation id. What it answered before a last
    message came in stays part of the answer."""

    found: Dict[str, Dict[str, Any]] = {}
    for structured in (*run.earlier, run.structured):
        for key, item in _match_results(structured, inputs).items():
            was = found.get(key)
            if was is None or was["answer"] == item["answer"]:
                found[key] = item
                continue
            files = [*(was.get("files") or []), *(item.get("files") or [])]
            answer = f"{was['answer']}\n\n{item['answer']}"
            found[key] = {**item, "answer": answer, "files": files}
    return found


def _existing_files(root: Path, files: Any) -> List[Dict[str, Any]]:
    kept = []
    for item in files if isinstance(files, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            continue
        path = re.sub(r":\d+(-\d+)?$", "", item["path"].strip())
        prefix = str(root).rstrip("/") + "/"
        if path.startswith(prefix):
            path = path[len(prefix) :]
        while path.startswith("./"):
            path = path[2:]
        relative = Path(path)
        if (
            not path
            or relative.is_absolute()
            or ".." in relative.parts
            or not (root / relative).is_file()
        ):
            continue
        entry: Dict[str, Any] = {"path": path}
        for key in ("start_line", "end_line"):
            value = item.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                entry[key] = value
        kept.append(entry)
    return kept


def _diff(worktree: Path, base: str) -> Dict[str, Any]:
    _git(worktree, "add", "-A", "--", ".", *_EXCLUDE)
    patch = _git(worktree, "diff", "--cached", "--binary", base, "--", ".", *_EXCLUDE)
    if not patch.strip():
        return {}
    files = []
    stat = _git(
        worktree, "diff", "--cached", "--numstat", "-z", base, "--", ".", *_EXCLUDE
    )
    fields = iter(stat.split("\0"))
    for field in fields:
        if not field:
            continue
        added, deleted, path = (field.split("\t", 2) + ["", "", ""])[:3]
        if not path:  # a rename: its old and new names come next
            next(fields, "")
            path = next(fields, "")
        files.append(
            {
                "path": shown(path),
                "added": int(added) if added.isdigit() else 0,
                "deleted": int(deleted) if deleted.isdigit() else 0,
            }
        )
    return {"patch": patch, "files": files, "ranges": changed_ranges(patch)}


def _change(repo: Path, worktree: Path, base: str, run_dir: Path) -> Dict[str, Any]:
    """``_diff``, and what the agent did where git does not look: ignored
    files and submodules (``workspace.outside_patch``). A submodule that cannot
    be read ends it: the change would look whole without those edits."""

    workspace.unnest(worktree, run_dir)
    found = _diff(worktree, base)
    pulled = _brought_in(worktree, base) if found else {}
    if pulled:
        found["pulled"] = pulled
    try:
        outside = workspace.outside_patch(repo, worktree, run_dir)
    except workspace.SubmoduleUnread:
        raise
    except Exception:  # noqa: BLE001 - the change itself is still there
        log.exception("could not read the ignored files of %s", worktree)
        outside = ""
    path = run_dir / OUTSIDE_PATCH
    if not outside:
        path.unlink(missing_ok=True)
        return found
    write_patch(path, outside)
    found = found or {"patch": "", "files": [], "ranges": {}}
    found["patch"] += outside
    found["files"] += workspace.files_of(outside)
    return found


#: In the run's folder: where the agent left git when its turn ended.
LEFT_FILE = "left.json"


def _index_of(worktree: Path) -> Dict[str, str]:
    """What is staged now, before CodeNib stages everything to read the change."""

    head = _git(worktree, "rev-parse", "HEAD", check=False).strip()
    # An index with conflicts has no tree.
    return {"head": head, "index": _git(worktree, "write-tree", check=False).strip()}


def _left(worktree: Path, left: Dict[str, str]) -> Dict[str, str]:
    """``left`` as the turn ends: a commit made since has what was staged."""

    head = _git(worktree, "rev-parse", "HEAD").strip()
    return left if left.get("head") == head else {"head": head, "index": ""}


def _leave(worktree: Path, task_id: str, run_dir: Path, left: Dict[str, str]) -> None:
    """End a turn: note where the agent had git, now that its work is
    committed on the task's branch for review (see ``_resume``)."""

    left = {**left, "done": _git(worktree, "rev-parse", "HEAD").strip()}
    (run_dir / LEFT_FILE).write_text(json.dumps(left), encoding="utf-8")
    _git(worktree, "update-ref", "-d", _turn_ref(task_id), check=False)


def _resume(
    repo: Path, tasks: TaskStore, task: Task, worktree: Path, run_dir: Path
) -> bool:
    """Give the agent git as it left it, for its next turn.

    CodeNib commits a turn's work for review. In a terminal that work would
    still be uncommitted, and "commit that" means it: so the branch goes back
    to the agent's own last commit and the files stay. False when others
    already build on the branch, which then keeps its commits.
    """

    ref = _turn_ref(task.id)
    if _git_run(worktree, "rev-parse", "-q", "--verify", ref).returncode == 0:
        return True  # the last turn was cut off, and git is as it was then
    try:
        left = json.loads((run_dir / LEFT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return not task.diff
    head = _git(worktree, "rev-parse", "HEAD").strip()
    if (
        head != left.get("done")
        or not _SHA.match(str(left.get("head") or ""))
        or task.pull_request
        or any(other.parent == task.id for other in tasks.list())
    ):
        return False
    _git(worktree, "update-ref", ref, head)
    _git(worktree, "update-ref", "HEAD", left["head"])
    index = str(left.get("index") or "")
    if not index or _git_run(worktree, "read-tree", index).returncode != 0:
        _git(worktree, "read-tree", "HEAD")
    # Read the files' times into the index, or every one looks edited.
    _git_run(worktree, "update-index", "-q", "--refresh")
    return True


def _end_ref(task_id: str, message: str = "") -> str:
    """Keeps the commit a turn ended in, once later turns replace it."""

    return f"refs/codenib/ends/{task_id.lower()}/{message}".rstrip("/")


def _ended_turn(
    task: Task, worktree: Path, run: AgentRun, session: str, events: EventLog
) -> List[Dict[str, Any]]:
    """The task's turns with the one that just ended, for a fork to start
    there. Only a turn whose last message Claude Code saved is one."""

    message = run.message
    if not session or not re.fullmatch(r"[0-9A-Fa-f-]{36}", message or ""):
        return task.turns
    head = _git(worktree, "rev-parse", "HEAD").strip()
    _git(worktree, "update-ref", _end_ref(task.id, message), head)
    turn = {
        "seq": events.last(),
        "message": message,
        "session": session,
        "commit": head,
    }
    return [*(t for t in task.turns if t.get("message") != message), turn]


def _turn_ref(task_id: str) -> str:
    return f"refs/codenib/turns/{task_id.lower()}"


def _settle(
    worktree: Path, task_id: str, base: str, own: bool = True
) -> List[Dict[str, str]]:
    """Put the worktree on the task's branch, on top of the commit the change
    starts from, with its files and index as they are.

    An agent may have made a branch, and one that starts from edits not
    committed yet works on the commit before them. Returns the commits the
    agent made itself, oldest first; the last is kept alive by a ref. Without
    ``own`` the branch has CodeNib's commits too, and none is reported.
    """

    branch = f"refs/heads/{branch_name(task_id)}"
    head = _git(worktree, "rev-parse", "HEAD").strip()
    if _git(worktree, "symbolic-ref", "-q", "HEAD", check=False).strip() != branch:
        _git(worktree, "update-ref", branch, head)
        _git(worktree, "symbolic-ref", "HEAD", branch)
    start = _snapshot_parent(worktree, base) or base
    made: List[Dict[str, str]] = []
    if own and head not in (start, base) and _is_ancestor(worktree, start, head):
        for line in _git(
            worktree, "log", "--reverse", "--format=%H %s", f"{start}..{head}"
        ).splitlines():
            commit, _, subject = line.partition(" ")
            made.append({"commit": commit, "subject": shown(subject)})
        _git(worktree, "update-ref", _tip_ref(task_id), head)
    if not _is_ancestor(worktree, base, head):
        _git(worktree, "reset", "-q", "--soft", base)
    return made


#: What a worktree's log of HEAD says of a commit made in it, as opposed to
#: one it was moved to by a pull, a merge or a rebase.
_MADE_HERE = re.compile(
    r"commit\b|cherry-pick\b|revert\b|am\b|.*Merge made|"
    # Its own commits again, on top of what a rebase or a pull brought.
    r"(rebase|pull)\b.*\((pick|reword|edit|squash|fixup|continue)\)"
)


def brought_in(
    worktree: Path, base: str, env: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """What the agent pulled or merged in rather than wrote: other people's
    ``commits``, and the ``paths`` that are just as those commits left them.
    ``{}`` when it brought in none.

    The change still holds these files, so merging it brings them along; but
    they are not the agent's work to review or to test. ``env`` names an index
    that has the worktree's files; else what is staged is read.
    """

    head = _git(worktree, "rev-parse", "HEAD").strip()
    start = _snapshot_parent(worktree, base) or base
    if head in (start, base) or not _is_ancestor(worktree, start, head):
        return {}
    log_of_head = _git(
        worktree, "reflog", "show", "--format=%H %gs", "HEAD", check=False
    ).splitlines()
    if not log_of_head:
        return {}
    made = {
        line.split(" ", 1)[0]
        for line in log_of_head
        if _MADE_HERE.match(line.partition(" ")[2])
    }
    # A fork's worktree begins with its parent's commits, and one merged back
    # brings its own: a task's work, on no branch but the tasks'.
    begun = log_of_head[-1].split(" ", 1)[0]
    listed = ("rev-list", "--topo-order", head, f"^{start}", f"^{begun}")
    since = _git(worktree, *listed).split()
    tasks_only = set(
        _git(
            worktree,
            *listed,
            "--not",
            "--remotes",
            f"--exclude={branch_name('*')}",
            "--branches",
        ).split()
    )
    commits = [c for c in since if c not in made and c not in tasks_only]
    if not commits:
        return {}
    # What a merge of them alone would have given: a file that is still so
    # has nothing of the agent's in it.
    merged = _git_run(worktree, "merge-tree", "--write-tree", base, commits[0])
    tree = (
        merged.stdout.split("\n", 1)[0].strip() if merged.returncode in (0, 1) else ""
    )
    tree = tree if _SHA.match(tree) else commits[0]
    only = ("--", ".", *_EXCLUDE)

    def names(against: str) -> set:
        done = subprocess.run(
            _git_argv(
                worktree,
                ("diff", "--cached", "--no-renames", "--name-only", "-z", against)
                + only,
            ),
            capture_output=True,
            check=True,
            stdin=subprocess.DEVNULL,
            env=env or {**os.environ, **_QUIET},
            timeout=30,
        )
        return {shown(p) for p in _text(done.stdout).split("\0") if p}

    return {"commits": commits[:500], "paths": sorted(names(base) - names(tree))}


def _brought_in(
    worktree: Path, base: str, env: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    try:
        return brought_in(worktree, base, env)
    except Exception:  # noqa: BLE001 - the change then shows whole
        log.exception("could not tell pulled commits apart in %s", worktree)
        return {}


def _is_ancestor(repo: Path, old: str, new: str) -> bool:
    return _git_run(repo, "merge-base", "--is-ancestor", old, new).returncode == 0


def _tip_ref(task_id: str) -> str:
    return f"refs/codenib/tips/{task_id.lower()}"


#: What an agent writes in its worktree for CodeNib to commit with: the message
#: for what is not committed yet (a follow-up's commit takes the place of the one
#: before, see ``_resume``), and the title and description of its pull request.
COMMIT_FILE = Path(".codenib") / "commit.md"
PULL_FILE = Path(".codenib") / "pull_request.md"
_MAX_WORDS = 30_000
_MAX_TITLE = 200


def _take_words(worktree: Path, file: Path) -> str:
    """What the agent wrote in ``file``, which is taken away; "" if nothing."""

    path = worktree / file
    try:
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            return ""
        with path.open(encoding="utf-8", errors="replace") as opened:
            text = opened.read(_MAX_WORDS)
        path.unlink()
    except OSError:
        log.exception("could not read %s", path)
        return ""
    return text.replace("\0", "").strip()


def _names_files(paths: Sequence[str]) -> str:
    """A subject for a change its agent did not describe: the files in it."""

    names = [" ".join(shown(Path(path).name).split()) for path in paths]
    if not names:
        return "Change files"
    more = len(names) - 1
    rest = f" and {more} more file{'s' if more > 1 else ''}" if more else ""
    return f"Change {names[0]}{rest}"


def _changed_names(where: Path, *what: str) -> List[str]:
    found = _git(where, "diff", "--name-only", "-z", *what, "--", ".", *_EXCLUDE)
    return [path for path in found.split("\0") if path]


def _commit_turn(tasks: TaskStore, task_id: str, worktree: Path, note: str) -> None:
    """Commit what a turn left staged, in its agent's words, and keep what it
    says of the whole change. The person's request is never the message: it says
    what they asked, not what was done."""

    message = _take_words(worktree, COMMIT_FILE)
    title, _, body = _take_words(worktree, PULL_FILE).partition("\n")
    title = " ".join(title.lstrip("# ").split())
    if not title and message and not tasks.get(task_id).change_title:
        title = " ".join(message.splitlines()[0].split())
    if title:
        tasks.update(task_id, change_title=title[:_MAX_TITLE])
    if body.strip():
        tasks.update(task_id, change_body=body.strip())
    message = message or _names_files(_changed_names(worktree, "--cached"))
    _commit_staged(worktree, f"{message}\n\n{note}")


def _pull_title(repo: Path, task: Task, base: str, tip: str) -> str:
    """What the change's pull request is called."""

    commits = task.diff.get("commits") or []
    named = task.title if task.title != task.auto_title else ""
    title = (
        named
        or task.change_title
        or (str(commits[0].get("subject") or "") if commits else "")
        or _names_files(_changed_names(repo, f"{base}...{tip}"))
    )
    return title[:_MAX_TITLE]


def _commit_staged(worktree: Path, message: str = "") -> bool:
    """Commit what is staged on the task's branch, named by its files without
    a ``message``; False when nothing is."""

    if _git_run(worktree, "diff", "--cached", "--quiet").returncode == 0:
        return False
    message = message or _names_files(_changed_names(worktree, "--cached"))
    _git(worktree, *_IDENTITY, "commit", "-q", "--no-verify", "-m", message)
    return True


def _commit_all(worktree: Path, message: str = "") -> bool:
    """Commit everything in the worktree, the person's own edits included."""

    _git(worktree, "add", "-A", "--", ".", *_EXCLUDE)
    return _commit_staged(worktree, message)


def changed_ranges(patch: str) -> Dict[str, List[Tuple[int, int]]]:
    """The lines each file's change touches, numbered as in the base commit.

    Only changed lines count, not the context around them. A removed line is
    itself; an inserted line touches the two lines it falls between.
    """

    marks: Dict[str, List[int]] = {}
    path = ""
    header = False
    replacing = False
    old = 0
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            header, path = True, ""
        elif header and line.startswith("--- "):
            name = line[4:].strip()
            path = name[2:] if name.startswith("a/") else ""
        elif header and line.startswith("+++ "):
            name = line[4:].strip()
            if not path and name.startswith("b/"):
                path = name[2:]
        elif path and (match := _HUNK.match(line)):
            header, replacing = False, False
            old = int(match.group(1))
            if match.group(2) == "0":
                old += 1  # an insertion at the top: the hunk names the line before
        elif path and not header:
            if line.startswith("+"):
                # Lines added right after removed ones replace them; only a
                # pure insertion touches its neighbours.
                if not replacing:
                    marks.setdefault(path, []).extend({max(old - 1, 1), max(old, 1)})
            elif line.startswith("-"):
                marks.setdefault(path, []).append(old)
                old += 1
                replacing = True
            elif line.startswith(" "):
                old += 1
                replacing = False
    ranges: Dict[str, List[Tuple[int, int]]] = {}
    for name, lines in marks.items():
        spans: List[Tuple[int, int]] = []
        for number in sorted(set(lines)):
            if spans and number <= spans[-1][1] + 1:
                spans[-1] = (spans[-1][0], number)
            else:
                spans.append((number, number))
        ranges[name] = spans
    return ranges


#: Git's list of worktrees is changed by one task at a time: a ``prune`` would
#: take away the entry of a worktree another task is just adding.
_WORKTREES = threading.RLock()


def _remove_worktree(repo: Path, worktree: Path, shared: bool = False) -> None:
    previews.stop(worktree)
    with _WORKTREES:
        if shared:
            # A private clone: the shared checkout knows nothing about it.
            shutil.rmtree(worktree, ignore_errors=True)
            return
        if worktree.exists():
            _git(repo, "worktree", "remove", "--force", str(worktree), check=False)
            shutil.rmtree(worktree, ignore_errors=True)
        _git(repo, "worktree", "prune", check=False)


def _clear_away(
    repo: Path, tasks: TaskStore, task_id: str, worktree: Path
) -> Dict[str, Any]:
    """Remove the worktree and branch of a run that changed nothing; the fields
    of the task that change with it.

    The task has no worktree from before the first file goes: whoever reads its
    change meanwhile (``review``) would take the missing files for deleted ones.
    """

    tasks.update(task_id, worktree="")
    _remove_worktree(repo, worktree)
    _drop_branch(repo, task_id, False)
    return {"worktree": "", "branch": ""}


def _parent_worktree(repo: Path, tasks: TaskStore, task: Task) -> List[Path]:
    """The worktree a fork came from, when it is there."""

    try:
        found = own_worktree(repo, tasks.get(task.parent)) if task.parent else None
    except AnnotationError:
        found = None
    return [found] if found is not None and found.is_dir() else []


def _follow(checkout: Path, worktree: Path) -> None:
    """Let a plain ``git pull`` in the task's worktree bring what it brings in
    the checkout. A push still refuses to go to that branch, whose name is
    another: with settings that would let it, nothing is followed."""

    how = _git(checkout, "config", "push.default", check=False).strip()
    if how in ("upstream", "tracking"):
        return
    upstream = _git(
        checkout,
        "rev-parse",
        "--abbrev-ref",
        "--symbolic-full-name",
        "@{upstream}",
        check=False,
    ).strip()
    if upstream:
        _git(worktree, "branch", "-q", f"--set-upstream-to={upstream}", check=False)


def _checked_out(worktree: Path) -> None:
    """Run the hook a project may set up its worktrees in. Git runs it for a
    new one, but not with ``--no-checkout``."""

    head = _git(worktree, "rev-parse", "HEAD").strip()
    told = ("post-checkout", "--", "0" * len(head), head, "1")
    _git_run(worktree, "hook", "run", "--ignore-missing", *told)


def _make_workspace(
    repo: Path,
    worktree: Path,
    base: str,
    task_id: str,
    shared: bool,
    edits_of: Optional[Path] = None,
    near: Sequence[Path] = (),
    staged: str = "",
) -> None:
    """A worktree at ``base`` on the task's branch. With ``edits_of``, a
    checkout whose edits ``base`` records, they are left uncommitted in it.
    Files that ``near`` worktrees have too share their disk space."""

    with _WORKTREES:
        parent = _snapshot_parent(repo, base) if edits_of and not shared else ""
        _remove_worktree(repo, worktree, shared)
        worktree.parent.mkdir(parents=True, exist_ok=True)
        if shared:
            # Borrow the checkout's objects, write nothing into it.
            _git(
                worktree.parent,
                "clone",
                "-q",
                "--shared",
                "--no-checkout",
                str(repo),
                str(worktree),
            )
            _git(worktree, "checkout", "-q", "--detach", base)
            return
        clones = sharing.can_clone(repo, worktree.parent)
        _git(
            repo,
            "worktree",
            "add",
            "-q",
            *(["--no-checkout"] if clones else []),
            "-b",
            branch_name(task_id),
            str(worktree),
            parent or base,
        )
        if clones:
            sharing.lay_out([*near, edits_of or repo], worktree)
            _checked_out(worktree)
        _follow(edits_of or repo, worktree)
    if parent and edits_of:
        workspace.show_edits(edits_of, worktree, base, staged)


def _drop_branch(repo: Path, task_id: str, shared: bool) -> None:
    if not shared:
        _git(repo, "update-ref", "-d", _tip_ref(task_id), check=False)
        _git(repo, "update-ref", "-d", _turn_ref(task_id), check=False)
        ends = _git_run(repo, "for-each-ref", "--format=%(refname)", _end_ref(task_id))
        for ref in ends.stdout.split() if ends.returncode == 0 else []:
            _git(repo, "update-ref", "-d", ref, check=False)
        _git(repo, "branch", "-D", branch_name(task_id), check=False)


def task_title(texts: Sequence[str], task_id: str) -> str:
    """A commit subject from the first request: its first line, shortened."""

    for text in texts:
        text = pictures.without(str(text))
        line = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        line = " ".join(line.split())
        if line:
            return line if len(line) <= 72 else line[:71].rstrip() + "…"
    return f"CodeNib task {task_id}"


def _title(repo: Path, task: Task, state: Optional[Path]) -> str:
    if task.away.get("words"):  # what it is for here, not where it began
        return task_title([task.away["words"]], task.id)
    store = AnnotationStore(repo, state)
    texts = []
    for annotation_id in task.inputs:
        try:
            texts.append(store.get(annotation_id).text)
        except AnnotationError:
            continue
    return task_title(texts, task.id)


def _takes_sessions(agent: Any) -> bool:
    try:
        parameters = inspect.signature(agent.run).parameters
    except (TypeError, ValueError):
        return False
    return "on_event" in parameters and "session" in parameters


def _runs_commands(agent: Any) -> bool:
    """Claude Code runs a message that starts with ``/name`` as a command."""

    from .agents import ClaudeCode

    return isinstance(agent, ClaudeCode)


def _run_agent(
    agent: Agent,
    prompt: str,
    *,
    session: Optional[str],
    on_event: Optional[OnEvent],
    **kwargs: Any,
) -> AgentRun:
    """Run the agent; sessions and events only for an agent that takes them."""

    with _measuring(agent, on_event, kwargs):
        if on_event is not None and _takes_sessions(agent):
            return agent.run(  # type: ignore[call-arg]
                prompt, session=session, on_event=on_event, **kwargs
            )
        return agent.run(prompt, **kwargs)


def _measuring(
    agent: Agent, emit: Optional[OnEvent], kwargs: Dict[str, Any]
) -> ContextManager[Any]:
    """While an agent works on a change on the person's own machine, it can
    have kernels measured there: it is told how where there are some, and what
    it asks is answered."""

    if (
        not isinstance(emit, _Emitter)
        or emit.tasks.state is not None
        or not kwargs.get("edit")
        or getattr(agent, "plan", False)
        or getattr(agent, "runs_app", False)
    ):
        return nullcontext()
    kwargs["system"] += tuning.hint(kwargs["cwd"])
    return tuning.Listener(emit.tasks, emit.task_id, kwargs["cwd"])


def own_system(agent: Agent) -> str:
    """The instructions of a turn that ends in words, not in a result."""

    from .agents import ClaudeCode

    if not getattr(agent, "trusted", False):
        return SYSTEM_PROMPT
    if getattr(agent, "runs_app", False):
        return home.SYSTEM_PROMPT
    if not isinstance(agent, ClaudeCode):
        return OWN_SYSTEM_PROMPT  # the picture is shown by Claude Code's tool
    return OWN_SYSTEM_PROMPT + page_tool()


def _checkout_of(repo: Path, task: Task, state: Optional[Path]) -> Path:
    """The person's checkout a change was asked in."""

    try:
        return resolve(repo, _asked_at(_inputs(repo, task, state))).folder or repo
    except (AnnotationError, PlaceError):
        return repo


def _describe(event: Dict[str, Any], label: str) -> str:
    kind = event.get("kind")
    if kind == "read":
        if event.get("path") and not event.get("text"):
            return f"{label} is reading {event['path']}"
        return f"{label} is searching the code"
    if kind == "edit":
        return f"{label} is editing {event.get('path')}"
    if kind == "run" and str(event.get("command") or "").startswith(HANDED):
        return f"{label} started a {str(event['command'])[:80]}"
    if kind == "run":
        return f"{label} ran {str(event.get('command') or '')[:80]}"
    if kind == "wait":
        return str(event.get("text") or "")
    if kind == "text":
        first = str(event.get("text") or "").strip().splitlines()[:1]
        return f"{label}: {first[0][:100]}" if first else ""
    return ""


def _is_plan(event: Dict[str, Any]) -> bool:
    return event.get("kind") == "text" and str(event.get("text") or "").startswith(
        PLAN_PREFIX
    )


#: Ids kept of messages an agent heard while it worked.
MAX_HEARD = 100
#: Subagents of one run kept on its task; its log has them all.
MAX_SUBAGENTS = 50
#: How the command of a step that hands work on starts.
HANDED = (SUBAGENT, WORKFLOW)


#: Files larger than this are named, not compared, when an agent edits them.
MAX_SHOWN_FILE = 1_000_000


class _Emitter:
    """Appends each event to the log and keeps ``progress`` on the latest one.

    The newest ``text`` event is held until the next event: an agent's last
    words are usually its answer, which the ``result`` event then carries,
    so the same paragraph is not shown twice.
    """

    def __init__(
        self,
        tasks: TaskStore,
        task_id: str,
        events: EventLog,
        roots: Sequence[Path],
        label: str,
    ):
        self.tasks, self.task_id, self.events = tasks, task_id, events
        self.roots, self.label = list(roots), label
        self.held: Optional[Dict[str, Any]] = None
        self.last = 0.0
        #: Whether the task's state still tells of a lost connection.
        self.away = False
        #: The subagents this run started; see ``Task.subagents``.
        self.subagents: List[Dict[str, Any]] = []
        #: The workflow each of a workflow's agents at work is one of.
        self._flow_of: Dict[str, Dict[str, Any]] = {}
        #: The tree the turn starts from, and each edited file as last seen:
        #: what an edit did, for an agent that only names the file (Codex).
        self.tree = ""
        self._seen: Dict[str, str] = {}
        #: Tool calls that wrote a message to another thread: shown as that.
        self._writing: Set[str] = set()
        #: What the log shows for the mark of a comment, "" for no mark at all.
        self._named: Dict[str, str] = {}
        self.drop_asks()  # of a run cut off with the service

    def drop_asks(self) -> None:
        """Nobody waits any more for what a run that is over asked."""

        with self.tasks.lock:
            asking = self.tasks.get(self.task_id).asking
            if asking:
                self.tasks.update(self.task_id, asking=[])
        for ident in asking:
            self.events.append("asked", call=ident, text="withdrawn")

    def _write(self, event: Dict[str, Any]) -> None:
        if self._is_letter(event):
            self._send()
            return
        # In the log first, so its words are never in neither place.
        if event.get("kind") == "edit" and not event.get("call") and self.tree:
            event = {**event, "diff": self._edited(str(event.get("path") or ""))}
        self._append(event)
        set_saying(self.task_id, "")
        self._send()

    def _is_letter(self, event: Dict[str, Any]) -> bool:
        """Whether a step only writes a message to another thread, or the
        words CodeNib commits with."""

        call = str(event.get("call") or "")
        if event.get("kind") == "edit":
            path = str(event.get("path") or "")
            words = (str(COMMIT_FILE), str(PULL_FILE))
            if path.startswith(f"{letters.SEND}/") or path in words:
                self._writing.add(call)
                return True
        return bool(call) and event.get("kind") == "out" and call in self._writing

    def _send(self) -> None:
        """Deliver what the agent wrote to other threads."""

        if self.tasks.state is not None:
            return
        try:
            for event in letters.collect(self.tasks.repo, self.task_id, self.roots[0]):
                self._append(event)
        except Exception:  # noqa: BLE001 - the task goes on
            log.exception("could not send a message of task %s", self.task_id)

    def _append(self, event: Dict[str, Any]) -> None:
        kept = None
        if event.get("kind") == "image":
            if self.tasks.state is not None:  # a visitor's: nothing shows it
                return
            folder = self.events.path.parent / pictures.FOLDER
            kept = pictures.save(folder, str(event.get("image") or ""))
            # One the person sent already stands in their message.
            if kept is None or Path(str(event.get("path") or "")).name == kept.name:
                return
        if event.get("exit") and any(map(is_stopping, self.roots[:1])):
            event = {**event, "exit": None}
        self._handed(event)  # first: the step is what a reader waits for
        self.events.append(
            str(event.get("kind")),
            path=event.get("path"),
            command=event.get("command"),
            text=event.get("text"),
            call=event.get("call"),
            output=event.get("output"),
            diff=event.get("diff"),
            exit=event.get("exit"),
            picture=kept.name if kept else None,
            thread=event.get("thread"),
            name=event.get("name"),
            within=event.get("within"),
            phase=event.get("phase"),
        )
        if event.get("kind") == "letter" and event.get("call"):
            letters.given(self.tasks.repo, self.task_id, [str(event["call"])])
        if event.get("kind") == "you" and event.get("comments"):
            # Before it counts as heard, or they would seem unsent for a moment.
            store = AnnotationStore(self.tasks.repo, self.tasks.state)
            comments.reached(store, self.task_id, event["comments"])
        if event.get("kind") == "you" and event.get("call"):
            heard = self.tasks.get(self.task_id).heard
            self.tasks.update(
                self.task_id, heard=[*heard, str(event["call"])][-MAX_HEARD:]
            )
            if self.tasks.state is None:
                letters.person_spoke(self.tasks.repo, self.task_id)

        if event.get("kind") in ("ask", "asked"):
            ident = str(event.get("call") or "")
            with self.tasks.lock:
                asking = self.tasks.get(self.task_id).asking
                asking = [each for each in asking if each != ident]
                if event["kind"] == "ask":
                    asking.append(ident)
                self.tasks.update(self.task_id, asking=asking)

    def _handed(self, event: Dict[str, Any]) -> None:
        """Keep the task's list of the subagents its run started."""

        call, command = str(event.get("call") or ""), str(event.get("command") or "")
        if not call:
            return
        flow = self._flow_of.get(call)
        if event.get("kind") == "run" and command.startswith(HANDED):
            within = str(event.get("within") or "")
            flow = next(
                (s for s in self.subagents if s["call"] == within and "agents" in s),
                None,
            )
            started = {
                "call": call,
                "name": command.partition(": ")[2][:200],
                "at": utc_now(),
            }
            if command.startswith(WORKFLOW):
                started.update(agents=0, over=0)
            if event.get("within"):
                started["within"] = str(event["within"])
            if flow is not None:
                # A workflow may start dozens: it says how many it did.
                self._flow_of[call] = flow
                flow["agents"] += 1
            else:
                self.subagents = [*self.subagents, started][-MAX_SUBAGENTS:]
        elif event.get("kind") == "out" and flow is not None:
            flow["over"] += 1
            del self._flow_of[call]
        elif event.get("kind") == "out":
            of = next((s for s in self.subagents if s["call"] == call), None)
            if of is None:
                return
            of.update(ended=utc_now(), failed=bool(event.get("exit")))
        else:
            return
        self.tasks.update(self.task_id, subagents=self.subagents)

    def _edited(self, path: str) -> str:
        """The hunks between a file as last seen and as it is now."""

        root = self.roots[0]
        before = self._seen.get(path)
        if before is None:
            done = _git_run(root, "show", f"{self.tree}:{path}")
            before = done.stdout if done.returncode == 0 else ""
        try:
            file = root / path
            if file.is_symlink() or file.stat().st_size > MAX_SHOWN_FILE:
                return ""
            now = file.read_bytes().decode("utf-8", "surrogateescape")
        except OSError:  # deleted
            now = ""
        self._seen[path] = now
        if "\0" in now or "\0" in before or len(before) > MAX_SHOWN_FILE:
            return ""
        lines = difflib.unified_diff(
            before.splitlines(), now.splitlines(), lineterm="", n=3
        )
        return shown("\n".join(list(lines)[2:]))

    def drop(self, text: str) -> None:
        """Forget the held words if they are these: not meant for the person."""

        held = self.held
        if held is not None and str(held.get("text") or "").strip() == text.strip():
            self.held = None

    def flush(self) -> None:
        held, self.held = self.held, None
        if held is not None:
            self._write(held)

    def end(self) -> None:
        self.flush()
        set_saying(self.task_id, "")
        set_doing(self.task_id, None)
        self._send()
        self.drop_asks()

    def __call__(self, event: Dict[str, Any]) -> None:
        event = relativize(event, self.roots)
        if event.get("kind") == "doing":
            set_doing(self.task_id, event)
            if self.away and event.get("what") not in ("", "retrying", "waiting"):
                # It has its connection back, before its next step says so.
                self.away = False
                self.tasks.update(self.task_id, progress=f"{self.label} is working")
            return
        if event.get("kind") in ("text", "result", "saying") and event.get("text"):
            event = {**event, "text": self._readable(event)}
        if event.get("kind") == "saying":
            self.flush()
            set_saying(self.task_id, str(event.get("text") or ""))
            return
        if event.get("within"):
            # A subagent's step does not end what the agent itself is saying.
            self._append(event)
            self._tell(event)
            return
        if event.get("kind") == "result" and self.held is not None:
            if (
                str(self.held.get("text") or "").strip()
                == str(event.get("text") or "").strip()
            ):
                self.held = None
        if _is_plan(event) and self.held is not None and _is_plan(self.held):
            # Back-to-back updates of the to-do list (one per item created
            # or ticked) show as the latest list only.
            self.held = None
        self.flush()
        if event.get("kind") == "text":
            self.held = event
        else:
            self._write(event)
        self._tell(event)

    def _readable(self, event: Dict[str, Any]) -> str:
        """An event's words, with the place of a comment for its mark."""

        text = str(event["text"])
        new = set(comments.marks_in(text)) - set(self._named)
        if new:
            store = AnnotationStore(self.tasks.repo, self.tasks.state)
            found = comments.names(comments.of_task(store, self.task_id))
            self._named.update({key: found.get(key, "") for key in new})
        named = {key: name for key, name in self._named.items() if name}
        return comments.readable(text, named, unfinished=event["kind"] == "saying")

    def _tell(self, event: Dict[str, Any]) -> None:
        now = time.monotonic()
        progress = _describe(event, self.label)
        if progress and (event.get("kind") == "wait" or now - self.last >= 0.25):
            self.last = now
            self.away = event.get("kind") == "wait"
            self.tasks.update(self.task_id, progress=progress)


def _emitter(
    tasks: TaskStore,
    task_id: str,
    events: Optional[EventLog],
    roots: Sequence[Path],
    label: str,
) -> Optional[_Emitter]:
    return None if events is None else _Emitter(tasks, task_id, events, roots, label)


def _say_given(emit: Optional[_Emitter], given: context.Given) -> None:
    """Show the person what went to the agent along with their request."""

    if emit is None or not given.said:
        return
    try:
        emit({"kind": "given", "text": given.said})
    except Exception:  # noqa: BLE001 - the log is a view, the task goes on
        log.exception("could not record a request's context")


def _record_end(emit: Optional[_Emitter], run: AgentRun) -> None:
    """A ``result`` event with the answer, and an ``error`` one if it failed."""

    if emit is None:
        return
    text = answer_of(run)
    try:
        if text and not (run.error and text == run.text.strip()):
            emit({"kind": "result", "text": text})
        if run.error:
            emit({"kind": "error", "text": run.error})
        emit.end()
    except Exception:  # noqa: BLE001 - the log is a view, the task goes on
        log.exception("could not record the end of a run")


def _settle_comments(
    tasks: TaskStore,
    task_id: str,
    texts: Sequence[str],
    error: str,
    message: str = "",
) -> None:
    """Store an ended run's answers to the comments it had."""

    store = AnnotationStore(tasks.repo, tasks.state)
    try:
        comments.settle(store, task_id, texts, error=error, message=message)
    except Exception:  # noqa: BLE001 - the conversation has the answers too
        log.exception("could not store the answers to comments on %s", task_id)
        _give_back_comments(store, task_id)


def _give_back_comments(store: AnnotationStore, task_id: str) -> None:
    try:
        comments.give_back(store, task_id)
    except Exception:  # noqa: BLE001 - the task still has to end
        log.exception("could not give back the comments on %s", task_id)


def run_task(
    repo: Path,
    task_id: str,
    *,
    agent: Agent,
    page_lookup: PageLookup,
    pages_citing: Optional[PagesCiting] = None,
    repo_name: str = "",
    state: Optional[Path] = None,
    shared: bool = False,
) -> Task:
    """Run one task to the end; never raises for a failure of the agent."""

    clock = time.monotonic()
    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    task = tasks.update(
        task_id,
        status="running",
        started=utc_now(),
        progress="Starting",
        subagents=[],
    )
    run_dir = tasks.run_dir(task.id)
    if not shared:
        from . import titles

        titles.name_later(repo, task.id, state)
    edit = task.kind == "change"
    # A local change keeps its worktree, branch and agent session for review,
    # follow-ups and the person's own look; a hosted one only its diff.
    keep = edit and not shared
    worktree = task_worktree(repo, task.id) if keep else run_dir / "worktree"
    # A branch's files, checked out for a question to read; gone once answered.
    reading = run_dir / "reading"
    events = None if shared else EventLog(run_dir / EVENTS_FILE)
    label = getattr(agent, "label", agent.name)
    emit: Optional[_Emitter] = None
    base = ""
    made = False
    try:
        inputs = [store.get(i) for i in task.inputs]
        place = _place_of(repo, inputs)
        cwd = place.folder or reading
        theirs = place.folder or repo
        left: List[str] = []
        if not shared:
            work_for(agent, theirs, repo)
        if edit:
            base = _start_of(repo, task, place)
            _make_workspace(
                repo,
                worktree,
                base,
                task.id,
                shared,
                place.folder,
                _parent_worktree(repo, tasks, task),
                staged=str(task.take.get("staged") or ""),
            )
            takes.keep_apart(repo, task, worktree, state)
            made = True
            cwd = worktree
            if keep:
                tasks.update(task.id, progress="Copying your checkout")
                left = workspace.carry(theirs, worktree, run_dir)
            if keep:
                tasks.update(
                    task.id,
                    worktree=str(worktree),
                    branch=branch_name(task.id),
                    base=base,
                )
        elif place.folder is None:
            _make_workspace(repo, reading, place.commit, task.id, shared=True)
        emit = _emitter(tasks, task.id, events, (cwd, repo), label)
        if emit is not None and keep:
            emit.tree = base
        session: Optional[str] = "" if keep else None
        # An agent that takes a chosen session id (Claude Code) has it recorded
        # before it starts: if CodeNib stops mid-run, the next start resumes
        # this session in this worktree.
        names_session = keep and bool(getattr(agent, "session_flags", False))
        if names_session:
            fresh = str(uuid.uuid4())
            session = f"{NEW_SESSION}{fresh}"
            session += _copy_of_parent(tasks, task, agent, fresh)
            tasks.update(task.id, session=fresh)
        _keep_out_of_parent(tasks, task, agent)
        results: Dict[str, Dict[str, Any]] = {}
        usage: Dict[str, Any] = dict(task.usage)
        last_error = ""
        said: List[str] = []
        pending = list(inputs)
        for attempt in (1, 2):
            note = ""
            if attempt == 2:
                note = (
                    "Your previous run returned no usable result for the annotations "
                    "below. Handle only these, and return one result for each."
                )
            doing = "editing a worktree" if edit else "reading the code"
            # Say why there is a second try: a run that timed out or lost its
            # connection is not "answering what it missed".
            why = (
                f"failed ({last_error})"
                if last_error
                else f"left {len(pending)} without a result"
            )
            retry = f"The first try {why}; {label} is trying once more"
            tasks.update(
                task.id,
                attempts=attempt,
                progress=f"{label} is {doing}" if attempt == 1 else retry,
            )
            if attempt == 2 and emit is not None:
                try:
                    emit({"kind": "text", "text": retry})
                    emit.flush()
                except Exception:  # noqa: BLE001 - the log is a view
                    log.exception("could not record the retry")
            # A retry that goes on with the same session has been told already.
            starts = not session or session.startswith(NEW_SESSION)
            given = context.Given()
            if starts and not shared:
                given = context.gather(
                    repo, cwd, pending, session=new_session_id(session)
                )
                if edit:
                    note_ = workspace.left_note(left, theirs)
                    given.text = "\n\n".join(t for t in (given.text, note_) if t)
                _say_given(emit, given)
            plain = (
                keep
                and len(pending) == 1
                and pending[0].kind == "request"
                and bool(getattr(agent, "trusted", False))
            )
            prompt = build_prompt(
                pending,
                store,
                page_lookup,
                repo_name=repo_name,
                retry_note=note,
                context=given.text,
                plain=plain,
            )
            if task.parent and base:
                here = cwd if "@" in (session or "") else None
                whole = not task.parent_turn
                until = task.parent_turn
                prompt = (
                    _fork_note(repo, task.parent, state, here, whole, until) + prompt
                )
            if keep:
                prompt += _to_pass(task, worktree, repo, run_dir)
                prompt += takes.to_compare(repo, task, state)
                prompt += "" if plain else COMMIT_NOTE
                prompt += letters.directory(repo, task)
            command = (
                _runs_commands(agent)
                and len(pending) == 1
                and is_command(pending[0].text)
            )
            if command:
                # A slash command goes to Claude Code as typed, as in its own
                # terminal: anything put before it would make it plain text.
                prompt = pending[0].text.strip()
            run: AgentRun = _run_agent(
                agent,
                prompt,
                session=session,
                on_event=emit,
                cwd=cwd,
                system=own_system(agent) if plain else SYSTEM_PROMPT,
                schema=None if plain else RESULT_SCHEMA,
                edit=edit,
                log_dir=run_dir,
            )
            if "@" in (session or "") and _COPY_REFUSED.match(run.error or ""):
                # The conversation cannot be copied after all: start without.
                fresh = str(uuid.uuid4())
                session = f"{NEW_SESSION}{fresh}"
                tasks.update(task.id, session=fresh)
                continue
            if names_session and run.error and run.usage.get("turns") == 0:
                # Claude Code named the session but kept none, as when it could
                # not start on the message: going on with it would fail too,
                # and its error would hide this one.
                copied = (session or "").partition("@")[2]
                fresh = str(uuid.uuid4())
                session = f"{NEW_SESSION}{fresh}" + (f"@{copied}" if copied else "")
                tasks.update(task.id, session=fresh)
            elif keep and run.session:
                # The retry continues the same session.
                session = run.session
                tasks.update(task.id, session=session)
            elif names_session:
                # Nothing started under that id; a retry starts afresh.
                fresh = str(uuid.uuid4())
                session = f"{NEW_SESSION}{fresh}"
                tasks.update(task.id, session=fresh)
            _record_end(emit, run)
            usage = add_usage(usage, run.usage)
            last_error = run.error
            said += said_in(run)
            results.update(_match_all(run, pending))
            if (
                (command or plain)
                and not run.error
                and pending[0].id not in results
                and (plain or run.text.strip())
            ):
                # A command's own output (``/context``, a bare ``/goal``) is
                # its answer; asking again would only repeat it. A failed run
                # keeps its error in ``text`` too, so it is not an answer.
                words = [t for t in (*run.earlier_text, run.text.strip()) if t]
                results[pending[0].id] = {
                    "answer": "\n\n".join(words)
                    or "The agent finished without saying anything."
                }
            pending = [a for a in inputs if a.id not in results]
            if not pending or run.error == STOPPED or run.lost:
                # A run the person stopped is not tried again, nor one that
                # already waited for its connection several times.
                break
        if keep:
            _settle_comments(tasks, task.id, said, last_error)
        if names_session and (session or "").startswith(NEW_SESSION):
            # Nobody has heard the request yet: the next turn is told it.
            tasks.update(task.id, heard_to=0)
        left = _index_of(worktree) if keep else {}
        fixes: List[str] = []
        fix_error = ""
        if keep and last_error != STOPPED and _has_changes(worktree, base):
            fixed = _check_and_fix(
                tasks,
                task.id,
                worktree,
                repo,
                base,
                agent=agent,
                session=session,
                emit=emit,
                label=label,
                fix=not command,
            )
            usage = add_usage(usage, fixed["usage"])
            fixes = fixed["notes"]
            fix_error = fixed["error"]
            run.message = fixed["message"] or run.message
            if fixed["session"] and fixed["session"] != session:
                session = fixed["session"]
                tasks.update(task.id, session=session)
        tasks.update(task.id, usage=usage, progress="Writing results back")

        diff: Dict[str, Any] = {}
        if edit:
            found = (
                _change(theirs, worktree, base, run_dir)
                if keep
                else _diff(worktree, base)
            )
            if keep:
                left = _left(worktree, left)
            commits = _settle(worktree, task.id, base) if keep else []
            if commits and not found:
                found = {"patch": "", "files": [], "ranges": {}}
            if found:
                _commit_turn(tasks, task.id, worktree, f"CodeNib task {task.id}")
                if commits:
                    found["commits"] = commits
                if keep and _snapshot_parent(repo, base):
                    found["on_edits"] = True
                patch = found.pop("patch")
                ranges = found.pop("ranges")
                write_patch(run_dir / "diff.patch", patch)
                branch = "" if shared else branch_name(task.id)
                diff = {"branch": branch, "base": base, **found}
                if pages_citing:
                    try:
                        diff["pages"] = pages_citing(ranges)
                    except Exception:  # noqa: BLE001 - placement is a bonus
                        log.exception("could not place task %s on pages", task.id)
            if keep:
                _leave(worktree, task.id, run_dir, left)
                turns = _ended_turn(task, worktree, run, session or "", events)
                tasks.update(task.id, turns=turns)

        written: List[str] = []
        named = comments.names(comments.of_task(store, task.id)) if keep else {}
        for annotation in inputs:
            result = results.get(annotation.id)
            if result is None:
                store.update(annotation.id, status="failed")
                continue
            answers = annotation.kind == "question" or (
                annotation.kind == "request" and not diff
            )
            reply = store.create(
                kind="answer" if answers else "summary",
                text=comments.readable(
                    _with_fix(str(result["answer"]).strip(), answers, fixes), named
                ),
                on=annotation.on,
                author="agent",
                status="open",
                reply_to=annotation.id,
                task=task.id,
                files=_existing_files(cwd, result.get("files")),
            )
            written.append(reply.id)
            if annotation.kind == "question" or not diff:
                store.update(annotation.id, status="answered")
            else:
                store.update(annotation.id, status="needs_review")
        origin_pages = {a.page for a in inputs}
        origin = next(iter(sorted(p for p in origin_pages if p)), "")
        origin_title = origin
        if origin:
            try:
                origin_title = str((page_lookup(origin) or {}).get("title") or origin)
            except Exception:  # noqa: BLE001 - the id is still a usable link
                pass
        for page in diff.get("pages") or []:
            if page.get("id") in origin_pages:
                continue
            files = ", ".join(f"`{f}`" for f in sorted(page.get("files") or []))
            where = f"[{origin_title}](?p={origin})" if origin else "another page"
            # The note points back to the request; the diff is reviewed there.
            note = store.create(
                kind="summary",
                text=(
                    f"A change requested on {where} edits lines of "
                    f"{files or 'the code'} that this page cites. Review it on "
                    "that page before it is applied."
                ),
                on={"page": str(page["id"])},
                author="agent",
                status="open",
                task=task.id,
                files=[{"path": f} for f in page.get("files") or []],
            )
            written.append(note.id)

        if STOPPED in (last_error, fix_error) and diff:
            # Stopped part way: what it changed is there to review or go on with.
            status, error = "needs_review", STOPPED
        elif not results:
            status = "failed"
            error = last_error or "the agent returned no result"
        else:
            status = "needs_review" if diff else "done"
            error = (
                fix_error
                if not pending
                else (f"no result for {len(pending)} of {len(inputs)} annotations")
            )
        cleared: Dict[str, Any] = {}
        if edit and shared:
            # A private clone is not needed once its diff is saved.
            _remove_worktree(repo, worktree, shared)
        elif edit and not diff and (not results or _only_asked(store, task)):
            # No change to review. An answered request makes its worktree anew
            # if a follow-up needs one (``start_follow_up``).
            cleared = {**_clear_away(repo, tasks, task.id, worktree), "turns": []}
        return tasks.update(
            task.id,
            status=status,
            error=error,
            results=written,
            diff=diff,
            finished=utc_now(),
            worked=_worked(task, clock),
            progress="",
            **cleared,
        )
    except Exception as exc:  # noqa: BLE001 - a task must end in a state
        log.exception("task %s failed", task_id)
        for annotation_id in task.inputs:
            try:
                store.update(annotation_id, status="failed")
            except AnnotationError:
                pass
        _give_back_comments(store, task.id)
        cleared = {}
        unread = isinstance(exc, workspace.SubmoduleUnread)
        if edit and (
            shared or not made or not (unread or _has_changes(worktree, base))
        ):
            if keep:
                cleared = _clear_away(repo, tasks, task.id, worktree)
            else:
                _remove_worktree(repo, worktree, shared)
        message = str(exc) or exc.__class__.__name__
        if emit is not None:
            try:
                emit({"kind": "error", "text": message})
            except Exception:  # noqa: BLE001 - the task still has to end
                pass
        return tasks.update(
            task.id,
            status="failed",
            error=message,
            finished=utc_now(),
            worked=_worked(task, clock),
            progress="",
            **cleared,
        )
    finally:
        may_start(worktree)
        if reading.exists():
            _remove_worktree(repo, reading, shared=True)


def _worked(task: Task, clock: float) -> float:
    """The seconds of all turns, with the one that began at ``clock``."""

    return round(task.worked + time.monotonic() - clock, 1)


def _only_asked(store: AnnotationStore, task: Task) -> bool:
    """Whether the task is a request whose agent decides if code changes: with
    no change made, it was a question, and leaves no worktree behind."""

    if task.mode == "plan":
        return False
    try:
        return all(store.get(i).kind == "request" for i in task.inputs)
    except AnnotationError:
        return False


#: The most of the person's uncommitted edits a request's prompt carries.


# --- Follow-up messages ----------------------------------------------------


#: Told to the agent of a thread that goes on after its change was taken.
TAKEN_FILE = "taken.json"


def _taken(task: Task) -> bool:
    """A change the person merged into their own branch: all of it is there,
    and its branch is gone. Not one applied hunk by hunk, whose branch still
    holds what was left out; nor one that went into the change it was forked
    from, which goes on there; nor one with a pull request, which its branch
    on the remote still serves."""

    return (
        task.status == "done"
        and not task.worktree
        and not task.pull_request
        and bool(task.diff.get("merged"))
    )


def _reopens(store: AnnotationStore, task: Task) -> bool:
    """A thread whose worktree went, and is made again for its next message:
    a request that changed nothing (it was answered, or the person stopped it
    to say something else first), or a change the person merged."""

    if task.worktree or not (task.session or task.heard_to >= 0):
        return False
    if _taken(task):
        # One asked on a branch was merged in whichever worktree had it
        # then: there is no checkout of its own to go on from.
        try:
            at = _asked_at([store.get(i) for i in task.inputs])
        except AnnotationError:
            return False
        return not at.startswith(BRANCH)
    return (
        (task.status == "done" or (task.status == "failed" and task.error == STOPPED))
        and not task.diff
        and _only_asked(store, task)
    )


def _reopen(repo: Path, store: AnnotationStore, tasks: TaskStore, task: Task) -> Task:
    """Make a thread's worktree again, where its agent session expects it,
    from the code as it is now.

    A change that was merged is in that code. The thread starts a new change
    on top of it, and keeps what it had merged in ``landed``.
    """

    taken = _taken(task)
    place = _place_of(repo, [store.get(i) for i in task.inputs])
    # The last change it had merged: this one, or one before a turn that
    # changed nothing and left no worktree.
    merged = str(task.diff.get("merged") or "") if taken else ""
    if not merged and task.landed:
        merged = str(task.landed[-1].get("commit") or "")
    if merged:
        # The checkout it was asked in, as it is now: the merge went there.
        # For a fork that is not its parent's branch, which has no merge.
        base = _task_base(place.folder or repo, task.id)
    else:
        base = _start_of(repo, task, place)
    worktree = task_worktree(repo, task.id)
    _drop_branch(repo, task.id, False)
    _make_workspace(
        repo,
        worktree,
        base,
        task.id,
        False,
        place.folder,
        _parent_worktree(repo, tasks, task),
        staged="" if merged else str(task.take.get("staged") or ""),
    )
    takes.keep_apart(repo, task, worktree, state=tasks.state)
    run_dir = tasks.run_dir(task.id)
    workspace.carry(place.folder or repo, worktree, run_dir)
    again: Dict[str, Any] = {}
    if taken:
        went = {"commit": merged, "into": str(task.diff.get("merged_into") or "")}
        was = {
            "base": str(task.diff.get("base") or task.base),
            "agent": str(task.diff.get("merged_by") or task.agent),
            "at": task.finished,
        }
        # Its ignored files that did not fit the checkout are in no commit:
        # their patch is kept, under a name of its own.
        outside = run_dir / OUTSIDE_PATCH
        if task.diff.get("outside_left") and outside.is_file():
            was["left"] = f"outside-left-{len(task.landed) + 1}.patch"
            outside.replace(run_dir / was["left"])
        # Their checkout may be on another branch by now.
        told = {**went, "here": _is_ancestor(repo, merged, base)}
        # Its turns ended in commits that went with the branch, so there is
        # none to fork; what was measured was of the code that is merged, and
        # what its agent called the change is not what the next one is.
        again = {
            "diff": {},
            "checks": {},
            "trials": {},
            "turns": [],
            "change_title": "",
            "change_body": "",
            "landed": [*task.landed, {**went, **was}],
        }
        # What is left of the change that is done would be read as this one's.
        for name in (LEFT_FILE, "diff.patch", TURN_PATCH, OUTSIDE_PATCH):
            (run_dir / name).unlink(missing_ok=True)
        shutil.rmtree(run_dir / "tune", ignore_errors=True)
        (run_dir / TAKEN_FILE).write_text(json.dumps(told), encoding="utf-8")
    return tasks.update(
        task.id, worktree=str(worktree), branch=branch_name(task.id), base=base, **again
    )


def _taken_note(run_dir: Path) -> str:
    """Told once to the agent of a thread whose change was merged and whose
    worktree was made again: the files are the person's as they are now, not
    as the thread left them. It comes after what an agent that takes the
    thread over is told of the work before it, and has the last word."""

    path = run_dir / TAKEN_FILE
    try:
        was = json.loads(path.read_text(encoding="utf-8"))
        path.unlink()
    except (OSError, ValueError):
        return ""
    into = f" into `{was['into']}`" if was.get("into") else ""
    has = "it has that change, and whatever else changed since"
    if not was.get("here", True):
        has = "they are on other code now, which does not have that change"
    return (
        f"The change made in this thread was merged{into} (commit "
        f"{str(was.get('commit') or '')[:12]}), and its worktree was "
        "removed. This is a new worktree at the same path, made from the "
        f"person's code as it is now: {has}. Read a file again before you "
        "edit it. What you change from here on is a new change for the "
        "person to review.\n\n"
    )


def start_follow_up(
    repo: Path,
    task_id: str,
    text: str,
    *,
    state: Optional[Path] = None,
    shared: bool = False,
    go: bool = False,
    by_letter: bool = False,
    by: str = "",
    asked: Sequence[str] = (),
) -> Task:
    """Check a message can go to the task's agent; record it; mark it running.

    Only a local change whose agent saved a session, and that is not running,
    takes a message. Its worktree is still there, or is made again: for a
    request that changed nothing, and for a change the person merged, which
    goes on from their code as it is now (``_reopen``). Run ``follow_up``
    next.
    ``go``: the person told the agent to carry out its plan. ``by_letter``:
    other threads' messages carry it on, and the person said nothing.
    ``asked``: the comments the message is made of, by id.
    """

    if shared:
        raise FinishConflict("Follow-up messages need the Wiki on your machine")
    text = text.strip()
    if not text and not by_letter:
        raise AnnotationError("write a message for the agent")
    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    with takes.going_on(repo, task_id, state):
        _awake(repo, tasks.get(task_id), state)
        return _start_turn(repo, store, tasks, task_id, text, go, by, asked)


def _start_turn(
    repo: Path,
    store: AnnotationStore,
    tasks: TaskStore,
    task_id: str,
    text: str,
    go: bool,
    by: str,
    asked: Sequence[str],
) -> Task:
    with tasks.lock:
        task = tasks.get(task_id)
        if task.kind != "change":
            raise AnnotationError("only a change task takes follow-up messages")
        if task.status in ("queued", "running"):
            raise AnnotationError("the agent is still working on this task")
        worktree = own_worktree(repo, task)
        if worktree is None and _reopens(store, task):
            # A message that cannot go is refused before anything is made.
            comments.sendable(store, task.id, asked)
            task = _reopen(repo, store, tasks, task)
            worktree = own_worktree(repo, task)
        if worktree is None or not worktree.is_dir():
            raise AnnotationError(
                "this task's worktree is gone; send the request as a new task"
            )
        if not task.session and not task.away and task.heard_to < 0:
            raise AnnotationError("this task has no saved agent session to continue")
        if task.status == "needs_review" and task.diff.get("accepted"):
            raise AnnotationError(
                "part of this change is already applied; finish its review first"
            )
        comments.reached(store, task.id, asked)
        if text:
            EventLog(tasks.run_dir(task.id) / EVENTS_FILE).append(
                "you", text=text, name=by or None
            )
        away = task.away
        if away and text and not away.get("words") and not task.joining:
            away = {**away, "words": text[:2_000]}
        return tasks.update(
            task.id,
            away=away,
            status="running",
            progress="Starting",
            error="",
            approved=task.approved or go,
        )


def _with_fix(answer: str, answers: bool, fixes: List[str]) -> str:
    """A change's summary, with what its agent did about failing tests: that
    belongs with the change it reports on (not with an answer)."""

    if fixes and not answers:
        return answer + "\n\n**After CodeNib's test run:** " + fixes[-1]
    return answer


def _fix_rounds() -> int:
    value = os.environ.get("CODENIB_TASK_FIX_ROUNDS", "").strip()
    try:
        return max(0, int(value)) if value else FIX_ROUNDS
    except ValueError:
        return FIX_ROUNDS


def _check_and_fix(
    tasks: TaskStore,
    task_id: str,
    worktree: Path,
    repo: Path,
    base: str,
    *,
    agent: Agent,
    session: Optional[str],
    emit: Optional[_Emitter],
    label: str,
    fix: bool = True,
) -> Dict[str, Any]:
    """Run the change's tests; while they fail, resume its agent's session
    with the failure, up to ``_fix_rounds()`` times, and run them again.

    Only a change whose agent kept a session can be sent back, and only
    after a turn that asked for work (``fix``), not a slash command. Returns
    ``{"usage", "session", "notes", "error"}``: what the fix rounds cost, the
    session they left, what the agent said in each, and why the last one
    failed, if it did. A round the person stopped runs no more tests.
    """

    usage: Dict[str, Any] = {}
    notes: List[str] = []
    error = message = ""
    _checks(tasks, task_id, worktree, repo, base, by=label)
    for _ in range(_fix_rounds() if fix else 0):
        now = tasks.get(task_id)
        checks, astray = now.checks or {}, now.limits.get("outside") or []
        failed = checks.get("status") in ("failed", "timeout")
        if (
            not (failed or astray)
            or not session
            or session.startswith(NEW_SESSION)
            or not _takes_sessions(agent)
        ):
            break
        said = (
            f"CodeNib ran `{checks.get('command') or 'the tests'}` and it failed "
            f"({checks.get('summary') or 'see the output'}); {label} is fixing it"
            if failed
            else f"The change touches {len(astray)} "
            f"{'file' if len(astray) == 1 else 'files'} outside its limits; "
            f"{label} is putting that right"
        )
        asks = [limits.outside_prompt(now.limits)] if astray else []
        asks += [checks_failed_prompt(checks)] if failed else []
        tasks.update(task_id, progress=said)
        if emit is not None:
            try:
                emit({"kind": "text", "text": said})
                emit.flush()
            except Exception:  # noqa: BLE001 - the log is a view
                log.exception("could not record the fix round")
        run = _run_agent(
            agent,
            "\n\n---\n\n".join(asks),
            session=session,
            on_event=emit,
            cwd=worktree,
            system=own_system(agent),
            schema=None,
            edit=True,
            log_dir=tasks.run_dir(task_id),
        )
        _record_end(emit, run)
        _settle_comments(tasks, task_id, said_in(run), run.error)
        usage = add_usage(usage, run.usage)
        session = run.session or session
        message = run.message or message
        if run.text.strip() and not run.error:
            notes.append(run.text.strip())
        error = run.error or ""
        if error == STOPPED:
            break
        _checks(tasks, task_id, worktree, repo, base, by=label)
        if error:
            break
    return {
        "usage": usage,
        "session": session or "",
        "message": message,
        "notes": notes,
        "error": error,
    }


def check_again(repo: Path, task_id: str, state: Optional[Path] = None) -> Task:
    """Run a finished change's tests once more, such as after its environment
    was fixed; the result replaces the one on the task."""

    tasks = TaskStore(repo, state)
    task = _awake(repo, tasks.get(task_id), state)
    worktree = own_worktree(repo, task)
    if worktree is None or not worktree.is_dir():
        raise AnnotationError("this change no longer has a worktree")
    before = task.progress
    found = _look(task, worktree, repo, tasks.run_dir(task_id), task.base or "")
    return tasks.update(task_id, **found, progress=before)


def _to_pass(task: Task, worktree: Path, repo: Path, run_dir: Path) -> str:
    """For the agent's prompt: what CodeNib checks once it is done."""

    if task.compares:  # it changes nothing, so there is nothing to run
        return ""
    if task.limits.get("command"):
        return limits.note(task.limits)
    return test_hint(worktree, repo, run_dir) + limits.note(task.limits)


def _look(
    task: Task, worktree: Path, repo: Path, run_dir: Path, base: str, **tests: Any
) -> Dict[str, Any]:
    """The task's ``checks``, by the person's command or else the tests, and
    its ``limits`` with what it touched besides."""

    others = _others(worktree, base)
    command = str(task.limits.get("command") or "")
    if command:
        checks = limits.run(command, worktree, repo, run_dir)
    else:
        checks = run_checks(worktree, repo, run_dir, base=base, others=others, **tests)
    only = task.limits.get("only")
    if not only:
        return {"checks": checks}
    changed = limits.changed(worktree, base)
    if changed is None:
        raise AnnotationError("git could not say what this change touches")
    astray = limits.outside(only, changed - set(others))
    return {"checks": checks, "limits": {**task.limits, "outside": astray}}


def _others(worktree: Path, base: Optional[str]) -> List[str]:
    """The files that are as commits the agent pulled in left them."""

    if not base or not _SHA.match(base):
        return []
    index = _git(worktree, "rev-parse", "--git-path", "index", check=False).strip()
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "index"
        env = {**os.environ, **_QUIET, "GIT_INDEX_FILE": str(copy)}
        if index and (worktree / index).is_file():
            shutil.copy2(worktree / index, copy)
        subprocess.run(
            _git_argv(worktree, ("add", "-A", "--", ".", *_EXCLUDE)),
            capture_output=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env=env,
        )
        return list(_brought_in(worktree, base, env).get("paths") or [])


def _checks(
    tasks: TaskStore,
    task_id: str,
    worktree: Path,
    repo: Path,
    base: str = "",
    by: str = "the agent",
) -> None:
    """Run the change's tests in its worktree and keep the result on the task;
    a failure to run them is recorded, never raised."""

    tasks.update(task_id, progress="Running the tests")
    try:
        run_dir = tasks.run_dir(task_id)
        steps = EventLog(run_dir / EVENTS_FILE).read(limit=100_000)
        task = tasks.get(task_id)
        found = _look(task, worktree, repo, run_dir, base, events=steps, by=by)
    except Exception as exc:  # noqa: BLE001 - tests are a bonus on the review
        log.exception("could not run the tests of task %s", task_id)
        found = {"checks": {"command": "", "status": "error", "summary": str(exc)}}
    tasks.update(task_id, **found)


def follow_up(
    repo: Path,
    task_id: str,
    text: str,
    *,
    agent: Agent,
    pages_citing: Optional[PagesCiting] = None,
    state: Optional[Path] = None,
    worker: Optional[Callable[[Task], Agent]] = None,
) -> Task:
    """Continue the change's agent session in its worktree with a message.

    The change is then diffed against its base again; it waits for review if
    it changes anything. Never raises for a failure of the agent.

    While a plan waits for a go-ahead, ``agent`` can only read, and decides
    whether the message is one. If it is, ``worker`` makes the agent that
    carries the plan out, in the same session; without it, no message is.
    """

    from . import parking

    clock = time.monotonic()
    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    task = tasks.get(task_id)
    run_dir = tasks.run_dir(task.id)
    _keep_out_of_parent(tasks, task, agent)
    events = EventLog(run_dir / EVENTS_FILE)
    label = getattr(agent, "label", agent.name)
    emit: Optional[_Emitter] = None
    worktree: Optional[Path] = None
    try:
        worktree = own_worktree(repo, task)
        if worktree is None or not worktree.is_dir():
            raise AnnotationError("this task's worktree is gone")
        base = task.base if _SHA.match(task.base or "") else ""
        base = base or str(task.diff.get("base") or "")
        if not _SHA.match(base):
            raise AnnotationError("this task does not record the commit it started on")
        theirs = _checkout_of(repo, task, state)
        work_for(agent, theirs, repo)
        # The files as this turn finds them, so its own change can be shown
        # apart from the turns before it.
        own = _resume(repo, tasks, task, worktree, run_dir)
        try:
            turn_from = _snapshot_tree(worktree)
        except AnnotationError:
            log.exception("could not snapshot task %s before its turn", task.id)
            turn_from = ""
        emit = _emitter(tasks, task.id, events, (worktree, repo), label)
        emit.tree = turn_from
        tasks.update(task.id, progress=f"{label} is reading your message")
        given = context.for_message(repo, worktree, text) if text else context.Given()
        _say_given(emit, given)
        asked = _last_said(events) if text else None
        caught_up = _caught_up(repo, task, state, label, asked)
        if caught_up and task.others:
            emit({"kind": "agent", "text": label})
        command = _runs_commands(agent) and is_command(text) and not caught_up
        # Another agent's words never reach one that judges a go-ahead.
        mail = (
            []
            if command or task.planning
            else letters.begin_turn(repo, task.id, bool(text))
        )
        for letter in mail:
            emit(letter.event())
        news = letters.prompt_of(mail)
        # Those it was sent with, or, resumed after a restart, still has.
        notes = comments.note_for(comments.under_way(store, task.id))
        more = "".join(f"\n\n{part}" for part in (notes, given.text) if part)
        hint = _to_pass(task, worktree, repo, run_dir)
        intro = parking.lost_note(worktree, run_dir)
        bare = bool(getattr(agent, "trusted", False))
        hint += "" if bare else COMMIT_NOTE

        session = task.session
        if not session:  # from another machine or agent: this is its first here
            command = False
            if task.away:
                intro = travel.brought_note(repo, task) + intro
            if getattr(agent, "session_flags", False):
                fresh = str(uuid.uuid4())
                session = f"{NEW_SESSION}{fresh}"
                tasks.update(task.id, session=fresh)
        elif not task.heard_to and getattr(agent, "session_flags", False):
            # Its first turn was stopped before the agent was up.
            copy = _copy_of_parent(tasks, task, agent, session)
            if task.parent:
                here, until = worktree if copy else None, task.parent_turn
                note = _fork_note(repo, task.parent, state, here, not until, until)
                caught_up = note + caught_up
            session = f"{NEW_SESSION}{session}{copy}"

        def turn(agent: Agent, prompt: str, session: str) -> AgentRun:
            return _run_agent(
                agent,
                prompt,
                session=session,
                on_event=emit,
                cwd=worktree,
                system=own_system(agent),
                schema=None,
                edit=True,
                log_dir=run_dir,
            )

        if command:
            run = turn(agent, text.strip(), session)
        elif task.planning:
            asks = planning_prompt(text, may_go=worker is not None)
            prompt = caught_up + asks + more
            run = turn(agent, prompt, session)
        else:
            told = follow_up_prompt(text, plain=bare) if text else ""
            told = "\n\n---\n\n".join(part for part in (told, news) if part)
            # Told in the first turn that carries it: a command does not.
            taken = _taken_note(run_dir)
            prompt = intro + caught_up + taken + told + more
            prompt += hint if text else ""
            prompt += letters.directory(repo, task) if text else ""
            run = turn(agent, prompt, session)
        if task.planning and not command and says_go(run.text) and not run.error:
            emit.drop(run.text)
            if worker is None:
                raise AnnotationError("the plan still waits for your go-ahead")
            judged = run
            task = tasks.update(
                task.id, approved=True, progress=f"{label} is carrying out the plan"
            )
            agent = worker(task)
            work_for(agent, theirs, repo)
            run = turn(
                agent,
                follow_up_prompt(text, go=True, plain=bare) + more + hint,
                judged.session or task.session,
            )
            run.usage = add_usage(judged.usage, run.usage)
            run.session = run.session or judged.session
        _record_end(emit, run)
        # With nothing else said to it meanwhile, its reply answers the message.
        alone = tasks.get(task.id).heard == task.heard and not mail
        _settle_comments(tasks, task.id, said_in(run), run.error, text if alone else "")
        left = _index_of(worktree)
        fixes: List[str] = []
        if run.error != STOPPED and _has_changes(worktree, base):
            # Only a turn that changed files is sent back to its tests: an
            # answer about a change whose tests fail must edit nothing.
            edited = _edited_since(worktree, turn_from)
            fixed = _check_and_fix(
                tasks,
                task.id,
                worktree,
                repo,
                base,
                agent=agent,
                session=run.session or task.session,
                emit=emit,
                label=label,
                fix=edited and not command and not task.planning,
            )
            run.usage = add_usage(run.usage, fixed["usage"])
            run.error = run.error or fixed["error"]
            if fixed["session"]:
                run.session = fixed["session"]
            run.message = fixed["message"] or run.message
            fixes = fixed["notes"]
        tasks.update(task.id, progress="Looking at the change")
        found = _change(theirs, worktree, base, run_dir)
        left = _left(worktree, left)
        commits = _settle(worktree, task.id, base, own)
        if not own:
            commits = task.diff.get("commits") or []
        diff: Dict[str, Any] = {}
        patch_path = run_dir / "diff.patch"
        if commits and not found:
            found = {"patch": "", "files": [], "ranges": {}}
        if found:
            if commits:
                found["commits"] = commits
            if _snapshot_parent(repo, base):
                found["on_edits"] = True
            note = f"CodeNib task {task.id}, follow-up"
            _commit_turn(tasks, task.id, worktree, note)
            patch = found.pop("patch")
            ranges = found.pop("ranges")
            write_patch(patch_path, patch)
            diff = {"branch": branch_name(task.id), "base": base, **found}
            turn = _turn_patch(worktree, turn_from)
            write_patch(run_dir / TURN_PATCH, turn)
            if turn.strip():
                diff["turn"] = True
            if pages_citing:
                try:
                    diff["pages"] = pages_citing(ranges)
                except Exception:  # noqa: BLE001 - placement is a bonus
                    log.exception("could not place task %s on pages", task.id)
        else:
            patch_path.unlink(missing_ok=True)
        if own:
            _leave(worktree, task.id, run_dir, left)
        turns = _ended_turn(task, worktree, run, run.session or task.session, events)
        for annotation_id in task.inputs:
            try:
                if store.get(annotation_id).kind in ("change", "request"):
                    store.update(
                        annotation_id, status="needs_review" if diff else "answered"
                    )
            except AnnotationError:
                continue
        cleared: Dict[str, Any] = {}
        if not diff and not run.error and _only_asked(store, task):
            cleared = _clear_away(repo, tasks, task.id, worktree)
            turns = []
        last = ""
        if task.take and not run.error and not command:
            # No form was asked of it: an object it gives is its answer.
            last = (answer_of(run) or ("" if run.structured else run.text)).strip()
            last = comments.readable(
                _with_fix(last, not diff, fixes),
                comments.names(comments.of_task(store, task.id)),
            )
        return tasks.update(
            task.id,
            **cleared,
            **({"said": last} if last else {}),
            status="needs_review" if diff else "done",
            error=run.error,
            diff=diff,
            usage=add_usage(task.usage, run.usage),
            **_kept(task, run, asked),
            turns=turns,
            finished=utc_now(),
            worked=_worked(task, clock),
            progress="",
        )
    except Exception as exc:  # noqa: BLE001 - a task must end in a state
        log.exception("follow-up on task %s failed", task_id)
        message = str(exc) or exc.__class__.__name__
        if emit is not None:
            try:
                emit({"kind": "error", "text": message})
            except Exception:  # noqa: BLE001 - the task still has to end
                pass
        _give_back_comments(store, task.id)
        return tasks.update(
            task.id,
            status="failed",
            error=message,
            finished=utc_now(),
            worked=_worked(task, clock),
            progress="",
        )
    finally:
        if worktree is not None:
            may_start(worktree)


def _last_said(events: EventLog) -> Optional[int]:
    """Where the log has the last thing the person said."""

    said = [e["seq"] for e in events.read(limit=100_000) if e.get("kind") == "you"]
    return said[-1] if said else None


def _kept(task: Task, run: AgentRun, asked: Optional[int]) -> Dict[str, Any]:
    """The session a turn leaves. One that took the thread over and could not
    start has none, and is told everything again next time; so is the message
    at ``asked`` if the agent was stopped before it was up to hear it."""

    unheard = run.error == STOPPED and not run.session and (asked or 0) > 1
    if unheard and task.heard_to < 0:
        return {"session": task.session, "heard_to": asked - 1}
    kept = bool(run.session) and (
        task.agent != "claude-code" or saved_conversation(run.session)
    )
    if task.heard_to >= 0 and run.error and not kept:
        return {"session": task.session}
    return {"session": run.session or task.session, "heard_to": -1}


def steer_task(
    repo: Path,
    task_id: str,
    ident: str,
    text: str,
    state: Optional[Path] = None,
    asked: Sequence[str] = (),
) -> str:
    """Say something to the agent of a change while it works.

    ``sent``: it hears it at its next step, and ``ident`` is then in the
    task's ``heard``. ``soon``: nobody listens just now (it is starting, or
    its tests run). ``later``: this waits until the agent is done. ``asked``:
    the comments the message is made of; the agent has them once it hears it.
    """

    task = TaskStore(repo, state).get(task_id)
    if ident in task.heard:
        return "sent"
    if (
        task.kind != "change"
        or task.planning
        or task.status not in ("queued", "running")
        or not text.strip()
        or is_command(text)
    ):
        return "later"
    worktree = own_worktree(repo, task)
    talk = talk_in(worktree) if worktree is not None else None
    if worktree is None or talk is None:
        return "soon"
    given = context.for_message(repo, worktree, text)
    text = text.strip()
    going = comments.sendable(AnnotationStore(repo, state), task.id, asked)
    parts = (text, comments.note_for(going), given.text)
    prompt = "\n\n".join(part for part in parts if part)
    event = {"kind": "you", "text": text, "call": ident}
    if going:
        event["comments"] = [comment.id for comment in going]
    return "sent" if talk.say(ident, text, prompt, given.said, event) else "soon"


def take_back(
    repo: Path, task_id: str, ident: str, state: Optional[Path] = None
) -> bool:
    """Whether a message sent with ``steer_task`` will not be heard."""

    tasks = TaskStore(repo, state)
    worktree = own_worktree(repo, tasks.get(task_id))
    talk = talk_in(worktree) if worktree is not None else None
    if talk is not None and not talk.take_back(ident):
        return False
    return ident not in tasks.get(task_id).heard


def answer_ask(
    repo: Path,
    task_id: str,
    ident: str,
    *,
    allow: bool,
    always: bool = False,
    state: Optional[Path] = None,
) -> bool:
    """Tell a waiting agent whether it may; False when it no longer waits."""

    tasks = TaskStore(repo, state)
    task = tasks.get(task_id)
    worktree = own_worktree(repo, task)
    talk = talk_in(worktree) if worktree is not None else None
    if talk is None or not talk.answer(ident, allow, always):
        return False
    said = ("always" if always else "allowed") if allow else "denied"
    log_ = EventLog(tasks.run_dir(task_id) / EVENTS_FILE)
    log_.append("asked", call=ident, text=said)
    with tasks.lock:
        asking = [each for each in tasks.get(task_id).asking if each != ident]
        tasks.update(task_id, asking=asking)
    return True


def first_request(repo: Path, task: Task, state: Optional[Path] = None) -> str:
    """What a thread was started with; its log begins after that."""

    store = AnnotationStore(repo, state)
    texts = []
    for annotation_id in task.inputs[:1]:
        try:
            texts.append(store.get(annotation_id).text.strip()[:4_000])
        except AnnotationError:
            continue
    return "\n\n".join(texts)


def _caught_up(
    repo: Path, task: Task, state: Optional[Path], label: str, asked: Optional[int]
) -> str:
    """What an agent has not heard of its thread, because it takes it over or
    was stopped before it was up: all of the conversation, or what followed its
    own last turn in it. ``asked``: where the log has what the person said that
    it is about to be given."""

    if task.heard_to < 0:
        return ""
    told = _said_so_far(repo, task.id, state, "", since=task.heard_to, before=asked)
    if not task.heard_to:
        first = first_request(repo, task, state)
        told = "\n\n".join(p for p in (first and f"**The person:** {first}", told) if p)
    if not told:
        return ""
    if not task.others:
        head = (
            "You were stopped before you could read this. It is what was said in "
            "this thread since your last turn."
            if task.heard_to
            else "You were stopped before you started on this thread. This is what "
            "was said so far."
        )
    elif task.heard_to:
        head = (
            "Another agent went on with this thread after your last turn. This is "
            "what was said since, and its work is in this worktree: read a file "
            "again before you edit it."
        )
    else:
        head = (
            f"You are {label}, and take this thread over from another agent, in "
            "the same worktree, where its work is as it left it (see `git log` and "
            "`git status`). This is what was said so far."
        )
    now = "The person now says:\n\n" if asked else ""
    return f"{head}\n\n{told}\n\n---\n\n{now}"


def hand_over(
    repo: Path, task_id: str, agent: str, state: Optional[Path] = None
) -> Task:
    """Let another agent go on with a thread, in the same worktree.

    Each agent keeps a session of its own, what the person had it run with,
    and the place up to which it knows the conversation, so one that comes back
    resumes and is told only what it missed. Nothing runs until the next
    message.
    """

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        if agent == task.agent:
            return task
        if task.kind != "change":
            raise AnnotationError("only a change can go to another agent")
        if task.status in ("queued", "running"):
            raise AnnotationError("the agent is still working; stop it or let it end")
        if task.planning:
            raise AnnotationError("its plan waits for the person's go-ahead first")
        if own_worktree(repo, task) is None and not _reopens(store, task):
            raise AnnotationError("this thread's worktree is gone")
        others = dict(task.others)
        mark = EventLog(tasks.run_dir(task.id) / EVENTS_FILE).last()
        # One that never had its turn knows no more than before.
        known = mark if task.heard_to < 0 else task.heard_to
        others[task.agent] = {
            "session": task.session,
            "heard": known if task.session else 0,
            "model": task.model,
            "effort": task.effort,
            # An agreed plan is over, and is not asked for again.
            "mode": "" if task.mode == "plan" else task.mode,
        }
        back = others.pop(agent, {})
        return tasks.update(
            task.id,
            agent=agent,
            model=str(back.get("model") or ""),
            effort=str(back.get("effort") or ""),
            mode=str(back.get("mode") or ""),
            session=str(back.get("session") or ""),
            heard_to=int(back.get("heard") or 0),
            others=others,
        )


def set_task(
    repo: Path,
    task_id: str,
    state: Optional[Path] = None,
    *,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    mode: Optional[str] = None,
) -> Task:
    """Change what a task's next turn runs with; a new model reaches the
    agent that is at work too."""

    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        changes: Dict[str, Any] = {}
        if model is not None:
            changes["model"] = model
        if effort is not None:
            changes["effort"] = effort
        if mode is not None and mode != task.mode:
            # Back to planning needs a go-ahead of its own.
            changes.update(mode=mode, approved=False if mode == "plan" else True)
        task = tasks.update(task_id, **changes)
    worktree = own_worktree(repo, task)
    talk = talk_in(worktree) if worktree is not None else None
    if talk is not None and model is not None:
        talk.control(subtype="set_model", model=model or "default")
    return task


def stop_task(
    repo: Path, task_id: str, state: Optional[Path] = None, *, shared: bool = False
) -> bool:
    """Stop the agent working on a change now; whether one was running, or
    about to: one that is not up yet, as while its worktree is made, does not
    start.

    What it changed so far stays in the worktree for review, and a follow-up
    message continues its session.
    """

    tasks = TaskStore(repo, state)
    ahead = False
    # With the lock, so that a run that ends meanwhile leaves nothing behind.
    with tasks.lock:
        task = tasks.get(task_id)
        worktree = own_worktree(repo, task)
        if (
            not shared
            and task.kind == "change"
            and task.status in ("queued", "running")
        ):
            worktree = worktree or task_worktree(repo, task.id)
            ahead = stop_before_start(worktree)
    return ahead or (worktree is not None and stop_agent(worktree))


# --- Review and finishing ----------------------------------------------------


TURN_PATCH = "turn.patch"
#: The part of a change that no commit holds (``workspace.outside_patch``).
OUTSIDE_PATCH = "outside.patch"


def _turn_patch(worktree: Path, turn_from: str) -> str:
    """What the last turn changed: its files now against how it found them."""

    if not turn_from:
        return ""
    return _git(
        worktree,
        "diff",
        "--binary",
        turn_from,
        "HEAD",
        "--",
        ".",
        *_EXCLUDE,
        check=False,
    )


def task_patch(
    repo: Path, task_id: str, state: Optional[Path] = None, turn: bool = False
) -> str:
    name = TURN_PATCH if turn else "diff.patch"
    path = TaskStore(repo, state).run_dir(task_id) / name
    try:
        with path.open("rb") as handle:
            return _text(handle.read(_MAX_PATCH_BYTES))
    except FileNotFoundError:
        return ""


def _live_patch(repo: Path, task: Task) -> Optional[Tuple[str, Dict[str, Any]]]:
    """The change so far of a task still at work, whose patch is written when
    its turn ends, and what of it was pulled; None when that cannot be read.
    The agent may be using git
    at this moment, so its index is copied and never written."""

    worktree = own_worktree(repo, task)
    if worktree is None or not worktree.is_dir() or not _SHA.match(task.base or ""):
        return None
    index = _git(worktree, "rev-parse", "--git-path", "index", check=False).strip()
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "index"
        env = {**os.environ, **_QUIET, "GIT_INDEX_FILE": str(copy)}
        only = ("--", ".", *_EXCLUDE)
        try:
            # With the index's file times, only edited files are read again.
            if index and (worktree / index).is_file():
                shutil.copy2(worktree / index, copy)
            for args in (
                ("add", "-A", *only),
                ("diff", "--cached", "--binary", task.base, *only),
            ):
                done = subprocess.run(
                    _git_argv(worktree, args),
                    capture_output=True,
                    check=False,
                    stdin=subprocess.DEVNULL,
                    env=env,
                    timeout=20,
                )
                if done.returncode != 0:
                    return None
        except (OSError, subprocess.TimeoutExpired):
            return None
        pulled = _brought_in(worktree, task.base, env)
    return _text(done.stdout)[:_MAX_PATCH_BYTES], pulled


def _run_of(task: Task) -> Tuple[str, str, str]:
    """Differs once the run a live patch was read in is over, also when the
    next one has begun in a worktree at the same path."""

    return task.status, task.worktree, task.finished


def _mark(repo: Path, task: Task, status: str, state: Optional[Path] = None) -> None:
    store = AnnotationStore(repo, state)
    for annotation_id in task.inputs + task.results:
        try:
            annotation = store.get(annotation_id)
        except AnnotationError:
            continue
        if annotation.kind in ("change", "request", "summary"):
            store.update(annotation_id, status=status)


def _close_change(
    repo: Path,
    task: Task,
    status: str,
    state: Optional[Path] = None,
    shared: bool = False,
    drop_branch: bool = False,
) -> Dict[str, Any]:
    """Mark the change's annotations and remove its worktree.

    Returns the fields of the task that change with it.
    """

    _mark(repo, task, status, state)
    changes: Dict[str, Any] = {}
    if task.worktree:
        path = own_worktree(repo, task)
        if path is not None:
            _remove_worktree(repo, path)
        changes.update(worktree="", parked="")
    else:
        # A hosted clone, or a task from before worktrees were kept.
        legacy = TaskStore(repo, state).run_dir(task.id) / "worktree"
        _remove_worktree(repo, legacy, shared)
    if drop_branch:
        _drop_branch(repo, task.id, shared)
        if task.branch:
            changes["branch"] = ""
    return changes


def review(
    repo: Path, task_id: str, state: Optional[Path] = None, turn: bool = False
) -> Dict[str, Any]:
    """A change's diff, hunk by hunk, with what was decided about each.

    With ``turn``, only what the last follow-up changed; its hunks are to
    read, and are decided on in the whole change.
    """

    tasks = TaskStore(repo, state)
    task = tasks.get(task_id)
    if turn and not task.diff.get("turn"):
        return {"patch": "", "hunks": []}
    patch = None
    pulled = task.diff.get("pulled")
    if task.status == "running" and task.kind == "change" and not turn:
        live = _live_patch(repo, task)
        if _run_of(tasks.get(task_id)) != _run_of(task):
            # It ended while its files were read, and a worktree without a
            # change is removed then: what was missing is not the agent's doing.
            return review(repo, task_id, state)
        if live is not None:
            patch, pulled = live
    elif pulled is None and task.diff.get("commits"):
        # Finished before CodeNib told the two apart.
        worktree = own_worktree(repo, task)
        if worktree is not None and worktree.is_dir() and _SHA.match(task.base or ""):
            pulled = _brought_in(worktree, task.base)
    pulled = pulled or {}
    others = set(pulled.get("paths") or [])
    if patch is None:
        patch = task_patch(repo, task_id, state, turn=turn)
    accepted = set(task.diff.get("accepted") or [])
    rejected = set(task.diff.get("rejected") or [])
    hunks = []
    for hunk in all_hunks(parse_patch(patch)):
        state = (
            "accepted"
            if hunk.id in accepted
            else "rejected" if hunk.id in rejected else "open"
        )
        lines = [shown(line) for line in hunk.lines[:2000]]
        entry = {**hunk.to_json(), "state": state, "lines": lines}
        if entry["path"] in others:
            entry["pulled"] = True
        hunks.append(entry)
    found = {"patch": shown(patch), "hunks": hunks}
    if pulled:
        found["pulled"] = {"commits": pulled["commits"], "files": len(others)}
    return found


def _decide(
    repo: Path,
    task_id: str,
    hunks: Optional[Sequence[str]],
    decision: str,
    state: Optional[Path] = None,
    shared: bool = False,
    keep_branch: bool = False,
) -> Task:
    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        if task.status != "needs_review":
            raise AnnotationError(
                f"task {task_id} is {task.status}, not waiting for review"
            )
        path = tasks.run_dir(task.id) / "diff.patch"
        if not path.is_file():
            raise AnnotationError("the diff of this task is gone")
        files = parse_patch(read_patch(path))
        every = [hunk.id for hunk in all_hunks(files)]
        accepted = list(task.diff.get("accepted") or [])
        rejected = list(task.diff.get("rejected") or [])
        undecided = [i for i in every if i not in accepted and i not in rejected]
        chosen = list(dict.fromkeys(hunks)) if hunks else undecided
        for hunk_id in chosen:
            if hunk_id not in every:
                raise AnnotationError(f"this change has no hunk {hunk_id}")
            if hunk_id not in undecided:
                raise AnnotationError(f"hunk {hunk_id} was already decided")
        if decision == "accept" and chosen and shared:
            # Nothing to apply to: the kept hunks become the patch to take.
            accepted += chosen
        elif decision == "accept" and chosen:
            into = _finish_in(repo, task, state)
            partial = tasks.run_dir(task.id) / f"accept-{len(accepted)}.patch"
            write_patch(partial, patch_for(files, chosen))
            completed = subprocess.run(
                ["git", "-C", str(into), "apply", "--check", "--recount", str(partial)],
                capture_output=True,
                text=True,
                check=False,
            )
            if completed.returncode != 0:
                raise AnnotationError(
                    "The change no longer applies to your working tree: "
                    + (completed.stderr.strip().splitlines() or ["conflict"])[0]
                )
            _git(into, "apply", "--recount", str(partial))
            accepted += chosen
        else:
            rejected += chosen
        diff = {**task.diff, "accepted": accepted, "rejected": rejected}
        if any(i not in accepted and i not in rejected for i in every):
            return tasks.update(task.id, diff=diff)
        # Every hunk is decided: the change is applied if any part of it was.
        changes = _close_change(
            repo,
            task,
            "applied" if accepted else "rejected",
            state,
            shared,
            drop_branch=not accepted and not keep_branch,
        )
        return tasks.update(
            task.id,
            diff=diff,
            status="done" if accepted else "rejected",
            finished=utc_now(),
            **changes,
        )


def _ready_to_finish(repo: Path, task: Task, state: Optional[Path]) -> List[str]:
    """The hunk ids of a change that can be merged or pushed whole."""

    if task.status != "needs_review":
        raise AnnotationError(
            f"task {task.id} is {task.status}, not waiting for review"
        )
    if task.diff.get("accepted") or task.diff.get("rejected"):
        raise AnnotationError(
            "Some hunks of this change were already decided; finish it hunk by hunk"
        )
    branch = branch_name(task.id)
    if not _branch_exists(repo, branch):
        raise AnnotationError(
            f"The branch {branch} is gone; apply the change hunk by hunk instead"
        )
    patch = task_patch(repo, task.id, state)
    return [hunk.id for hunk in all_hunks(parse_patch(patch))]


def _apply_to(
    into: Path, patch: Path, check: bool = False, staged: bool = False
) -> str:
    """Apply a patch to a checkout's files; git's complaint when it does not
    fit, and then nothing is changed. With ``staged``, to the staged version
    of each file as well."""

    if not patch.is_file() or not patch.stat().st_size:
        return ""
    # What is staged first: another git at work may have it locked.
    places = (("--cached",), ()) if staged else ((),)
    for flags in (("--check",),) if check else (("--check",), ()):
        for place in places:
            done = _git_run(into, "apply", *flags, *place, "--recount", str(patch))
            if done.returncode != 0:
                return (done.stderr.strip().splitlines() or ["conflict"])[0]
    return ""


def _take_outside(into: Path, run_dir: Path, task_id: str) -> Dict[str, str]:
    """Files git ignores are in no commit: they go to the checkout itself.
    What to record when they do not fit there."""

    problem = _apply_to(into, run_dir / OUTSIDE_PATCH)
    if not problem:
        return {}
    log.warning("ignored files of task %s were not taken: %s", task_id, problem)
    return {"outside_left": shown(problem)}


def _restage(into: Path, old: str, new: str) -> None:
    """Move the index along when the branch goes from ``old`` to ``new``, and
    keep staged what the person staged. Where the commits change such a file
    too, their version counts; the person's edits are still in the file."""

    move = ("read-tree", "-i", "-m", old, new)
    if _git_run(into, *move).returncode != 0:

        def names(*args: str) -> Set[str]:
            diff = ("diff", "--name-only", "--no-renames", "-z")
            return set(_git(into, *diff, *args).split("\0")) - {""}

        both = names("--cached", old) & names("--cached", new) & names(old, new)
        if both:
            only = ("--literal-pathspecs", "reset", "-q", old, "--", *sorted(both))
            _git_run(into, *only)
        if _git_run(into, *move).returncode != 0:  # conflicts of theirs, say
            _git_run(into, "reset", "-q", "--mixed")
    # Without it, git's plumbing would take every file for edited.
    _git_run(into, "update-index", "-q", "--refresh")


def _replay(repo: Path, onto: str, tip: str, run_dir: Path) -> str:
    """The change without the edits it started from: its own commits, put on
    top of ``onto``. The task's branch and worktree stay as they are."""

    start = workspace.snapshot_in(repo, tip, onto)
    if not start:
        return _git(repo, "rev-parse", tip).strip()
    with _aside(repo, tip, run_dir) as aside:
        done = _git_run(aside, *_IDENTITY, *_NO_HOOKS, "rebase", "--onto", onto, start)
        if done.returncode != 0:
            files = _git(aside, "diff", "--name-only", "--diff-filter=U", check=False)
            _git_run(aside, "rebase", "--abort")
            named = ", ".join(shown(files).splitlines()[:5])
            raise FinishConflict(
                "This change builds on edits you have not committed"
                + (f" ({named})" if named else "")
                + ". Apply it to your files, or commit your edits first"
            )
        return _git(aside, "rev-parse", "HEAD").strip()


@contextmanager
def _aside(repo: Path, commit: str, run_dir: Path) -> Iterator[Path]:
    """A throwaway worktree to work out a merge in, away from the person's."""

    path = run_dir / "aside"
    with _WORKTREES:
        _remove_worktree(repo, path)
        _git(repo, "worktree", "add", "-q", "--detach", str(path), commit)
    try:
        yield path
    finally:
        _remove_worktree(repo, path)


def _merged(task: Task, commit: str, into: str) -> Dict[str, str]:
    """What a merge records in the change's diff: the commit, the branch it
    went into, and whose change it was, which a thread that goes on with
    another agent would not tell any more."""

    return {"merged": commit, "merged_into": into, "merged_by": task.agent}


def _merge(repo: Path, task_id: str, state: Optional[Path]) -> Task:
    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        every = _ready_to_finish(repo, task, state)
        branch = branch_name(task.id)
        run_dir = tasks.run_dir(task.id)
        into = _finish_in(repo, task, state)
        target = _git(into, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
        target = target.strip()
        if not target:
            raise FinishConflict(
                "Your checkout is not on a branch; check out the branch to merge "
                "into, or apply the change hunk by hunk"
            )
        if _git_run(into, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
            raise FinishConflict(
                "A merge is already in progress in your checkout; finish or abort it"
            )
        worktree = own_worktree(repo, task)
        if into == repo and _unborn(repo):
            return _merge_into_empty(repo, task, target, worktree, every, state)
        dirty = _git(
            into, "status", "--porcelain", "--untracked-files=no", "--", ".", *_EXCLUDE
        ).splitlines()
        if worktree is not None and worktree.is_dir():
            _commit_all(worktree)
        head = _git(into, "rev-parse", "HEAD").strip()
        tip = _replay(repo, head, branch, run_dir)
        identity: Tuple[str, ...] = ()
        if not _git(repo, "config", "--get", "user.email", check=False).strip():
            identity = _IDENTITY
        said = f"Merge branch '{branch}' into {target}"  # noqa: B907 - git's own words
        merge = (*identity, "merge", "--no-ff", "-m", said, tip)
        if dirty:
            commit = _merge_beside(repo, into, head, merge, dirty, run_dir)
        else:
            merged = _git_run(into, *merge)
            if merged.returncode != 0:
                raise _merge_failed(into, merged, branch, target)
            commit = _git(into, "rev-parse", "HEAD").strip()
        outside = _take_outside(into, run_dir, task.id)
        changes = _close_change(repo, task, "applied", state)
        _drop_branch(repo, task.id, False)
        changes["branch"] = ""
        diff = {**task.diff, "accepted": every, "rejected": [], **outside}
        return tasks.update(
            task.id,
            status="done",
            finished=utc_now(),
            diff={**diff, **_merged(task, commit, target)},
            **changes,
        )


def _merge_failed(
    where: Path, merged: "subprocess.CompletedProcess[str]", branch: str, target: str
) -> FinishConflict:
    """Undo a merge that stopped, and say why it did."""

    conflicts = _git(
        where, "diff", "--name-only", "--diff-filter=U", check=False
    ).splitlines()
    if _git_run(where, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        _git_run(where, "merge", "--abort")
    detail = (
        "conflicts in " + ", ".join(shown(c) for c in conflicts[:10])
        if conflicts
        else _last_line(merged)
    )
    return FinishConflict(
        f"Merging {branch} into {target} failed: {detail}. The merge was "
        "aborted and your checkout is as it was. Resolve it in the task's "
        "worktree, send the agent a follow-up, or apply the change hunk "
        "by hunk."
    )


def _merge_beside(
    repo: Path,
    into: Path,
    head: str,
    merge: Sequence[str],
    dirty: Sequence[str],
    run_dir: Path,
) -> str:
    """Merge into a checkout that has edits not committed: the merge is made
    elsewhere, the change is applied to the files, and the edits stay
    uncommitted on top of it, and staged where they were."""

    with _aside(repo, head, run_dir) as aside:
        merged = _git_run(aside, *merge)
        if merged.returncode != 0:
            raise _merge_failed(aside, merged, "the change", "your branch")
        commit = _git(aside, "rev-parse", "HEAD").strip()
        made = run_dir / "merge.patch"
        write_patch(made, _git(aside, "diff", "--binary", head, commit))
    problem = _apply_to(into, made, staged=True)
    if problem:
        names = ", ".join(line[3:] for line in dirty[:5])
        raise FinishConflict(
            f"Your checkout has uncommitted changes ({names}) where this change "
            f"edits too ({shown(problem)}); commit them first, or apply the "
            "change hunk by hunk"
        )
    _git(into, "update-ref", "-m", "CodeNib merge", "HEAD", commit, head)
    _git_run(into, "update-index", "-q", "--refresh")
    return commit


def _take_commits(repo: Path, task_id: str, state: Optional[Path]) -> Task:
    """Finish a change whose agent was asked to commit: the person's branch
    moves to its commits, and what it left uncommitted stays so."""

    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        every = _ready_to_finish(repo, task, state)
        into = _finish_in(repo, task, state)
        base = str(task.diff.get("base") or task.base)
        start = _snapshot_parent(repo, base) or base
        head = _git(into, "rev-parse", "HEAD").strip()
        tip = _git(repo, "rev-parse", _tip_ref(task.id)).strip()
        if head != start:
            raise FinishConflict(
                "Your branch has moved on since this task started, so its commits "
                "do not fit on it; ask the agent to rebase them, or open a pull "
                "request"
            )
        problem = _apply_to(into, tasks.run_dir(task.id) / "diff.patch")
        if problem:
            raise FinishConflict(
                f"The change no longer applies to your files: {shown(problem)}"
            )
        _git(into, "update-ref", "-m", "CodeNib: take commits", "HEAD", tip, head)
        _restage(into, head, tip)
        target = _git(into, "symbolic-ref", "-q", "--short", "HEAD", check=False)
        changes = _close_change(repo, task, "applied", state)
        _drop_branch(repo, task.id, False)
        changes["branch"] = ""
        diff = {**task.diff, "accepted": every, "rejected": []}
        return tasks.update(
            task.id,
            status="done",
            finished=utc_now(),
            diff={**diff, **_merged(task, tip, target.strip())},
            **changes,
        )


def _merge_into_parent(repo: Path, task_id: str, state: Optional[Path]) -> Task:
    tasks = TaskStore(repo, state)
    task = tasks.get(task_id)
    if task.parent and tasks.get(task.parent).status == "needs_review":
        _awake(repo, tasks.get(task.parent), state)
    with tasks.lock:
        task = tasks.get(task_id)
        if not task.parent:
            raise AnnotationError("this change was not forked from another")
        every = _ready_to_finish(repo, task, state)
        parent = tasks.get(task.parent)
        into = own_worktree(repo, parent)
        if parent.status in ("queued", "running"):
            raise FinishConflict("The change it was forked from is still running")
        if parent.status != "needs_review" or into is None or not into.is_dir():
            raise FinishConflict(
                "The change it was forked from is finished or its worktree is "
                "gone; merge this one into your branch instead"
            )
        base = parent.base if _SHA.match(parent.base or "") else ""
        base = base or str(parent.diff.get("base") or "")
        if not _SHA.match(base):
            raise FinishConflict("The change it was forked from has no base commit")
        worktree = own_worktree(repo, task)
        _join_outside(repo, task, worktree, into, state, check=True)
        # Read again after the merge: said now if it cannot be.
        workspace.outside_patch(
            _checkout_of(repo, parent, state), into, tasks.run_dir(parent.id)
        )
        if worktree is not None and worktree.is_dir():
            _commit_all(worktree)
        _commit_all(into)
        branch = branch_name(task.id)
        merged = _git_run(into, *_IDENTITY, "merge", "--no-edit", branch)
        if merged.returncode != 0:
            found = _git_run(into, "diff", "--name-only", "-z", "--diff-filter=U")
            files = [name for name in found.stdout.split("\0") if name]
            if (
                _git_run(into, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode
                == 0
            ):
                _git_run(into, "merge", "--abort")
            raise MergeConflict(
                f"Merging {branch} into the change it was forked from failed: "
                f"{_last_line(merged)}. Nothing was changed.",
                files,
            )
        _join_outside(repo, task, worktree, into, state)
        # The parent now holds both: its diff, and what it reaches, again.
        run_dir = tasks.run_dir(parent.id)
        found = _change(_checkout_of(repo, parent, state), into, base, run_dir)
        diff = {
            k: v for k, v in parent.diff.items() if k not in ("turn", "files", "stat")
        }
        if found:
            write_patch(run_dir / "diff.patch", found.pop("patch"))
            found.pop("ranges", None)
            diff.update(found)
        tasks.update(parent.id, diff=diff)
        if state is None:
            files = [f["path"] for f in task.diff.get("files") or []]
            letters.tell(
                repo,
                parent.id,
                task,
                "(From CodeNib: this thread was forked from yours and is now merged "
                f"into your worktree. It changed {', '.join(files[:12]) or 'files'}; "
                "read them again before you edit them.)",
            )
        changes = _close_change(repo, task, "applied", state)
        if _git_run(repo, "branch", "-D", branch).returncode == 0:
            changes["branch"] = ""
        return tasks.update(
            task.id,
            status="done",
            finished=utc_now(),
            diff={
                **task.diff,
                "accepted": every,
                "rejected": [],
                "merged_into": branch_name(parent.id),
            },
            **changes,
        )


def _join_outside(
    repo: Path,
    task: Task,
    worktree: Optional[Path],
    into: Path,
    state: Optional[Path],
    check: bool = False,
) -> None:
    """Take a fork's work in ignored files, which no merge brings, into the
    worktree of the change it came from. Refused where the two do not fit."""

    run_dir = TaskStore(repo, state).run_dir(task.id)
    if worktree is not None and worktree.is_dir():
        checkout = _checkout_of(repo, task, state)
        given = (checkout, worktree, run_dir, into)
        try:
            where = ", ".join(workspace.join_outside(*given, check=check)[1][:8])
        except OSError as exc:
            where = str(exc)
    else:
        where = shown(_apply_to(into, run_dir / OUTSIDE_PATCH, check))
    if where:
        raise FinishConflict(
            "Files that git ignores changed here and in the change this was "
            f"forked from, and the two do not fit ({where}). Nothing was "
            "changed; make them alike in one of the two worktrees first"
        )


def settle_with_parent(repo: Path, task_id: str) -> str:
    """Merge a fork into the change it came from. "" once it is, or will be
    when the parent's turn ends (``joining``). Where the two conflict, the
    fork's agent, who knows why it wrote its side, is to settle it: its
    worktree then holds the merge, this returns what to tell it, and
    ``settled`` goes on when its turn is over."""

    tasks = TaskStore(repo)
    with tasks.lock:
        task = tasks.get(task_id)
        parent = tasks.get(task.parent) if task.parent else None
        if parent is not None and parent.status in ("queued", "running"):
            _ready_to_finish(repo, task, None)
            tasks.update(task.id, joining="waiting")
            return ""
        tasks.update(task.id, joining="")
    try:
        _merge_into_parent(repo, task_id, None)
        return ""
    except MergeConflict as exc:
        task = _awake(repo, task, None)
        mine = own_worktree(repo, task)
        goes_on = task.session or task.away
        if mine is None or not mine.is_dir() or not goes_on or not exc.files:
            raise
        assert parent is not None
        with tasks.lock:
            _git_run(
                mine,
                *_IDENTITY,
                "merge",
                "--no-ff",
                "--no-commit",
                branch_name(parent.id),
            )
            tasks.update(task.id, joining="settling")
        where = ", ".join(exc.files[:8])
        return (
            "Merge this into the thread it was forked from, "
            f"“{_title(repo, parent, None)}”. That went on meanwhile, and the two "
            f"conflict in {where}. CodeNib has merged its work into your worktree: "
            "edit those files so that both do what they were meant to, leave no "
            "conflict marker (<<<<<<<, =======, >>>>>>>), and run the tests that "
            "cover them. Do not run git merge or commit; CodeNib finishes the "
            "merge when you are done."
        )


#: One at a time: it reads much of the disk.
_sharing = threading.Lock()


def share_space(repo: Path, task_id: str) -> int:
    """Have a thread that rests share, with the checkout and other threads,
    the disk space of what it installed or built the same; the bytes saved."""

    tasks = TaskStore(repo)

    def resting() -> bool:
        return tasks.get(task_id).status not in ("queued", "running")

    worktree = own_worktree(repo, tasks.get(task_id))
    if worktree is None or not worktree.is_dir() or not _sharing.acquire(False):
        return 0
    try:
        others = [Path(repo)]
        for each in reversed(tasks.list()):
            place = own_worktree(repo, each) if each.id != task_id else None
            if place is not None and place.is_dir() and len(others) < MAX_SHARED_WITH:
                others.append(place)
        return workspace.share(worktree, others, lambda: not resting())
    finally:
        _sharing.release()


def conflicts_left(where: Path, base: str) -> List[str]:
    """Files changed since ``base`` that still hold a conflict marker."""

    found = _git_run(
        where, "grep", "-lzE", "-e", "^(<<<<<<<|>>>>>>>) ", "--", "."
    ).stdout
    changed = set(_git_run(where, "diff", "--name-only", "-z", base).stdout.split("\0"))
    return [f for f in found.split("\0") if f and f in changed]


def _merge_open(worktree: Path) -> bool:
    done = _git_run(worktree, "rev-parse", "-q", "--verify", "MERGE_HEAD")
    return done.returncode == 0


def settled(repo: Path, task_id: str) -> bool:
    """Whether a fork's agent settled the conflict it was given: the merge is
    then committed, and the fork can go into its parent. Otherwise its log
    says what is left, and the person decides."""

    tasks = TaskStore(repo)
    task = tasks.update(task_id, joining="")
    mine = own_worktree(repo, task)
    if task.error or mine is None:
        why = "Its agent did not finish; send it a message to go on."
    else:
        left = conflicts_left(mine, task.base)
        why = f"Conflicts are left in {', '.join(left[:5])}." if left else ""
    if why:
        not_joined(repo, task_id, why)
        return False
    assert mine is not None
    if _merge_open(mine):
        _commit_all(mine, "Merge the change this one was forked from")
        if _merge_open(mine):  # settled to exactly what it had
            _git(mine, *_IDENTITY, "commit", "-q", "--no-edit")
    return True


def not_joined(repo: Path, task_id: str, why: str) -> None:
    EventLog(TaskStore(repo).run_dir(task_id) / EVENTS_FILE).append(
        "error", text=f"Not merged into the thread it was forked from. {why}"
    )


def _merge_into_empty(
    repo: Path,
    task: Task,
    target: str,
    worktree: Optional[Path],
    every: List[str],
    state: Optional[Path],
) -> Task:
    """Finish a change in a repository with no commits yet. Git cannot merge
    into an empty branch over untracked files, so when the files are still
    exactly those the change started from, the branch is pointed at the
    change, whose first commit records them, and its files are written."""

    tasks = TaskStore(repo, state)
    branch = branch_name(task.id)
    base = str(task.diff.get("base") or task.base or "")
    started = _git(repo, "rev-parse", f"{base}^{{tree}}", check=False).strip()
    if not started or _snapshot_tree(repo) != started:
        raise FinishConflict(
            "Your files changed since this change started, and the repository "
            "has no commits to merge into; commit your files first, or apply "
            "the change hunk by hunk"
        )
    if worktree is not None and worktree.is_dir():
        _commit_all(worktree)
    commit = _git(repo, "rev-parse", branch).strip()
    _git(repo, "update-ref", f"refs/heads/{target}", commit, "")
    # The files on disk are the change's base; write its result over them.
    _git(repo, "reset", "-q", "--hard", commit)
    outside = _take_outside(repo, tasks.run_dir(task.id), task.id)
    changes = _close_change(repo, task, "applied", state)
    if _git_run(repo, "branch", "-D", branch).returncode == 0:
        changes["branch"] = ""
    return tasks.update(
        task.id,
        status="done",
        finished=utc_now(),
        diff={
            **task.diff,
            "accepted": every,
            "rejected": [],
            **_merged(task, commit, target),
            **outside,
        },
        **changes,
    )


#: GitHub refuses an address much longer than this.
_MAX_URL = 7000


def compare_url(
    remote: str, branch: str, base: str = "", title: str = "", body: str = ""
) -> str:
    """GitHub's page for opening a pull request from ``branch``; "" if not GitHub.
    A ``body`` too long for an address is left out."""

    match = _GITHUB.search(remote.strip())
    if not match:
        return ""
    head = f"{base}...{branch}" if base else branch
    owner, name = match.group(1), match.group(2)
    url = f"https://github.com/{owner}/{name}/compare/{head}?expand=1"
    if title:
        url += f"&title={quote(title, safe='')}"
    more = f"&body={quote(body, safe='')}" if body else ""
    return url + more if len(url + more) <= _MAX_URL else url


def _open_pull_request(
    where: Path, branch: str, base: str, title: str, body: Optional[str]
) -> str:
    """``gh pr create``, filled from the commits when ``body`` is None; the pull
    request's address, or "" without one."""

    gh = shutil.which("gh")
    if not gh:
        return ""
    said = ["--fill"] if body is None else ["--body", body]
    argv = [gh, "pr", "create", *said, "--title", title, "--head", branch]
    if base:
        argv += ["--base", base]
    try:
        opened = subprocess.run(
            argv,
            cwd=str(where),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={**os.environ, **_QUIET},
            timeout=_NETWORK_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired):
        log.warning("gh pr create did not finish for %s", branch)
        return ""
    # A pull request that already exists for the branch is named in the
    # error; its address is as good as a new one.
    found = _PULL_URL.findall(f"{opened.stdout}\n{opened.stderr}")
    if not found:
        log.warning("gh pr create: %s", _last_line(opened))
    return found[-1] if found else ""


def _goes_into(repo: Path, task: Task, state: Optional[Path]) -> Tuple[Place, str]:
    """Where the change was asked for, and the branch of ``origin`` its pull
    request goes into; "" for GitHub's default one."""

    try:
        place = resolve(repo, _asked_at(_inputs(repo, task, state)))
    except PlaceError:
        place = resolve(repo)  # its worktree or branch is gone since
    upstream = _git(
        place.folder or repo,
        "rev-parse",
        "--abbrev-ref",
        "--symbolic-full-name",
        f"{place.branch}@{{upstream}}",
        check=False,
    ).strip()
    if place.branch.startswith("origin/"):
        upstream = place.branch
    return place, upstream.split("/", 1)[1] if upstream.startswith("origin/") else ""


def pull_request_words(
    repo: Path, task_id: str, state: Optional[Path] = None
) -> Dict[str, str]:
    """What a change's pull request would say, to read before it is pushed.
    ``opened`` is the one it has already: a push updates that one's commits and
    leaves its words alone. ``on`` is the GitHub repository it is opened on and
    ``into`` the branch, each "" when not known here."""

    task = TaskStore(repo, state).get(task_id)
    _ready_to_finish(repo, task, state)
    opened = _PULL_URL.search(task.pull_request or "")
    remote = _git(repo, "remote", "get-url", "origin", check=False).strip()
    on = _GITHUB.search(remote)
    return {
        "title": _pull_title(repo, task, task.base, branch_name(task.id)),
        "body": task.change_body,
        "opened": opened.group(0) if opened else "",
        "on": "/".join(on.groups()) if on else "",
        "into": _goes_into(repo, task, state)[1],
    }


def _pull_request(
    repo: Path,
    task_id: str,
    state: Optional[Path],
    title: Optional[str] = None,
    body: Optional[str] = None,
) -> Task:
    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        every = _ready_to_finish(repo, task, state)
        branch = branch_name(task.id)
        remote = _git(repo, "remote", "get-url", "origin", check=False).strip()
        if not remote:
            raise FinishConflict(
                "This checkout has no origin remote to push to; merge or apply the "
                "change instead"
            )
        worktree = own_worktree(repo, task)
        where = worktree if worktree is not None and worktree.is_dir() else repo
        if where is not repo:
            _commit_all(where)
        place, base = _goes_into(repo, task, state)
        head = _git(repo, "rev-parse", f"refs/heads/{branch}").strip()
        ours = _git(place.folder or repo, "rev-parse", place.commit or "HEAD").strip()
        # Edits not committed are theirs to publish, not this change's.
        tip = _replay(repo, ours, branch, tasks.run_dir(task.id))
        push = ("push", "-u", "origin", branch)
        if tip != head:
            push = ("push", "--force", "origin", f"{tip}:refs/heads/{branch}")
            head = tip
        title = " ".join((title or "").split()) or _pull_title(repo, task, ours, head)
    # Pushing and opening the pull request talk to the network: not under the
    # lock, which every annotation write of this repository takes.
    pushed = _git_run(where, *push, timeout=_NETWORK_TIMEOUT_SECONDS)
    if pushed.returncode != 0:
        raise FinishConflict(f"Could not push {branch}: {_last_line(pushed)}")
    if body is None:
        body = task.change_body or None
    url = _open_pull_request(where, branch, base, title, body)
    url = url or compare_url(remote, branch, base, title, body or "")
    with tasks.lock:
        task = tasks.get(task_id)
        _mark(repo, task, "applied", state)
        return tasks.update(
            task.id,
            status="done",
            finished=utc_now(),
            pull_request=url,
            diff={**task.diff, "accepted": every, "rejected": [], "pushed": head},
        )


def accept(
    repo: Path,
    task_id: str,
    hunks: Optional[Sequence[str]] = None,
    state: Optional[Path] = None,
    shared: bool = False,
    mode: str = "apply",
    title: Optional[str] = None,
    body: Optional[str] = None,
) -> Task:
    """Finish a change by taking it; ``mode`` says how.

    - ``apply`` (the default): apply hunks to the working tree, all undecided
      ones unless ``hunks`` names some. Once every hunk is decided the
      worktree is removed. With ``shared`` the hunks are only recorded as
      kept (see ``kept_patch``).
    - ``merge``: commit everything in the task's worktree on its branch, merge
      the branch into the checkout's current branch with ``--no-ff``, then
      remove the worktree and the merged branch. A dirty checkout or a
      conflict raises ``FinishConflict`` and changes nothing.
    - ``parent``: for a fork, merge its branch into the change it was forked
      from, in that change's worktree; the parent then waits for review with
      both, and the fork is closed. A conflict changes nothing.
    - ``pull_request``: commit, push the branch to ``origin`` and open a pull
      request with ``gh`` (else record GitHub's compare page). The worktree
      and the branch stay, so a follow-up can update the pull request.
      ``title`` and ``body`` are the person's words for it, else its agent's
      (see ``pull_request_words``).

    One of several tries at a card is taken once all have ended, and the
    others are then put away (see ``takes``).
    """

    if mode not in ACCEPT_MODES:
        raise AnnotationError(f"accept mode must be one of {', '.join(ACCEPT_MODES)}")
    task = TaskStore(repo, state).get(task_id)
    if not task.take:
        return _accept(repo, task_id, hunks, state, shared, mode, title, body)
    with takes.picking(repo, task):
        takes.wait_for_all(repo, task, state)
        task = _accept(repo, task_id, hunks, state, shared, mode, title, body)
        if task.status == "done" or mode == "pull_request":
            return takes.pick(repo, task, state)
        return task


def _accept(
    repo: Path,
    task_id: str,
    hunks: Optional[Sequence[str]],
    state: Optional[Path],
    shared: bool,
    mode: str,
    title: Optional[str],
    body: Optional[str],
) -> Task:
    if not shared and not hunks and mode in ("apply", "merge"):
        if TaskStore(repo, state).get(task_id).diff.get("commits"):
            return _take_commits(repo, task_id, state)
    if mode == "apply":
        return _decide(repo, task_id, hunks, "accept", state, shared)
    if shared:
        raise FinishConflict(
            "A change on the hosted Wiki is taken away as a patch; it cannot be "
            "merged or pushed"
        )
    if hunks:
        raise AnnotationError(
            f"{mode} takes the whole change; apply chooses hunks one by one"
        )
    if mode == "merge":
        return _merge(repo, task_id, state)
    if mode == "parent":
        return _merge_into_parent(repo, task_id, state)
    return _pull_request(repo, task_id, state, title, body)


def reject(
    repo: Path,
    task_id: str,
    hunks: Optional[Sequence[str]] = None,
    state: Optional[Path] = None,
    shared: bool = False,
    keep_branch: bool = False,
) -> Task:
    """Discard hunks of a change; all undecided ones by default.

    Once every hunk is decided the worktree is removed. When nothing of the
    change was applied its branch goes too, unless ``keep_branch``; the
    record stays.
    """

    task = TaskStore(repo, state).get(task_id)
    if not task.take:
        return _decide(repo, task_id, hunks, "reject", state, shared, keep_branch)
    with takes.picking(repo, task):
        task = TaskStore(repo, state).get(task_id)
        if task.diff.get("accepted"):
            takes.wait_for_all(repo, task, state)
        task = _decide(repo, task_id, hunks, "reject", state, shared, keep_branch)
        # The rest of one that was taken in part: that part is the pick.
        return takes.pick(repo, task, state) if task.status == "done" else task


def drop_worktree(
    repo: Path,
    task_id: str,
    *,
    delete_branch: bool = False,
    state: Optional[Path] = None,
    shared: bool = False,
) -> Task:
    """Remove a task's worktree folder and leave its status as it is.

    The branch stays unless ``delete_branch``: a change waiting for review can
    still be merged from it, or applied from its saved diff.
    """

    if shared:
        raise FinishConflict("A task on the hosted Wiki has no worktree of its own")
    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        if task.status in ("queued", "running"):
            raise AnnotationError("the agent is still working in this worktree")
        if not task.worktree:
            raise AnnotationError("this task has no worktree")
        path = own_worktree(repo, task)
        if path is not None:
            _remove_worktree(repo, path)
        changes: Dict[str, Any] = {"worktree": "", "parked": ""}
        if delete_branch:
            _drop_branch(repo, task.id, shared)
            changes["branch"] = ""
        return tasks.update(task.id, **changes)


def kept_patch(repo: Path, task_id: str, state: Optional[Path] = None) -> str:
    """The change without the hunks a person discarded."""

    task = TaskStore(repo, state).get(task_id)
    rejected = set(task.diff.get("rejected") or [])
    files = parse_patch(task_patch(repo, task_id, state))
    return patch_for(files, [h.id for h in all_hunks(files) if h.id not in rejected])
