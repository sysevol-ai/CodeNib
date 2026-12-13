# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib docs``: review doc updates from finished work in a terminal.

The same proposals the desktop app's Inbox shows: edits to the repository's
own docs that the person's agent proposed after reading a finished session
or task, or to fix references the code moved under. ``list`` shows those
waiting, ``show`` prints one, ``apply`` writes it and ``reject`` drops it.
``watch on`` turns doc updates on for a repository without the app; a
session's hooks (``codenib work hook``) then start ``read`` as work finishes.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


class DocsCommandError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"codenib docs: {message}")


def _repo(value: str) -> Path:
    from .doc_watch import repository_root

    root = repository_root(str(Path(value).expanduser()))
    if root is None:
        raise DocsCommandError(f"{value} is not inside a git repository")
    return root


def _store(args: argparse.Namespace):
    from . import doc_updates as core

    return core.ProposalStore(_repo(args.repo))


def _ago(seconds: float) -> str:
    gone = max(0, time.time() - seconds)
    for size, unit in ((86400, "d"), (3600, "h"), (60, "m")):
        if gone >= size:
            return f"{int(gone // size)}{unit} ago"
    return "just now"


def _source(proposal: Dict[str, Any]) -> str:
    source = str((proposal.get("thread") or {}).get("source") or "")
    return {
        "claude-code": "Claude Code",
        "codex": "Codex",
        "codenib": "CodeNib task",
        "docs": "doc check",
    }.get(source, source)


def _get(store, proposal_id: str) -> Dict[str, Any]:
    proposal = store.get(proposal_id)
    if proposal is None:
        raise DocsCommandError(f"no proposal {proposal_id} (see `codenib docs list`)")
    return proposal


def _run_list(args: argparse.Namespace) -> int:
    from .doc_watch import waiting, watched

    store = _store(args)
    found = store.list() if args.all else waiting(store)
    if args.json:
        print(json.dumps(found, indent=2, ensure_ascii=False))
        return 0
    if not watched(store.repo):
        print("Doc updates are off here; `codenib docs watch on` turns them on.")
    if not found:
        print("No doc updates waiting for review.")
        return 0
    for proposal in found:
        edits = proposal.get("edits") or []
        paths = ", ".join(sorted({str(e.get("path") or "") for e in edits})) or "-"
        title = str((proposal.get("thread") or {}).get("title") or "").strip()
        status = "" if not args.all else f" [{proposal.get('status')}]"
        print(
            f"{proposal['id']}{status}  {len(edits)} edit"
            f"{'' if len(edits) == 1 else 's'} to {paths}"
            f"  ({_source(proposal)}, {_ago(float(proposal.get('created') or 0))})"
        )
        if title:
            print(f"    {title[:100]}")
    if not args.all:
        print(
            "\n`codenib docs show ID` prints one; `apply ID` or `reject ID` settles it."
        )
    return 0


def _lines(prefix: str, text: str) -> List[str]:
    return [f"{prefix}{line}" for line in text.splitlines()] or [prefix]


def render(proposal: Dict[str, Any]) -> str:
    """One proposal as the person reads it in a terminal."""

    thread = proposal.get("thread") or {}
    out = [
        f"{proposal['id']}  {proposal.get('status')}  from {_source(proposal)}"
        + (f": {thread.get('title')}" if thread.get("title") else "")
    ]
    if proposal.get("summary"):
        out += ["", str(proposal["summary"]).strip()]
    broken = proposal.get("broken") or []
    if broken:
        path = thread.get("title") or "the document"
        out += ["", f"References in {path} that no longer hold:"]
        for ref in broken:
            line = f"line {ref['doc_line']}: " if ref.get("doc_line") else ""
            out.append(f"  {line}{ref.get('text', '')} ({ref.get('reason', '')})")
    for number, edit in enumerate(proposal.get("edits") or [], 1):
        old = str(edit.get("old") or "")
        out += [
            "",
            f"[{number}] {edit.get('kind', '')} in {edit.get('path', '')}"
            + ("" if old.strip() else " (added at the end)"),
        ]
        if edit.get("why"):
            out.append(f"    why: {edit['why']}")
        for note in edit.get("unverified") or []:
            out.append(f"    not found in the code: {note}")
        if old.strip():
            out += _lines("  - ", old)
        out += _lines("  + ", str(edit.get("new") or ""))
    dropped = proposal.get("dropped") or []
    if dropped:
        out += ["", "Dropped by the checks:"]
        for edit in dropped:
            out.append(f"  {edit.get('path', '')}: {edit.get('reason', '')}")
    if proposal.get("error"):
        out += ["", f"error: {proposal['error']}"]
    return "\n".join(out)


def _run_show(args: argparse.Namespace) -> int:
    proposal = _get(_store(args), args.id)
    if args.json:
        print(json.dumps(proposal, indent=2, ensure_ascii=False))
    else:
        print(render(proposal))
    return 0


def _keep(value: Optional[str], count: int) -> Optional[List[int]]:
    if not value:
        return None
    picked = []
    for part in value.replace(" ", "").split(","):
        if not part:
            continue
        if not part.isdigit() or not 1 <= int(part) <= count:
            raise DocsCommandError(f"--keep takes edit numbers from 1 to {count}")
        picked.append(int(part) - 1)
    return picked


def _decide(args: argparse.Namespace, decision: str) -> int:
    from . import doc_updates as core

    store = _store(args)
    proposal = _get(store, args.id)
    chosen = None
    if decision == "accept":
        chosen = _keep(args.keep, len(proposal.get("edits") or []))
    try:
        done = core.decide(store, args.id, decision, chosen)
    except ValueError as exc:
        raise DocsCommandError(str(exc)) from exc
    except core.DocConflict as exc:
        raise DocsCommandError(f"{exc}; nothing was written") from exc
    if decision == "accept":
        print(f"Wrote {', '.join(done.get('written') or []) or 'nothing'}.")
    else:
        print(f"Dropped {args.id}.")
    return 0


def _run_watch(args: argparse.Namespace) -> int:
    store = _store(args)
    if args.state is not None:
        with store.lock:
            ledger = store.ledger()
            ledger["watching"] = args.state == "on"
            if ledger["watching"] and not ledger.get("since"):
                ledger["since"] = time.time()
            store.save_ledger(ledger)
    ledger = store.ledger() if store.has_ledger() else {}
    if ledger.get("watching"):
        since = time.strftime(
            "%Y-%m-%d %H:%M", time.localtime(float(ledger.get("since") or 0))
        )
        print(f"Doc updates are on here: work that finished after {since} is read.")
    else:
        print("Doc updates are off here.")
    return 0


def _run_read(args: argparse.Namespace) -> int:
    from .doc_watch import read_finished

    repo = _repo(args.repo)
    made = read_finished(repo, args.agent, args.ended or ())
    for proposal in made:
        edits = proposal.get("edits") or []
        print(
            f"{time.strftime('%Y-%m-%d %H:%M:%S')} {proposal['id']} "
            f"{proposal.get('status')}: {len(edits)} edits, "
            f"{(proposal.get('thread') or {}).get('key', '')}",
            flush=True,
        )
    if not made and sys.stdout.isatty():
        print("Nothing finished to read.")
    return 0


def add_docs_parser(subparsers, formatter) -> None:
    parser = subparsers.add_parser(
        "docs",
        help="review doc updates proposed from finished agent work",
        formatter_class=formatter,
    )
    commands = parser.add_subparsers(dest="docs_command", required=True)

    def command(name: str, help_text: str):
        sub = commands.add_parser(name, help=help_text, formatter_class=formatter)
        sub.add_argument("--repo", default=".", help="a folder in the repository")
        return sub

    listing = command("list", "doc updates waiting for review")
    listing.add_argument("--all", action="store_true", help="every proposal")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(handler=_run_list)

    show = command("show", "print one proposal's edits")
    show.add_argument("id")
    show.add_argument("--json", action="store_true")
    show.set_defaults(handler=_run_show)

    apply = command("apply", "write a proposal's edits into the docs")
    apply.add_argument("id")
    apply.add_argument("--keep", help="only these edits, by number: 1,3")
    apply.set_defaults(handler=lambda args: _decide(args, "accept"))

    reject = command("reject", "drop a proposal")
    reject.add_argument("id")
    reject.set_defaults(handler=lambda args: _decide(args, "reject"))

    watch = command("watch", "turn doc updates on or off here, or say which")
    watch.add_argument("state", nargs="?", choices=("on", "off"))
    watch.set_defaults(handler=_run_watch)

    read = command("read", "read the work that finished now (what the hooks start)")
    read.add_argument("--agent", choices=("claude-code", "codex"))
    read.add_argument(
        "--ended",
        action="append",
        metavar="KEY",
        help="a thread known to have ended (source:id), read without waiting",
    )
    read.set_defaults(handler=_run_read)


__all__ = ["add_docs_parser", "render"]
