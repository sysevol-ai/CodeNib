# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""``codenib threads``: issue and pull request context inside a token budget."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from .judge import CANDIDATES as JUDGE_CANDIDATES
from .judge import DEFAULT_JUDGE

_REMOTE_RE = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def _error(message: str):
    from ..cli import CLIError

    return CLIError(message)


def _checkout(value: str | None, *, required: bool = True) -> Path | None:
    """The clone to resolve code against; ``None`` when there is none.

    A path the user named with --checkout must be a repository. The current
    directory, or a ticket's work directory, is used only if it is one.
    """

    path = Path(value or ".").expanduser().resolve()
    proc = subprocess.run(
        ["git", "-C", str(path), "rev-parse", "--git-dir"],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        if value and required:
            raise _error(f"{path} is not a git repository")
        return None
    return path


def _repo_name(args: argparse.Namespace, checkout: Path | None) -> str:
    if args.repo:
        return args.repo
    if checkout is not None:
        proc = subprocess.run(
            ["git", "-C", str(checkout), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
        )
        match = _REMOTE_RE.search(proc.stdout.strip())
        if match:
            return match.group(1)
    raise _error("pass --repo owner/name, or run inside a clone of a GitHub repository")


def _client(args: argparse.Namespace):
    from .github_source import connect

    try:
        return connect(getattr(args, "api_url", None))
    except ValueError as exc:
        raise _error(str(exc)) from exc


def _store(args: argparse.Namespace, checkout: Path | None):
    from .log_store import ThreadStore

    root = Path(args.store).expanduser() if args.store else None
    try:
        return ThreadStore(_repo_name(args, checkout), root)
    except ValueError as exc:
        raise _error(str(exc)) from exc


def _sync(
    args, store, numbers: list[int], *, refresh_linked: bool, quiet: bool
) -> None:
    from .sync import sync_thread

    client = _client(args)
    for number in numbers:
        try:
            written = sync_thread(
                client,
                store,
                number,
                refresh_linked=refresh_linked,
                on_progress=(
                    None if quiet else (lambda msg: print(f"  {msg}", file=sys.stderr))
                ),
            )
        except RuntimeError as exc:
            raise _error(str(exc)) from exc
        if not written:
            raise _error(f"{store.repo}#{number} was not found")
        if not quiet:
            total = sum(written.values())
            print(
                f"#{number}: {total} new events across {len(written)} threads",
                file=sys.stderr,
            )


def _sync_open_pulls(args, store, limit: int, quiet: bool) -> None:
    from .in_flight import fetch_open_pulls, write_index

    try:
        pulls = fetch_open_pulls(_client(args), store.repo, limit)
    except RuntimeError as exc:
        raise _error(str(exc)) from exc
    write_index(store, pulls)
    if not quiet:
        print(f"indexed {len(pulls)} open pull requests", file=sys.stderr)


def _sync_catalog(args, store, quiet: bool) -> None:
    from .catalog import sync_catalog

    try:
        written = sync_catalog(
            _client(args),
            store,
            on_progress=None if quiet else (lambda m: print(f"  {m}", file=sys.stderr)),
        )
    except RuntimeError as exc:
        raise _error(str(exc)) from exc
    if not quiet:
        print(f"catalog: {written} threads added or changed", file=sys.stderr)


def _run_sync(args: argparse.Namespace) -> int:
    if not args.numbers and not args.open_pulls and not args.catalog:
        raise _error("name a thread number, or pass --open-pulls or --catalog")
    store = _store(args, _checkout(args.checkout))
    _sync(
        args,
        store,
        args.numbers,
        refresh_linked=args.refresh_linked,
        quiet=args.quiet,
    )
    if args.open_pulls:
        _sync_open_pulls(args, store, args.open_pulls, args.quiet)
    if args.catalog:
        _sync_catalog(args, store, args.quiet)
    return 0


def _run_search(args: argparse.Namespace) -> int:
    from .catalog import Catalog
    from .search import ThreadSearch, attach_fix_files, load_embedder, render_hits

    query = " ".join(args.words).strip()
    if bool(query) == (args.like is not None):
        raise _error("give words to search for, or --like N, not both")
    if args.judge and args.like is None:
        raise _error(
            "--judge needs --like N: it asks whether N repeats an earlier issue"
        )
    if args.judge and args.kind != "issue":
        raise _error("--judge compares issues: leave out --kind")
    store = _store(args, _checkout(args.checkout, required=False))
    catalog = Catalog(store)
    if not args.offline and (args.sync or not catalog.exists()):
        _sync_catalog(args, store, args.json)
    if not catalog.exists():
        raise _error(
            f"no catalog for {store.repo} yet: run `codenib threads sync --catalog`"
        )

    def progress(message: str) -> None:
        if not args.json:
            print(f"  {message}", file=sys.stderr)

    embedder = None
    if not args.words_only:
        embedder = load_embedder(args.embed_model)
        if embedder is None:
            progress(
                "matching by words only: install `codenib[semantic]` "
                "to match by meaning too"
            )
    search = ThreadSearch(catalog, embedder)
    before, limit = args.before, args.limit
    try:
        if args.judge:
            # The judge reads the issues opened before N: an original is older.
            opened = search.entry(args.like).created_at
            before = min(t for t in (args.before, opened) if t)
            limit = max(limit, JUDGE_CANDIDATES)
        hits = search.search(
            query,
            like=args.like,
            kind=args.kind,
            state=args.state,
            before=before,
            limit=limit,
            on_progress=progress,
        )
    except KeyError:
        raise _error(f"#{args.like} is not in the catalog of {store.repo}") from None
    verdict = None
    if args.judge:
        verdict = _judge(args, store.repo, search.entry(args.like), hits, progress)
        hits = hits[: args.limit]
    if not attach_fix_files(catalog, hits, None if args.offline else _client(args)):
        progress(
            "GitHub could not be reached: fixing pull requests shown without files"
        )
    if args.json:
        payload = []
        for hit in hits:
            item = hit.to_json()
            item["fixed_by"] = [
                {
                    "number": pull.number,
                    "merged_at": pull.merged_at,
                    "files": catalog.pull_files(pull.number),
                }
                for pull in hit.fixed_by
            ]
            payload.append(item)
        if args.judge:
            judged = verdict.to_json() if verdict else None
            print(json.dumps({"verdict": judged, "hits": payload}, indent=2))
        else:
            print(json.dumps(payload, indent=2))
        return 0
    if args.like is not None:
        target = search.entry(args.like)
        heading = f"Threads like #{args.like} in {store.repo}: {target.title}"
    else:
        heading = f"Threads matching {query!r} in {store.repo}"
    if verdict is not None:
        from .judge import render_verdict

        titles = {n: e.title for n, e in catalog.entries().items()}
        heading += "\n\n" + render_verdict(verdict, titles)
    print(render_hits(catalog, hits, heading=heading, judged=verdict is not None))
    return 0


def _judge(args, repo, issue, hits, progress):
    """The judge's verdict on the top hits, or None when it cannot answer."""

    from .judge import judge_duplicate

    progress(f"asking {args.judge_model} whether #{issue.number} repeats one of these")
    try:
        return judge_duplicate(
            repo,
            issue,
            [hit.entry for hit in hits[:JUDGE_CANDIDATES]],
            model=args.judge_model,
        )
    except Exception as exc:  # each backend raises its own errors
        progress(f"could not judge with {args.judge_model}: {exc}")
        return None


def _packet(args: argparse.Namespace):
    from .in_flight import read_index
    from .serve import build_packet, load_bundle

    checkout = _checkout(args.checkout)
    store = _store(args, checkout)
    if not args.offline and (args.sync or not store.has(args.number)):
        _sync(args, store, [args.number], refresh_linked=args.sync, quiet=True)
    bundle = load_bundle(store, args.number, at=args.at)
    if bundle is None:
        raise _error(
            f"{store.repo}#{args.number} is not in the store; "
            f"run `codenib threads sync {args.number}`"
        )
    try:
        return build_packet(
            bundle,
            budget=args.budget,
            code_budget=args.code_budget,
            since=args.since,
            checkout=None if args.no_anchors else checkout,
            rev=args.rev,
            open_pulls=read_index(store),
        )
    except KeyError as exc:
        raise _error(str(exc.args[0])) from exc


def _run_show(args: argparse.Namespace) -> int:
    packet = _packet(args)
    if args.json:
        print(json.dumps(packet.to_json(), indent=2))
    else:
        sys.stdout.write(packet.text)
    return 0


def _run_context(args: argparse.Namespace) -> int:
    packet = _packet(args)
    target = Path(args.output).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(packet.text, encoding="utf-8")
    print(f"Wrote {target} ({packet.tokens} tokens, cursor {packet.head})")
    return 0


def _run_page(args: argparse.Namespace) -> int:
    from .github_source import default_api_url
    from .page import fetch_page, page_name, parse_target, render_page, web_root

    try:
        host, repo, number = parse_target(args.thread)
        web = web_root(args.api_url or default_api_url(), host)
    except ValueError as exc:
        raise _error(str(exc)) from exc
    if repo and args.repo and repo.lower() != args.repo.lower():
        raise _error(f"the link is to {repo}, but --repo says {args.repo}")
    if not repo:
        repo = _repo_name(args, _checkout(args.checkout))

    def progress(message: str) -> None:
        print(f"  {message}", file=sys.stderr)

    try:
        page = fetch_page(_client(args), repo, number, web, on_progress=progress)
    except (RuntimeError, OSError) as exc:
        raise _error(f"could not read {repo}#{number}: {exc}") from exc
    if page is None:
        raise _error(f"{repo}#{number} was not found, or your token cannot read it")
    # A lone surrogate in someone's post cannot be written as UTF-8.
    data = render_page(page).encode("utf-8", "replace")
    if args.output == "-":
        sys.stdout.write(data.decode("utf-8"))
    else:
        target = Path(args.output or page_name(page)).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        print(f"Wrote {target} ({max(1, len(data) // 1024):,} KB)")
    if page.private:
        print(
            f"{page.repo} is private, and the page holds its code and comments: "
            "send it only to people who may read them.",
            file=sys.stderr,
        )
    return 0


def _run_events(args: argparse.Namespace) -> int:
    from .mailbox import Mailbox
    from .serve import short

    checkout = _checkout(args.checkout)
    store = _store(args, checkout)
    wanted = {short(a) for a in args.addresses}
    numbers = {int(m.group(1)) for a in wanted if (m := re.match(r"#(\d+)/", a))}
    found = []
    for number in sorted(numbers):
        found += [e for e in store.events(number) if short(e.address) in wanted]
    found += Mailbox(store).find(wanted)
    if not found:
        raise _error("no stored event has that address")
    if args.json:
        print(json.dumps([e.to_json() for e in found], indent=2))
        return 0
    for event in found:
        role = f" ({event.association.lower()})" if event.association else ""
        print(
            f"[{short(event.address)}] {event.at} {event.kind} by {event.actor}{role}"
        )
        for part in (event.meta.get("hunk"), event.body, event.meta.get("log")):
            if part:
                print(part)
        print()
    return 0


def _book(args: argparse.Namespace, checkout: Path | None):
    from .tickets import TicketBook

    return TicketBook(_store(args, checkout))


def _ticket(book, number: int):
    ticket = book.get(number)
    if ticket is None:
        raise _error(
            f"no ticket for #{number}; start one with `codenib threads open {number}`"
        )
    return ticket


def _emit(args: argparse.Namespace, packet, directory: str) -> None:
    if getattr(args, "json", False):
        print(json.dumps(packet.to_json(), indent=2))
    else:
        _write(args, packet.text, directory)


def _write(args: argparse.Namespace, text: str, directory: str) -> None:
    if args.output or directory:
        target = Path(args.output or Path(directory) / "THREAD_CONTEXT.md").expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        print(f"Wrote {target}", file=sys.stderr)
    else:
        sys.stdout.write(text)


def _run_open(args: argparse.Namespace) -> int:
    from .in_flight import read_index
    from .tickets import open_ticket

    if args.checkout:
        checkout = _checkout(args.checkout)
    else:
        checkout = _checkout(args.dir, required=False) or _checkout(None)
    book = _book(args, checkout)
    if not args.offline and (args.sync or not book.store.has(args.number)):
        _sync(
            args,
            book.store,
            [args.number, *args.follow],
            refresh_linked=args.sync,
            quiet=True,
        )
    opened = open_ticket(
        book,
        args.number,
        directory=str(Path(args.dir).expanduser().resolve()) if args.dir else "",
        follow=args.follow,
        budget=args.budget,
        code_budget=args.code_budget,
        checkout=None if args.no_anchors else checkout,
        rev=args.rev,
        open_pulls=read_index(book.store),
    )
    if opened is None:
        raise _error(f"{book.store.repo}#{args.number} is not in the store")
    ticket, packet = opened
    _emit(args, packet, ticket.directory)
    follows = ", ".join(f"#{n}" for n in ticket.threads)
    print(f"Ticket #{ticket.number} follows {follows}", file=sys.stderr)
    return 0


# Exit status of `inbox` when another worker holds the ticket's claim, so a
# scheduled run can tell "busy" from an error (2) and from "nothing new" (0).
BUSY_EXIT = 3


def _run_inbox(args: argparse.Namespace) -> int:
    from .tickets import TicketBusy, claim_inbox, read_inbox

    if args.peek and args.claim:
        raise _error("--peek and --claim do not go together")
    if (args.worker or args.lease is not None) and not args.claim:
        raise _error("--worker and --lease need --claim")
    checkout = _checkout(args.checkout)
    book = _book(args, checkout)
    ticket = _ticket(book, args.number)
    if args.sync:
        _sync(args, book.store, ticket.threads, refresh_linked=False, quiet=True)
    if checkout is None and ticket.directory:
        checkout = _checkout(ticket.directory, required=False)
    serving = {
        "budget": args.budget,
        "code_budget": args.code_budget,
        "checkout": None if args.no_anchors else checkout,
        "rev": args.rev,
    }
    try:
        if args.claim:
            lease = args.lease if args.lease is not None else 30
            if lease < 1:
                raise _error("--lease must be at least 1 minute")
            delivery = claim_inbox(
                book,
                ticket.number,
                worker=args.worker or "",
                lease_seconds=lease * 60,
                **serving,
            )
        else:
            packet = read_inbox(book, ticket, advance=not args.peek, **serving)
    except TicketBusy as exc:
        print(f"{exc}.", file=sys.stderr)
        return BUSY_EXIT
    if args.claim:
        if delivery is None:
            print(f"Nothing new for ticket #{ticket.number}.", file=sys.stderr)
            return 0
        if args.json:
            print(json.dumps(delivery.to_json(), indent=2))
        else:
            _write(args, delivery.packet.text, "")
        print(
            f"Claimed delivery {delivery.id} for {delivery.worker} until "
            f"{delivery.expires}. When the work is done: "
            f"codenib threads ack {ticket.number} {delivery.id}",
            file=sys.stderr,
        )
        return 0
    if packet is None:
        print(f"Nothing new for ticket #{ticket.number}.", file=sys.stderr)
        return 0
    _emit(args, packet, "")
    return 0


def _run_ack(args: argparse.Namespace) -> int:
    from .serve import short
    from .tickets import StaleDelivery, ack_inbox

    book = _book(args, _checkout(args.checkout))
    _ticket(book, args.number)
    try:
        ticket = ack_inbox(book, args.number, args.delivery)
    except StaleDelivery as exc:
        raise _error(str(exc)) from exc
    print(
        f"Ticket #{ticket.number} read up to {short(ticket.cursor)}.", file=sys.stderr
    )
    return 0


def _run_poll(args: argparse.Namespace) -> int:
    from .poll import poll

    book = _book(args, _checkout(args.checkout))
    if not book.all():
        raise _error("no tickets; start one with `codenib threads open N`")
    try:
        result = poll(_client(args), book)
    except RuntimeError as exc:
        raise _error(str(exc)) from exc
    if args.json:
        print(json.dumps(result.__dict__, indent=2))
        return 0
    print(
        f"{len(result.refetched)} threads fetched in {result.requests} requests; "
        f"{sum(result.new_events.values())} new events"
    )
    for number in result.tickets_with_news:
        print(f"  ticket #{number} has news: codenib threads inbox {number}")
    return 0


def _run_board(args: argparse.Namespace) -> int:
    from .in_flight import read_index
    from .tickets import board, live_claim

    book = _book(args, _checkout(args.checkout))
    rows = board(book, read_index(book.store))
    if args.json:
        print(
            json.dumps(
                [
                    {
                        "number": r.ticket.number,
                        "title": r.title,
                        "state": r.state,
                        "unread": r.unread,
                        "follows": r.ticket.threads,
                        "shares_code_with": r.shares_code_with,
                        "open_pulls_on_same_symbols": r.open_pulls,
                        "claim": live_claim(r.ticket) or None,
                    }
                    for r in rows
                ],
                indent=2,
            )
        )
        return 0
    if not rows:
        print("No tickets.")
        return 0
    for row in rows:
        unread = f"{row.unread} unread" if row.unread else "up to date"
        claim = live_claim(row.ticket)
        claimed = (
            f", claimed by {claim['worker']} until {claim['expires']}" if claim else ""
        )
        print(
            f"#{row.ticket.number} [{row.state}, {unread}, follows "
            f"{len(row.ticket.threads)} threads{claimed}] {row.title}"
        )
        for other, symbols in sorted(row.shares_code_with.items()):
            names = ", ".join(f"`{s}`" for s in dict.fromkeys(symbols))
            print(f"    same code as ticket #{other}: {names}")
        for number, symbols in sorted(row.open_pulls.items())[:8]:
            names = ", ".join(f"`{s}`" for s in symbols[:3])
            print(f"    open pull request #{number} changes {names}")
    return 0


def _run_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import build_server

    checkout = _checkout(args.checkout)
    root = Path(args.store).expanduser() if args.store else None
    try:
        server = build_server(
            _repo_name(args, checkout),
            root,
            checkout,
            api_url=args.api_url,
            words_only=args.words_only,
            embed_model=args.embed_model,
            judge_model=args.judge_model,
        )
    except ImportError as exc:
        raise _error(
            "the MCP server needs the mcp package: pip install 'codenib[mcp]'"
        ) from exc
    server.run(transport="stdio")
    return 0


def _run_overlay(args: argparse.Namespace) -> int:
    from .in_flight import read_index
    from .wiki_overlay import build_overlay, load_wiki_pages

    checkout = _checkout(args.checkout)
    if checkout is None:
        raise _error("run inside a clone of the repository, or pass --checkout")
    pages = load_wiki_pages(Path(args.wiki).expanduser())
    if not pages:
        raise _error(f"no Wiki pages found in {args.wiki}")
    store = _store(args, checkout)
    overlay = build_overlay(
        pages,
        repo=store.repo,
        checkout=checkout,
        rev=args.rev,
        store=None if args.no_threads else store,
        open_pulls=[] if args.no_threads else read_index(store),
        history=args.history,
        heat_window=args.heat_window,
        include_closed=args.include_closed,
    )
    text = json.dumps(overlay, indent=2, ensure_ascii=False) + "\n"
    if args.output == "-":
        sys.stdout.write(text)
    else:
        from .wiki_overlay import OVERLAY_FILE

        output = Path(args.output) if args.output else store.dir / OVERLAY_FILE
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(text, encoding="utf-8")
        summary = overlay["summary"]
        print(
            f"{summary['pages_with_items']} of {summary['pages']} pages have items; "
            f"wrote {output}",
            file=sys.stderr,
        )
    return 0


def _run_close(args: argparse.Namespace) -> int:
    from .mailbox import close_mail

    book = _book(args, _checkout(args.checkout))
    removed = book.remove(args.number)
    print(f"Ticket #{args.number} " + ("closed." if removed else "did not exist."))
    if removed:
        _released(close_mail(book, args.number), args.number)
    return 0


def _released(delivered: list, number: int) -> None:
    for event in delivered:
        print(
            f"Delivered {event.address} to ticket #{event.thread}, "
            f"which waited for #{number}.",
            file=sys.stderr,
        )


def _run_send(args: argparse.Namespace) -> int:
    from .mailbox import send_message

    book = _book(args, _checkout(args.checkout))
    text = " ".join(args.text)
    if text == "-":
        text = sys.stdin.read()
    try:
        sent = send_message(
            book, args.to, text, sender=args.sender, when_done=args.when_done
        )
    except KeyError as exc:
        raise _error(
            f"no ticket for #{exc.args[0]}; start one with "
            f"`codenib threads open {exc.args[0]}`"
        ) from exc
    except ValueError as exc:
        raise _error(str(exc)) from exc
    if args.json:
        print(json.dumps(sent.to_json(), indent=2))
    elif sent.status == "held":
        print(
            f"Held {sent.held_id} for ticket #{args.to} until ticket "
            f"#{sent.when_done} is done (`codenib threads done {sent.when_done}`)."
        )
    else:
        print(f"Sent {sent.address} to ticket #{args.to}.")
    return 0


def _run_done(args: argparse.Namespace) -> int:
    from .mailbox import mark_done

    book = _book(args, _checkout(args.checkout))
    _ticket(book, args.number)
    delivered = mark_done(book, args.number)
    print(f"Ticket #{args.number} is done.")
    _released(delivered, args.number)
    return 0


def _run_notify_changes(args: argparse.Namespace) -> int:
    from .mailbox import notify_changes

    book = _book(args, _checkout(args.checkout))
    ticket = _ticket(book, args.number)
    if args.checkout:
        checkout = _checkout(args.checkout)
    else:
        checkout = _checkout(ticket.directory, required=False) or _checkout(None)
    if checkout is None:
        raise _error(
            "run inside the ticket's worktree, open the ticket with --dir, "
            "or pass --checkout"
        )
    try:
        notice = notify_changes(book, args.number, checkout, args.rev)
    except ValueError as exc:
        raise _error(str(exc)) from exc
    if args.json:
        print(json.dumps(notice.to_json(), indent=2))
        return 0
    span = f"{notice.base[:12]}..{notice.head[:12]}"
    print(f"{span} changes {len(notice.symbols)} symbols.")
    for number, symbols in sorted(notice.notified.items()):
        names = ", ".join(f"`{s.split(':', 1)[-1]}`" for s in symbols)
        print(f"  told ticket #{number}: {names}")
    if notice.skipped:
        told = ", ".join(f"#{n}" for n in notice.skipped)
        print(f"  already told of {span}: {told}")
    if not notice.notified and not notice.skipped:
        print("  no other open ticket follows that code.")
    return 0


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--repo", help="owner/name; default: the origin remote")
    parser.add_argument(
        "--checkout", help="local clone used to resolve code locations (default: .)"
    )
    parser.add_argument(
        "--store", help="thread store directory (default: CodeNib home)"
    )
    parser.add_argument(
        "--api-url",
        help="GitHub REST API root, for GitHub Enterprise "
        "(default: $GITHUB_API_URL, else https://api.github.com)",
    )


def _serving(parser: argparse.ArgumentParser) -> None:
    from .defaults import DEFAULT_BUDGET, DEFAULT_CODE_BUDGET

    parser.add_argument("number", type=int, help="issue or pull request number")
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET, help="max tokens")
    parser.add_argument(
        "--code-budget",
        type=int,
        default=DEFAULT_CODE_BUDGET,
        help="extra tokens for the source of the symbols the thread points at",
    )
    parser.add_argument(
        "--since", help="event id from an earlier packet; return only what followed it"
    )
    parser.add_argument("--rev", default="HEAD", help="commit to resolve code against")
    parser.add_argument("--at", help="ISO time; serve the thread as it was then")
    parser.add_argument("--sync", action="store_true", help="refetch before serving")
    parser.add_argument("--offline", action="store_true", help="never call GitHub")
    parser.add_argument(
        "--no-anchors", action="store_true", help="skip code location resolution"
    )
    _common(parser)


def add_threads_parser(subparsers, formatter) -> None:
    parser = subparsers.add_parser(
        "threads",
        help="serve issue and pull request context inside a token budget",
        formatter_class=formatter,
    )
    commands = parser.add_subparsers(dest="threads_command", required=True)

    sync = commands.add_parser(
        "sync", help="fetch threads and their linked threads", formatter_class=formatter
    )
    sync.add_argument("numbers", type=int, nargs="*")
    sync.add_argument(
        "--open-pulls",
        type=int,
        nargs="?",
        const=100,
        default=0,
        metavar="N",
        help="also index what the N most recently updated open pull requests change",
    )
    sync.add_argument(
        "--catalog",
        action="store_true",
        help="also list every issue and pull request (title, opening post, state) "
        "for `threads search`; a later run fetches only what changed",
    )
    sync.add_argument(
        "--refresh-linked",
        action="store_true",
        help="also refetch linked threads already stored",
    )
    sync.add_argument("--quiet", action="store_true")
    _common(sync)
    sync.set_defaults(handler=_run_sync)

    show = commands.add_parser(
        "show", help="print the context of one thread", formatter_class=formatter
    )
    _serving(show)
    show.add_argument("--json", action="store_true")
    show.set_defaults(handler=_run_show)

    context = commands.add_parser(
        "context",
        help="write the context to a file before an agent starts",
        formatter_class=formatter,
    )
    _serving(context)
    context.add_argument("--output", default="THREAD_CONTEXT.md")
    context.set_defaults(handler=_run_context)

    paging = commands.add_parser(
        "page",
        help="write a pull request or issue as one HTML file to send to someone",
        formatter_class=formatter,
    )
    paging.add_argument(
        "thread", help="its link, owner/name#number, or its number in this repository"
    )
    paging.add_argument(
        "--output",
        help="file to write, '-' for stdout (default: NAME-pr-NUMBER.html here)",
    )
    paging.add_argument("--repo", help="owner/name; default: the origin remote")
    paging.add_argument(
        "--checkout", help="local clone whose origin names the repository (default: .)"
    )
    paging.add_argument(
        "--api-url",
        help="GitHub REST API root, for GitHub Enterprise "
        "(default: $GITHUB_API_URL, else https://api.github.com)",
    )
    paging.set_defaults(handler=_run_page)

    opened = commands.add_parser(
        "open",
        help="start a ticket on a thread and write its first context",
        formatter_class=formatter,
    )
    _serving(opened)
    opened.add_argument("--dir", help="the ticket's work directory")
    opened.add_argument(
        "--follow", type=int, nargs="*", default=[], help="other threads to follow"
    )
    opened.add_argument("--output", help="file to write (default: stdout, or --dir)")
    opened.add_argument("--json", action="store_true")
    opened.set_defaults(handler=_run_open)

    inbox = commands.add_parser(
        "inbox",
        help="print what a ticket's threads gained since it last read",
        formatter_class=formatter,
    )
    _serving(inbox)
    inbox.add_argument("--peek", action="store_true", help="do not mark as read")
    inbox.add_argument(
        "--claim",
        action="store_true",
        help="deliver under a lease and mark nothing read until `ack`; while the "
        f"lease lasts other workers get exit status {BUSY_EXIT}",
    )
    inbox.add_argument(
        "--worker",
        help="name of the claiming worker; the same name may claim again before "
        "the lease ends (default: host and process id)",
    )
    inbox.add_argument(
        "--lease",
        type=int,
        metavar="MINUTES",
        help="how long the claim lasts (default: 30)",
    )
    inbox.add_argument("--output", help="file to write (default: stdout)")
    inbox.add_argument("--json", action="store_true")
    inbox.set_defaults(handler=_run_inbox)

    acking = commands.add_parser(
        "ack",
        help="mark a claimed delivery read once the work is done",
        formatter_class=formatter,
    )
    acking.add_argument("number", type=int)
    acking.add_argument("delivery", help="the id `inbox --claim` printed")
    _common(acking)
    acking.set_defaults(handler=_run_ack)

    polling = commands.add_parser(
        "poll",
        help="fetch what changed on the threads tickets follow",
        formatter_class=formatter,
    )
    polling.add_argument("--json", action="store_true")
    _common(polling)
    polling.set_defaults(handler=_run_poll)

    boards = commands.add_parser(
        "board",
        help="list tickets, their unread events, and tickets on the same code",
        formatter_class=formatter,
    )
    boards.add_argument("--json", action="store_true")
    _common(boards)
    boards.set_defaults(handler=_run_board)

    sending = commands.add_parser(
        "send",
        help="hand a local message to another ticket's inbox (never posted to "
        "GitHub)",
        formatter_class=formatter,
    )
    sending.add_argument("text", nargs="+", help="the message; '-' reads stdin")
    sending.add_argument(
        "--to", type=int, required=True, metavar="TICKET", help="recipient ticket"
    )
    sending.add_argument(
        "--from", dest="sender", type=int, metavar="TICKET", help="sending ticket"
    )
    sending.add_argument(
        "--when-done",
        type=int,
        metavar="TICKET",
        help="hold the message until that ticket reports done or is closed",
    )
    sending.add_argument("--json", action="store_true")
    _common(sending)
    sending.set_defaults(handler=_run_send)

    done = commands.add_parser(
        "done",
        help="report a ticket's work done; deliver messages that waited for it",
        formatter_class=formatter,
    )
    done.add_argument("number", type=int)
    _common(done)
    done.set_defaults(handler=_run_done)

    notifying = commands.add_parser(
        "notify-changes",
        help="tell the other tickets that follow the symbols a ticket's commits "
        "change",
        formatter_class=formatter,
    )
    notifying.add_argument("number", type=int, help="the ticket that made the change")
    notifying.add_argument(
        "--rev",
        help="BASE..HEAD, BASE...HEAD or BASE (to HEAD); default: the commits "
        "HEAD made since it left its upstream or main",
    )
    notifying.add_argument("--json", action="store_true")
    _common(notifying)
    notifying.set_defaults(handler=_run_notify_changes)

    closing = commands.add_parser(
        "close",
        help="stop following a ticket's threads; counts as done for held messages",
        formatter_class=formatter,
    )
    closing.add_argument("number", type=int)
    _common(closing)
    closing.set_defaults(handler=_run_close)

    searching = commands.add_parser(
        "search",
        help="find issues or pull requests by words and meaning, with the "
        "pull requests that fixed them",
        formatter_class=formatter,
    )
    searching.add_argument("words", nargs="*", help="what to search for")
    searching.add_argument(
        "--like", type=int, metavar="N", help="find threads that read like thread N"
    )
    searching.add_argument(
        "--kind", choices=("issue", "pr", "all"), default="issue", help="thread kind"
    )
    searching.add_argument(
        "--state",
        choices=("open", "closed", "all"),
        default="all",
        help="closed includes merged",
    )
    searching.add_argument(
        "--before", metavar="TIME", help="only threads created before an ISO time"
    )
    searching.add_argument("--limit", type=int, default=10)
    searching.add_argument(
        "--words-only",
        action="store_true",
        help="match by words alone, without the embedding model",
    )
    searching.add_argument(
        "--embed-model",
        help="sentence-transformers model for matching by meaning "
        "(default: Qwen/Qwen3-Embedding-0.6B)",
    )
    searching.add_argument(
        "--judge",
        action="store_true",
        help="with --like N: ask a model whether N repeats one of the earlier "
        "issues found (calls the model, which may cost money)",
    )
    searching.add_argument(
        "--judge-model",
        default=DEFAULT_JUDGE,
        help="claude-code/<model> runs your Claude Code; typesafe/jev-* calls Jev "
        "through OpenRouter; other names go through LiteLLM",
    )
    searching.add_argument(
        "--sync", action="store_true", help="refresh the catalog before searching"
    )
    searching.add_argument("--offline", action="store_true", help="never call GitHub")
    searching.add_argument("--json", action="store_true")
    _common(searching)
    searching.set_defaults(handler=_run_search)

    mcp = commands.add_parser(
        "mcp",
        help="serve thread context and tickets over the Model Context Protocol",
        formatter_class=formatter,
    )
    mcp.add_argument(
        "--words-only",
        action="store_true",
        help="thread_search matches by words alone, without the embedding model",
    )
    mcp.add_argument("--embed-model", help="embedding model for thread_search")
    mcp.add_argument(
        "--judge-model",
        default=DEFAULT_JUDGE,
        help="model thread_search asks when called with judge=true",
    )
    _common(mcp)
    mcp.set_defaults(handler=_run_mcp)

    overlay = commands.add_parser(
        "overlay",
        help="place stored threads, open pull requests and recent changes "
        "on the Wiki pages they concern",
        formatter_class=formatter,
    )
    overlay.add_argument(
        "--wiki",
        required=True,
        help="a published Wiki's repository directory (wiki.json and pages/), "
        "or a directory of page JSON files",
    )
    overlay.add_argument(
        "--output",
        help="file to write, '-' for stdout (default: the thread store, "
        "where the CodeNib Web app serves it from)",
    )
    overlay.add_argument("--rev", default="HEAD", help="commit the Wiki describes")
    overlay.add_argument(
        "--history",
        type=int,
        default=200,
        metavar="N",
        help="also place the last N first-parent commits (0 to skip)",
    )
    overlay.add_argument(
        "--heat-window",
        type=int,
        default=300,
        metavar="N",
        help="recent commits that decide which files are too hot for file-level "
        "matches (0 keeps every match)",
    )
    overlay.add_argument(
        "--include-closed", action="store_true", help="also place closed threads"
    )
    overlay.add_argument(
        "--no-threads",
        action="store_true",
        help="use git history only; read no stored threads",
    )
    _common(overlay)
    overlay.set_defaults(handler=_run_overlay)

    events = commands.add_parser(
        "events", help="print raw events by id", formatter_class=formatter
    )
    events.add_argument("addresses", nargs="+", help="ids such as '#12/comment/345'")
    events.add_argument("--json", action="store_true")
    _common(events)
    events.set_defaults(handler=_run_events)

    from .agent_cli import add_agent_parser

    add_agent_parser(commands, formatter)


__all__ = ["add_threads_parser"]
