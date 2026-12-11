# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib work``: who is changing what across a repository's checkouts."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from .hooks import EVENTS

_LOCATION = re.compile(r"^(?P<file>.+?)(?::(?P<start>\d+)(?:-(?P<end>\d+))?)?$")


class WorkError(SystemExit):
    def __init__(self, message: str):
        super().__init__(f"codenib work: {message}")


def _board(path: str):
    from .board import load_board

    board = load_board(Path(path).expanduser())
    if board is None:
        raise WorkError(f"{path} is not inside a git repository")
    return board


def _run_status(args: argparse.Namespace) -> int:
    board = _board(args.path)
    if args.json:
        print(json.dumps(board.to_json(), indent=1, ensure_ascii=False))
        return 0
    from .render import status_text

    print(status_text(board))
    return 0


def _run_note(args: argparse.Namespace) -> int:
    from .store import clip

    board = _board(args.path)
    here = board.here
    if here is None:
        raise WorkError("this directory is not a worktree of the repository")
    if args.clear:
        board.store.update_checkout(
            here.path, intent="", intent_source="", intent_session=""
        )
        print(f"Cleared the note of {here.label}.")
        return 0
    text = " ".join(args.text).strip()
    if not text:
        raise WorkError("give the note text, or --clear")
    board.store.update_checkout(
        here.path, branch=here.worktree.branch, intent=clip(text), intent_source="note"
    )
    print(f"Recorded for {here.label}.")
    return 0


def _run_check(args: argparse.Namespace) -> int:
    match = _LOCATION.match(args.location)
    if not match:
        raise WorkError("give FILE, FILE:LINE or FILE:START-END")
    board = _board(args.path)
    file = match.group("file").strip("/")
    start = int(match.group("start") or 0)
    end = int(match.group("end") or start)
    ranges = [(start, end)] if start else [(1, 10**9)]
    hits = board.check_edit(file, ranges)
    if args.json:
        print(json.dumps([h.to_json() for h in hits], indent=1, ensure_ascii=False))
        return 0
    from .render import edit_warning

    print(edit_warning(file, hits, board) or "No other checkout is changing that code.")
    return 0


def _run_log(args: argparse.Namespace) -> int:
    from .store import age

    board = _board(args.path)
    records = board.store.merged(days=args.days)
    if args.json:
        print(json.dumps(records, indent=1, ensure_ascii=False))
        return 0
    if not records:
        print("No merged work recorded.")
        return 0
    from .changes import symbol_name
    from .render import quoted

    for record in reversed(records):
        names = ", ".join(symbol_name(s) for s in (record.get("symbols") or [])[:5])
        when = age(str(record.get("at") or ""))
        head = str(record.get("head") or "")[:10]
        print(f"{record.get('label')}  merged {when}  {head}")
        if record.get("intent"):
            print(f"    {quoted(record['intent'])}")
        if names:
            print(f"    changed {names}")
    return 0


def _run_pages(args: argparse.Namespace) -> int:
    from ..threads.wiki_overlay import load_wiki_pages

    board = _board(args.path)
    source = Path(args.wiki).expanduser()
    pages = [
        {
            "id": page.id,
            "title": page.title,
            "citations": [
                {"file": c.file, "start_line": c.start_line, "end_line": c.end_line}
                for c in page.citations
            ],
        }
        for page in load_wiki_pages(source)
    ]
    if not pages:
        raise WorkError(f"no Wiki pages found in {source}")
    changed = board.store.save_pages(pages, repo=str(source))
    state = "Saved" if changed else "Already had"
    print(f"{state} the citations of {len(pages)} Wiki pages for every checkout.")
    return 0


def _run_peer(args: argparse.Namespace) -> int:
    from .peers import Peer, PeerError, add_peer, peers, remove_peer, sync_status
    from .store import age

    board = _board(args.path)
    store = board.store
    if args.peer_command == "add":
        try:
            add_peer(
                store,
                Peer(
                    args.name, args.host, args.remote_path, args.command, args.as_name
                ),
            )
        except PeerError as exc:
            raise WorkError(str(exc)) from exc
        print(
            f"Added {args.name}: {args.host}:{args.remote_path}. "
            "Run `codenib work sync` to see its checkouts."
        )
        return 0
    if args.peer_command == "remove":
        if not remove_peer(store, args.name):
            raise WorkError(f"no peer named {args.name!r}")
        print(f"Removed {args.name}.")
        return 0
    found = peers(store)
    if args.json:
        print(json.dumps([p.to_json() for p in found], indent=1))
        return 0
    if not found:
        print("No peers. Add one with `codenib work peer add NAME HOST PATH`.")
    for peer in found:
        state = sync_status(store, peer.name)
        if not state:
            last = "never synced"
        elif state.get("ok"):
            last = f"synced {age(str(state.get('at') or ''))}"
        else:
            last = f"failed {age(str(state.get('at') or ''))}: {state.get('error')}"
        print(f"{peer.name}  {peer.host}:{peer.path}  ({last})")
    return 0


def _run_sync(args: argparse.Namespace) -> int:
    from .peers import peers, sync

    board = _board(args.path)
    chosen = [p for p in peers(board.store) if not args.peer or p.name == args.peer]
    if not chosen:
        raise WorkError(
            f"no peer named {args.peer!r}" if args.peer else "no peers to sync with"
        )
    failed = 0
    for peer in chosen:
        line = sync(board, peer)
        failed += "could not sync" in line
        print(line)
    return 1 if failed else 0


def _run_exchange(args: argparse.Namespace) -> int:
    from .peers import PeerError, exchange

    board = _board(args.path)
    try:
        payload = json.loads(sys.stdin.read() or "{}")
        answer = exchange(
            board, args.peer, payload if isinstance(payload, dict) else {}
        )
    except (ValueError, PeerError) as exc:
        raise WorkError(str(exc)) from exc
    print(json.dumps(answer, ensure_ascii=False))
    return 0


def _run_send(args: argparse.Namespace) -> int:
    from .peers import PeerError, send

    board = _board(args.path)
    try:
        print(send(board, args.to, " ".join(args.text)))
    except PeerError as exc:
        raise WorkError(str(exc)) from exc
    return 0


def _run_inbox(args: argparse.Namespace) -> int:
    from .peers import mark_read, messages_text, unread

    board = _board(args.path)
    found = unread(board)
    if args.json:
        print(json.dumps(found, indent=1, ensure_ascii=False))
    else:
        print(messages_text(found) or "No new messages for this checkout.")
    mark_read(board, found)
    return 0


def _run_hook(args: argparse.Namespace) -> int:
    from .hooks import run_hook

    return run_hook(args.agent, args.event, sys.stdin.read())


def _run_mcp(args: argparse.Namespace) -> int:
    try:
        from .mcp_server import build_server

        server = build_server(Path(args.path).expanduser().resolve())
    except ImportError as exc:
        raise WorkError(
            "the MCP server needs the mcp package: pip install 'codenib[mcp]'"
        ) from exc
    server.run(transport="stdio")
    return 0


def add_work_parser(subparsers, formatter) -> None:
    parser = subparsers.add_parser(
        "work",
        help="see what agents in other checkouts of this repository are changing",
        formatter_class=formatter,
    )
    commands = parser.add_subparsers(dest="work_command", required=True)

    status = commands.add_parser(
        "status",
        help="every checkout with changes, and where they overlap",
        formatter_class=formatter,
    )
    status.add_argument("path", nargs="?", default=".")
    status.add_argument("--json", action="store_true")
    status.set_defaults(handler=_run_status)

    note = commands.add_parser(
        "note", help="say what this checkout is working on", formatter_class=formatter
    )
    note.add_argument("text", nargs="*")
    note.add_argument("--path", default=".")
    note.add_argument("--clear", action="store_true")
    note.set_defaults(handler=_run_note)

    check = commands.add_parser(
        "check",
        help="whether other checkouts are changing FILE[:START[-END]]",
        formatter_class=formatter,
    )
    check.add_argument("location")
    check.add_argument("--path", default=".")
    check.add_argument("--json", action="store_true")
    check.set_defaults(handler=_run_check)

    log = commands.add_parser(
        "log", help="work recorded as merged into the trunk", formatter_class=formatter
    )
    log.add_argument("path", nargs="?", default=".")
    log.add_argument("--days", type=int, default=30)
    log.add_argument("--json", action="store_true")
    log.set_defaults(handler=_run_log)

    pages = commands.add_parser(
        "pages",
        help="name Wiki pages from a published Wiki (a `codenib pages` site directory)",
        formatter_class=formatter,
    )
    pages.add_argument("wiki", help="the directory holding wiki.json and pages/")
    pages.add_argument("--path", default=".")
    pages.set_defaults(handler=_run_pages)

    peer = commands.add_parser(
        "peer",
        help="other machines with a checkout of this repository, reached over ssh",
        formatter_class=formatter,
    )
    peer_commands = peer.add_subparsers(dest="peer_command")
    peer_add = peer_commands.add_parser(
        "add", help="sync with the repository at HOST:PATH", formatter_class=formatter
    )
    peer_add.add_argument("name", help="what to call the machine, e.g. devbox")
    peer_add.add_argument("host", help="an ssh host, as `ssh HOST` reaches it")
    peer_add.add_argument("remote_path", metavar="path", help="the repository there")
    peer_add.add_argument(
        "--command",
        default="codenib",
        help="how to run CodeNib there, e.g. 'uvx codenib'",
    )
    peer_add.add_argument(
        "--as",
        dest="as_name",
        default="",
        help="what the peer calls this machine (default: its host name)",
    )
    peer_remove = peer_commands.add_parser("remove", formatter_class=formatter)
    peer_remove.add_argument("name")
    peer_commands.add_parser("list", formatter_class=formatter)
    peer.add_argument("--path", default=".")
    peer.add_argument("--json", action="store_true")
    peer.set_defaults(handler=_run_peer, peer_command="list")

    sync = commands.add_parser(
        "sync",
        help="swap checkouts and messages with the peers, one ssh call each",
        formatter_class=formatter,
    )
    sync.add_argument("--peer", help="only this peer")
    sync.add_argument("--path", default=".")
    sync.set_defaults(handler=_run_sync)

    exchange = commands.add_parser(
        "exchange",
        help="the peer's side of `sync` (reads JSON on stdin)",
        formatter_class=formatter,
    )
    exchange.add_argument("--from", dest="peer", required=True)
    exchange.add_argument("--path", default=".")
    exchange.set_defaults(handler=_run_exchange)

    send = commands.add_parser(
        "send",
        help="leave a message for a checkout: BRANCH, PEER:BRANCH or PEER",
        formatter_class=formatter,
    )
    send.add_argument("to")
    send.add_argument("text", nargs="+")
    send.add_argument("--path", default=".")
    send.set_defaults(handler=_run_send)

    inbox = commands.add_parser(
        "inbox", help="messages for this checkout", formatter_class=formatter
    )
    inbox.add_argument("--path", default=".")
    inbox.add_argument("--json", action="store_true")
    inbox.set_defaults(handler=_run_inbox)

    hook = commands.add_parser(
        "hook",
        help="run from an agent's lifecycle hook (reads its JSON on stdin)",
        formatter_class=formatter,
    )
    hook.add_argument("event", choices=EVENTS)
    hook.add_argument("--agent", choices=("auto", "claude", "codex"), default="auto")
    hook.set_defaults(handler=_run_hook)

    mcp = commands.add_parser(
        "mcp",
        help="serve the board over MCP stdio, for hosts without hooks",
        formatter_class=formatter,
    )
    mcp.add_argument("path", nargs="?", default=".")
    mcp.set_defaults(handler=_run_mcp)


__all__ = ["add_work_parser"]
