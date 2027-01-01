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

from ..annotations import board, limits
from ..annotations.agents import AGENTS, EFFORTS
from ..annotations.model import AnnotationError
from . import annotations as wiki

router = APIRouter()


class CardIn(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)
    agent: str = "claude-code"
    model: str = Field(
        default="", max_length=64, pattern=r"^([A-Za-z0-9][A-Za-z0-9._:\[\]-]*)?$"
    )
    effort: str = Field(default="", max_length=32)  # one of its ``EFFORTS``
    mode: wiki.Mode = ""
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


def _kept(body: CardIn) -> Dict[str, Any]:
    if body.agent not in AGENTS:
        raise HTTPException(
            status_code=400, detail=f"No adapter for {body.agent!r} yet"
        )
    if body.effort and body.effort not in EFFORTS.get(body.agent, ()):
        raise HTTPException(
            status_code=422, detail=f"{body.agent} takes no effort {body.effort!r}"
        )
    wiki._check_mode(body.agent, body.mode)
    try:
        held = limits.clean(body.only, body.command)
    except AnnotationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    kept = body.model_dump(exclude={"only", "command"})
    return {**kept, "limits": held}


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
    """Start the card's work: now, or once a running task makes room."""

    space = await _local(request, repo_id)

    def begin() -> dict:
        task = board.start(space.repo, card_id)
        wiki._launch(space, task.id, wiki._agent_of(task))
        return task.to_json()

    try:
        return await asyncio.to_thread(begin)
    except AnnotationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
