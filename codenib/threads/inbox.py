# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""A read-only look at a repository's tickets and the agent's waiting drafts.

For an inbox in another program, such as the Wiki's: which threads have
news, and which replies and questions the always-on agent filed for a
maintainer. Looking moves nothing. Unread counts come from ``pending``, never
from ``read_inbox``, so no ticket cursor advances and no lease is claimed.

Only two things change state here, and only on a maintainer's request:
``discard`` drops a waiting draft (as ``codenib threads agent discard``
does) and ``send_draft`` posts a reply draft (as ``agent send`` does).
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .agent import AgentHome
from .github_source import default_api_url
from .log_store import ThreadStore
from .outbox import Message, Outbox, SendError, send
from .tickets import TicketBook, board

_REMOTE_RE = re.compile(r"github\.com[:/]([\w.-]+/[\w.-]+?)(?:\.git)?/?$")


def checkout_repo(checkout: Path) -> str:
    """``owner/name`` of a clone's GitHub origin, or "" when it has none."""

    proc = subprocess.run(
        ["git", "-C", str(checkout), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    match = _REMOTE_RE.search(proc.stdout.strip())
    return match.group(1) if match else ""


def find_store(names: list[str], root: Path | None = None) -> ThreadStore | None:
    """The thread store of the first ``owner/name`` that has one."""

    for name in names:
        try:
            store = ThreadStore(name, root)
        except ValueError:
            continue
        if store.dir.is_dir():
            return store
    return None


def web_root(api_url: str | None = None) -> str:
    """The web address that goes with a REST API root."""

    url = (api_url or default_api_url()).rstrip("/")
    if url == "https://api.github.com":
        return "https://github.com"
    if url.endswith("/api/v3"):
        return url[: -len("/api/v3")]
    return "https://github.com"


def thread_url(repo: str, number: int, is_pr: bool, root: str = "") -> str:
    kind = "pull" if is_pr else "issues"
    return f"{root or web_root()}/{repo}/{kind}/{int(number)}"


def outbox_of(store: ThreadStore) -> Outbox:
    return AgentHome(TicketBook(store)).outbox


def _url(store: ThreadStore, number: int, root: str) -> str:
    header = store.header(number)
    return thread_url(store.repo, number, bool(header and header.is_pr), root)


def draft_json(store: ThreadStore, message: Message, root: str = "") -> dict:
    return {
        "id": message.id,
        "ticket": message.ticket,
        "thread": message.ticket,
        "url": _url(store, message.ticket, root or web_root()),
        "kind": message.kind,
        "text": message.body,
        "created": message.created,
        "status": message.status,
        "reason": message.reason,
        "comment_url": message.comment_url,
    }


def peek(store: ThreadStore) -> dict:
    """Tickets with their unread counts, and the drafts waiting, newest first.

    Writes nothing: no cursor moves and no lease is taken.
    """

    root = web_root()
    book = TicketBook(store)
    tickets = []
    for row in board(book):
        ticket = row.ticket
        header = store.header(ticket.number)
        times = [
            event.at
            for number in dict.fromkeys([ticket.number, *ticket.threads])
            for event in store.events(number)
        ]
        tickets.append(
            {
                "id": ticket.number,
                "title": row.title,
                "thread": ticket.number,
                "url": thread_url(
                    store.repo, ticket.number, bool(header and header.is_pr), root
                ),
                "unread": row.unread,
                "updated": (
                    max(times) if times else (header.created_at if header else "")
                ),
                "state": row.state,
                "kind": "pull_request" if header and header.is_pr else "issue",
            }
        )
    tickets.sort(key=lambda item: (item["updated"], item["id"]), reverse=True)
    waiting = sorted(
        outbox_of(store).waiting(), key=lambda m: (m.created, m.id), reverse=True
    )
    return {
        "tickets": tickets,
        "drafts": [draft_json(store, message, root) for message in waiting],
    }


def discard(store: ThreadStore, ident: str) -> Message:
    """Drop a waiting reply or question; the agent hears of it on its next run.

    Raises ``KeyError`` when there is no such draft and ``ValueError`` when it
    no longer waits.
    """

    outbox = outbox_of(store)
    message = outbox.get(ident)
    if message is None:
        raise KeyError(ident)
    if not message.waiting:
        raise ValueError(f"{ident} is {message.status}; only a waiting one can go")
    message.status = "discarded"
    outbox.put(message)
    return message


def send_draft(store: ThreadStore, ident: str, *, token: str, api_url: str) -> Message:
    """Post a reply draft as a comment on its thread.

    Raises ``KeyError`` when there is no such draft, ``SendError`` when it is
    not a reply draft or GitHub refuses it.
    """

    outbox = outbox_of(store)
    message = outbox.get(ident)
    if message is None:
        raise KeyError(ident)
    return send(outbox, message, repo=store.repo, token=token, api_url=api_url)


__all__ = [
    "SendError",
    "checkout_repo",
    "discard",
    "draft_json",
    "find_store",
    "outbox_of",
    "peek",
    "send_draft",
    "thread_url",
    "web_root",
]
