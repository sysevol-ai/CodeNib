# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What another program may do with the threads of a local project.

``codenib app`` and its MCP server ask here, with a key of their own (see
``codenib/control/services.py``). They can start threads, read them, tell them
things, hand them to another agent and stop them. They cannot do what only the
person decides: merge or apply a change, answer a permission, or let a plan go
ahead. No route here does, and their key opens no other route.
"""

from __future__ import annotations

import asyncio
import hmac
import os
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..annotations import letters
from ..annotations.agents import AGENTS, ASKS, EFFORTS, detect_agents
from ..annotations.events import EVENTS_FILE, EventLog
from ..annotations.model import AnnotationError, AnnotationStore
from ..annotations.runner import (
    _title,
    dispatch,
    first_request,
    hand_over,
    start_follow_up,
    steer_task,
    stop_task,
)
from ..annotations.tasks import Task, TaskStore
from ..control.services import HEADER, KEY_ENV
from . import annotations as wiki

router = APIRouter(prefix="/api/control/{repo_id}")

#: Threads other programs may start here in an hour: an agent in a loop must
#: not spend the person's plan.
MAX_STARTS = 40
_starts: Deque[float] = deque()
_starts_lock = threading.Lock()
#: How long a message waits for an agent that is just starting.
SOON_SECONDS = 8.0
#: An answer longer than this is cut, with a note that says so.
MAX_SAID = 12_000

_STATES = {
    "queued": "waiting to start",
    "running": "working",
    "needs_review": "waiting for the person to review its change",
    "done": "done",
    "failed": "stopped with an error",
    "rejected": "discarded by the person",
}


async def _space(request: Request, repo_id: str) -> wiki.Space:
    key = os.environ.get(KEY_ENV, "").strip()
    if not key or wiki._access is None or not wiki.enabled():
        raise HTTPException(status_code=404, detail="Not Found")
    host = request.headers.get("host", "")
    hostname = host[1:].split("]")[0] if host[:1] == "[" else host.rsplit(":", 1)[0]
    if hostname not in wiki._LOOPBACK or request.headers.get("origin"):
        raise HTTPException(status_code=403, detail="Only programs on this machine")
    if not hmac.compare_digest(request.headers.get(HEADER, "").encode(), key.encode()):
        raise HTTPException(status_code=403, detail="Wrong control key")
    repo, name = await asyncio.to_thread(wiki._repo, repo_id)
    space = wiki.Space(repo_id, repo, name)
    wiki._spaces[str(repo)] = space
    return space


def _found(repo: Path, name: str) -> Task:
    """A thread by its id, or the end of one as agents are told it."""

    wanted = name.strip().lower()
    fits = [
        t
        for t in TaskStore(repo).list()
        if len(wanted) >= 4 and t.id.lower().endswith(wanted)
    ]
    if len(fits) != 1:
        why = "several threads end in" if fits else "no thread"
        raise HTTPException(status_code=404, detail=f"{why} {name!r} in this project")
    return fits[0]


def _brief(repo: Path, task: Task) -> Dict[str, Any]:
    state = _STATES.get(task.status, task.status)
    if task.asking:
        state = "waiting for the person to allow something"
    elif task.planning and task.status not in ("queued", "running", "failed"):
        state = "waiting for the person to agree to its plan"
    return {
        "id": task.id,
        "short": letters.short(task.id),
        "title": task.title or _title(repo, task, None),
        "agent": task.agent,
        "model": task.model,
        "state": state,
        "working": task.status in ("queued", "running"),
        "doing": task.progress if task.status == "running" else "",
        "error": task.error,
        "parent": letters.short(task.parent) if task.parent else "",
        "crew": bool(task.crew),
        "created": task.created,
    }


def _said(repo: Path, task: Task, since: int) -> Dict[str, Any]:
    log_ = EventLog(TaskStore(repo).run_dir(task.id) / EVENTS_FILE)
    names = {"you": "person", "result": "agent", "letter": "thread", "error": "error"}
    said: List[Dict[str, Any]] = []
    if not since:
        said.append({"who": "person", "text": first_request(repo, task)})
    steps = last = 0
    for event in log_.read(limit=100_000):
        last = event["seq"]
        if last <= since:
            continue
        kind, text = str(event.get("kind")), str(event.get("text") or "")
        if kind not in names:
            steps += kind in ("read", "edit", "run")
            continue
        if len(text) > MAX_SAID:
            text = text[:MAX_SAID] + "\n(The rest is in the thread.)"
        who = names[kind] if kind != "letter" else f"thread {event.get('name') or ''}"
        said.append({"who": who.strip(), "text": text})
    return {"said": said, "steps": steps, "seq": last}


def _whole(repo: Path, task: Task, since: int = 0) -> Dict[str, Any]:
    checks = task.checks or {}
    return {
        **_brief(repo, task),
        **_said(repo, task, since),
        "files": [
            {k: f.get(k) for k in ("path", "added", "removed", "deleted")}
            for f in (task.diff.get("files") or [])
            if isinstance(f, dict)
        ],
        "tests": str(checks.get("summary") or checks.get("status") or ""),
        "branch": task.branch,
        "worktree": task.worktree,
    }


class StartIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    agent: str = "claude-code"
    model: str = Field(
        default="", max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9._:\[\]-]*)?$"
    )
    effort: str = Field(default="", max_length=32)
    #: ``plan``: it plans first, and the person agrees in the app.
    mode: Literal["", "plan"] = ""
    #: A thread it goes on from: its work and its conversation.
    parent: str = Field(default="", max_length=64)


def _check_agent(agent: str, effort: str) -> None:
    known = {a["id"]: a for a in detect_agents()}
    if agent not in AGENTS:
        raise HTTPException(
            status_code=422, detail=f"No agent {agent!r}; there are {', '.join(AGENTS)}"
        )
    found = known.get(agent)
    if found is not None and not found.get("available"):
        raise HTTPException(status_code=409, detail=f"{found['name']} is not installed")
    if found is not None and found.get("signed_in") is False:
        raise HTTPException(status_code=409, detail=f"{found['name']} is not signed in")
    if effort and effort not in EFFORTS.get(agent, ()):
        raise HTTPException(status_code=422, detail=f"{agent} takes no such effort")


@router.get("")
async def project(repo_id: str, request: Request) -> dict:
    space = await _space(request, repo_id)

    def read() -> dict:
        tasks = [t for t in TaskStore(space.repo).list() if t.kind == "change"]
        return {
            "name": space.name,
            "path": str(space.repo),
            "agents": [
                {
                    "id": a["id"],
                    "name": a["name"],
                    "ready": bool(a["available"]) and a.get("signed_in") is not False,
                }
                for a in detect_agents()
            ],
            "threads": [_brief(space.repo, t) for t in reversed(tasks[-60:])],
        }

    return await asyncio.to_thread(read)


@router.post("/threads")
async def start(repo_id: str, body: StartIn, request: Request) -> dict:
    space = await _space(request, repo_id)

    def begin() -> dict:
        _check_agent(body.agent, body.effort)
        wiki._recover(space.repo, None, space)
        source = _found(space.repo, body.parent) if body.parent else None
        mode: str = body.mode
        if source is not None and source.planning and mode != "plan":
            # A fork knows the plan, and would carry it out.
            raise HTTPException(
                status_code=409,
                detail="Its plan waits for the person, who answers in the app; "
                "until then only a thread that plans first can go on from it",
            )
        if source is not None and source.mode in ASKS and body.agent == source.agent:
            mode = mode or source.mode
        with _starts_lock:
            now = time.monotonic()
            while _starts and now - _starts[0] > 3600:
                _starts.popleft()
            if len(_starts) >= MAX_STARTS:
                raise HTTPException(
                    status_code=429,
                    detail=f"{MAX_STARTS} threads were started this way within an "
                    "hour; the person can start more in the app",
                )
            _starts.append(now)
        note = AnnotationStore(space.repo).create(
            kind="change" if source else "request", text=body.text, on={}
        )
        task = dispatch(
            space.repo,
            [note.id],
            agent=body.agent,
            wait=True,
            parent=source.id if source else "",
            model=body.model,
            effort=body.effort,
            mode=mode,
        )
        task = TaskStore(space.repo).update(task.id, by=BY)
        wiki._launch(space, task.id, wiki._agent_of(task))
        return _brief(space.repo, TaskStore(space.repo).get(task.id))

    try:
        return await asyncio.to_thread(begin)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


#: Who a message or a thread came from, where it was not typed in the window.
BY = "codenib app"


@router.get("/threads/{name}")
async def thread(repo_id: str, name: str, request: Request, since: int = 0) -> dict:
    space = await _space(request, repo_id)

    def read() -> dict:
        wiki._recover(space.repo, None, space)
        return _whole(space.repo, _found(space.repo, name), since)

    return await asyncio.to_thread(read)


class TellIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    #: Another agent goes on with the thread, and hears this first.
    agent: Optional[str] = None


@router.post("/threads/{name}/messages")
async def tell(repo_id: str, name: str, body: TellIn, request: Request) -> dict:
    """Give a thread a message: at its agent's next step, or as its next turn."""

    space = await _space(request, repo_id)

    def say() -> dict:
        repo = space.repo
        wiki._recover(repo, None, space)
        task = _found(repo, name)
        if task.planning:
            # Its agent would read these words as the go-ahead.
            raise HTTPException(
                status_code=409,
                detail="Its plan waits for the person, who answers in the app",
            )
        if body.agent and body.agent != task.agent:
            _check_agent(body.agent, "")
            if task.mode in ASKS:
                # The other agent would do unasked what this one asks for.
                raise HTTPException(
                    status_code=409,
                    detail="It asks the person before it acts, and another agent "
                    "would not; the person can hand it over in the app",
                )
            task = hand_over(repo, task.id, body.agent)
        if task.status in ("queued", "running"):
            return _while_working(repo, task, body.text)
        agent = wiki._agent_of(task)
        with wiki._running_lock:
            if task.id in wiki._running:
                raise HTTPException(status_code=409, detail="It is just ending; again")
            wiki._running.add(task.id)
        try:
            task = start_follow_up(repo, task.id, body.text, by=BY)
        except AnnotationError:
            wiki._not_started(repo, task.id)
            raise
        wiki._start(space, task.id, agent, message=body.text)
        return {**_brief(repo, task), "heard": True}

    try:
        return await asyncio.to_thread(say)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _while_working(repo: Path, task: Task, text: str) -> dict:
    ident, ends = str(uuid.uuid4()), time.monotonic() + SOON_SECONDS
    while True:
        status = steer_task(repo, task.id, ident, text)
        if status == "sent":
            return {**_brief(repo, TaskStore(repo).get(task.id)), "heard": True}
        if status == "later" or time.monotonic() > ends:
            raise HTTPException(
                status_code=409,
                detail="It cannot hear a message in the middle of this turn; "
                "wait until it is done, then send it",
            )
        time.sleep(0.4)


@router.post("/threads/{name}/stop")
async def stop(repo_id: str, name: str, request: Request) -> dict:
    space = await _space(request, repo_id)

    def end() -> dict:
        task = _found(space.repo, name)
        stopped = stop_task(space.repo, task.id, None)
        return {**_brief(space.repo, task), "stopped": stopped}

    try:
        return await asyncio.to_thread(end)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
