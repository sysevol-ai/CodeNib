# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The board's cards over HTTP, for a local Wiki.

They are read with the notes (``GET annotations``, ``cards``); here they are
written, moved and started. A started card is a task, and has its routes.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..annotations import board, limits, takes
from ..annotations.agents import AGENTS, EFFORTS
from ..annotations.model import AnnotationError
from . import annotations as wiki

router = APIRouter()


class MakerIn(BaseModel):
    """Who does a card, and how."""

    agent: str = "claude-code"
    model: str = Field(
        default="", max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9._:\[\]-]*)?$"
    )
    effort: str = Field(default="", max_length=32)  # one of its ``EFFORTS``
    mode: wiki.Mode = ""


class CardIn(MakerIn):
    text: str = Field(min_length=1, max_length=20_000)
    #: Who else does it, for the person to pick one of the results.
    takes: List[MakerIn] = Field(default_factory=list, max_length=takes.MOST - 1)
    #: Who compares the results, once all of them are done; none for nobody.
    compare: Optional[MakerIn] = None
    #: The files its change may touch; none for any.
    only: List[str] = Field(default_factory=list, max_length=limits.MOST_PATHS)
    #: What its change has to pass; "" for the project's tests.
    command: str = Field(default="", max_length=limits.MOST_COMMAND)


class MoveIn(BaseModel):
    #: Its new place among the cards, 0 at the top.
    index: int = Field(ge=0, le=board.MOST_CARDS)


async def _local(request: Request, repo_id: str) -> wiki.Space:
    space = await wiki._space(request, repo_id)
    if space.hosted:
        raise HTTPException(
            status_code=403, detail="The board needs the Wiki on your machine"
        )
    return space


def _check(body: MakerIn) -> None:
    if body.agent not in AGENTS:
        raise HTTPException(
            status_code=400, detail=f"No adapter for {body.agent!r} yet"
        )
    if body.effort and body.effort not in EFFORTS.get(body.agent, ()):
        raise HTTPException(
            status_code=422, detail=f"{body.agent} takes no effort {body.effort!r}"
        )
    wiki._check_mode(body.agent, body.mode)


def _check_alone(body: MakerIn) -> None:
    if body.mode not in takes.ALONE:
        raise HTTPException(
            status_code=422, detail="Comparing needs Auto or Bypass permissions"
        )


def _kept(body: CardIn) -> Dict[str, Any]:
    for each in (body, *body.takes):
        _check(each)
        if body.takes and each.mode not in takes.ALONE:
            raise HTTPException(
                status_code=422,
                detail="Several versions need Auto or Bypass permissions: in "
                "another mode each of them would stop to ask you",
            )
    if body.compare:
        _check(body.compare)
        _check_alone(body.compare)
    try:
        held = limits.clean(body.only, body.command)
    except AnnotationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    kept = body.model_dump(exclude={"only", "command"})
    return {**kept, "compare": kept["compare"] or {}, "limits": held}


@router.post("/api/repos/{repo_id}/board/cards")
async def add_card(repo_id: str, body: CardIn, request: Request) -> dict:
    space = await _local(request, repo_id)
    kept = _kept(body)
    text = kept.pop("text")
    try:
        card = await asyncio.to_thread(board.add, space.repo, text, **kept)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return asdict(card)


async def _change(
    space: wiki.Space, card_id: str, index: Optional[int] = None, **how: Any
) -> dict:
    try:
        card = await asyncio.to_thread(board.change, space.repo, card_id, index, **how)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return asdict(card)


@router.put("/api/repos/{repo_id}/board/cards/{card_id}")
async def rewrite_card(
    repo_id: str, card_id: str, body: CardIn, request: Request
) -> dict:
    space = await _local(request, repo_id)
    return await _change(space, card_id, **_kept(body))


@router.post("/api/repos/{repo_id}/board/cards/{card_id}/move")
async def move_card(repo_id: str, card_id: str, body: MoveIn, request: Request) -> dict:
    space = await _local(request, repo_id)
    return await _change(space, card_id, body.index)


@router.delete("/api/repos/{repo_id}/board/cards/{card_id}")
async def delete_card(repo_id: str, card_id: str, request: Request) -> dict:
    space = await _local(request, repo_id)
    try:
        await asyncio.to_thread(board.remove, space.repo, card_id)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True}


@router.post("/api/repos/{repo_id}/board/cards/{card_id}/start")
async def start_card(repo_id: str, card_id: str, request: Request) -> dict:
    """Start the card's work: now, or once a running task makes room. The
    first of its tasks, when it is done several times."""

    space = await _local(request, repo_id)

    def begin() -> dict:
        made = board.start(space.repo, card_id)
        for task in made:
            wiki._launch(space, task.id, wiki._agent_of(task))
        return made[0].to_json()

    try:
        return await asyncio.to_thread(begin)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/repos/{repo_id}/board/takes/{task_id}/compare")
async def compare(repo_id: str, task_id: str, body: MakerIn, request: Request) -> dict:
    """Have an agent read the versions of this one's card against each
    other: a thread of its own, which it gives back."""

    space = await _local(request, repo_id)
    _check(body)
    _check_alone(body)

    def begin() -> dict:
        task = takes.compare(space.repo, task_id, **body.model_dump())
        wiki._launch(space, task.id, wiki._agent_of(task))
        return task.to_json()

    try:
        return await asyncio.to_thread(begin)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/api/repos/{repo_id}/board/takes/{task_id}/back")
async def bring_back(repo_id: str, task_id: str, request: Request) -> dict:
    """Open a version again that was put away when another was picked."""

    space = await _local(request, repo_id)
    try:
        task = await asyncio.to_thread(takes.bring_back, space.repo, task_id)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return task.to_json()


@router.post("/api/repos/{repo_id}/board/takes/{task_id}/none")
async def pick_none(repo_id: str, task_id: str, request: Request) -> dict:
    """Take none of the versions this one belongs to: put them all away."""

    space = await _local(request, repo_id)
    try:
        await asyncio.to_thread(takes.pick_none, space.repo, task_id)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"ok": True}
