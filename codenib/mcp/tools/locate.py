# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Name the files an issue is about and say whether a search is still needed."""

from __future__ import annotations

import logging
import subprocess
from typing import Any

from ...index.history import HistoryIndex
from ...locate import (
    ANSWER_FILES,
    HINT_FILES,
    VIEW_WEIGHTS,
    Location,
    build_prompt,
    excerpt,
    locate,
)
from ..context import ServerContext
from ._validation import required_text
from .source import _MAX_SOURCE_FILE_BYTES

logger = logging.getLogger(__name__)

HISTORY_FILENAME = "commit_history.json"
_ANSWER_NOW = (
    "All views agree on the first file. Choose the files to change from this list "
    "now, without searching first."
)
_SEARCH = (
    "The views do not agree on a first file. Search as usual. The list is a "
    "starting point and can be incomplete or wrong."
)


def locate_files_impl(ctx: ServerContext, issue: str) -> dict[str, Any]:
    """Rank the files that *issue* is about and report whether the views agree."""

    issue = required_text(issue, name="issue")
    return _payload(ctx, locate_in_context(ctx, issue))


def locate_with_prompt(ctx: ServerContext, issue: str) -> dict[str, Any]:
    """Like :func:`locate_files_impl`, with the first message for an agent."""

    issue = required_text(issue, name="issue")
    location = locate_in_context(ctx, issue)
    return {
        **_payload(ctx, location),
        "prompt": build_prompt(issue, location, lambda name: _text(ctx, name)),
    }


def locate_in_context(ctx: ServerContext, issue: str) -> Location:
    """Ask every view that *ctx* has loaded."""

    if ctx.bm25 is None:
        raise RuntimeError(
            "BM25 index is not available. "
            + ctx.errors.get("bm25", "No 'bm25' entry in manifest or status != fresh.")
        )
    return locate(
        issue,
        lexical=ctx.bm25,
        dense=ctx.vector,
        history=_history(ctx),
    )


def _payload(ctx: ServerContext, location: Location) -> dict[str, Any]:
    missing = [view for view in VIEW_WEIGHTS if view not in location.views]
    files = []
    for row in location.files[: ANSWER_FILES if location.agree else HINT_FILES]:
        entry: dict[str, Any] = {
            "file": row.file,
            "start_line": row.span.start_line,
            "end_line": row.span.end_line,
            "symbol": row.span.symbol,
            "ranks": dict(row.ranks),
        }
        if location.agree:
            entry["lines"] = excerpt(_text(ctx, row.file), row.span)
        files.append(entry)
    return {
        "agree": location.agree,
        "next_step": _ANSWER_NOW if location.agree else _SEARCH,
        "missing_views": missing,
        "commit": ctx.manifest.commit,
        "files": files,
    }


def _text(ctx: ServerContext, name: str) -> str:
    data = ctx.read_source_bytes(name, max_bytes=_MAX_SOURCE_FILE_BYTES)
    return data.decode("utf-8", "replace")


def _history(ctx: ServerContext) -> HistoryIndex | None:
    """Commits up to the indexed one; only those not seen before are read."""

    commit = ctx.manifest.commit
    if not commit or ctx.artifact is not None or ctx._artifact_binding is not None:
        return None
    if ctx._history is not None and ctx._history.head == commit:
        return ctx._history
    path = ctx._local_manifest_path
    saved = path.with_name(HISTORY_FILENAME) if path is not None else None
    known = HistoryIndex.load(saved) if saved is not None else None
    try:
        history = HistoryIndex.read(ctx.manifest.repo_path, commit, known=known)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        logger.warning("The commit history cannot be read: %s", exc)
        return None
    if saved is not None and history is not known:
        try:
            history.save(saved)
        except OSError as exc:
            logger.warning("The commit history was not saved: %s", exc)
    ctx._history = history
    return history


__all__ = ["locate_files_impl", "locate_with_prompt"]
