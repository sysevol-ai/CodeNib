# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Crews over HTTP: several agents on one goal, for a local Wiki.

The work is in ``codenib.annotations.crew``; here are its routes, behind the
same session key and loopback check as the annotation routes, and the thread
each crew runs on. A crew is named by its lead task, which the task routes
serve like any other.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any, Callable, Dict, List, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..annotations import crew
from ..annotations.agents import AGENTS, EFFORTS
from ..annotations.crew_plan import graph_uses
from ..annotations.model import AnnotationError
from ..annotations.runner import start_follow_up
from ..annotations.tasks import Task, TaskStore
from . import annotations as wiki

log = logging.getLogger(__name__)
T = TypeVar("T")

router = APIRouter()

# The thread each crew was last given, by its lead task.
_threads: Dict[str, threading.Thread] = {}


class CrewIn(BaseModel):
    annotation: str
    agent: str = "claude-code"
    model: str = Field(
        default="", max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9._:\[\]-]*)?$"
    )
    effort: Literal["", "low", "medium", "high", "xhigh", "max"] = ""


class GoIn(BaseModel):
    #: Parts to leave out, by id.
    drop: List[str] = Field(default_factory=list, max_length=20)


async def _local(request: Request, repo_id: str) -> wiki.Space:
    space = await wiki._space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=403, detail="Several agents need the Wiki on your machine"
        )
    return space


def _thread(lead_id: str, work: Callable[[], Any]) -> None:
    """Run a crew's work on a thread of its own, held as running meanwhile."""

    def held() -> None:
        try:
            work()
        except Exception:  # noqa: BLE001 - the task says what failed
            log.exception("crew %s stopped", lead_id)
        finally:
            with wiki._running_lock:
                wiki._running.discard(lead_id)
                if _threads.get(lead_id) is thread:
                    del _threads[lead_id]

    thread = threading.Thread(target=held, name=f"codenib-crew-{lead_id}", daemon=True)
    with wiki._running_lock:
        if lead_id in wiki._running:
            return
        wiki._running.add(lead_id)
        _threads[lead_id] = thread
    thread.start()


def _then(lead_id: str, choose: Callable[[], T]) -> T:
    """Take the person's choice for a crew, once its last thread has ended.

    A thread shows its result before it has tidied up. A crew chosen for in
    between is still held as running, so nothing would start it.
    """

    with wiki._running_lock:
        last = _threads.get(lead_id)
    chosen = choose()  # refused while the crew really is at work
    if last is not None:
        last.join(timeout=60)
    return chosen


def _plan(space: wiki.Space, task: Task) -> None:
    def work() -> None:
        uses = None
        access = wiki._access
        try:
            graph = access.graph(space.repo_id) if access and access.graph else None
            uses = graph_uses(graph) if graph is not None else None
        except Exception:  # noqa: BLE001 - the files say it too, less exactly
            log.exception("could not read the symbol graph of %s", space.repo_id)
        crew.plan(
            space.repo,
            task.id,
            wiki.agent_for(task.agent, task.model, task.effort),
            uses,
        )

    _thread(task.id, work)


def _run(space: wiki.Space, lead_id: str) -> None:
    tasks = TaskStore(space.repo)

    def launch(task_id: str) -> None:
        wiki._launch(space, task_id, wiki._agent_of(tasks.get(task_id)))

    def message(task_id: str, text: str) -> None:
        # Held first, or a look for tasks a restart cut off would take it up.
        with wiki._running_lock:
            wiki._running.add(task_id)
        try:
            start_follow_up(space.repo, task_id, text)
        except AnnotationError:
            with wiki._running_lock:
                wiki._running.discard(task_id)
            raise
        wiki._start(space, task_id, wiki._agent_of(tasks.get(task_id)), message=text)

    hands = crew.Hands(
        launch=launch,
        message=message,
        agent=wiki._agent_of,
        pages_citing=wiki._pages_citing(space.repo_id),
    )
    _thread(lead_id, lambda: crew.run(space.repo, lead_id, hands))


def go_on(space: wiki.Space, task: Task) -> None:
    """Take up a crew that a restart cut off."""

    if task.stage == "planning":
        _plan(space, task)
    else:
        _run(space, task.id)


async def _do(work: Callable[[], Any], refused: int = 409) -> Any:
    try:
        return await asyncio.to_thread(work)
    except AnnotationError as exc:
        status = 404 if str(exc).startswith(("no crew", "no task", "bad")) else refused
        raise HTTPException(status_code=status, detail=str(exc)) from exc


@router.post("/api/repos/{repo_id}/crews")
async def create_crew(repo_id: str, body: CrewIn, request: Request) -> dict:
    """Plan a crew for the goal an annotation states; its lead task."""

    space = await _local(request, repo_id)
    if body.agent not in AGENTS:
        raise HTTPException(
            status_code=400, detail=f"No adapter for {body.agent!r} yet"
        )
    if body.effort and body.effort not in EFFORTS.get(body.agent, ()):
        raise HTTPException(
            status_code=422, detail=f"{body.agent} takes no effort {body.effort!r}"
        )

    def begin() -> dict:
        task = crew.create(
            space.repo,
            body.annotation,
            agent=body.agent,
            model=body.model,
            effort=body.effort,
        )
        _plan(space, task)
        return task.to_json()

    return await _do(begin, 400)


@router.get("/api/repos/{repo_id}/crews/{lead_id}")
async def get_crew(repo_id: str, lead_id: str, request: Request) -> dict:
    """The crew's parts, how they stand, and what was measured."""

    space = await _local(request, repo_id)
    return await _do(lambda: crew.report(space.repo, lead_id))


@router.post("/api/repos/{repo_id}/crews/{lead_id}/start")
async def start_crew(repo_id: str, lead_id: str, body: GoIn, request: Request) -> dict:
    space = await _local(request, repo_id)

    def begin() -> dict:
        _then(lead_id, lambda: crew.start(space.repo, lead_id, body.drop))
        _run(space, lead_id)
        return crew.report(space.repo, lead_id)

    return await _do(begin)


@router.post("/api/repos/{repo_id}/crews/{lead_id}/solo")
async def solo(repo_id: str, lead_id: str, request: Request) -> dict:
    """Give the whole goal to one agent instead."""

    space = await _local(request, repo_id)

    def begin() -> dict:
        task = _then(lead_id, lambda: crew.go_solo(space.repo, lead_id))
        wiki._launch(space, lead_id, wiki._agent_of(task))
        return task.to_json()

    return await _do(begin)


@router.post("/api/repos/{repo_id}/crews/{lead_id}/stop")
async def stop_crew(repo_id: str, lead_id: str, request: Request) -> dict:
    space = await _local(request, repo_id)
    await _do(lambda: crew.stop(space.repo, lead_id))
    return {"stopping": True}


@router.post("/api/repos/{repo_id}/crews/{lead_id}/retry")
async def retry_crew(repo_id: str, lead_id: str, request: Request) -> dict:
    """Run the parts that did not make it in once more."""

    space = await _local(request, repo_id)

    def begin() -> dict:
        _then(lead_id, lambda: crew.retry(space.repo, lead_id))
        _run(space, lead_id)
        return crew.report(space.repo, lead_id)

    return await _do(begin)
