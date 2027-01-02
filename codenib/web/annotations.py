# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Wiki annotations over HTTP: on the person's machine, or hosted.

Local: these routes write files into the person's repository and start their
coding agent, so they exist only when ``codenib wiki`` launched this server
on the person's machine: the launcher sets ``CODENIB_LOCAL_SESSION_TOKEN`` and
opens the browser with that token. A request needs the token in the
``X-CodeNib-Session`` header and a loopback ``Host``. A custom header makes a
cross-site request preflight, which CORS refuses, and the ``Host`` check
stops DNS rebinding.

Hosted (``CODENIB_HOSTED_ANNOTATIONS=1``, the public demo): the served
checkout is shared and read-only. Each browser holds a random visitor key
(``X-CodeNib-Visitor``) and its annotations and tasks live in a folder of
their own on the server. Questions and changes run Claude Code in a container
on the visitor's own OpenRouter or Anthropic key (``Authorization: Bearer``),
sent with each task and never stored; a change is taken away as a patch.
Page edits stay local-only for now.

A local change works in a worktree of its own that stays until the person
finishes it: accept it (apply the hunks, merge the branch, or open a pull
request), reject it, or drop the worktree of a change they parked. While it
waits they can send the agent follow-up messages, and the task's events say
what the agent read, edited and ran. Merging, pushing, follow-ups and
worktrees are local only.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import shlex
import subprocess
import threading
import time
import zlib
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..annotations import (
    AnnotationError,
    AnnotationStore,
    TaskStore,
    comments,
    letters,
    pictures,
    takes,
    travel,
    versions,
)
from ..annotations.agents import AGENTS, EFFORTS, agent_for, detect_agents, modes_of
from ..annotations.anchoring import context, follow, head_commit, locate
from ..annotations.data_path import data_path
from ..annotations.doing import doing
from ..annotations.doing import stamp as doing_stamp
from ..annotations.edits import (
    apply_edit,
    fold_into,
    page_source,
    revert_page,
    save_page,
)
from ..annotations.events import EVENTS_FILE, EventLog, saying, search_logs
from ..annotations.kernels import kernels
from ..annotations.model import COMMENT_KIND, HUMAN_KINDS
from ..annotations.parking import look, park_idle, wake
from ..annotations.places import Place, PlaceError, resolve
from ..annotations.reach import reach
from ..annotations.runner import (
    accept,
    answer_ask,
    attach_change,
    check_again,
    detach_change,
    dispatch,
    drop_worktree,
    follow_up,
    hand_over,
    kept_patch,
    not_joined,
    own_worktree,
    pull_request_words,
    reject,
    review,
    route_change,
    run_task,
    set_task,
    settle_with_parent,
    settled,
    share_space,
    start_follow_up,
    steer_task,
    stop_task,
    take_back,
)
from ..annotations.sandbox import DEFAULT_BUDGET_USD, SandboxedClaude
from ..annotations.sandbox import available as sandbox_available
from ..annotations.sandbox import check_key, provider_of
from ..annotations.session import session_view
from ..annotations.tasks import Task
from ..annotations.uses import graph_uses
from ..paths import repo_state_dir
from ..tune import change as tuned_change
from ..tune import service as measuring
from ..tune.build import BuildError
from ..tune.judge import RunError
from ..tune.launch import LaunchError
from ..tune.loop import Tune
from ..wiki.left_behind import left_behind
from ..wiki.repo_docs import is_doc_id
from .tokens import TOKEN_ENV

log = logging.getLogger(__name__)

HEADER = "x-codenib-session"
HOSTED_ENV = "CODENIB_HOSTED_ANNOTATIONS"
VISITOR_HEADER = "x-codenib-visitor"
_VISITOR = re.compile(r"\A[A-Za-z0-9_-]{32,128}\Z")
#: Hosted runs at once on this server, and per hour; each visitor runs one.
HOSTED_MAX_RUNNING = int(os.environ.get("CODENIB_HOSTED_MAX_TASKS", "2") or 2)
HOSTED_MAX_PER_HOUR = int(os.environ.get("CODENIB_HOSTED_TASKS_PER_HOUR", "60") or 60)
HOSTED_MAX_ANNOTATIONS = 500
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}

router = APIRouter()
# Citations of a whole file or its import header, not of code a change edits.
_WHOLE_FILE_TYPES = {"header", "file", "module"}


@dataclass
class RepoAccess:
    """What the routes need from the Wiki app, supplied by ``configure``."""

    #: repo id -> (repository checkout, "owner/name")
    repo: Callable[[str], tuple]
    #: (repo id, page id) -> the page dict, or None
    page: Callable[[str, str], Optional[Dict[str, Any]]]
    #: repo id -> [{"id", "title", "citations": [{"file", "start_line",
    #: "end_line"}]}] for every page
    pages: Callable[[str], List[Dict[str, Any]]]
    #: Where hosted visitors' folders live (the server's data dir).
    state_root: Optional[Callable[[], Path]] = None
    #: repo id -> [{"id", "title", "citations"}] for every repository doc,
    #: citing the code its sections link to (each citation has "section").
    #: Only the overlay of another checkout reads these.
    doc_links: Optional[Callable[[str], List[Dict[str, Any]]]] = None
    #: repo id -> its symbol graph, or None; may take a while to load.
    graph: Optional[Callable[[str], Any]] = None


@dataclass(frozen=True)
class Space:
    """The code annotations sit on, and where they are kept."""

    repo_id: str
    repo: Path
    name: str
    #: None: in the repository (local); else a hosted visitor's folder.
    state: Optional[Path] = None

    @property
    def hosted(self) -> bool:
        return self.state is not None


_access: Optional[RepoAccess] = None
#: Tasks this process holds: running, or waiting for the one running in their
#: repository (a task it does not hold was cut off by a restart).
_running: set = set()
_running_lock = threading.Lock()
#: Per repository (see ``_line``), how many tasks run now, each on a thread.
_busy: Dict[str, int] = {}
#: Per repository, the tasks waiting for a free place, oldest first.
_waiting: Dict[str, List[tuple]] = {}
#: Annotations already located against unchanged files (see anchoring.follow).
_anchor_cache: Dict[str, tuple] = {}
#: The local Wiki's working-tree follower, when there is one.
_worktree: Any = None


def set_worktree(follower: Any) -> None:
    global _worktree
    _worktree = follower


def configure(access: RepoAccess) -> None:
    global _access
    _access = access


def enabled() -> bool:
    return bool(os.environ.get(TOKEN_ENV, "").strip())


def hosted_enabled() -> bool:
    """The public Wiki lets visitors annotate, on their own keys."""

    if enabled():
        return False
    return os.environ.get(HOSTED_ENV, "").strip().lower() in {"1", "true", "yes"}


_hosted_runs: List[float] = []


def _visitor_folder(repo_id: str, visitor: str) -> Path:
    assert _access is not None and _access.state_root is not None
    digest = hashlib.sha256(visitor.encode()).hexdigest()[:32]
    safe_repo = re.sub(r"[^A-Za-z0-9_.-]", "_", repo_id)[:120]
    return Path(_access.state_root()) / "hosted-annotations" / safe_repo / digest


async def _space(request: Request, repo_id: str) -> Space:
    """Who may annotate this repository, and where their annotations go."""

    if hosted_enabled() and _access is not None and _access.state_root:
        visitor = request.headers.get(VISITOR_HEADER, "")
        if not _VISITOR.match(visitor):
            raise HTTPException(
                status_code=401, detail="This browser has no visitor key yet"
            )
        repo, name = await asyncio.to_thread(_repo, repo_id)
        return Space(repo_id, repo, name, _visitor_folder(repo_id, visitor))
    _authorize(request)
    repo, name = await asyncio.to_thread(_repo, repo_id)
    space = Space(repo_id, repo, name)
    _spaces[str(repo)] = space
    return space


def _local_only(space: Space) -> None:
    if space.hosted:
        raise HTTPException(
            status_code=403,
            detail="Editing Wiki pages needs the Wiki on your machine for now",
        )


async def _local_space(request: Request, repo_id: str) -> Space:
    space = await _space(request, repo_id)
    _local_only(space)
    return space


def request_limit(scope: Any) -> Optional[int]:
    """What brings more than a request may hold otherwise: a thread from
    another machine, with its commits, and a file for a message. Only the
    person's own app sends them."""

    path = scope["path"]
    if scope.get("method") != "POST":
        return None
    if path.endswith("/arrivals"):
        most = travel.MAX_BUNDLE
    elif path.endswith("/attachments"):
        most = pictures.MAX_FILE
    else:
        return None
    token = os.environ.get(TOKEN_ENV, "").strip().encode()
    supplied = dict(scope.get("headers", ())).get(HEADER.encode(), b"")
    if not token or not hmac.compare_digest(supplied, token):
        return None
    return most * 4 // 3 + 8 * 1024 * 1024


def _authorize(request: Request) -> None:
    token = os.environ.get(TOKEN_ENV, "").strip()
    if not token or _access is None:
        raise HTTPException(status_code=404, detail="Not Found")
    host = request.headers.get("host", "")
    hostname = (
        host.rsplit(":", 1)[0] if not host.startswith("[") else host[1:].split("]")[0]
    )
    if hostname not in _LOOPBACK:
        raise HTTPException(status_code=403, detail="Annotations are local only")
    supplied = request.headers.get(HEADER, "")
    if not hmac.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(
            status_code=403,
            detail="Open the Wiki from the link `codenib wiki` printed to annotate it",
        )


def _repo(repo_id: str) -> tuple:
    assert _access is not None
    path, name = _access.repo(repo_id)
    path = Path(path)
    probe = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        check=False,
    )
    if probe.returncode != 0:
        raise HTTPException(
            status_code=409,
            detail="Agents work on a copy that git makes: run `git init` in this "
            "folder first",
        )
    return path, str(name or repo_id)


def _fail(exc: AnnotationError) -> HTTPException:
    return HTTPException(status_code=400, detail=str(exc))


#: What a change's agent is told when CodeNib restarted under it.
RESUME_MESSAGE = (
    "CodeNib restarted while you were working on this, so your last run was cut "
    "off. Your edits so far are in this worktree. Check where you got to, then "
    "carry on and finish the requests."
)


def _resumable(repo: Path, tasks: TaskStore, task: Any) -> bool:
    """A local change cut off mid-run that can go on in its own session, once."""

    if task.kind != "change" or task.status != "running" or not task.session:
        return False
    worktree = own_worktree(repo, task)
    if worktree is None or not worktree.is_dir():
        return False
    said = EventLog(tasks.run_dir(task.id) / EVENTS_FILE)._records()
    return not any(
        r.get("kind") == "you" and r.get("text") == RESUME_MESSAGE for r in said
    )


def _recover(
    repo: Path, state: Optional[Path] = None, space: Optional[Space] = None
) -> None:
    """A task this process is not running was cut off by a restart.

    On a local Wiki a change that was running goes on where it stopped: its
    agent session resumes in its worktree. A task still waiting starts again.
    Anything else is marked interrupted.
    """

    with _recover_lock:
        _recover_locked(repo, state, space)


_recover_lock = threading.Lock()


def _recover_locked(repo: Path, state: Optional[Path], space: Optional[Space]) -> None:
    tasks = TaskStore(repo, state)
    store = AnnotationStore(repo, state)
    local = space is not None and not space.hosted
    for task in tasks.list():
        if task.status not in ("queued", "running"):
            continue
        with _running_lock:
            alive = task.id in _running
        if alive:
            continue
        # The list was read before that look: the task may have ended between.
        task = tasks.get(task.id)
        if task.status not in ("queued", "running"):
            continue
        if local and task.status == "queued":
            try:
                _launch(
                    space,
                    task.id,
                    _agent_of(task),
                )
                continue
            except Exception:  # noqa: BLE001 - fall through to interrupted
                log.exception("could not restart waiting task %s", task.id)
        if local and _resumable(repo, tasks, task):
            try:
                tasks.update(task.id, status="failed", error="")
                start_follow_up(repo, task.id, RESUME_MESSAGE, state=state)
                tasks.update(task.id, progress="Resuming after a restart")
                _start(
                    space,
                    task.id,
                    _agent_of(task),
                    message=RESUME_MESSAGE,
                )
                continue
            except Exception:  # noqa: BLE001 - fall through to interrupted
                log.exception("could not resume task %s", task.id)
        tasks.update(task.id, status="failed", error="interrupted: the server stopped")
        for annotation_id in task.inputs:
            try:
                if store.get(annotation_id).status == "dispatched":
                    store.update(annotation_id, status="failed")
            except AnnotationError:
                pass
        comments.give_back(store, task.id)


class AnnotationIn(BaseModel):
    kind: Literal["question", "change", "request", "note", "comment"]
    text: str = Field(min_length=1, max_length=20_000)
    on: Dict[str, Any] = Field(default_factory=dict)
    reply_to: Optional[str] = None
    # The change a comment is on; nothing else takes one.
    task: Optional[str] = None


class AnnotationPatch(BaseModel):
    text: Optional[str] = Field(default=None, min_length=1, max_length=20_000)
    kind: Optional[Literal["question", "change", "request", "note"]] = None
    status: Optional[Literal["draft", "open", "resolved"]] = None


Mode = Literal["", "plan", "manual", "acceptEdits", "auto", "bypassPermissions"]


class TaskIn(BaseModel):
    annotations: List[str] = Field(min_length=1, max_length=50)
    agent: str = "claude-code"
    # The model the agent runs with; "" for its default.
    model: str = Field(
        default="", max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9._:\[\]-]*)?$"
    )
    # How hard the agent thinks; "" for its default.
    effort: str = Field(default="", max_length=32)  # one of its ``EFFORTS``
    # What a change's agent may do unasked (``agents.MODES``); "plan": it plans
    # first and edits only once told to.
    mode: Mode = ""
    # A change request near an open change joins it unless this is set.
    separate: bool = False
    # Fork: a new change that starts on this change's branch.
    parent: str = ""
    # Which of its turns to start after, by the turn's message; "" for the last.
    parent_turn: str = Field(default="", pattern=r"^([0-9A-Fa-f-]{36})?$")


def _hosted_agents() -> List[Dict[str, Any]]:
    return [
        {
            "id": "claude-code",
            "name": "Claude Code",
            "available": sandbox_available(),
            "hosted": True,
            "budget_usd": DEFAULT_BUDGET_USD,
        }
    ]


def _state(space: Space, page: Optional[str]) -> Dict[str, Any]:
    repo = space.repo
    _recover(repo, space.state, space)
    store, tasks = AnnotationStore(repo, space.state), TaskStore(repo, space.state)
    # Tasks first: what one is said to have heard or done is then in what is
    # read of its annotations, never the other way round.
    recent = tasks.list()
    # Code moves under its annotations; follow it before showing them.
    annotations = follow(store, store.list(page), _anchor_cache)
    task_ids = {a.task for a in annotations if a.task}
    shown = [t for t in recent if page is None or t.id in task_ids][-20:]
    active = tasks.active()
    # By its id: its agent may have written to its record since `recent`.
    if active is not None and active.id not in {t.id for t in shown}:
        shown.append(active)
    # The versions of one card are compared, so they come together.
    # They are older than what compares them, and can be out of the last ones.
    cards = {(t.take or t.compares).get("card") for t in shown} - {None}
    if cards:
        known = {t.id for t in shown}
        shown = [
            t
            for t in recent
            if t.id in known or (t.take or t.compares).get("card") in cards
        ]
    return {
        "annotations": [a.to_json() for a in annotations],
        "tasks": [t.to_json() for t in shown],
        **({} if space.hosted else {"cards": _cards(repo), "takes": takes.MOST}),
        "agents": _hosted_agents() if space.hosted else detect_agents(),
        "kinds": list(HUMAN_KINDS),
        "mode": "hosted" if space.hosted else "local",
        "worktree": (
            _worktree.status() if _worktree is not None and not space.hosted else None
        ),
    }


def _cards(repo: Path) -> List[Dict[str, Any]]:
    """What the board has to do; a file that cannot be read hides no thread."""

    from ..annotations import board

    try:
        return [asdict(card) for card in board.cards(repo)]
    except AnnotationError:
        log.exception("could not read the board of %s", repo)
        return []


@router.get("/api/repos/{repo_id}/annotations")
async def list_annotations(
    repo_id: str, request: Request, page: Optional[str] = None
) -> dict:
    space = await _space(request, repo_id)
    return await asyncio.to_thread(_state, space, page)


def _asked_in(space: Space, on: Dict[str, Any]) -> Place:
    """The worktree or branch an annotation is made in, which ``on["at"]``
    names; the Wiki's own checkout is written as no ``at`` at all."""

    at = on.pop("at", "") or ""
    if not isinstance(at, str):
        raise AnnotationError("on.at must be text")
    if at and space.hosted:
        raise AnnotationError("The hosted Wiki has only its own checkout")
    try:
        place = resolve(space.repo, at)
    except PlaceError as exc:
        raise AnnotationError(str(exc)) from exc
    if not place.is_source:
        # As the window spelled it, which is how it finds the annotation again.
        on["at"] = at.strip()
    return place


@router.post("/api/repos/{repo_id}/annotations")
async def create_annotation(repo_id: str, body: AnnotationIn, request: Request) -> dict:
    space = await _space(request, repo_id)
    repo = space.repo
    store = AnnotationStore(repo, space.state)

    def create() -> Any:
        if space.hosted and len(store.list()) >= HOSTED_MAX_ANNOTATIONS:
            raise AnnotationError(
                f"This browser has {HOSTED_MAX_ANNOTATIONS} annotations on this "
                "Wiki; resolve or delete some first"
            )
        if body.kind == COMMENT_KIND:
            if space.hosted:
                raise AnnotationError(
                    "Comments on a change need the Wiki on your machine"
                )
            return comments.write(
                repo, body.task or "", body.text, body.on, space.state
            )
        on = dict(body.on)
        state = ""
        place = _asked_in(space, on)
        if on.get("path") and place.folder is None:
            # A branch read from git: its code is as committed there.
            on["commit"] = place.commit
            state = "current"
        elif on.get("path"):
            # The panel shows the indexed code; anchor to the working tree.
            root = place.folder
            on["commit"] = head_commit(root)
            # About the whole file: there are no lines to follow.
            lines = on.get("start_line") or on.get("quote")
            found = locate(root, on) if lines else None
            if found is not None and found.state != "detached":
                on.update(
                    path=found.path,
                    start_line=found.start_line,
                    end_line=found.end_line,
                )
                # Remember the neighbours, to tell this code from copies of it.
                source = (root / found.path).read_text(
                    encoding="utf-8", errors="replace"
                )
                on["before"], on["after"] = context(
                    source.splitlines(), found.start_line, found.end_line
                )
                state = "current"
            elif found is not None:
                state = "detached"
        annotation = store.create(
            kind=body.kind, text=body.text, on=on, reply_to=body.reply_to or ""
        )
        if state:
            annotation = store.update(annotation.id, anchor_state=state)
        return annotation

    try:
        annotation = await asyncio.to_thread(create)
    except AnnotationError as exc:
        raise _fail(exc) from exc
    return annotation.to_json()


@router.patch("/api/repos/{repo_id}/annotations/{annotation_id}")
async def update_annotation(
    repo_id: str, annotation_id: str, body: AnnotationPatch, request: Request
) -> dict:
    space = await _space(request, repo_id)
    store = AnnotationStore(space.repo, space.state)
    changes = body.model_dump(exclude_none=True)

    def apply() -> dict:
        current = store.get(annotation_id)
        if current.author != "human" and set(changes) - {"status"}:
            raise AnnotationError("an agent's annotation can only be resolved")
        if ("text" in changes or "kind" in changes) and current.status == "dispatched":
            raise AnnotationError("this annotation is in a running task")
        if "kind" in changes and current.kind == COMMENT_KIND:
            raise AnnotationError("a comment on a change stays one")
        return store.update(annotation_id, **changes).to_json()

    try:
        return await asyncio.to_thread(apply)
    except AnnotationError as exc:
        raise _fail(exc) from exc


@router.delete("/api/repos/{repo_id}/annotations/{annotation_id}")
async def delete_annotation(repo_id: str, annotation_id: str, request: Request) -> dict:
    space = await _space(request, repo_id)
    store = AnnotationStore(space.repo, space.state)

    def remove() -> None:
        current = store.get(annotation_id)
        if current.author != "human" or current.status not in (
            "draft",
            "open",
            "failed",
        ):
            raise AnnotationError("only your own unsent annotations can be deleted")
        if any(a.reply_to == annotation_id for a in store.list()):
            raise AnnotationError("this annotation has replies; resolve it instead")
        store.delete(annotation_id)

    try:
        await asyncio.to_thread(remove)
    except AnnotationError as exc:
        raise _fail(exc) from exc
    return {"deleted": annotation_id}


def _pages_citing(
    repo_id: str,
) -> Callable[[Dict[str, List[tuple]]], List[Dict[str, Any]]]:
    """Pages whose citations reach the changed lines, not just the file.

    A file such as ``sessions.py`` is cited by most pages of a Wiki; a note on
    every one of them would be noise. A citation counts when its line range
    contains a changed line. A file's import header does not count: a page
    that cites it is not about the code that changed.
    """

    def find(changed: Dict[str, List[tuple]]) -> List[Dict[str, Any]]:
        assert _access is not None
        found = []
        # The repository's own docs too, by the code their sections link to:
        # a change there may leave a doc wrong, to update in the same change.
        docs: List[Dict[str, Any]] = []
        if _access.doc_links is not None:
            try:
                docs = [{**d, "doc": True} for d in _access.doc_links(repo_id)]
            except Exception:  # noqa: BLE001 - the Wiki's pages still count
                log.exception("could not read the doc links of %s", repo_id)
        # A doc is often a page already, citing only itself: its links to
        # code join that page rather than being dropped as a second copy.
        pages = list(_access.pages(repo_id))
        at = {page.get("id"): n for n, page in enumerate(pages)}
        for doc in docs:
            n = at.get(doc.get("id"))
            if n is None:
                pages.append(doc)
                continue
            page = pages[n]
            pages[n] = {
                **page,
                "doc": True,
                "citations": [
                    *(page.get("citations") or []),
                    *(doc.get("citations") or []),
                ],
            }
        for page in pages:
            hits = set()
            sections: List[str] = []
            # A design's planned file the change wrote: the page it builds.
            builds = sorted(set(page.get("plans") or ()) & set(changed))
            hits.update(builds)
            for citation in page.get("citations") or []:
                if citation.get("type") in _WHOLE_FILE_TYPES:
                    continue
                spans = changed.get(citation.get("file") or "")
                if not spans:
                    continue
                start = citation.get("start_line")
                end = citation.get("end_line") or start
                if not start:
                    continue
                if citation.get("type") == "doc_link" and start <= 1:
                    # A doc naming a whole module ("requests.models") is not
                    # about the lines that changed in it.
                    continue
                if any(start <= b and a <= end for a, b in spans):
                    hits.add(citation["file"])
                    section = citation.get("section")
                    if section and section not in sections:
                        sections.append(str(section))
            if hits:
                found.append(
                    {
                        "id": page["id"],
                        "title": page.get("title"),
                        "files": sorted(hits),
                        **({"builds": builds} if builds else {}),
                        **({"doc": True} if page.get("doc") else {}),
                        **(
                            {"sections": sections}
                            if page.get("doc") and sections
                            else {}
                        ),
                    }
                )
        return found

    return find


def _line(space: Space) -> str:
    """The queue a task waits in: one per repository (and hosted visitor)."""

    return f"{space.repo}\0{space.state or ''}"


def _capacity(space: Space) -> int:
    """How many tasks of one repository run at once.

    Each change has a worktree of its own, so a local Wiki runs several, as a
    person runs several agents in several worktrees (``CODENIB_TASK_PARALLEL``,
    3 by default). A hosted visitor's run one at a time.
    """

    if space.hosted:
        return 1
    try:
        return max(1, int(os.environ.get("CODENIB_TASK_PARALLEL", "") or 3))
    except ValueError:
        return 3


def _full(space: Space) -> bool:
    return _busy.get(_line(space), 0) >= _capacity(space)


def _launch(space: Space, task_id: str, agent: Any) -> bool:
    """Run a queued task now, or once a task of its repository ends.

    True when it started now. A task that already runs or waits is left alone:
    ``_recover`` may have found it queued just before its sender got here, and
    two runs of one task take each other's worktree away.
    """

    line = _line(space)
    with _running_lock:
        if task_id in _running:
            return False
        if _full(space):
            _running.add(task_id)
            _waiting.setdefault(line, []).append((task_id, agent))
            return False
        # Take the slot with the check, so two requests at once cannot both
        # find the repository idle and both start.
        _running.add(task_id)
        _busy[line] = _busy.get(line, 0) + 1
    _start(space, task_id, agent, reserved=True)
    return True


def _not_started(repo: Path, task_id: str, state: Optional[Path] = None) -> None:
    """Take back the mark of a run that was refused.

    Not where the task runs all the same, which may be why it was refused:
    that run ends by dropping the mark. Without it, ``_recover`` would take the
    task for one a restart cut off, and start a second agent in its worktree.
    """

    try:
        if TaskStore(repo, state).get(task_id).status in ("queued", "running"):
            return
    except AnnotationError:
        pass
    with _running_lock:
        _running.discard(task_id)


#: The person's own repositories by path, for a thread that a message wakes.
_spaces: Dict[str, Space] = {}


def _carry_on(repo: Path, task_id: str) -> bool:
    """Continue a resting thread with the messages of others that wait for
    it; False when it cannot go on."""

    space = _spaces.get(str(repo))
    if space is None:
        return False
    try:
        agent = _agent_of(TaskStore(repo).get(task_id))
        with _running_lock:
            if task_id in _running:
                return True  # its end hands them over
            _running.add(task_id)
        try:
            start_follow_up(repo, task_id, "", by_letter=True)
        except AnnotationError:
            _not_started(repo, task_id)
            raise
    except AnnotationError:
        log.info("a message cannot carry on task %s", task_id, exc_info=True)
        return False
    _start(space, task_id, agent, message="")
    return True


letters.on_wake(_carry_on)


def _join(space: Space, task_id: str) -> Task:
    """Merge a fork into its parent, now or after the parent's turn, or have
    its agent settle what conflicts first."""

    repo = Path(space.repo)
    words = settle_with_parent(repo, task_id)
    task = TaskStore(repo).get(task_id)
    if not words:
        return task
    agent = _agent_of(task)
    with _running_lock:
        _running.add(task_id)
    try:
        task = start_follow_up(repo, task_id, words)
    except AnnotationError:
        _not_started(repo, task_id)
        raise
    _start(space, task_id, agent, message=words)
    return task


def _after_turn(space: Space, task_id: str) -> None:
    """What waited for a thread's turn to end: its own merge into the thread
    it was forked from, those of its forks, and messages. Then it rests, and
    what it has in common with other threads takes their disk space only."""

    repo = Path(space.repo)
    tasks = TaskStore(repo)

    def join(each: str) -> None:
        try:
            _join(space, each)
        except AnnotationError as exc:
            not_joined(repo, each, str(exc))

    try:
        if tasks.get(task_id).joining == "settling" and settled(repo, task_id):
            join(task_id)
        # One at a time, each onto what the last one left.
        for fork in tasks.list():
            if fork.parent == task_id and fork.joining == "waiting":
                join(fork.id)
        letters.turn_over(repo, task_id)
    except Exception:  # noqa: BLE001 - they wait for the next turn
        log.exception("could not go on after task %s", task_id)
    try:
        made = takes.compare_once(repo, task_id)
        if made is not None:
            _launch(space, made.id, _agent_of(made))
    except Exception:  # noqa: BLE001 - the person can still ask for it
        log.exception("could not compare the versions of task %s", task_id)
    try:
        share_space(repo, task_id)
    except Exception:  # noqa: BLE001 - it only takes more room
        log.exception("could not share the files of task %s", task_id)
    try:
        park_idle(repo)
    except Exception:  # noqa: BLE001 - as above
        log.exception("could not put idle threads away")


def _start(
    space: Space,
    task_id: str,
    agent: Any,
    message: Optional[str] = None,
    reserved: bool = False,
) -> None:
    """Run the task, or continue it with ``message``, on a thread of its own;
    when it ends, the next task waiting in its repository starts.

    ``reserved``: the caller already counted this task in ``_busy``.
    """

    assert _access is not None
    access = _access
    repo, repo_id = space.repo, space.repo_id
    line = _line(space)

    def work() -> None:
        if not space.hosted:
            from .repo_memory import warm

            threading.Thread(
                target=warm, args=(repo,), name="codenib-warm", daemon=True
            ).start()
        try:
            if message is not None:
                follow_up(
                    repo,
                    task_id,
                    message,
                    agent=agent,
                    pages_citing=_pages_citing(repo_id),
                    state=space.state,
                    # A restart's own words never tell an agent to start.
                    worker=None if message == RESUME_MESSAGE else _agent_of,
                )
                return
            run_task(
                repo,
                task_id,
                agent=agent,
                page_lookup=lambda page_id: apply_edit(
                    repo, page_id, access.page(repo_id, page_id)
                ),
                pages_citing=_pages_citing(repo_id),
                repo_name=space.name,
                state=space.state,
                shared=space.hosted,
            )
        finally:
            forget = getattr(agent, "forget_key", None)
            if callable(forget):
                forget()
            with _running_lock:
                _running.discard(task_id)
                waiting = _waiting.get(line) or []
                following = waiting.pop(0) if waiting else None
                if not waiting:
                    _waiting.pop(line, None)
                # The next task takes over this slot; only an idle queue frees it.
                if following is None:
                    _busy[line] = max(0, _busy.get(line, 0) - 1)
                    if not _busy[line]:
                        del _busy[line]
            if following is not None:
                _start(space, *following, reserved=True)
            if not space.hosted:
                _after_turn(space, task_id)

    with _running_lock:
        _running.add(task_id)
        if not reserved:
            _busy[line] = _busy.get(line, 0) + 1
    threading.Thread(target=work, name=f"codenib-task-{task_id}", daemon=True).start()


def _hosted_agent(request: Request) -> SandboxedClaude:
    """The visitor's key, checked, in an agent that forgets it after the run."""

    header = request.headers.get("authorization", "")
    key = header[7:].strip() if header.lower().startswith("bearer ") else ""
    if not key:
        raise HTTPException(
            status_code=402,
            detail="Add your OpenRouter or Anthropic key to send this to Claude Code",
        )
    try:
        provider_of(key)
    except AnnotationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not sandbox_available():
        raise HTTPException(
            status_code=503, detail="This server cannot run Claude Code right now"
        )
    with _running_lock:
        now = time.monotonic()
        _hosted_runs[:] = [t for t in _hosted_runs if now - t < 3600]
        if len(_hosted_runs) >= HOSTED_MAX_PER_HOUR:
            raise HTTPException(
                status_code=429,
                detail="The hosted Wiki is busy; try again in a few minutes",
                headers={"Retry-After": "300"},
            )
        if len(_running) >= HOSTED_MAX_RUNNING:
            raise HTTPException(
                status_code=429,
                detail="Claude Code is answering other visitors; try again in a minute",
                headers={"Retry-After": "60"},
            )
    try:
        provider = check_key(key)
    except AnnotationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return SandboxedClaude(key, provider=provider)


def _check_mode(agent: str, mode: str) -> None:
    if agent in AGENTS and mode not in modes_of(agent):
        raise HTTPException(status_code=422, detail=f"{agent} has no mode {mode!r}")


@router.post("/api/repos/{repo_id}/tasks")
async def create_task(repo_id: str, body: TaskIn, request: Request) -> dict:
    space = await _space(request, repo_id)
    repo = space.repo
    local_agent = body.agent in AGENTS and not space.hosted
    if (
        body.agent != "claude-code"
        and not local_agent
        and (space.hosted or not os.environ.get("CODENIB_TASK_AGENT_COMMAND"))
    ):
        raise HTTPException(
            status_code=400, detail=f"No adapter for {body.agent!r} yet"
        )
    if body.effort and body.effort not in EFFORTS.get(body.agent, ()):
        raise HTTPException(
            status_code=422, detail=f"{body.agent} takes no effort {body.effort!r}"
        )
    _check_mode(body.agent, body.mode)
    agent: Any = None
    if space.hosted:
        agent = await asyncio.to_thread(_hosted_agent, request)

    def begin() -> dict:
        _recover(repo, space.state, space)
        routed = _route(space, body)
        if routed is not None:
            return routed
        # A local Wiki keeps a task sent while another runs, to run next; a
        # hosted visitor's waits for nothing and is refused.
        task = dispatch(
            repo,
            body.annotations,
            agent=body.agent,
            state=space.state,
            wait=not space.hosted,
            parent="" if space.hosted else body.parent,
            parent_turn="" if space.hosted else body.parent_turn,
            model="" if space.hosted else body.model,
            effort="" if space.hosted else body.effort,
            mode="" if space.hosted else body.mode,
        )
        if space.hosted:
            with _running_lock:
                _hosted_runs.append(time.monotonic())
            _start(space, task.id, agent)
        else:
            _launch(space, task.id, _agent_of(task))
        return task.to_json()

    try:
        return await asyncio.to_thread(begin)
    except AnnotationError as exc:
        if agent is not None:
            agent.forget_key()
        raise _fail(exc) from exc


def _agent_of(task: Task) -> Any:
    """The agent a stored task runs with: one that only reads while its plan
    waits for a go-ahead."""

    return agent_for(
        task.agent, task.model, task.effort, plan=task.planning, mode=task.mode
    )


def _route(space: Space, body: TaskIn) -> Optional[dict]:
    """Send one change request to the open change it is near, continuing that
    change's agent session in its worktree; None to make a task of its own."""

    if (
        space.hosted
        or body.separate
        or body.parent
        or body.mode == "plan"
        or len(body.annotations) != 1
    ):
        return None
    target = route_change(space.repo, body.annotations[0], state=space.state)
    if target is None or target.agent != body.agent:
        return None
    agent = _agent_of(target)
    with _running_lock:
        if _full(space):
            return None
        _running.add(target.id)
    message = attach_change(
        space.repo, target.id, body.annotations[0], state=space.state
    )
    try:
        task = start_follow_up(space.repo, target.id, message, state=space.state)
    except AnnotationError:
        # It could not continue after all: the request gets a task of its own.
        detach_change(space.repo, target.id, body.annotations[0], state=space.state)
        _not_started(space.repo, target.id, space.state)
        return None
    _start(space, task.id, agent, message=message)
    return {**task.to_json(), "routed": True}


@router.get("/api/repos/{repo_id}/agent-commands")
async def agent_commands_route(
    repo_id: str, request: Request, agent: str = "claude-code"
) -> dict:
    """The agent's slash commands and skills here, and the models it can run."""

    from ..annotations.commands import agent_commands

    space = await _space(request, repo_id)
    if space.hosted or agent not in AGENTS:
        return {"agent": agent, "commands": [], "models": []}
    return await asyncio.to_thread(agent_commands, agent, Path(space.repo))


class EnvironmentIn(BaseModel):
    # One of the environments the GET lists; "" to have CodeNib find it.
    python: str = Field(default="", max_length=4096)


@router.get("/api/repos/{repo_id}/environment")
async def environment_route(repo_id: str, request: Request) -> dict:
    """What a task in this repository runs in: its Python and its network."""

    from ..annotations.person_env import describe

    space = await _space(request, repo_id)
    _local_only(space)
    return await asyncio.to_thread(describe, Path(space.repo))


@router.post("/api/repos/{repo_id}/environment")
async def choose_environment_route(
    repo_id: str, body: EnvironmentIn, request: Request
) -> dict:
    """Run this repository's tasks on another of its Python environments."""

    from ..annotations.person_env import choose_python, describe

    space = await _space(request, repo_id)
    _local_only(space)
    try:
        await asyncio.to_thread(choose_python, Path(space.repo), body.python)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return await asyncio.to_thread(describe, Path(space.repo))


@router.get("/api/repos/{repo_id}/tasks/{task_id}")
async def get_task(repo_id: str, task_id: str, request: Request) -> dict:
    space = await _space(request, repo_id)
    try:
        return (
            await asyncio.to_thread(TaskStore(space.repo, space.state).get, task_id)
        ).to_json()
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class TaskPatch(BaseModel):
    #: The task's name; blank to go by its first request's words again.
    title: str = Field(max_length=200)


@router.patch("/api/repos/{repo_id}/tasks/{task_id}")
async def rename_task(
    repo_id: str, task_id: str, body: TaskPatch, request: Request
) -> dict:
    """Name a task, at any point in its life; nothing else about it changes."""

    space = await _space(request, repo_id)
    tasks = TaskStore(space.repo, space.state)
    title = " ".join(body.title.split())
    try:
        task = await asyncio.to_thread(tasks.update, task_id, title=title)
        # The versions of one card go by one name.
        for other in await asyncio.to_thread(
            takes.others, space.repo, task, space.state
        ):
            await asyncio.to_thread(tasks.update, other.id, title=title)
        return task.to_json()
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/repos/{repo_id}/tasks/{task_id}/diff")
async def get_task_diff(
    repo_id: str, task_id: str, request: Request, turn: bool = False
) -> dict:
    """The diff, and each hunk with whether it was accepted or discarded;
    with ``turn``, only what the last follow-up changed."""

    space = await _space(request, repo_id)
    try:
        return await asyncio.to_thread(review, space.repo, task_id, space.state, turn)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/repos/{repo_id}/tasks/{task_id}/pull-request")
async def get_task_pull_request(repo_id: str, task_id: str, request: Request) -> dict:
    """The title and description a pull request of this change would have, and
    the address of the one it has; nothing is pushed."""

    space = await _space(request, repo_id)
    try:
        return await asyncio.to_thread(
            pull_request_words, space.repo, task_id, space.state
        )
    except AnnotationError as exc:
        status = 404 if str(exc).startswith("no task") else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc


def _own_hunks(space: Space, task_id: str) -> tuple[Path, List[Dict[str, Any]]]:
    """A change's worktree and what it edited there itself; no hunks when it
    has no worktree any more."""

    task = look(space.repo, task_id, space.state)
    if task.kind != "change" or not task.worktree or not Path(task.worktree).is_dir():
        return Path(space.repo), []
    found = review(space.repo, task_id, space.state)["hunks"]
    return Path(task.worktree), [hunk for hunk in found if not hunk.get("pulled")]


def _uses(space: Space) -> Any:
    """Who uses a symbol, from the project's graph where there is one."""

    try:
        graph = _access.graph(space.repo_id) if _access and _access.graph else None
        return graph_uses(graph) if graph is not None else None
    except Exception:  # noqa: BLE001 - the files say it too, less exactly
        log.exception("could not read the symbol graph of %s", space.repo_id)
        return None


def _reach(space: Space, task_id: str) -> List[Dict[str, Any]]:
    worktree, hunks = _own_hunks(space, task_id)
    return reach(worktree, hunks, _uses(space)) if hunks else []


def _kernels(space: Space, task_id: str) -> Dict[str, Any]:
    worktree, hunks = _own_hunks(space, task_id)
    return kernels(worktree, hunks, lambda: _uses(space))


@router.get("/api/repos/{repo_id}/tasks/{task_id}/reach")
async def get_task_reach(repo_id: str, task_id: str, request: Request) -> dict:
    """Code the change did not touch that uses the functions it edited."""

    space = await _space(request, repo_id)
    try:
        return {"places": await asyncio.to_thread(_reach, space, task_id)}
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/repos/{repo_id}/tasks/{task_id}/kernels")
async def get_task_kernels(repo_id: str, task_id: str, request: Request) -> dict:
    """The GPU kernels the functions this change edited are compiled into."""

    space = await _space(request, repo_id)
    try:
        return await asyncio.to_thread(_kernels, space, task_id)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _data_path(space: Space, task_id: str) -> Dict[str, Any]:
    worktree, hunks = _own_hunks(space, task_id)
    return data_path(worktree, hunks, lambda: _uses(space))


@router.get("/api/repos/{repo_id}/tasks/{task_id}/data-path")
async def get_task_data_path(repo_id: str, task_id: str, request: Request) -> dict:
    """Which memory each line of the kernel code this change edited goes to."""

    space = await _space(request, repo_id)
    try:
        return await asyncio.to_thread(_data_path, space, task_id)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/repos/{repo_id}/tasks/{task_id}/search")
async def read_task_search(repo_id: str, task_id: str, request: Request) -> dict:
    """Read again the search this thread shows, at the measuring service that
    holds it (``codenib.tune.service``). The window asks while the thread is
    looked at. A read that fails leaves what was shown, and so does one that
    answers after the thread came to follow another search."""

    space = await _local_space(request, repo_id)
    tasks = TaskStore(space.repo, space.state)
    try:
        source = (await asyncio.to_thread(tasks.get, task_id)).trials.get("source")
        if not source:
            raise HTTPException(status_code=409, detail="This thread shows no search")
        found = await measuring.read(source["service"], source["search"])
        shown = await asyncio.to_thread(measuring.show, tasks, task_id, found, source)
        return {"trials": shown}
    except measuring.ServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _own_kernels(space: Space, task_id: str) -> tuple:
    worktree, hunks = _own_hunks(space, task_id)
    found = kernels(worktree, hunks, lambda: _uses(space))["kernels"] if hunks else []
    return Tune(TaskStore(space.repo, space.state), task_id), worktree, hunks, found


@router.get("/api/repos/{repo_id}/tasks/{task_id}/measure")
async def get_task_measure(repo_id: str, task_id: str, request: Request) -> dict:
    """The kernel of this change that can be measured without its agent, and
    what it would run on."""

    space = await _space(request, repo_id)
    if space.hosted:
        return {}
    try:
        found = await asyncio.to_thread(
            lambda: tuned_change.can(*_own_kernels(space, task_id))
        )
        return found or {}
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class Measuring(BaseModel):
    #: What tells this version from the others: what the person asked for.
    title: str = Field(default="", max_length=400)


@router.post("/api/repos/{repo_id}/tasks/{task_id}/measure")
async def measure_task(
    repo_id: str, task_id: str, body: Measuring, request: Request
) -> dict:
    """Run the kernel of a change beside what it was, on this machine."""

    space = await _space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=403, detail="Kernels run only in the app on your machine"
        )

    def run() -> Dict[str, Any]:
        task = look(space.repo, task_id, space.state)
        if task.status in ("queued", "running"):
            raise HTTPException(
                status_code=409, detail="The agent is working in this worktree"
            )
        tuned_change.measure(*_own_kernels(space, task_id), body.title.strip())
        return TaskStore(space.repo, space.state).get(task_id).trials

    try:
        return {"trials": await asyncio.to_thread(run)}
    except (BuildError, LaunchError, RunError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _left_behind(space: Space, task_id: str) -> List[Dict[str, Any]]:
    task = look(space.repo, task_id, space.state)
    if task.kind != "change" or not task.worktree or not Path(task.worktree).is_dir():
        return []
    found = review(space.repo, task_id, space.state)["hunks"]
    hunks = [hunk for hunk in found if not hunk.get("pulled")]
    return left_behind(Path(space.repo), Path(task.worktree), hunks) if hunks else []


@router.get("/api/repos/{repo_id}/tasks/{task_id}/docs")
async def get_task_docs(repo_id: str, task_id: str, request: Request) -> dict:
    """Documents that name something this change took away."""

    space = await _space(request, repo_id)
    try:
        return {"docs": await asyncio.to_thread(_left_behind, space, task_id)}
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


#: The most of a file ``GET .../tasks/{id}/file`` returns.
TASK_FILE_BYTES = 2_000_000


def _read_in_worktree(worktree: Path, path: str) -> Dict[str, Any]:
    """A text file in a change's worktree, for reading beside the task."""

    root = worktree.resolve()
    target = (root / path).resolve()
    if not target.is_relative_to(root) or target == root:
        raise HTTPException(status_code=400, detail="Not a file in the worktree")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="The change deleted this file")
    with target.open("rb") as handle:
        data = handle.read(TASK_FILE_BYTES + 1)
    if b"\0" in data[:8000]:
        return {"path": path, "binary": True, "text": "", "truncated": False}
    truncated = len(data) > TASK_FILE_BYTES
    text = data[:TASK_FILE_BYTES].decode("utf-8", errors="replace")
    return {"path": path, "binary": False, "text": text, "truncated": truncated}


@router.get("/api/repos/{repo_id}/tasks/{task_id}/file")
async def get_task_file(
    repo_id: str, task_id: str, request: Request, path: str
) -> dict:
    """A file as the change left it in its worktree."""

    space = await _space(request, repo_id)
    try:
        task = await asyncio.to_thread(look, space.repo, task_id, space.state)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not task.worktree or not Path(task.worktree).is_dir():
        raise HTTPException(
            status_code=404, detail="This change no longer has a worktree"
        )
    return await asyncio.to_thread(_read_in_worktree, Path(task.worktree), path)


RUN_SECONDS = 120
RUN_BYTES = 100_000


class RunIn(BaseModel):
    command: str = Field(min_length=1, max_length=4000)


def _run_in_worktree(worktree: Path, command: str) -> dict:
    """``command`` in the person's login shell, in the change's worktree: its
    exit code and output (the last RUN_BYTES of it), stopped after
    RUN_SECONDS."""

    shell = os.environ.get("SHELL") or "/bin/sh"
    if not Path(shell).is_file():
        shell = "/bin/sh"
    started = time.monotonic()
    process = subprocess.Popen(
        # A login profile may change folder before the command runs.
        [shell, "-lc", f"cd {shlex.quote(str(worktree))}\n{command}"],
        cwd=worktree,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    timed_out = False
    try:
        raw, _ = process.communicate(timeout=RUN_SECONDS)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(process.pid, 9)
        except OSError:
            process.kill()
        raw, _ = process.communicate()
    truncated = len(raw) > RUN_BYTES
    output = raw[-RUN_BYTES:].decode("utf-8", errors="replace")
    return {
        "command": command,
        "exit": process.returncode,
        "output": output,
        "truncated": truncated,
        "timed_out": timed_out,
        "seconds": round(time.monotonic() - started, 2),
    }


@router.post("/api/repos/{repo_id}/tasks/{task_id}/run")
async def run_in_task(
    repo_id: str, task_id: str, body: RunIn, request: Request
) -> dict:
    """Run a shell command in the change's worktree, as Delta's ``!command``:
    on this machine only, and not while the agent is editing there."""

    space = await _space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=403, detail="Commands run only in the app on your machine"
        )
    try:
        task = await asyncio.to_thread(look, space.repo, task_id, space.state)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not task.worktree or not Path(task.worktree).is_dir():
        raise HTTPException(
            status_code=404, detail="This change no longer has a worktree"
        )
    if task.status in ("queued", "running"):
        raise HTTPException(
            status_code=409, detail="The agent is working in this worktree"
        )
    return await asyncio.to_thread(_run_in_worktree, Path(task.worktree), body.command)


@router.post("/api/repos/{repo_id}/tasks/{task_id}/checks")
async def check_task_again(repo_id: str, task_id: str, request: Request) -> dict:
    """Run the change's tests again, on this machine only."""

    space = await _space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=403, detail="Tests run only in the app on your machine"
        )
    try:
        task = await asyncio.to_thread(TaskStore(space.repo, space.state).get, task_id)
        if task.status in ("queued", "running"):
            raise HTTPException(
                status_code=409, detail="The agent is working in this worktree"
            )
        task = await asyncio.to_thread(check_again, space.repo, task_id, space.state)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"checks": task.checks}


class PictureIn(BaseModel):
    # Base64, as the window reads a pasted or dropped file.
    data: str = Field(min_length=1, max_length=pictures.MAX_BYTES * 4 // 3 + 4)


def _pasted(space: Space) -> Path:
    """Where the pictures a person puts in their messages are kept."""

    return repo_state_dir(space.repo) / pictures.FOLDER


@router.post("/api/repos/{repo_id}/pictures")
async def keep_picture(repo_id: str, body: PictureIn, request: Request) -> dict:
    """Keep a picture for a message; ``path`` is what the message names."""

    space = await _space(request, repo_id)
    _local_only(space)
    path = await asyncio.to_thread(pictures.save, _pasted(space), body.data)
    if path is None:
        raise HTTPException(
            status_code=400, detail="Only PNG, JPEG, GIF and WebP pictures up to 5 MB"
        )
    return {"path": str(path)}


class FileIn(BaseModel):
    name: str = Field(min_length=1, max_length=1000)
    # Base64; an empty file is one too.
    data: str = Field(max_length=pictures.MAX_FILE * 4 // 3 + 4)


@router.post("/api/repos/{repo_id}/attachments")
async def keep_file(repo_id: str, body: FileIn, request: Request) -> dict:
    """Keep any file for a message; ``path`` is where its agent opens it."""

    space = await _space(request, repo_id)
    _local_only(space)
    folder = repo_state_dir(space.repo) / pictures.FILES
    path = await asyncio.to_thread(pictures.save_file, folder, body.name, body.data)
    if path is None:
        raise HTTPException(status_code=400, detail="Only files up to 20 MB")
    return {"path": str(path)}


@router.get("/api/repos/{repo_id}/attachments/{key}")
async def get_file(repo_id: str, key: str, request: Request) -> dict:
    """A file kept for a message, to send along to another machine."""

    space = await _local_space(request, repo_id)
    folder = repo_state_dir(space.repo) / pictures.FILES
    data = await asyncio.to_thread(pictures.read_file, folder, key)
    if data is None:
        raise HTTPException(status_code=404, detail="That file is gone")
    return {"data": data}


@router.get("/api/repos/{repo_id}/pictures/{name}")
async def get_picture(
    repo_id: str, name: str, request: Request, task: str = ""
) -> dict:
    """A picture of a message or, with ``task``, one its agent looked at."""

    space = await _space(request, repo_id)
    _local_only(space)
    folder = _pasted(space)
    if task:
        try:
            run_dir = TaskStore(space.repo, space.state).run_dir(task)
        except AnnotationError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        folder = run_dir / pictures.FOLDER
    found = await asyncio.to_thread(pictures.read, folder, name)
    if found is None:
        raise HTTPException(status_code=404, detail="That picture is gone")
    return found


@router.get("/api/repos/{repo_id}/tasks/{task_id}/session")
async def get_task_session(repo_id: str, task_id: str, request: Request) -> dict:
    """What the task's agent works with: its model, how full its context is,
    its MCP servers, skills and memory, and which of them it used."""

    space = await _space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=403, detail="Shown only in the app on your machine"
        )

    def read() -> dict:
        tasks = TaskStore(space.repo, space.state)
        task = tasks.get(task_id)
        folder = own_worktree(space.repo, task) or space.repo
        run_dir = tasks.run_dir(task.id)
        return session_view(run_dir, task.agent, folder, task.session or "")

    try:
        return await asyncio.to_thread(read)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/api/repos/{repo_id}/tasks/{task_id}/patch")
async def get_task_patch(repo_id: str, task_id: str, request: Request) -> Response:
    """The change, without discarded hunks, as a file for ``git apply``."""

    space = await _space(request, repo_id)
    try:
        patch = await asyncio.to_thread(kept_patch, space.repo, task_id, space.state)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not patch:
        raise HTTPException(status_code=404, detail="This task changed no code")
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", space.repo_id)[:60]
    return Response(
        patch.encode("utf-8", "surrogateescape"),
        media_type="text/x-diff; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="codenib-{name}-{task_id.lower()}.patch"'
            ),
            "Cache-Control": "no-store",
        },
    )


#: Events a page of ``GET .../events`` holds at most.
EVENTS_PAGE = 500
#: And about how many bytes of JSON: one event's text may be 20 kB, and the
#: desktop app's proxy refuses a reply over 10 MB, which froze the log.
EVENTS_BYTES = 1_000_000


#: Seconds a repository's ``_file_pages`` serve before they are found again.
FILE_PAGES_TTL = 30.0
#: Seconds a reader of an agent's steps waits for them.
FILE_PAGES_WAIT = 0.5

_pages_lock = threading.Lock()
_pages_known: Dict[str, tuple] = {}
_pages_finding: Dict[str, threading.Thread] = {}


def _file_pages_soon(repo_id: str) -> Dict[str, List[Dict[str, Any]]]:
    """``_file_pages`` as last found. Reading every document of a large
    repository takes many seconds, and an agent's steps never wait for it."""

    def find() -> None:
        try:
            found = _file_pages(repo_id)
            with _pages_lock:
                _pages_known[repo_id] = (time.monotonic(), access, found)
        except Exception:  # noqa: BLE001 - the steps matter more
            log.exception("could not list the pages of %s", repo_id)
        finally:
            with _pages_lock:
                _pages_finding.pop(repo_id, None)

    access = _access
    with _pages_lock:
        known = _pages_known.get(repo_id)
        if known and known[1] is not access:
            known = None
        if known and time.monotonic() - known[0] < FILE_PAGES_TTL:
            return known[2]
        finding = _pages_finding.get(repo_id)
        if finding is None:
            finding = threading.Thread(target=find, daemon=True)
            _pages_finding[repo_id] = finding
            finding.start()
    if known:
        return known[2]
    finding.join(FILE_PAGES_WAIT)
    with _pages_lock:
        known = _pages_known.get(repo_id)
    return known[2] if known and known[1] is access else {}


def _file_pages(repo_id: str) -> Dict[str, List[Dict[str, Any]]]:
    """Each cited file -> the Wiki pages citing it: ``[{"id", "title"}]``."""

    assert _access is not None
    found: Dict[str, List[Dict[str, Any]]] = {}
    for page in _access.pages(repo_id):
        files = {c.get("file") for c in page.get("citations") or [] if c.get("file")}
        for name in sorted(files):
            found.setdefault(name, []).append(
                {"id": page["id"], "title": page.get("title")}
            )
    return found


@router.get("/api/repos/{repo_id}/task-search")
async def search_task_steps(repo_id: str, request: Request, q: str = "") -> dict:
    """Tasks whose steps (what the agent said, ran, read or edited, and the
    person's messages) mention every word of ``q``, newest first."""

    space = await _space(request, repo_id)

    def search() -> dict:
        tasks = TaskStore(space.repo, space.state)
        logs = {t.id: tasks.run_dir(t.id) / EVENTS_FILE for t in tasks.list()}
        return {"hits": search_logs(logs, q[:200])}

    return await asyncio.to_thread(search)


#: The longest one request for a task's steps is held until there is news, how
#: often it looks, and when a mere count of words is news enough.
EVENTS_WAIT = 20.0
EVENTS_LOOK = 0.04
EVENTS_COUNT = 1.0


def _task_stamp(tasks: TaskStore, task_id: str) -> str:
    """Differs once there is anything new to tell of a task: a step, more of
    what its agent is saying, something else that it does, another status."""

    marks = []
    for path in (tasks.run_dir(task_id) / EVENTS_FILE, tasks.path(task_id)):
        try:
            told = path.stat()
        except OSError:
            marks.append("")
            continue
        mark = f"{told.st_size:x}"
        # The steps are only ever added to. Their file's time moves a moment
        # before its size does, when the new step cannot be read yet.
        if path.name != EVENTS_FILE:
            mark += f".{told.st_mtime_ns:x}"
        marks.append(mark)
    now = f"{saying(task_id)}\0{doing_stamp(task_id)}".encode("utf-8", "replace")
    return "-".join([*marks, f"{zlib.crc32(now):x}"])


async def _news(request: Request, space: Space, task_id: str, seen: str, wait: float):
    """Wait until a task's stamp is no longer ``seen``, for ``wait`` at most."""

    tasks = TaskStore(space.repo, space.state)
    leaving = getattr(request.app.state, "leaving", None)
    start = time.monotonic()
    count = (doing(task_id) or {}).get("tokens")
    while _task_stamp(tasks, task_id) == seen:
        waited = time.monotonic() - start
        if waited >= min(wait, EVENTS_WAIT) or (leaving is not None and leaving()):
            return
        if waited >= EVENTS_COUNT and count != (doing(task_id) or {}).get("tokens"):
            return
        await asyncio.sleep(EVENTS_LOOK)


@router.get("/api/repos/{repo_id}/tasks/{task_id}/events")
async def get_task_events(
    repo_id: str,
    task_id: str,
    request: Request,
    after: int = 0,
    wait: float = 0,
    seen: str = "",
) -> dict:
    """What the agent did after event ``after``: files read and edited,
    commands run, what it said, and the person's follow-up messages.

    ``next`` is the ``after`` to ask with next; it moves past events that are
    left out, so a reader never asks for the same ones twice. ``more`` is
    true when this page stopped short and the next one can be asked for at
    once. ``done`` is true once the task stopped running and every event is
    out. ``saying`` is what the agent is in the middle of saying, not yet an
    event. A ``read`` or ``edit`` event lists the Wiki pages citing its file.
    ``doing`` is what the agent does at this moment (``annotations.doing``).

    With ``wait``, the answer has a ``stamp``; asked again with that as
    ``seen``, it is held for that many seconds or until there is news, so a
    reader learns of a step as it is taken without asking over and over.
    """

    space = await _space(request, repo_id)
    if wait > 0 and seen:
        try:
            await _news(request, space, task_id, seen, wait)
        except AnnotationError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    def read() -> dict:
        _recover(space.repo, space.state, space)
        tasks = TaskStore(space.repo, space.state)
        # The status first: events written before it ended are then all read.
        task = tasks.get(task_id)
        log_path = tasks.run_dir(task.id) / EVENTS_FILE
        # Before all else is read: what comes meanwhile is news again.
        mark = _task_stamp(tasks, task.id) if wait > 0 else ""
        now = doing(task.id)
        # Before the events: words that end meanwhile are then among them.
        words = saying(task.id).strip()
        raw = EventLog(log_path).read(after=max(after, 0), limit=EVENTS_PAGE)
        events: List[Dict[str, Any]] = []
        size = 0
        for event in raw:
            size += len(json.dumps(event, ensure_ascii=False))
            if events and size > EVENTS_BYTES:
                break
            events.append(event)
        more = len(events) < len(raw) or len(raw) >= EVENTS_PAGE
        if any(e.get("path") and e["kind"] in ("read", "edit") for e in events):
            pages = _file_pages_soon(space.repo_id)
            for event in events:
                if event["kind"] in ("read", "edit") and event.get("path"):
                    event["pages"] = pages.get(event["path"], [])
        finished = task.status not in ("queued", "running")
        # The agent reading CodeNib's own notes (the prompt names them) is
        # not a step the person needs to see.
        shown = [
            e for e in events if not str(e.get("path") or "").startswith(".codenib/")
        ]
        if any(
            str(e.get("text") or "").startswith(words)
            for e in events
            if e["kind"] in ("text", "result") and not e.get("within")
        ):
            words = ""
        return {
            "events": shown,
            "saying": words if not finished and not more else "",
            "next": events[-1]["seq"] if events else max(after, 0),
            "more": more,
            "done": finished and not more,
            "status": task.status,
            **({"stamp": mark} if mark else {}),
            **({"doing": now} if now and not finished else {}),
        }

    try:
        return await asyncio.to_thread(read)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class ThreadsIn(BaseModel):
    here: str
    threads: List[Dict[str, Any]] = Field(max_length=200)


@router.put("/api/repos/{repo_id}/elsewhere")
async def set_elsewhere(repo_id: str, body: ThreadsIn, request: Request) -> dict:
    """What the app knows of the other machines; what waits to go there."""

    space = await _local_space(request, repo_id)
    repo = Path(space.repo)

    def note() -> dict:
        travel.set_elsewhere(repo, body.here, body.threads)
        return {"letters": travel.outbox(repo)}

    return await asyncio.to_thread(note)


@router.post("/api/repos/{repo_id}/letters")
async def letter_arrives(repo_id: str, body: Dict[str, Any], request: Request) -> dict:
    space = await _local_space(request, repo_id)
    try:
        why = await asyncio.to_thread(letters.arrived, Path(space.repo), body)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="not a message") from exc
    except AnnotationError as exc:
        raise _fail(exc) from exc
    return {"held": why}


@router.delete("/api/repos/{repo_id}/letters/{letter_id}")
async def letter_sent(repo_id: str, letter_id: str, request: Request) -> dict:
    space = await _local_space(request, repo_id)
    await asyncio.to_thread(travel.sent, Path(space.repo), letter_id)
    return {}


class HaveIn(BaseModel):
    have: List[str] = Field(default_factory=list, max_length=1000)


@router.get("/api/repos/{repo_id}/commits")
async def known_commits(repo_id: str, request: Request) -> dict:
    space = await _local_space(request, repo_id)
    return {"have": await asyncio.to_thread(travel.known, Path(space.repo))}


@router.post("/api/repos/{repo_id}/tasks/{task_id}/parcel")
async def pack_task(repo_id: str, task_id: str, body: HaveIn, request: Request) -> dict:
    space = await _local_space(request, repo_id)
    try:
        return await asyncio.to_thread(
            travel.pack, Path(space.repo), task_id, body.have
        )
    except AnnotationError as exc:
        raise _fail(exc) from exc


class ArrivalIn(BaseModel):
    parcel: Dict[str, Any]
    agent: str = ""
    model: str = ""
    effort: str = ""
    mode: str = ""
    #: The thread here that it is merged into: it comes home.
    parent: str = ""


@router.post("/api/repos/{repo_id}/arrivals")
async def task_arrives(repo_id: str, body: ArrivalIn, request: Request) -> dict:
    space = await _local_space(request, repo_id)
    agent = body.agent or str(body.parcel.get("agent") or "")
    if agent not in AGENTS:
        raise HTTPException(status_code=422, detail=f"No adapter for {agent!r} yet")
    if body.effort and body.effort not in EFFORTS.get(agent, ()):
        raise HTTPException(status_code=422, detail=f"{agent} takes no such effort")
    _check_mode(agent, body.mode)

    def take() -> dict:
        task = travel.arrive(
            Path(space.repo),
            body.parcel,
            agent=agent,
            model=body.model,
            effort=body.effort,
            mode=body.mode,
            parent=body.parent,
        )
        return (_join(space, task.id) if body.parent else task).to_json()

    try:
        return await asyncio.to_thread(take)
    except AnnotationError as exc:
        raise _fail(exc) from exc


class WentIn(BaseModel):
    to: str


@router.post("/api/repos/{repo_id}/tasks/{task_id}/went")
async def task_went(repo_id: str, task_id: str, body: WentIn, request: Request) -> dict:
    space = await _local_space(request, repo_id)
    try:
        task = await asyncio.to_thread(travel.went, Path(space.repo), task_id, body.to)
    except AnnotationError as exc:
        raise _fail(exc) from exc
    return task.to_json()


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    # The person pressed "Carry out the plan": nothing is left to judge.
    go: bool = False
    # The comments on lines of the change that the text is made of, by id.
    comments: List[str] = Field(default_factory=list, max_length=200)


@router.post("/api/repos/{repo_id}/tasks/{task_id}/messages")
async def send_task_message(
    repo_id: str, task_id: str, body: MessageIn, request: Request
) -> dict:
    """Continue a change's agent session in its worktree with a message."""

    space = await _space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=409,
            detail="Follow-up messages need the Wiki on your machine",
        )

    def begin() -> dict:
        _recover(space.repo, space.state, space)
        # 404 when there is no such task.
        task = TaskStore(space.repo, space.state).get(task_id)
        agent = _agent_of(replace(task, approved=task.approved or body.go))
        # Counted as running before it is marked so, or a concurrent
        # ``_recover`` would take it for one a restart cut off.
        with _running_lock:
            _running.add(task_id)
        try:
            task = start_follow_up(
                space.repo,
                task_id,
                body.text,
                state=space.state,
                go=body.go,
                asked=body.comments,
            )
        except AnnotationError as exc:
            _not_started(space.repo, task_id, space.state)
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        _start(space, task.id, agent, message=body.text)
        return task.to_json()

    try:
        return await asyncio.to_thread(begin)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class SteerIn(BaseModel):
    id: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
    text: str = Field(min_length=1, max_length=20_000)
    comments: List[str] = Field(default_factory=list, max_length=200)


@router.post("/api/repos/{repo_id}/tasks/{task_id}/steer")
async def steer_task_run(
    repo_id: str, task_id: str, body: SteerIn, request: Request
) -> dict:
    """Say something to the agent while it works; ``status`` as in
    ``runner.steer_task``. The sender chooses ``id``, so asking twice is safe."""

    space = await _space(request, repo_id)
    if space.hosted:
        return {"status": "later"}
    try:
        status = await asyncio.to_thread(
            steer_task,
            space.repo,
            task_id,
            body.id,
            body.text,
            space.state,
            body.comments,
        )
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": status}


@router.delete("/api/repos/{repo_id}/tasks/{task_id}/steer/{message_id}")
async def take_back_message(
    repo_id: str, task_id: str, message_id: str, request: Request
) -> dict:
    """Take back a message the agent has not heard yet."""

    space = await _space(request, repo_id)
    try:
        taken = await asyncio.to_thread(
            take_back, space.repo, task_id, message_id, space.state
        )
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"taken": taken}


class SettingsIn(BaseModel):
    model: Optional[str] = Field(
        default=None, max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9._:\[\]-]*)?$"
    )
    effort: Optional[str] = Field(default=None, max_length=32)
    mode: Optional[Mode] = None
    #: Another agent goes on with the thread.
    agent: Optional[str] = Field(default=None, max_length=32)


@router.post("/api/repos/{repo_id}/tasks/{task_id}/settings")
async def set_task_route(
    repo_id: str, task_id: str, body: SettingsIn, request: Request
) -> dict:
    """Change the agent, the model, the effort or the mode of its next turn."""

    space = await _space(request, repo_id)
    _local_only(space)

    def change() -> dict:
        task = TaskStore(space.repo, space.state).get(task_id)
        if body.agent and body.agent != task.agent:
            if body.agent not in AGENTS:
                raise HTTPException(
                    status_code=422, detail=f"No adapter for {body.agent!r} yet"
                )
            try:
                task = hand_over(space.repo, task_id, body.agent, space.state)
            except AnnotationError as exc:
                raise HTTPException(status_code=409, detail=str(exc)) from exc
        if body.effort and body.effort not in EFFORTS.get(task.agent, ()):
            raise HTTPException(
                status_code=422, detail=f"{task.agent} takes no effort {body.effort!r}"
            )
        _check_mode(task.agent, body.mode or "")
        changes = body.model_dump(exclude_none=True, exclude={"agent"})
        return set_task(space.repo, task_id, space.state, **changes).to_json()

    try:
        return await asyncio.to_thread(change)
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


class AnswerIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    allow: bool
    # Not to be asked about the like again in this turn.
    always: bool = False


@router.post("/api/repos/{repo_id}/tasks/{task_id}/answer")
async def answer_ask_route(
    repo_id: str, task_id: str, body: AnswerIn, request: Request
) -> dict:
    """Allow, or refuse, what the agent asked for in an ``ask`` event."""

    space = await _space(request, repo_id)
    _local_only(space)
    try:
        heard = await asyncio.to_thread(
            answer_ask,
            space.repo,
            task_id,
            body.id,
            allow=body.allow,
            always=body.always,
            state=space.state,
        )
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if not heard:
        raise HTTPException(status_code=409, detail="the agent no longer waits for it")
    return {"answered": True}


@router.post("/api/repos/{repo_id}/tasks/{task_id}/stop")
async def stop_task_run(repo_id: str, task_id: str, request: Request) -> dict:
    """Stop the agent working on a change, as Esc does in a terminal."""

    space = await _space(request, repo_id)
    try:
        stopped = await asyncio.to_thread(
            stop_task, space.repo, task_id, space.state, shared=space.hosted
        )
    except AnnotationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"stopped": stopped}


@router.post("/api/repos/{repo_id}/tasks/{task_id}/wake")
async def wake_task(repo_id: str, task_id: str, request: Request) -> dict:
    """Make the worktree of a thread that was idle for long again."""

    space = await _space(request, repo_id)
    try:
        task = await asyncio.to_thread(wake, space.repo, task_id, space.state)
    except AnnotationError as exc:
        status = 404 if str(exc).startswith("no task") else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc
    return task.to_json()


@router.delete("/api/repos/{repo_id}/tasks/{task_id}/worktree")
async def drop_task_worktree(
    repo_id: str, task_id: str, request: Request, delete_branch: bool = False
) -> dict:
    """Remove a parked task's worktree; its branch too with ``delete_branch``."""

    space = await _space(request, repo_id)
    try:
        return (
            await asyncio.to_thread(
                drop_worktree,
                space.repo,
                task_id,
                delete_branch=delete_branch,
                state=space.state,
                shared=space.hosted,
            )
        ).to_json()
    except AnnotationError as exc:
        status = 404 if str(exc).startswith("no task") else 409
        raise HTTPException(status_code=status, detail=str(exc)) from exc


class HunksIn(BaseModel):
    hunks: List[str] = Field(default_factory=list, max_length=500)
    #: accept: ``apply`` (the default), ``merge``, ``pull_request`` or, for a
    #: fork, ``parent``.
    mode: Optional[Literal["apply", "merge", "pull_request", "parent"]] = None
    #: accept with ``pull_request``: its title and description as the person
    #: confirmed them; the agent's when left out.
    title: Optional[str] = Field(default=None, max_length=256)
    body: Optional[str] = Field(default=None, max_length=65_536)
    #: reject: keep the task's branch after its worktree is removed.
    keep_branch: bool = False


@router.post("/api/repos/{repo_id}/tasks/{task_id}/versions/{version}/keep")
async def keep_version(
    repo_id: str, task_id: str, version: str, request: Request
) -> dict:
    """Make one version of a kernel what the change holds, measured again on
    this machine first; version 0 is the code before."""

    space = await _space(request, repo_id)
    _local_only(space)
    try:
        task = await asyncio.to_thread(
            versions.keep, space.repo, task_id, version, space.state
        )
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return task.to_json()


@router.post("/api/repos/{repo_id}/tasks/{task_id}/{decision}")
async def decide_task(
    repo_id: str,
    task_id: str,
    decision: Literal["accept", "reject"],
    request: Request,
    body: Optional[HunksIn] = None,
) -> dict:
    """Accept or discard the hunks named, or every undecided hunk.

    ``accept`` takes ``mode``: ``apply`` (the default, so older clients keep
    applying hunks to the working tree), ``merge`` or ``pull_request``, which
    take the whole change; ``pull_request`` also takes its ``title`` and
    ``body``. ``reject`` takes ``keep_branch``.
    """

    space = await _space(request, repo_id)
    hunks = (body.hunks if body else None) or None

    def decide() -> Any:
        if decision == "reject":
            return reject(
                space.repo,
                task_id,
                hunks,
                space.state,
                space.hosted,
                keep_branch=bool(body and body.keep_branch),
            )
        if body and body.mode == "parent" and not space.hosted:
            return _join(space, task_id)
        return accept(
            space.repo,
            task_id,
            hunks,
            space.state,
            space.hosted,
            mode=(body.mode if body else None) or "apply",
            title=body.title if body else None,
            body=body.body if body else None,
        )

    try:
        return (await asyncio.to_thread(decide)).to_json()
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# --- Generated pages become repository docs --------------------------------

_PROMOTE = (
    "Write this Wiki page into the repository's own documentation as `{path}`, "
    "so it is kept and reviewed with the code. Start from the page as shown "
    "and the code it cites. Check every statement against the code and leave "
    "out what you cannot confirm. Write for a reader of the repository's "
    "docs: no evidence markers, and name code as relative links to its files. "
    "If the repository lists its documents in a navigation file such as "
    "mkdocs.yml, add the new page there. Change nothing else."
)
_DOC_PATH = re.compile(r"\A[A-Za-z0-9_][A-Za-z0-9_./-]{0,200}\.md\Z")


class PromoteIn(BaseModel):
    agent: str = "claude-code"
    #: Where the document goes; ``docs/<page title>.md`` when left out.
    path: Optional[str] = Field(default=None, max_length=200)
    #: Send it to the agent now; else leave it as a draft change request.
    send: bool = True


def _promotion_path(repo: Path, page: Dict[str, Any], page_id: str) -> str:
    title = str(page.get("title") or page_id)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or page_id
    candidate, number = f"docs/{slug}.md", 2
    while (repo / candidate).exists():
        candidate, number = f"docs/{slug}-{number}.md", number + 1
    return candidate


@router.post("/api/repos/{repo_id}/pages/{page_id}/promote")
async def promote_page(
    repo_id: str,
    page_id: str,
    request: Request,
    body: Optional[PromoteIn] = None,
) -> dict:
    """Ask the coding agent to turn a generated page into a repository doc.

    This is an ordinary change request on the page (``on.scope: page``, so
    the agent gets the whole page and its citations), reviewed like any
    other change. With ``send`` off it stays a draft the person can edit.
    """

    space = await _space(request, repo_id)
    _local_only(space)
    body = body or PromoteIn()
    if is_doc_id(page_id):
        raise HTTPException(status_code=400, detail="This page is already a document")
    if body.path is not None and (
        not _DOC_PATH.match(body.path) or ".." in Path(body.path).parts
    ):
        raise HTTPException(
            status_code=400, detail="The document path must be a relative .md path"
        )
    if body.send and body.agent != "claude-code" and body.agent not in AGENTS:
        if not os.environ.get("CODENIB_TASK_AGENT_COMMAND"):
            raise HTTPException(
                status_code=400, detail=f"No adapter for {body.agent!r} yet"
            )
    repo = space.repo
    page = await asyncio.to_thread(_generated, repo_id, page_id)
    if page is None:
        raise HTTPException(status_code=404, detail=f"No page {page_id!r}")

    def promote() -> dict:
        target = body.path or _promotion_path(repo, page, page_id)
        store = AnnotationStore(repo, space.state)
        annotation = store.create(
            kind="change",
            text=_PROMOTE.format(path=target),
            on={"page": page_id, "scope": "page"},
        )
        result: Dict[str, Any] = {"path": target, "task": None}
        if body.send:
            _recover(repo, space.state, space)
            try:
                task = dispatch(
                    repo,
                    [annotation.id],
                    agent=body.agent,
                    wait=not space.hosted,
                )
            except AnnotationError as exc:
                # A hosted Wiki with a task running: the request waits as a draft.
                result["detail"] = str(exc)
            else:
                if space.hosted:
                    _start(space, task.id, agent_for(body.agent))
                else:
                    _launch(space, task.id, agent_for(body.agent))
                result["task"] = task.to_json()
                annotation = store.get(annotation.id)
        result["annotation"] = annotation.to_json()
        return result

    try:
        return await asyncio.to_thread(promote)
    except AnnotationError as exc:
        raise _fail(exc) from exc


# --- People write the Wiki -------------------------------------------------


class MarkdownIn(BaseModel):
    markdown: str = Field(min_length=1, max_length=400_000)
    base: str = Field(default="", max_length=64)


class FoldIn(BaseModel):
    annotation: str = Field(min_length=26, max_length=26)


def _generated(repo_id: str, page_id: str) -> Optional[Dict[str, Any]]:
    assert _access is not None
    return _access.page(repo_id, page_id)


@router.get("/api/repos/{repo_id}/pages/{page_id}/markdown")
async def get_page_markdown(repo_id: str, page_id: str, request: Request) -> dict:
    space = await _space(request, repo_id)
    _local_only(space)
    repo = space.repo
    try:
        page = await asyncio.to_thread(_generated, repo_id, page_id)
        return await asyncio.to_thread(page_source, repo, page_id, page)
    except (AnnotationError, OSError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/api/repos/{repo_id}/pages/{page_id}/markdown")
async def put_page_markdown(
    repo_id: str, page_id: str, body: MarkdownIn, request: Request
) -> dict:
    space = await _space(request, repo_id)
    _local_only(space)
    repo = space.repo
    try:
        page = await asyncio.to_thread(_generated, repo_id, page_id)
        return await asyncio.to_thread(
            save_page, repo, page_id, page, body.markdown, body.base
        )
    except AnnotationError as exc:
        status = 409 if "changed since" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.delete("/api/repos/{repo_id}/pages/{page_id}/markdown")
async def delete_page_markdown(repo_id: str, page_id: str, request: Request) -> dict:
    space = await _space(request, repo_id)
    _local_only(space)
    repo = space.repo
    try:
        reverted = await asyncio.to_thread(revert_page, repo, page_id)
    except AnnotationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"reverted": reverted}


@router.post("/api/repos/{repo_id}/pages/{page_id}/fold")
async def fold_answer(
    repo_id: str, page_id: str, body: FoldIn, request: Request
) -> dict:
    """Add an agent's answer to the page, under the question it answers."""

    space = await _space(request, repo_id)
    _local_only(space)
    repo = space.repo
    store = AnnotationStore(repo)

    def fold() -> dict:
        answer = store.get(body.annotation)
        if answer.author != "agent" or answer.kind != "answer":
            raise AnnotationError("only an agent's answer can be added to a page")
        question = store.get(answer.reply_to) if answer.reply_to else None
        page = _generated(repo_id, page_id)
        current = page_source(repo, page_id, page)
        markdown = fold_into(
            current["markdown"],
            section=str(answer.on.get("section") or ""),
            quote=str(answer.on.get("quote") or ""),
            question=question.text if question else "Answer",
            answer=answer.text,
        )
        saved = save_page(repo, page_id, page, markdown, current["base"])
        store.update(answer.id, status="applied")
        return saved

    try:
        return await asyncio.to_thread(fold)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
