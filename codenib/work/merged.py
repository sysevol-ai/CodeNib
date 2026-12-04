# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Write back work that reached the trunk.

When a checkout's committed work is in the trunk (merged, squashed or rebased),
what it changed and why is appended to ``merged.jsonl``, so agents that still
work from an older base are told when they edit the same code. When a Wiki has
recorded its page citations, each page the change reaches also gets a summary
annotation in the main checkout's ``.codenib/notes``, in the format Wiki tasks
already use. Nothing is written by a model: the summary is the recorded intent
plus the symbols the diff touched.

Entries for checkouts that are gone without merging are dropped.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from .changes import symbol_name, symbol_path
from .git import content_merged, git, is_ancestor
from .store import utc_now

if TYPE_CHECKING:  # pragma: no cover
    from .board import Board, Checkout

#: Pages one merged change may annotate; a wider change annotates none of them
#: individually beyond this many.
MAX_PAGES = 6


def _branch_head(board: "Board", branch: str) -> str:
    if not branch:
        return ""
    out = git(board.root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
    return out.strip() if out else ""


def _merged_head(board: "Board", entry: dict, current: Optional["Checkout"]) -> str:
    """The newest commit of this checkout's work that the trunk contains.

    Only committed work that was seen counts: the recorded head, or a later
    commit of the same branch that descends from it. A branch reset to the
    trunk is not a merge, and git alone cannot tell the two apart unless the
    work itself was seen committed.
    """

    base = str(entry.get("base") or "")
    seen = str(entry.get("head") or "")
    if not seen or seen == base or seen == entry.get("merged_head"):
        return ""
    later = [
        current.worktree.head if current is not None else "",
        _branch_head(board, str(entry.get("branch") or "")),
    ]
    for head in later:
        if head and head != seen and is_ancestor(board.root, seen, head):
            if any(content_merged(board.root, head, ref) for ref in board.trunk):
                return head
    if any(content_merged(board.root, seen, ref) for ref in board.trunk):
        return seen
    return ""


def _record(board: "Board", entry: dict, head: str) -> dict:
    path = str(entry.get("path") or "")
    branch = str(entry.get("branch") or "")
    record = {
        "at": utc_now(),
        "branch": branch,
        "label": branch or Path(path).name,
        "path": path,
        "intent": str(entry.get("intent") or ""),
        "agent": str(entry.get("agent") or ""),
        "head": head,
        "base": str(entry.get("base") or ""),
        "trunk": board.trunk[0] if board.trunk else "",
        "files": list(entry.get("files") or []),
        "symbols": list(entry.get("symbols") or []),
        "ranges": dict(entry.get("ranges") or {}),
        "pages": [],
    }
    pages = board.pages()
    if pages:
        from .board import pages_reached

        record["pages"] = [
            {"id": p["id"], "title": p["title"], "files": p["files"]}
            for p in pages_reached(pages, record["ranges"], limit=MAX_PAGES)
        ]
    return record


def summary_text(record: dict, files: Optional[list[str]] = None) -> str:
    """A model-free summary of one merged change, for a Wiki page."""

    files = files or record.get("files") or []
    symbols = [s for s in record.get("symbols") or () if symbol_path(s) in set(files)]
    symbols = symbols or list(record.get("symbols") or ())
    names = [f"`{symbol_name(s)}`" for s in symbols[:6]]
    more = len(symbols) - len(names)
    lines = [
        f"**Merged `{record.get('label') or 'a branch'}`** into "
        f"`{record.get('trunk') or 'the trunk'}` ({str(record.get('head') or '')[:10]})."
    ]
    intent = str(record.get("intent") or "").strip()
    lines.append(intent if intent else "No description of this work was recorded.")
    if names:
        listed = ", ".join(names) + (f" and {more} more" if more > 0 else "")
        lines.append(f"Changed {listed} in {', '.join(f'`{f}`' for f in files[:4])}.")
    elif files:
        lines.append(f"Changed {', '.join(f'`{f}`' for f in files[:4])}.")
    lines.append(
        "Recorded by `codenib work` from the branch's diff. Until the Wiki is "
        "regenerated, this page may still describe the code as it was before."
    )
    return "\n\n".join(lines)


def _annotate(board: "Board", record: dict) -> int:
    """Summary annotations on the pages a merged change reaches."""

    main = board.main
    if main is None or not record.get("pages"):
        return 0
    from ..annotations.model import Annotation, AnnotationStore, new_id

    store = AnnotationStore(main.path)
    written = 0
    for page in record["pages"][:MAX_PAGES]:
        cited = [
            {"path": name, "start_line": a, "end_line": min(b, a + 10_000)}
            for name in page["files"]
            for a, b in (record["ranges"].get(name) or [])[:3]
        ][:10]
        now = utc_now()
        annotation = Annotation(
            id=new_id(),
            kind="summary",
            text=summary_text(record, page["files"]),
            author="agent",
            status="open",
            on={"page": page["id"], "scope": "page"},
            files=cited,
            created=now,
            updated=now,
            extra={
                "work": {
                    "branch": record.get("branch") or "",
                    "head": record.get("head") or "",
                    "trunk": record.get("trunk") or "",
                }
            },
        )
        with contextlib.suppress(Exception):  # a note must never block the write-back
            store.save(annotation)
            written += 1
    return written


def reconcile(board: "Board") -> list[dict]:
    """Record merged work and forget checkouts that are gone. Returns new records."""

    store = board.store
    present = {c.path.resolve(): c for c in board.checkouts}
    written: list[dict] = []
    with store.lock():
        for entry in store.checkouts():
            path = Path(str(entry["path"]))
            current = present.get(path.resolve()) if path.exists() else None
            head = _merged_head(board, entry, current) if board.trunk else ""
            if head:
                if entry.get("files") or entry.get("symbols"):
                    record = _record(board, entry, head)
                    store.append_merged(record)
                    record["annotations"] = _annotate(board, record)
                    written.append(record)
                if current is None:
                    store.remove_checkout(path)
                    continue
                cleared = {
                    "path": entry["path"],
                    "branch": entry.get("branch") or "",
                    "agent": entry.get("agent") or "",
                    "session": entry.get("session") or "",
                    "active": entry.get("active") or "",
                    "merged_head": head,
                }
                store.save_checkout(cleared)
                current.entry = cleared
            elif current is None:
                store.remove_checkout(path)
    return written


__all__ = ["MAX_PAGES", "reconcile", "summary_text"]
