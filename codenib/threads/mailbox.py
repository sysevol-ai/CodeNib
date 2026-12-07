# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Local messages between tickets: hand-offs and notices of changed code.

A ticket is one unit of work, usually one agent in one worktree. Tickets on the
same machine can write to each other without GitHub. A message lands in the
recipient's mailbox, an append-only log kept beside the thread logs, and the
recipient's ``inbox`` (or ``inbox --claim``) delivers it together with its
thread news, under the same read position and the same lease. Nothing here
talks to GitHub.

A message can wait for another ticket to finish. It is then held aside, and it
enters the mailbox only when that ticket reports done or is closed. A held
message is never written into the log early, so a read position can never pass
over one that is still waiting.

Because tickets know the code they concern, a ticket can also tell the others
what it changed: the symbols its commits touch are matched against the symbols
every other ticket follows, the same rule ``board`` uses for "same code", and
only the tickets that share one get a notice.

Addresses are ``local:<ticket>/msg/<id>`` for a message and
``local:<ticket>/change/<id>`` for a notice of changed code.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator

from .events import ThreadEvent
from .log_store import ThreadStore

# The key under which a ticket keeps its read position in its own mailbox,
# beside the positions of the thread logs it follows.
LOCAL_POSITION = "local"
MESSAGE_KINDS = frozenset({"message", "code_change"})
_ADDRESS_KIND = {"message": "msg", "code_change": "change"}
# Refs tried, in order, for the base of a worktree's own changes.
_BASE_REFS = ("@{upstream}", "origin/HEAD", "origin/main", "main", "origin/master")


def local_address(ticket: int, kind: str, ident: str) -> str:
    return f"local:{int(ticket)}/{_ADDRESS_KIND.get(kind, kind)}/{ident}"


def is_local_address(address: str) -> bool:
    return address.startswith("local:")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class Mailbox:
    """The mailboxes of one repository's tickets, with held messages."""

    def __init__(self, store: ThreadStore) -> None:
        self.store = store
        self.dir = store.dir / "mail"

    # ---------------------------------------------------------------- files

    def _log(self, number: int) -> Path:
        return self.dir / f"{int(number)}.jsonl"

    @contextmanager
    def locked(self) -> Iterator[None]:
        from filelock import FileLock

        self.dir.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.dir / "mail.lock"), timeout=30):
            yield

    def _records(self, number: int) -> list[ThreadEvent]:
        path = self._log(number)
        if not path.exists():
            return []
        text = path.read_text(encoding="utf-8")
        # A line still being written has no newline yet. It is left for the
        # next read, so a position never counts a record it could not parse.
        complete = text[: text.rfind("\n") + 1]
        return [
            ThreadEvent.from_json(json.loads(line))
            for line in complete.splitlines()
            if line.strip()
        ]

    def _read_json(self, name: str, default):
        path = self.dir / name
        if not path.exists():
            return default
        return json.loads(path.read_text(encoding="utf-8"))

    def _write_json(self, name: str, data) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / name
        tmp = path.with_name(path.name + f".tmp{os.getpid()}")
        tmp.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(path)

    def _append(self, number: int, event: ThreadEvent) -> bool:
        """Write ``event`` to a mailbox unless its address is there already.

        Call with the lock held.
        """

        if any(e.address == event.address for e in self._records(number)):
            return False
        with self._log(number).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event.to_json(), sort_keys=True) + "\n")
        return True

    # ---------------------------------------------------------------- reads

    def length(self, number: int) -> int:
        """How many records the ticket's mailbox holds; a read position."""

        return len(self._records(number))

    def events_from(
        self, number: int, position: int, end: int | None = None
    ) -> list[ThreadEvent]:
        """Messages from ``position`` up to ``end`` (default: all), oldest first."""

        return self._records(number)[position:end]

    def find(self, addresses: set[str]) -> list[ThreadEvent]:
        """Delivered messages with these addresses."""

        numbers = set()
        for address in addresses:
            head = address[len("local:") :].split("/", 1)[0]
            if is_local_address(address) and head.isdigit():
                numbers.add(int(head))
        return [
            event
            for number in sorted(numbers)
            for event in self._records(number)
            if event.address in addresses
        ]

    def held(self) -> list[dict]:
        """Every message ever held, with its status: held, delivered or dropped."""

        return list(self._read_json("held.json", []))

    def waiting(self, number: int | None = None) -> list[dict]:
        """Held messages still waiting, optionally only those to one ticket."""

        return [
            entry
            for entry in self.held()
            if entry["status"] == "held" and number in (None, entry["to"])
        ]

    def done_at(self, number: int) -> str:
        """When the ticket reported done, or "" while it works."""

        return self._read_json("done.json", {}).get(str(int(number)), "")

    # --------------------------------------------------------------- writes

    def deliver(
        self,
        to: int,
        kind: str,
        body: str,
        *,
        sender: int | None = None,
        ident: str = "",
        meta: dict | None = None,
        now: Callable[[], datetime] = _utcnow,
    ) -> ThreadEvent | None:
        """Write one message to a mailbox. ``None`` if that address is there."""

        with self.locked():
            return self._deliver(to, kind, body, sender, ident, meta, now)

    def _deliver(self, to, kind, body, sender, ident, meta, now):
        event = ThreadEvent(
            address=local_address(to, kind, ident or secrets.token_hex(6)),
            thread=int(to),
            kind=kind,
            actor=f"ticket #{sender}" if sender else "local",
            at=_iso(now()),
            body=body,
            meta={**({"from": int(sender)} if sender else {}), **(meta or {})},
        )
        return event if self._append(to, event) else None

    def hold(
        self,
        to: int,
        body: str,
        *,
        sender: int | None,
        when_done: int,
        now: Callable[[], datetime] = _utcnow,
    ) -> dict | ThreadEvent:
        """Keep a message aside until ticket ``when_done`` reports done.

        Returns the held entry, or the delivered message when that ticket is
        done already. Both are decided under one lock, so a ticket that
        reports done at the same moment cannot leave the message held.
        """

        with self.locked():
            if self.done_at(when_done):
                meta = {"when_done": int(when_done)}
                return self._deliver(to, "message", body, sender, "", meta, now)
            entry = {
                "id": secrets.token_hex(6),
                "to": int(to),
                "from": int(sender) if sender else None,
                "when_done": int(when_done),
                "text": body,
                "created": _iso(now()),
                "status": "held",
            }
            self._write_json("held.json", [*self.held(), entry])
        return entry

    def mark_done(
        self,
        number: int,
        *,
        exists: Callable[[int], bool],
        now: Callable[[], datetime] = _utcnow,
    ) -> list[ThreadEvent]:
        """Record that a ticket is done and deliver what waited for it.

        A held message whose recipient no longer has a ticket is dropped.
        Returns the messages delivered now.
        """

        delivered = []
        with self.locked():
            done = self._read_json("done.json", {})
            done[str(int(number))] = _iso(now())
            self._write_json("done.json", done)
            entries = self.held()
            for entry in entries:
                if entry["status"] != "held" or entry["when_done"] != int(number):
                    continue
                entry["released"] = _iso(now())
                if not exists(entry["to"]):
                    entry["status"] = "dropped"
                    continue
                event = self._deliver(
                    entry["to"],
                    "message",
                    entry["text"],
                    entry["from"],
                    entry["id"],
                    {"when_done": entry["when_done"], "written": entry["created"]},
                    now,
                )
                entry["status"] = "delivered"
                if event is not None:
                    entry["address"] = event.address
                    delivered.append(event)
            self._write_json("held.json", entries)
        return delivered

    def reopen(self, number: int) -> None:
        """A ticket opened again is at work, not done."""

        if not self.done_at(number):
            return
        with self.locked():
            done = self._read_json("done.json", {})
            if done.pop(str(int(number)), None) is not None:
                self._write_json("done.json", done)

    def retire(self, number: int, now: Callable[[], datetime] = _utcnow) -> None:
        """Put a closed ticket's mailbox away and drop what still waits for it.

        A ticket opened later under the same number starts with an empty
        mailbox, so its new read position cannot deliver old mail again.
        """

        with self.locked():
            entries = self.held()
            changed = False
            for entry in entries:
                if entry["status"] == "held" and entry["to"] == int(number):
                    entry["status"] = "dropped"
                    entry["released"] = _iso(now())
                    changed = True
            if changed:
                self._write_json("held.json", entries)
            log = self._log(number)
            if log.exists():
                stamp = _iso(now()).replace(":", "")
                log.rename(log.with_name(f"{int(number)}.closed-{stamp}.jsonl"))


# ------------------------------------------------------------------ sending ---


@dataclass
class Sent:
    """What ``send_message`` did: delivered now, or held until a ticket is done."""

    status: str  # delivered | held
    address: str = ""
    held_id: str = ""
    when_done: int = 0

    def to_json(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v}


def send_message(
    book,
    to: int,
    text: str,
    *,
    sender: int | None = None,
    when_done: int | None = None,
    now: Callable[[], datetime] = _utcnow,
) -> Sent:
    """Send a local message to a ticket, now or once ``when_done`` is done.

    ``book`` is the repository's ``TicketBook``. Raises ``KeyError`` when the
    recipient has no ticket, and when ``when_done`` names a ticket that neither
    exists nor has reported done. Nothing is posted to GitHub.
    """

    text = text.strip()
    if not text:
        raise ValueError("the message is empty")
    if book.get(to) is None:
        raise KeyError(to)
    mailbox = Mailbox(book.store)
    if when_done:
        if book.get(when_done) is None and not mailbox.done_at(when_done):
            raise KeyError(when_done)
        held = mailbox.hold(to, text, sender=sender, when_done=when_done, now=now)
        if isinstance(held, ThreadEvent):
            return Sent("delivered", address=held.address)
        return Sent("held", held_id=held["id"], when_done=int(when_done))
    event = mailbox.deliver(to, "message", text, sender=sender, now=now)
    return Sent("delivered", address=event.address if event else "")


def mark_done(
    book, number: int, now: Callable[[], datetime] = _utcnow
) -> list[ThreadEvent]:
    """Report a ticket done and deliver the messages that waited for it."""

    return Mailbox(book.store).mark_done(
        number, exists=lambda n: book.get(n) is not None, now=now
    )


def close_mail(book, number: int, now: Callable[[], datetime] = _utcnow) -> list:
    """What closing a ticket does to mail: it counts as done, then retires.

    Call after the ticket is removed from ``book``.
    """

    delivered = mark_done(book, number, now)
    Mailbox(book.store).retire(number, now)
    return delivered


# ------------------------------------------------------------------ reading ---


def _describe(event: ThreadEvent) -> str:
    sender = event.meta.get("from")
    who = f"from ticket #{sender}" if sender else "local"
    if event.kind == "code_change":
        return f"code change {who}"
    if event.meta.get("when_done"):
        return f"message {who}, held until #{event.meta['when_done']} was done"
    return f"message {who}"


def render_local(
    number: int, events: list[ThreadEvent], *, waiting: int = 0, cut: int = 0
) -> str:
    """The local messages of a delivery, as the head of the inbox text.

    ``waiting`` messages did not fit and stay unread for the next read.
    ``cut`` shortens each body to that many characters (0 keeps it whole);
    a shortened message says how to read all of it.
    """

    noun = "message" if len(events) == 1 else "messages"
    out = [
        f"# Local messages for ticket #{number}",
        f"{len(events)} new {noun} from other tickets on this machine. They were "
        "not posted on GitHub.",
    ]
    if waiting:
        out.append(
            f"{waiting} more wait for the next inbox read: they did not fit "
            "the budget."
        )
    for event in events:
        out.append(f"\n[{event.address}] {event.at} {_describe(event)}")
        body = event.body.rstrip()
        if cut and len(body) > cut:
            body = (
                body[:cut].rstrip() + f"\n[... cut for budget; read it all with "
                f"`codenib threads events {event.address}`]"
            )
        out.append(body)
        sender = event.meta.get("from")
        if sender and event.kind == "message":
            out.append(
                f'(reply: codenib threads send --to {sender} --from {number} "...")'
            )
    return "\n".join(out).strip() + "\n"


def fit_local(number: int, events: list[ThreadEvent], budget: int) -> tuple[str, int]:
    """The local messages that fit ``budget`` tokens, oldest first.

    Returns the text and how many messages it holds; the rest stay unread.
    At least one message is always delivered, so a long one cannot block the
    mailbox: it is shortened instead, with a pointer to its full text.
    """

    from .serve import count_tokens

    taken = 0
    text = ""
    for count in range(1, len(events) + 1):
        trial = render_local(number, events[:count], waiting=len(events) - count)
        if count_tokens(trial) > budget:
            break
        taken, text = count, trial
    if taken:
        return text, taken
    first = events[:1]
    cut = max(200, len(first[0].body))
    while True:
        text = render_local(number, first, waiting=len(events) - 1, cut=cut)
        if count_tokens(text) <= budget or cut <= 200:
            return text, 1
        cut = max(200, cut * 2 // 3)


# ------------------------------------------------------------- code changes ---


def _git(repo: Path, *args: str) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=False
    )
    return proc.stdout.strip() if proc.returncode == 0 else None


def _commit(repo: Path, rev: str) -> str:
    sha = _git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if not sha:
        raise ValueError(f"{rev!r} is not a commit in {repo}")
    return sha


def resolve_range(repo: Path, rev: str | None) -> tuple[str, str]:
    """``(base, head)`` commits of ``A..B``, ``A...B``, ``A`` (to HEAD) or none.

    With none, the base is where HEAD left the branch it tracks (or the
    origin's default branch, or main): the worktree's own commits.
    """

    from .touched import merge_base

    if rev and "..." in rev:
        left, right = rev.split("...", 1)
        head = _commit(repo, right or "HEAD")
        base = merge_base(repo, _commit(repo, left or "HEAD"), head)
        if not base:
            raise ValueError(f"{left} and {right} have no common commit")
        return base, head
    if rev and ".." in rev:
        left, right = rev.split("..", 1)
        return _commit(repo, left or "HEAD"), _commit(repo, right or "HEAD")
    head = _commit(repo, "HEAD")
    if rev:
        return _commit(repo, rev), head
    for ref in _BASE_REFS:
        if _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"):
            base = merge_base(repo, ref, head)
            if base:
                return base, head
    raise ValueError("cannot tell where this branch started; pass --rev BASE..HEAD")


@dataclass
class ChangeNotice:
    base: str
    head: str
    symbols: list[str]  # every symbol the commits change, as path:name
    notified: dict[int, list[str]] = field(default_factory=dict)  # ticket -> shared
    skipped: list[int] = field(default_factory=list)  # already told of this range

    def to_json(self) -> dict:
        return {
            "base": self.base,
            "head": self.head,
            "symbols": self.symbols,
            "notified": {str(k): v for k, v in self.notified.items()},
            "already_notified": self.skipped,
        }


def _followed(anchors: list[list]) -> dict[str, tuple[str, str]]:
    """``path:symbol`` ids of the symbols a ticket follows.

    Only named symbols count, as on the board: sharing a file is too weak.
    """

    return {
        f"{path}:{symbol}": (path, symbol) for path, symbol, *_ in anchors if symbol
    }


def notify_changes(
    book,
    number: int,
    checkout: Path,
    rev: str | None = None,
    *,
    now: Callable[[], datetime] = _utcnow,
) -> ChangeNotice:
    """Tell every other open ticket on the code that ``number``'s commits change.

    The commits are resolved to symbols with :mod:`touched`; a ticket is told
    when a symbol it follows is among them. A ticket that reported done is
    not told. Telling twice about the same range writes nothing new.
    """

    from .touched import touched_between

    if book.get(number) is None:
        raise KeyError(number)
    base, head = resolve_range(checkout, rev)
    touched = touched_between(checkout, base, head)
    if touched is None:
        raise ValueError(f"cannot diff {base[:12]}..{head[:12]} in {checkout}")
    notice = ChangeNotice(base, head, sorted(touched.symbols))
    mailbox = Mailbox(book.store)
    for other in book.all():
        if other.number == number or mailbox.done_at(other.number):
            continue
        followed = _followed(other.anchors)
        shared = sorted(set(followed) & touched.symbols)
        if not shared:
            continue
        lines = [
            f"Ticket #{number} changed code this ticket follows, in commits "
            f"{base[:12]}..{head[:12]} of {checkout}:"
        ]
        lines += [f"- `{followed[s][1]}` in {followed[s][0]}" for s in shared]
        paths = " ".join(dict.fromkeys(followed[s][0] for s in shared))
        lines.append(
            f"See the change with: git -C {checkout} diff {base[:12]} {head[:12]} "
            f"-- {paths}"
        )
        ident = hashlib.sha256(
            f"{number}:{base}:{head}:{other.number}".encode()
        ).hexdigest()[:12]
        event = mailbox.deliver(
            other.number,
            "code_change",
            "\n".join(lines),
            sender=number,
            ident=ident,
            meta={"base": base, "head": head, "symbols": shared},
            now=now,
        )
        if event is None:
            notice.skipped.append(other.number)
        else:
            notice.notified[other.number] = shared
    return notice


__all__ = [
    "LOCAL_POSITION",
    "MESSAGE_KINDS",
    "ChangeNotice",
    "Mailbox",
    "Sent",
    "close_mail",
    "fit_local",
    "is_local_address",
    "local_address",
    "mark_done",
    "notify_changes",
    "render_local",
    "resolve_range",
    "send_message",
]
