# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib memory``: past sessions and commits, found by the code they are about."""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from . import DEFAULT_COMMITS


class MemoryCommandError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"codenib memory: {message}")


def _index(path: str, *, refresh: bool):
    from .hooks import ensure_index

    index = ensure_index(Path(path).expanduser(), refresh=refresh)
    if index is None:
        raise MemoryCommandError(
            f"no memory index for {path}: run `codenib memory index` inside a git repository"
        )
    return index


def _run_index(args: argparse.Namespace) -> int:
    from ..work.git import toplevel
    from .index import build_index, load_index, save_index

    root = toplevel(Path(args.path).expanduser())
    if root is None:
        raise MemoryCommandError(f"{args.path} is not inside a git repository")
    previous = None if args.rebuild else load_index(root)
    extra = list(args.sessions or ())
    if not extra and previous is not None:
        extra = list(previous.sources.get("extra") or ())
    started = time.monotonic()
    index = build_index(
        root,
        extra_sessions=[Path(p).expanduser().resolve() for p in extra],
        commits=args.commits,
        previous=previous,
    )
    path = save_index(index)
    anchored = sum(1 for s in index.sessions if s.anchors.symbols)
    print(
        f"Indexed {len(index.sessions)} sessions ({anchored} about named code) and "
        f"{len(index.commits)} commits in {time.monotonic() - started:.1f}s -> {path}"
    )
    return 0


def _run_search(args: argparse.Namespace) -> int:
    from .recall import search

    index = _index(args.path, refresh=not args.no_refresh)
    rows = search(index, " ".join(args.words), k=args.limit)
    if not rows:
        print("No records match.")
        return 0
    for key, _, line in rows:
        print(f"{key}  {line}")
    return 0


def _run_show(args: argparse.Namespace) -> int:
    from .recall import show

    index = _index(args.path, refresh=False)
    text = show(index, args.id)
    if text is None:
        raise MemoryCommandError(f"no record {args.id}")
    print(text)
    return 0


def _run_recall(args: argparse.Namespace) -> int:
    from .recall import recall, render, task_anchors

    index = _index(args.path, refresh=not args.no_refresh)
    text = " ".join(args.task)
    block = render(index, recall(index, text, task_anchors(index, text)), about=text)
    print(block or "No records about the code this task names.")
    return 0


def add_memory_parser(subparsers, formatter) -> None:
    parser = subparsers.add_parser(
        "memory",
        help="past agent sessions and commits, found by the code they are about",
        formatter_class=formatter,
    )
    commands = parser.add_subparsers(dest="memory_command", required=True)

    index = commands.add_parser(
        "index",
        help="index this repository's past sessions and recent commits",
        formatter_class=formatter,
    )
    index.add_argument("path", nargs="?", default=".")
    index.add_argument(
        "--sessions",
        action="append",
        metavar="DIR",
        help="another directory of session transcripts (.jsonl or .md); remembered",
    )
    index.add_argument(
        "--commits", type=int, default=DEFAULT_COMMITS, help="recent commits to read"
    )
    index.add_argument(
        "--rebuild", action="store_true", help="ignore the previous index"
    )
    index.set_defaults(handler=_run_index)

    search = commands.add_parser(
        "search",
        help="records that match some words or code names",
        formatter_class=formatter,
    )
    search.add_argument("words", nargs="+")
    search.add_argument("--path", default=".")
    search.add_argument("--limit", type=int, default=8)
    search.add_argument("--no-refresh", action="store_true")
    search.set_defaults(handler=_run_search)

    show = commands.add_parser(
        "show", help="print one record whole", formatter_class=formatter
    )
    show.add_argument("id", help="s:<session id> or c:<commit>")
    show.add_argument("--path", default=".")
    show.set_defaults(handler=_run_show)

    recall = commands.add_parser(
        "recall",
        help="what an agent would be told for a task, as the prompt hook gives it",
        formatter_class=formatter,
    )
    recall.add_argument("task", nargs="+")
    recall.add_argument("--path", default=".")
    recall.add_argument("--no-refresh", action="store_true")
    recall.set_defaults(handler=_run_recall)


__all__ = ["add_memory_parser"]
