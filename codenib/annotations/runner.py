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

import inspect
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from . import context
from .agents import (
    NEW_SESSION,
    STOPPED,
    Agent,
    AgentRun,
    add_usage,
    answer_of,
    stop_agent,
)
from .checks import run_checks, test_hint
from .commands import is_command
from .crew import brief, lead_note
from .events import EVENTS_FILE, PLAN_PREFIX, EventLog, OnEvent, relativize
from .hunks import all_hunks, parse_patch, patch_for
from .live_input import talk_in
from .model import Annotation, AnnotationError, AnnotationStore, utc_now
from .places import Place, PlaceError, branch_worktree, resolve
from .prompt import (
    RESULT_SCHEMA,
    SYSTEM_PROMPT,
    PageLookup,
    build_prompt,
    checks_failed_prompt,
    follow_up_prompt,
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
ACCEPT_MODES = ("apply", "merge", "pull_request", "parent")
WORKTREES_ENV = "CODENIB_TASK_WORKTREES"
_EXCLUDE = ":(exclude).codenib"
_MAX_PATCH_BYTES = 2_000_000
_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@")
_GITHUB = re.compile(r"github\.com[:/]([\w.-]+)/([\w.-]+?)(?:\.git)?/?$")
_SHA = re.compile(r"\A[0-9a-f]{40}(?:[0-9a-f]{24})?\Z")
_PULL_URL = re.compile(r"https?://[^\s'\"]+/pull/\d+")
_IDENTITY = ("-c", "user.name=CodeNib", "-c", "user.email=codenib@localhost")
_NETWORK_TIMEOUT_SECONDS = 180
_QUIET = {"GIT_TERMINAL_PROMPT": "0", "GIT_EDITOR": "true", "GH_PROMPT_DISABLED": "1"}


def _unborn(repo: Path) -> bool:
    """True for a repository whose branch has no commits yet."""

    return _git_run(repo, "rev-parse", "-q", "--verify", "HEAD").returncode != 0


def _snapshot_tree(repo: Path) -> str:
    """The tree of the checkout's files as they are now, tracked or not
    (ignored files and ``.codenib/`` left out), without touching its index."""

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

        run("add", "-A", "--", ".", _EXCLUDE)
        return run("write-tree").strip()


def _fork_base(repo: Path, task: Task) -> str:
    """The commit a forked change starts from: its parent's branch as it is
    now (every turn of the parent ends in a commit there)."""

    if not task.parent:
        return ""
    ref = f"refs/heads/{branch_name(task.parent)}"
    found = _git_run(repo, "rev-parse", "-q", "--verify", ref)
    return found.stdout.strip() if found.returncode == 0 else ""


def _fork_note(repo: Path, parent: str, state: Optional[Path]) -> str:
    """What a forked change's agent is told about the change it builds on."""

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
        if asked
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
    """The commit a change starts from: HEAD, or, in a repository with no
    commits yet (a design written before its code), a commit of its files as
    they are, which no branch points to and which leaves HEAD and the index
    alone."""

    if not _unborn(repo):
        return _git(repo, "rev-parse", "HEAD").strip()
    identity: Tuple[str, ...] = ()
    if not _git(repo, "config", "--get", "user.email", check=False).strip():
        identity = _IDENTITY
    tree = _snapshot_tree(repo)
    message = f"Files as they were before CodeNib task {task_id}"
    return _git(repo, *identity, "commit-tree", "-m", message, tree).strip()


class FinishConflict(AnnotationError):
    """The change could not be merged or pushed; nothing was changed."""


def _git(repo: Path, *args: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check and completed.returncode != 0:
        raise AnnotationError(
            completed.stderr.strip() or f"git {args[0]} exited {completed.returncode}"
        )
    return completed.stdout


def _git_run(
    repo: Path, *args: str, timeout: Optional[float] = None
) -> subprocess.CompletedProcess:
    """Run git where nobody can answer a prompt; the caller reads the result."""

    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={**os.environ, **_QUIET},
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise FinishConflict(
            f"git {args[0]} took longer than {int(timeout or 0)} s"
        ) from exc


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
    return None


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
    if not worktree.is_dir():
        return False
    if _git(worktree, "status", "--porcelain", check=False).strip():
        return True
    head = _git(worktree, "rev-parse", "HEAD", check=False).strip()
    return bool(base) and bool(head) and head != base


# --- Dispatch and the run ------------------------------------------------------


def dispatch(
    repo: Path,
    annotation_ids: Sequence[str],
    *,
    agent: str = "claude-code",
    state: Optional[Path] = None,
    wait: bool = False,
    parent: str = "",
    model: str = "",
    effort: str = "",
    mode: str = "",
) -> Task:
    """Make one task of these annotations and mark them dispatched.

    With ``parent``, a change that builds on that change: it starts from the
    parent's branch, so it sees and keeps what the parent did.

    With another task queued or running, it is refused, unless ``wait``: then
    it is made ``queued`` all the same, for the caller to run when there is
    room (a local Wiki runs a few at once, each change in its own worktree).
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
            if (
                _git_run(
                    repo,
                    "rev-parse",
                    "-q",
                    "--verify",
                    f"refs/heads/{branch_name(parent)}",
                ).returncode
                != 0
            ):
                raise AnnotationError("that change's branch is gone; start a new task")
            kind = "change"
        task = tasks.create(
            ids, kind, agent=agent, model=model, effort=effort, mode=mode
        )
        if parent:
            task = tasks.update(task.id, parent=parent)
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
        if worktree is None or not worktree.is_dir():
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
    _git(worktree, "add", "-A", "--", ".", _EXCLUDE)
    patch = _git(worktree, "diff", "--cached", "--binary", base, "--", ".", _EXCLUDE)
    if not patch.strip():
        return {}
    files = []
    for line in _git(
        worktree, "diff", "--cached", "--numstat", base, "--", ".", _EXCLUDE
    ).splitlines():
        added, deleted, path = (line.split("\t", 2) + ["", "", ""])[:3]
        files.append(
            {
                "path": path,
                "added": int(added) if added.isdigit() else 0,
                "deleted": int(deleted) if deleted.isdigit() else 0,
            }
        )
    return {"patch": patch, "files": files, "ranges": changed_ranges(patch)}


def _commit_staged(worktree: Path, message: str) -> bool:
    """Commit what is staged on the task's branch; False when nothing is."""

    if _git_run(worktree, "diff", "--cached", "--quiet").returncode == 0:
        return False
    _git(worktree, *_IDENTITY, "commit", "-q", "--no-verify", "-m", message)
    return True


def _commit_all(worktree: Path, message: str) -> bool:
    """Commit everything in the worktree, the person's own edits included."""

    _git(worktree, "add", "-A", "--", ".", _EXCLUDE)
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
    with _WORKTREES:
        if shared:
            # A private clone: the shared checkout knows nothing about it.
            shutil.rmtree(worktree, ignore_errors=True)
            return
        if worktree.exists():
            _git(repo, "worktree", "remove", "--force", str(worktree), check=False)
            shutil.rmtree(worktree, ignore_errors=True)
        _git(repo, "worktree", "prune", check=False)


def _make_workspace(
    repo: Path, worktree: Path, base: str, task_id: str, shared: bool
) -> None:
    with _WORKTREES:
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
        _git(
            repo,
            "worktree",
            "add",
            "-q",
            "-b",
            branch_name(task_id),
            str(worktree),
            base,
        )


def _drop_branch(repo: Path, task_id: str, shared: bool) -> None:
    if not shared:
        _git(repo, "branch", "-D", branch_name(task_id), check=False)


def task_title(texts: Sequence[str], task_id: str) -> str:
    """A commit subject from the first request: its first line, shortened."""

    for text in texts:
        line = next((ln.strip() for ln in str(text).splitlines() if ln.strip()), "")
        line = " ".join(line.split())
        if line:
            return line if len(line) <= 72 else line[:71].rstrip() + "…"
    return f"CodeNib task {task_id}"


def _title(repo: Path, task: Task, state: Optional[Path]) -> str:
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

    if on_event is not None and _takes_sessions(agent):
        return agent.run(  # type: ignore[call-arg]
            prompt, session=session, on_event=on_event, **kwargs
        )
    return agent.run(prompt, **kwargs)


def _describe(event: Dict[str, Any], label: str) -> str:
    kind = event.get("kind")
    if kind == "read":
        if event.get("path") and not event.get("text"):
            return f"{label} is reading {event['path']}"
        return f"{label} is searching the code"
    if kind == "edit":
        return f"{label} is editing {event.get('path')}"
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

    def _write(self, event: Dict[str, Any]) -> None:
        self.events.append(
            str(event.get("kind")),
            path=event.get("path"),
            command=event.get("command"),
            text=event.get("text"),
            call=event.get("call"),
            output=event.get("output"),
            diff=event.get("diff"),
            exit=event.get("exit"),
        )
        if event.get("kind") == "you" and event.get("call"):
            heard = self.tasks.get(self.task_id).heard
            self.tasks.update(
                self.task_id, heard=[*heard, str(event["call"])][-MAX_HEARD:]
            )

    def drop(self, text: str) -> None:
        """Forget the held words if they are these: not meant for the person."""

        held = self.held
        if held is not None and str(held.get("text") or "").strip() == text.strip():
            self.held = None

    def flush(self) -> None:
        held, self.held = self.held, None
        if held is not None:
            self._write(held)

    def __call__(self, event: Dict[str, Any]) -> None:
        event = relativize(event, self.roots)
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
        now = time.monotonic()
        progress = _describe(event, self.label)
        if progress and (event.get("kind") == "wait" or now - self.last >= 0.25):
            self.last = now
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
        emit.flush()
    except Exception:  # noqa: BLE001 - the log is a view, the task goes on
        log.exception("could not record the end of a run")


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

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    task = tasks.update(
        task_id, status="running", started=utc_now(), progress="Starting"
    )
    run_dir = tasks.run_dir(task.id)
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
        if edit:
            base = (
                _fork_base(repo, task)
                or place.commit
                or _task_base(place.folder or repo, task.id)
            )
            _make_workspace(repo, worktree, base, task.id, shared)
            made = True
            cwd = worktree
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
        session: Optional[str] = "" if keep else None
        # An agent that takes a chosen session id (Claude Code) has it recorded
        # before it starts: if CodeNib stops mid-run, the next start resumes
        # this session in this worktree.
        names_session = keep and bool(getattr(agent, "session_flags", False))
        if names_session:
            fresh = str(uuid.uuid4())
            session = f"{NEW_SESSION}{fresh}"
            tasks.update(task.id, session=fresh)
        results: Dict[str, Dict[str, Any]] = {}
        usage: Dict[str, Any] = dict(task.usage)  # a crew's planning, if any
        last_error = ""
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
                    repo, cwd, pending, session=(session or "")[len(NEW_SESSION) :]
                )
                if any(a.kind == "request" for a in pending):
                    unsaved = uncommitted_note(place.folder, pending)
                    given.text = "\n\n".join(t for t in (given.text, unsaved) if t)
                _say_given(emit, given)
            prompt = build_prompt(
                pending,
                store,
                page_lookup,
                repo_name=repo_name,
                retry_note=note,
                context=given.text,
            )
            if task.crew or task.kind == "change":
                prompt = brief(repo, task) + prompt
            if task.parent and base and not task.crew:
                prompt = _fork_note(repo, task.parent, state) + prompt
            if keep:
                prompt += test_hint(worktree, repo, run_dir)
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
                system=SYSTEM_PROMPT,
                schema=RESULT_SCHEMA,
                edit=edit,
                log_dir=run_dir,
            )
            if keep and run.session:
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
            results.update(_match_all(run, pending))
            if (
                command
                and not run.error
                and pending[0].id not in results
                and run.text.strip()
            ):
                # A command's own output (``/context``, a bare ``/goal``) is
                # its answer; asking again would only repeat it. A failed run
                # keeps its error in ``text`` too, so it is not an answer.
                results[pending[0].id] = {"answer": run.text.strip()}
            pending = [a for a in inputs if a.id not in results]
            if not pending or run.error == STOPPED or run.lost:
                # A run the person stopped is not tried again, nor one that
                # already waited for its connection several times.
                break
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
            if fixed["session"] and fixed["session"] != session:
                session = fixed["session"]
                tasks.update(task.id, session=session)
        tasks.update(task.id, usage=usage, progress="Writing results back")

        diff: Dict[str, Any] = {}
        if edit:
            found = _diff(worktree, base)
            if found:
                title = task_title([a.text for a in inputs], task.id)
                _commit_staged(worktree, f"{title}\n\nCodeNib task {task.id}")
                patch = found.pop("patch")
                ranges = found.pop("ranges")
                (run_dir / "diff.patch").write_text(patch, encoding="utf-8")
                branch = "" if shared else branch_name(task.id)
                diff = {"branch": branch, "base": base, **found}
                if pages_citing:
                    try:
                        diff["pages"] = pages_citing(ranges)
                    except Exception:  # noqa: BLE001 - placement is a bonus
                        log.exception("could not place task %s on pages", task.id)

        written: List[str] = []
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
                text=_with_fix(str(result["answer"]).strip(), answers, fixes),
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
            _remove_worktree(repo, worktree, shared)
            _drop_branch(repo, task.id, shared)
            cleared = {"worktree": "", "branch": ""}
        return tasks.update(
            task.id,
            status=status,
            error=error,
            results=written,
            diff=diff,
            finished=utc_now(),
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
        cleared = {}
        if edit and (shared or not made or not _has_changes(worktree, base)):
            _remove_worktree(repo, worktree, shared)
            _drop_branch(repo, task.id, shared)
            if keep:
                cleared = {"worktree": "", "branch": ""}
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
            progress="",
            **cleared,
        )
    finally:
        if reading.exists():
            _remove_worktree(repo, reading, shared=True)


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
_MAX_UNCOMMITTED = 12_000


def uncommitted_note(folder: Optional[Path], asked: Sequence[Annotation]) -> str:
    """What the person's checkout holds that the agent's worktree, made from a
    commit, does not: their question may be about it. "" when there is none."""

    if folder is None or _unborn(folder):
        return ""
    status = _git(folder, "status", "--porcelain", "--", ".", _EXCLUDE, check=False)
    files = [line[3:] for line in status.splitlines() if line.strip()]
    if not files:
        return ""
    mine = [str(a.on["path"]) for a in asked if a.on.get("path")]
    patch = ""
    for paths in (mine, ["."]):
        if not paths:
            continue
        more = _git(folder, "diff", "HEAD", "--", *paths, _EXCLUDE, check=False)
        if len(patch) + len(more) <= _MAX_UNCOMMITTED and more.strip():
            patch = more
    listed = "\n".join(f"- {name}" for name in files[:30])
    if len(files) > 30:
        listed += f"\n- … and {len(files) - 30} more"
    note = (
        "## Edits they have not committed\n\n"
        "Their own checkout differs from your worktree, which starts from its "
        "last commit. Files that differ:\n" + listed
    )
    if patch:
        note += (
            "\n\nTheir edits; read them when the message is about this code, and "
            "do not make them yourself:\n```diff\n" + patch.rstrip() + "\n```"
        )
    return note


# --- Follow-up messages ----------------------------------------------------


def _reopens(store: AnnotationStore, task: Task) -> bool:
    """A request whose worktree went because it changed nothing: it was
    answered, or the person stopped it to say something else first."""

    return (
        (task.status == "done" or (task.status == "failed" and task.error == STOPPED))
        and not task.worktree
        and not task.diff
        and bool(task.session)
        and _only_asked(store, task)
    )


def _reopen(repo: Path, store: AnnotationStore, tasks: TaskStore, task: Task) -> Task:
    """Make a request's worktree again, where its agent session expects it,
    from the code as it is now."""

    place = _place_of(repo, [store.get(i) for i in task.inputs])
    base = (
        _fork_base(repo, task)
        or place.commit
        or _task_base(place.folder or repo, task.id)
    )
    worktree = task_worktree(repo, task.id)
    _drop_branch(repo, task.id, False)
    _make_workspace(repo, worktree, base, task.id, False)
    return tasks.update(
        task.id, worktree=str(worktree), branch=branch_name(task.id), base=base
    )


def start_follow_up(
    repo: Path,
    task_id: str,
    text: str,
    *,
    state: Optional[Path] = None,
    shared: bool = False,
    go: bool = False,
) -> Task:
    """Check a message can go to the task's agent; record it; mark it running.

    Only a local change whose worktree is still there, whose agent saved a
    session, and that is not running takes a message. Run ``follow_up`` next.
    ``go``: the person told the agent to carry out its plan.
    """

    if shared:
        raise FinishConflict("Follow-up messages need the Wiki on your machine")
    text = text.strip()
    if not text:
        raise AnnotationError("write a message for the agent")
    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        if task.kind != "change":
            raise AnnotationError("only a change task takes follow-up messages")
        if task.status in ("queued", "running"):
            raise AnnotationError("the agent is still working on this task")
        worktree = own_worktree(repo, task)
        if worktree is None and _reopens(store, task):
            task = _reopen(repo, store, tasks, task)
            worktree = own_worktree(repo, task)
        if worktree is None or not worktree.is_dir():
            raise AnnotationError(
                "this task's worktree is gone; send the request as a new task"
            )
        if not task.session:
            raise AnnotationError("this task has no saved agent session to continue")
        if task.status == "needs_review" and task.diff.get("accepted"):
            raise AnnotationError(
                "part of this change is already applied; finish its review first"
            )
        EventLog(tasks.run_dir(task.id) / EVENTS_FILE).append("you", text=text)
        return tasks.update(
            task.id,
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
    error = ""
    _checks(tasks, task_id, worktree, repo, base)
    for _ in range(_fix_rounds() if fix else 0):
        checks = tasks.get(task_id).checks or {}
        if (
            checks.get("status") not in ("failed", "timeout")
            or not session
            or session.startswith(NEW_SESSION)
            or not _takes_sessions(agent)
        ):
            break
        said = (
            f"CodeNib ran `{checks.get('command') or 'the tests'}` and it failed "
            f"({checks.get('summary') or 'see the output'}); {label} is fixing it"
        )
        tasks.update(task_id, progress=said)
        if emit is not None:
            try:
                emit({"kind": "text", "text": said})
                emit.flush()
            except Exception:  # noqa: BLE001 - the log is a view
                log.exception("could not record the fix round")
        run = _run_agent(
            agent,
            checks_failed_prompt(checks),
            session=session,
            on_event=emit,
            cwd=worktree,
            system=SYSTEM_PROMPT,
            schema=None,
            edit=True,
            log_dir=tasks.run_dir(task_id),
        )
        _record_end(emit, run)
        usage = add_usage(usage, run.usage)
        session = run.session or session
        if run.text.strip() and not run.error:
            notes.append(run.text.strip())
        error = run.error or ""
        if error == STOPPED:
            break
        _checks(tasks, task_id, worktree, repo, base)
        if error:
            break
    return {
        "usage": usage,
        "session": session or "",
        "notes": notes,
        "error": error,
    }


def _checks(
    tasks: TaskStore, task_id: str, worktree: Path, repo: Path, base: str = ""
) -> None:
    """Run the change's tests in its worktree and keep the result on the task;
    a failure to run them is recorded, never raised."""

    tasks.update(task_id, progress="Running the tests")
    try:
        found = run_checks(worktree, repo, tasks.run_dir(task_id), base=base)
    except Exception as exc:  # noqa: BLE001 - tests are a bonus on the review
        log.exception("could not run the tests of task %s", task_id)
        found = {"command": "", "status": "error", "summary": str(exc)}
    tasks.update(task_id, checks=found)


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

    store, tasks = AnnotationStore(repo, state), TaskStore(repo, state)
    task = tasks.get(task_id)
    run_dir = tasks.run_dir(task.id)
    events = EventLog(run_dir / EVENTS_FILE)
    label = getattr(agent, "label", agent.name)
    emit: Optional[_Emitter] = None
    try:
        worktree = own_worktree(repo, task)
        if worktree is None or not worktree.is_dir():
            raise AnnotationError("this task's worktree is gone")
        base = task.base if _SHA.match(task.base or "") else ""
        base = base or str(task.diff.get("base") or "")
        if not _SHA.match(base):
            raise AnnotationError("this task does not record the commit it started on")
        # The files as this turn finds them, so its own change can be shown
        # apart from the turns before it.
        try:
            turn_from = _snapshot_tree(worktree)
        except AnnotationError:
            log.exception("could not snapshot task %s before its turn", task.id)
            turn_from = ""
        emit = _emitter(tasks, task.id, events, (worktree, repo), label)
        tasks.update(task.id, progress=f"{label} is reading your message")
        given = context.for_message(repo, worktree, text)
        _say_given(emit, given)
        more = f"\n\n{given.text}" if given.text else ""
        hint = test_hint(worktree, repo, run_dir)
        intro = lead_note(repo, task)

        def turn(agent: Agent, prompt: str, session: str) -> AgentRun:
            return _run_agent(
                agent,
                prompt,
                session=session,
                on_event=emit,
                cwd=worktree,
                system=SYSTEM_PROMPT,
                schema=None,
                edit=True,
                log_dir=run_dir,
            )

        command = _runs_commands(agent) and is_command(text)
        if command:
            run = turn(agent, text.strip(), task.session)
        elif task.planning:
            prompt = planning_prompt(text, may_go=worker is not None) + more
            run = turn(agent, prompt, task.session)
        else:
            prompt = intro + follow_up_prompt(text) + more + hint
            run = turn(agent, prompt, task.session)
        if task.planning and not command and says_go(run.text) and not run.error:
            emit.drop(run.text)
            if worker is None:
                raise AnnotationError("the plan still waits for your go-ahead")
            judged = run
            task = tasks.update(
                task.id, approved=True, progress=f"{label} is carrying out the plan"
            )
            agent = worker(task)
            run = turn(
                agent,
                follow_up_prompt(text, go=True) + more + hint,
                judged.session or task.session,
            )
            run.usage = add_usage(judged.usage, run.usage)
            run.session = run.session or judged.session
        _record_end(emit, run)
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
        tasks.update(task.id, progress="Looking at the change")
        found = _diff(worktree, base)
        diff: Dict[str, Any] = {}
        patch_path = run_dir / "diff.patch"
        if found:
            subject = task_title([text], task.id)
            _commit_staged(worktree, f"{subject}\n\nCodeNib task {task.id}, follow-up")
            patch = found.pop("patch")
            ranges = found.pop("ranges")
            patch_path.write_text(patch, encoding="utf-8")
            diff = {"branch": branch_name(task.id), "base": base, **found}
            turn = _turn_patch(worktree, turn_from)
            (run_dir / TURN_PATCH).write_text(turn, encoding="utf-8")
            if turn.strip():
                diff["turn"] = True
            if pages_citing:
                try:
                    diff["pages"] = pages_citing(ranges)
                except Exception:  # noqa: BLE001 - placement is a bonus
                    log.exception("could not place task %s on pages", task.id)
        else:
            patch_path.unlink(missing_ok=True)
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
            _remove_worktree(repo, worktree)
            _drop_branch(repo, task.id, False)
            cleared = {"worktree": "", "branch": ""}
        return tasks.update(
            task.id,
            **cleared,
            status="needs_review" if diff else "done",
            error=run.error,
            diff=diff,
            usage=add_usage(task.usage, run.usage),
            session=run.session or task.session,
            finished=utc_now(),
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
        return tasks.update(
            task.id, status="failed", error=message, finished=utc_now(), progress=""
        )


def steer_task(
    repo: Path,
    task_id: str,
    ident: str,
    text: str,
    state: Optional[Path] = None,
) -> str:
    """Say something to the agent of a change while it works.

    ``sent``: it hears it at its next step, and ``ident`` is then in the
    task's ``heard``. ``soon``: nobody listens just now (it is starting, or
    its tests run). ``later``: this waits until the agent is done.
    """

    task = TaskStore(repo, state).get(task_id)
    if ident in task.heard:
        return "sent"
    if (
        task.kind != "change"
        or task.agent != "claude-code"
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
    prompt = f"{text.strip()}\n\n{given.text}" if given.text else text.strip()
    return "sent" if talk.say(ident, text.strip(), prompt, given.said) else "soon"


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


def stop_task(repo: Path, task_id: str, state: Optional[Path] = None) -> bool:
    """Stop the agent working on a change now; whether one was running.

    What it changed so far stays in the worktree for review, and a follow-up
    message continues its session.
    """

    task = TaskStore(repo, state).get(task_id)
    worktree = own_worktree(repo, task)
    return worktree is not None and stop_agent(worktree)


# --- Review and finishing ----------------------------------------------------


TURN_PATCH = "turn.patch"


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
        _EXCLUDE,
        check=False,
    )


def task_patch(
    repo: Path, task_id: str, state: Optional[Path] = None, turn: bool = False
) -> str:
    name = TURN_PATCH if turn else "diff.patch"
    path = TaskStore(repo, state).run_dir(task_id) / name
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""
    return text[:_MAX_PATCH_BYTES]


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
        changes["worktree"] = ""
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

    task = TaskStore(repo, state).get(task_id)
    if turn and not task.diff.get("turn"):
        return {"patch": "", "hunks": []}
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
        hunks.append({**hunk.to_json(), "state": state, "lines": hunk.lines[:2000]})
    return {"patch": patch, "hunks": hunks}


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
        files = parse_patch(path.read_text(encoding="utf-8"))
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
            partial.write_text(patch_for(files, chosen), encoding="utf-8")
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


def _merge(repo: Path, task_id: str, state: Optional[Path]) -> Task:
    tasks = TaskStore(repo, state)
    with tasks.lock:
        task = tasks.get(task_id)
        every = _ready_to_finish(repo, task, state)
        branch = branch_name(task.id)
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
            into, "status", "--porcelain", "--untracked-files=no", "--", ".", _EXCLUDE
        ).splitlines()
        if dirty:
            names = ", ".join(line[3:] for line in dirty[:5])
            raise FinishConflict(
                f"Your checkout has uncommitted changes ({names}); commit or stash "
                "them first, or apply the change hunk by hunk"
            )
        if worktree is not None and worktree.is_dir():
            _commit_all(worktree, _title(repo, task, state))
        identity: Tuple[str, ...] = ()
        if not _git(repo, "config", "--get", "user.email", check=False).strip():
            identity = _IDENTITY
        merged = _git_run(into, *identity, "merge", "--no-ff", "--no-edit", branch)
        if merged.returncode != 0:
            conflicts = _git(
                into, "diff", "--name-only", "--diff-filter=U", check=False
            ).split()
            merging = _git_run(into, "rev-parse", "-q", "--verify", "MERGE_HEAD")
            if merging.returncode == 0:
                _git_run(into, "merge", "--abort")
            detail = (
                "conflicts in " + ", ".join(conflicts[:10])
                if conflicts
                else _last_line(merged)
            )
            raise FinishConflict(
                f"Merging {branch} into {target} failed: {detail}. The merge was "
                "aborted and your checkout is as it was. Resolve it in the task's "
                "worktree, send the agent a follow-up, or apply the change hunk "
                "by hunk."
            )
        commit = _git(into, "rev-parse", "HEAD").strip()
        changes = _close_change(repo, task, "applied", state)
        if _git_run(into, "branch", "-d", branch).returncode == 0:
            changes["branch"] = ""
        return tasks.update(
            task.id,
            status="done",
            finished=utc_now(),
            diff={
                **task.diff,
                "accepted": every,
                "rejected": [],
                "merged": commit,
                "merged_into": target,
            },
            **changes,
        )


def _merge_into_parent(repo: Path, task_id: str, state: Optional[Path]) -> Task:
    tasks = TaskStore(repo, state)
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
        if worktree is not None and worktree.is_dir():
            _commit_all(worktree, _title(repo, task, state))
        _commit_all(into, _title(repo, parent, state))
        branch = branch_name(task.id)
        merged = _git_run(into, *_IDENTITY, "merge", "--no-edit", branch)
        if merged.returncode != 0:
            if (
                _git_run(into, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode
                == 0
            ):
                _git_run(into, "merge", "--abort")
            raise FinishConflict(
                f"Merging {branch} into the change it was forked from failed: "
                f"{_last_line(merged)}. Nothing was changed."
            )
        # The parent now holds both: its diff, and what it reaches, again.
        found = _diff(into, base)
        run_dir = tasks.run_dir(parent.id)
        diff = {
            k: v for k, v in parent.diff.items() if k not in ("turn", "files", "stat")
        }
        if found:
            (run_dir / "diff.patch").write_text(found.pop("patch"), encoding="utf-8")
            found.pop("ranges", None)
            diff.update(found)
        tasks.update(parent.id, diff=diff)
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
        _commit_all(worktree, _title(repo, task, state))
    commit = _git(repo, "rev-parse", branch).strip()
    _git(repo, "update-ref", f"refs/heads/{target}", commit, "")
    # The files on disk are the change's base; write its result over them.
    _git(repo, "reset", "-q", "--hard", commit)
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
            "merged": commit,
            "merged_into": target,
        },
        **changes,
    )


def compare_url(remote: str, branch: str, base: str = "") -> str:
    """GitHub's page for opening a pull request from ``branch``; "" if not GitHub."""

    match = _GITHUB.search(remote.strip())
    if not match:
        return ""
    head = f"{base}...{branch}" if base else branch
    owner, name = match.group(1), match.group(2)
    return f"https://github.com/{owner}/{name}/compare/{head}?expand=1"


def _open_pull_request(where: Path, branch: str, base: str) -> str:
    """``gh pr create --fill``; the pull request's address, or "" without one."""

    gh = shutil.which("gh")
    if not gh:
        return ""
    argv = [gh, "pr", "create", "--fill", "--head", branch]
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


def _pull_request(repo: Path, task_id: str, state: Optional[Path]) -> Task:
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
            _commit_all(where, _title(repo, task, state))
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
        base = upstream.split("/", 1)[1] if upstream.startswith("origin/") else ""
        head = _git(repo, "rev-parse", f"refs/heads/{branch}").strip()
    # Pushing and opening the pull request talk to the network: not under the
    # lock, which every annotation write of this repository takes.
    pushed = _git_run(
        where, "push", "-u", "origin", branch, timeout=_NETWORK_TIMEOUT_SECONDS
    )
    if pushed.returncode != 0:
        raise FinishConflict(f"Could not push {branch}: {_last_line(pushed)}")
    url = _open_pull_request(where, branch, base) or compare_url(remote, branch, base)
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
    """

    if mode not in ACCEPT_MODES:
        raise AnnotationError(f"accept mode must be one of {', '.join(ACCEPT_MODES)}")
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
    return _pull_request(repo, task_id, state)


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

    return _decide(repo, task_id, hunks, "reject", state, shared, keep_branch)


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
        changes: Dict[str, Any] = {"worktree": ""}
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
