# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""How another checkout of the repository differs from its Wiki.

A repository has one Wiki, built on one checkout. Every other checkout of it
(a worktree, a task's worktree, a clone on another machine) only shows what it
changed: the app runs ``git diff -U0`` there, against the commit where the
checkout and the Wiki's commit meet, and posts the patch here. The answer is
the Wiki pages whose citations reach the changed lines, so a page can say
"this branch changed the code this paragraph explains".

The lines are numbered as at that meeting point. When the Wiki's branch has
also changed a file since then (``moved``), the numbers no longer match the
Wiki's, so that file matches by file instead of by line: wider, never wrong.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Tuple

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..annotations.runner import changed_ranges
from . import annotations as wiki_annotations

router = APIRouter()

#: Beyond this many changed lines in one file, the file counts as a whole.
_WHOLE_FILE = (1, 10**9)
_WHOLE_FILE_TYPES = {"header", "file", "module"}


class OverlayIn(BaseModel):
    patch: str = Field(default="", max_length=8_000_000)
    #: Every file the checkout changed (untracked ones too).
    files: List[str] = Field(default_factory=list, max_length=20_000)
    #: Files the Wiki's branch also changed since the meeting point.
    moved: List[str] = Field(default_factory=list, max_length=20_000)


def overlay(
    pages: List[Dict[str, Any]],
    patch: str,
    files: List[str],
    moved: List[str],
) -> Dict[str, Any]:
    """Pages whose citations reach what the checkout changed."""

    ranges: Dict[str, List[Tuple[int, int]]] = changed_ranges(patch) if patch else {}
    by_file = set(moved)
    # A file listed without lines (too large a patch, an untracked file, a
    # file the Wiki's branch moved) matches by file.
    for name in files:
        if name not in ranges:
            by_file.add(name)
    for name in by_file:
        ranges[name] = [_WHOLE_FILE]
    found = []
    reached = set()
    for page in pages:
        hits: Dict[str, List[Tuple[int, int]]] = {}
        for citation in page.get("citations") or []:
            name = citation.get("file") or ""
            spans = ranges.get(name)
            if not spans or citation.get("type") in _WHOLE_FILE_TYPES:
                continue
            start = citation.get("start_line") or 0
            end = citation.get("end_line") or start
            if not start:
                continue
            for a, b in spans:
                if start <= b and a <= end:
                    hits.setdefault(name, []).append((max(a, start), min(b, end)))
        if hits:
            reached.update(hits)
            found.append(
                {
                    "id": page["id"],
                    "title": page.get("title") or page["id"],
                    "files": sorted(hits),
                    "lines": {name: sorted(set(spans)) for name, spans in hits.items()},
                    "by_file": sorted(name for name in hits if name in by_file),
                }
            )
    found.sort(key=lambda p: (-sum(len(v) for v in p["lines"].values()), p["title"]))
    changed = sorted(set(files) | set(ranges))
    return {
        "files": changed,
        "ranges": {name: spans for name, spans in sorted(ranges.items())},
        "by_file": sorted(by_file),
        "pages": found,
        "unplaced": [name for name in changed if name not in reached],
    }


@router.post("/api/repos/{repo_id}/overlay")
async def checkout_overlay(repo_id: str, body: OverlayIn, request: Request) -> dict:
    """The Wiki pages another checkout's changes reach."""

    await wiki_annotations._space(request, repo_id)
    access = wiki_annotations._access
    assert access is not None
    pages = await asyncio.to_thread(access.pages, repo_id)
    return await asyncio.to_thread(overlay, pages, body.patch, body.files, body.moved)
