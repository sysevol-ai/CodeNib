# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The repository's issue and pull request inbox, for a local Wiki.

``codenib threads`` keeps a thread store per repository: tickets that follow
issues and pull requests, and the replies and questions its always-on agent
filed for a maintainer. These routes show them next to the Wiki's own tasks.
Looking is read-only: no ticket cursor moves and no lease is claimed. A
maintainer can discard a draft or send a reply draft, as
``codenib threads agent discard`` and ``send`` do.

They exist only for the Wiki on the person's machine, behind the same session
key and loopback check as the annotation routes.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from fastapi import APIRouter, HTTPException, Request

from . import annotations as wiki_annotations

if TYPE_CHECKING:
    from ..threads.log_store import ThreadStore

# The threads package is imported by the routes when first asked, so the
# Wiki starts without it.

router = APIRouter()
_DRAFT_ID = re.compile(r"\A[0-9A-Za-z][0-9A-Za-z_-]{0,99}\Z")


def _store(repo_id: str) -> Optional["ThreadStore"]:
    """The thread store of the repository this Wiki serves, if it has one."""

    from ..threads.inbox import checkout_repo, find_store

    access = wiki_annotations._access
    if access is None:
        raise HTTPException(status_code=404, detail="Not Found")
    path, name = access.repo(repo_id)
    names = [str(name or "")]
    if path:
        names.append(checkout_repo(Path(path)))
    return find_store([n for n in dict.fromkeys(names) if n])


def _draft_store(repo_id: str, draft_id: str) -> "ThreadStore":
    if not _DRAFT_ID.match(draft_id):
        raise HTTPException(status_code=404, detail="No such draft")
    store = _store(repo_id)
    if store is None:
        raise HTTPException(status_code=404, detail="This repository has no threads")
    return store


@router.get("/api/repos/{repo_id}/threads/inbox")
async def threads_inbox(repo_id: str, request: Request) -> dict:
    """Tickets with unread news and the agent's waiting drafts, newest first."""

    wiki_annotations._authorize(request)

    def look() -> dict:
        from ..threads.inbox import peek

        store = _store(repo_id)
        if store is None:
            return {"available": False, "tickets": [], "drafts": []}
        return {"available": True, "repo": store.repo, **peek(store)}

    return await asyncio.to_thread(look)


@router.post("/api/repos/{repo_id}/threads/drafts/{draft_id}/discard")
async def discard_draft(repo_id: str, draft_id: str, request: Request) -> dict:
    """Drop a waiting reply or question; the agent hears of it on its next run."""

    wiki_annotations._authorize(request)

    def drop() -> dict:
        from ..threads.inbox import discard, draft_json

        store = _draft_store(repo_id, draft_id)
        try:
            return draft_json(store, discard(store, draft_id))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="No such draft") from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    return await asyncio.to_thread(drop)


@router.post("/api/repos/{repo_id}/threads/drafts/{draft_id}/send")
async def send_reply_draft(repo_id: str, draft_id: str, request: Request) -> dict:
    """Post a reply draft as a comment on its thread, from the person's account."""

    wiki_annotations._authorize(request)

    def post() -> dict:
        from ..threads.github_source import default_api_url, resolve_token
        from ..threads.inbox import SendError, draft_json, outbox_of, send_draft

        store = _draft_store(repo_id, draft_id)
        message = outbox_of(store).get(draft_id)
        if message is None:
            raise HTTPException(status_code=404, detail="No such draft")
        if message.kind != "reply" or message.status != "draft":
            raise HTTPException(
                status_code=409,
                detail=f"{draft_id} is a {message.status} {message.kind}; only a "
                "reply draft can be sent",
            )
        token = resolve_token()
        if not token:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Sending needs a GitHub token that can comment: set GH_TOKEN, "
                    "or run `gh auth login`"
                ),
            )
        try:
            sent = send_draft(store, draft_id, token=token, api_url=default_api_url())
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="No such draft") from exc
        except SendError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        return draft_json(store, sent)

    return await asyncio.to_thread(post)
