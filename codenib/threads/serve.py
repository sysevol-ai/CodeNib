# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Serve one thread, with the threads it is linked to, inside a token budget.

The packet is built by code alone. Its parts, in the order they are kept when
the budget is tight: status, the ask, code locations, failing CI, linked thread
headers, discussion (newest first), review comments, the opening post of each
linked thread (at least its title and first line), then the rest of the linked
threads' posts, newest first.
Every part cites the address of the event it came from, so a reader can fetch
the raw event or ask later for only what followed it.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from .anchor import AnchorResolver, CodeAnchor, is_source_path
from .defaults import DEFAULT_BUDGET, DEFAULT_CODE_BUDGET  # noqa: F401 - re-exported
from .events import (
    BODY_KINDS,
    FAILED_CONCLUSIONS,
    ThreadEvent,
    ThreadHeader,
    check_outcome,
)
from .extract import Mention, clean_body, elide, failing_lines, mentions, paragraphs
from .log_store import ThreadStore

MAX_LINKED_THREADS = 8
_MAX_ANCHORS = 14
_MAX_IN_FLIGHT = 5
_REVIEW_CODE_LINES = 3
_CI_LINES = 40
_LINKED_PRIORITY = 5.5  # items at or above this come from linked threads
# A linked thread's opening post holds its bug report or its plan, and is its
# oldest post, so newest-first filling dropped it first. A one-line stand-in
# for it is kept ahead of the replies; the whole post replaces the stand-in
# when it fits in its turn.
_LEAD_PRIORITY = 5.505  # after linked CI summaries (5.5), before CI logs (5.51)
_LEAD_CHARS = 200
_CORE_CEILING = 3  # own posts stay whole up to this multiple of the budget
_STATE_EVENTS = {"closed": "closed", "reopened": "open", "merged": "merged"}


def count_tokens(text: str) -> int:
    try:
        import tiktoken
    except ImportError:  # pragma: no cover - optional dependency
        return (len(text) + 3) // 4
    return len(_encoding(tiktoken).encode(text, disallowed_special=()))


_ENCODING = None


def _encoding(tiktoken):
    global _ENCODING
    if _ENCODING is None:
        _ENCODING = tiktoken.get_encoding("cl100k_base")
    return _ENCODING


def short(address: str) -> str:
    """``gh:owner/repo#12/comment/34`` as ``#12/comment/34``."""

    return address[address.index("#") :] if "#" in address else address


@dataclass
class ThreadView:
    """One thread as of a moment: header facts plus its events up to then."""

    header: ThreadHeader
    events: list[ThreadEvent]
    relation: str = "root"

    @property
    def number(self) -> int:
        return self.header.number

    def state(self) -> str:
        state = "open"
        for event in self.events:
            if state == "merged":
                break  # GitHub records "closed" right after "merged"
            state = _STATE_EVENTS.get(event.kind, state)
        return state

    def labels(self) -> list[str]:
        labels: dict[str, bool] = {}
        for event in self.events:
            label = event.meta.get("label")
            if event.kind == "labeled" and label:
                labels[label] = True
            elif event.kind == "unlabeled" and label:
                labels.pop(label, None)
        return list(labels)

    def latest_checks(self) -> list[ThreadEvent]:
        checks = [e for e in self.events if e.kind == "check"]
        if not checks:
            return []
        # GitHub already reports only the latest run of each job. Two runs
        # with one name are different jobs (a matrix, or two apps), so they
        # are all kept: collapsing by name can hide the one that failed.
        last_sha = checks[-1].meta.get("sha")
        return [event for event in checks if event.meta.get("sha") == last_sha]

    def checks_by_outcome(self) -> dict[str, list[ThreadEvent]]:
        """The latest commit's checks, grouped by :func:`check_outcome`."""

        found: dict[str, list[ThreadEvent]] = {}
        for check in self.latest_checks():
            outcome = check_outcome(check.meta.get("conclusion"))
            found.setdefault(outcome, []).append(check)
        return found


@dataclass
class Bundle:
    root: ThreadView
    linked: list[ThreadView] = field(default_factory=list)

    @property
    def views(self) -> list[ThreadView]:
        return [self.root, *self.linked]

    def head(self) -> str:
        """Address of the newest event, the cursor for a later delta."""

        events = [e for view in self.views for e in view.events]
        return max(events, key=lambda e: (e.at, e.address)).address if events else ""


def load_bundle(
    store: ThreadStore,
    number: int,
    *,
    at: str | None = None,
    exclude: set[int] | None = None,
    subscribed: list[int] | None = None,
) -> Bundle | None:
    """The stored thread and its stored linked threads, optionally as of ``at``.

    ``subscribed`` adds threads that are followed without a link from the root,
    and keeps earlier ones when newer links would push them out.
    """

    header = store.header(number)
    if header is None:
        return None

    def view(hdr: ThreadHeader, relation: str) -> ThreadView | None:
        # A thread opened after ``at`` did not exist yet, even when it holds
        # earlier-dated events: a pull request's commits predate its opening.
        if at and hdr.created_at and hdr.created_at > at:
            return None
        events = store.events(hdr.number)
        if at:
            events = [e for e in events if e.at <= at]
        return ThreadView(hdr, events, relation) if events else None

    root = view(header, "root")
    if root is None:
        return None
    bundle = Bundle(root)
    refs = linked_numbers(root.header, root.events)
    refs += [n for n in subscribed or [] if n not in refs and n != number]
    for ref in refs:
        if exclude and ref in exclude:
            continue
        linked_header = store.header(ref)
        if linked_header is None:
            continue
        relation = header.links.get(str(ref), "subscribed")
        if relation == "subscribed" and ref in linked_numbers(root.header, root.events):
            relation = "mentions"
        if linked_header.links.get(str(number)) == "closes":
            relation = "closed-by"
        linked = view(linked_header, relation)
        if linked:
            bundle.linked.append(linked)
    return bundle


def linked_numbers(header: ThreadHeader, events: list[ThreadEvent]) -> list[int]:
    """Same-repository threads tied to this one, in the order they get the budget.

    A thread this pull request closes comes first: it is the report the pull
    request exists to fix, and often its oldest and least recently mentioned
    link. The rest follow, most recently referenced first.
    """

    order: dict[int, str] = {}
    for ref in header.links:
        if ref.isdigit():
            order.setdefault(int(ref), "")
    for event in events:
        ref = event.meta.get("from")
        if event.kind == "cross_reference" and isinstance(ref, int):
            order[ref] = event.at
    order.pop(header.number, None)
    closes = {int(r) for r, why in header.links.items() if why == "closes"}
    ranked = sorted(order, key=lambda n: (n in closes, order[n]), reverse=True)
    return ranked[:MAX_LINKED_THREADS]


# ------------------------------------------------------------------ items ---


@dataclass(eq=False)  # items are compared by identity
class _Item:
    section: str
    priority: float
    order: tuple
    text: str
    tokens: int = 0
    # A shorter item that says the same: kept in this one's place when this
    # one does not fit, and given back its room when this one does.
    stand_in: "_Item | None" = None


class _Dedup:
    """Drops a paragraph that an earlier part of the packet already carries."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def __call__(self, text: str) -> str:
        kept = []
        for paragraph in paragraphs(text):
            norm = re.sub(r"\s+", " ", paragraph.strip().lower())
            if len(norm) >= 80:
                key = hashlib.sha1(norm.encode()).hexdigest()
                if key in self._seen:
                    continue
                self._seen.add(key)
            kept.append(paragraph.strip())
        return "\n\n".join(kept)


def _date(at: str) -> str:
    return at[:10]


def _listed(names: list[str], cap: int) -> str:
    more = f" and {len(names) - cap} more" if len(names) > cap else ""
    return ", ".join(names[:cap]) + more


def _ended(check: ThreadEvent) -> str:
    """A conclusion in words: ``cancelled``, ``action required``."""

    return str(check.meta.get("conclusion")).replace("_", " ")


def _other_counts(checks: dict[str, list[ThreadEvent]]) -> list[str]:
    """Counts of the checks that neither failed, passed nor were cut short."""

    named = (
        ("still running", "running"),
        ("neutral", "neutral"),
        ("skipped", "skipped"),
    )
    return [f"{len(checks[key])} {word}" for key, word in named if checks.get(key)]


def _ci_status(view: ThreadView) -> str:
    """The latest commit's checks in one line. Every check that did not pass is
    named or counted, so that only passing ones go without mention."""

    checks = view.checks_by_outcome()
    failed = checks.get("failed", [])
    if failed:
        names = [c.meta.get("name", "?") for c in failed]
        said = [f"{len(failed)} failing ({_listed(names, 4)})"]
    else:
        said = [f"{sum(map(len, checks.values()))} checks, none failing"]
    unfinished = checks.get("did not finish", [])
    if unfinished:
        names = [f"{c.meta.get('name', '?')}: {_ended(c)}" for c in unfinished]
        said.append(f"{len(unfinished)} did not finish ({_listed(names, 4)})")
    return "CI: " + ", ".join(said + _other_counts(checks))


def _status_line(view: ThreadView) -> str:
    kind = "PR" if view.header.is_pr else "issue"
    opened = next((e for e in view.events if e.kind == "opened"), None)
    author = _author(opened) if opened else view.header.author
    parts = [
        f"{view.state()} {kind}",
        f"opened {_date(view.header.created_at)} by {author}",
    ]
    labels = view.labels()
    if labels:
        parts.append("labels: " + ", ".join(labels[:6]))
    if view.latest_checks():
        parts.append(_ci_status(view))
    return " · ".join(parts)


def _cited_mentions(views: list[ThreadView]) -> list[tuple[str, Mention]]:
    cited: list[tuple[str, Mention]] = []
    for view in views:
        for event in view.events:
            cite = short(event.address)
            if event.kind == "review_comment" and event.meta.get("path"):
                cited.append(
                    (
                        cite,
                        Mention(
                            "review",
                            event.meta["path"],
                            int(event.meta.get("line") or 0),
                        ),
                    )
                )
            if event.kind == "diff":
                for path in event.meta.get("files", [])[:30]:
                    cited.append((cite, Mention("diff", path)))
            if event.kind in BODY_KINDS and not event.is_bot:
                text = event.meta.get("title", "") + "\n" + event.body
                cited.extend((cite, m) for m in mentions(text))
            if (
                event.kind == "check"
                and event.meta.get("conclusion") in FAILED_CONCLUSIONS
            ):
                log = failing_lines(event.meta.get("log", ""))
                cited.extend((cite, m) for m in mentions(log) if m.kind != "symbol")
    return cited


def resolve_anchors(
    bundle: Bundle, checkout: Path | None, rev: str = "HEAD"
) -> list[CodeAnchor]:
    if checkout is None:
        return []
    resolver = AnchorResolver(checkout, rev)
    return resolver.resolve(_cited_mentions(bundle.views))


def _anchor_line(anchor: CodeAnchor) -> str:
    name = f" `{anchor.symbol}`" if anchor.symbol else ""
    cites = ", ".join(anchor.cites[:3]) + (" ..." if len(anchor.cites) > 3 else "")
    return f"- {anchor.location()}{name} ({anchor.basis}; {cites})"


# The author's relation to the repository, in GitHub's terms. An agent that
# works unattended can then tell a maintainer's request from a stranger's.
_ROLES = {
    "OWNER": "owner",
    "MEMBER": "member",
    "COLLABORATOR": "collaborator",
    "CONTRIBUTOR": "contributor",
    "FIRST_TIME_CONTRIBUTOR": "first-time contributor",
    "FIRST_TIMER": "first-time contributor",
    "NONE": "not a contributor",
}


def _author(event: ThreadEvent) -> str:
    role = _ROLES.get(event.association)
    return f"{event.actor} ({role})" if role else event.actor


def _event_items(
    view: ThreadView,
    dedup: _Dedup,
    *,
    base_priority: float,
    section: str,
    skip_opened: bool,
    body_chars: int,
    lead_priority: float | None = None,
) -> list[_Item]:
    items: list[_Item] = []
    humans = [
        e
        for e in view.events
        if e.kind in ("comment", "review") and not e.is_bot and e.body.strip()
    ]
    if not skip_opened:
        humans = [e for e in view.events if e.kind == "opened"] + humans
    for rank, event in enumerate(reversed(humans)):
        body = dedup(clean_body(event.body))
        if not body:
            continue
        state = f" [{event.meta['state']}]" if event.meta.get("state") else ""
        head = f"[{short(event.address)}] {_date(event.at)} {_author(event)}{state}:"
        item = _Item(
            section,
            base_priority + rank * 0.001,
            (view.number, event.at),
            f"{head}\n{elide(body, body_chars)}",
        )
        if lead_priority is not None and event.kind == "opened":
            line = _lead_line(body)
            if len(line) + 40 < len(body):
                omitted = len(body) - len(line)
                item.stand_in = _Item(
                    section,
                    lead_priority,
                    item.order,
                    f"{head}\n{view.header.title} — {line}\n"
                    f"[... {omitted} chars omitted ...]",
                )
            else:
                item.priority = lead_priority  # short enough to keep whole
        items.append(item)
    return items


def _lead_line(body: str) -> str:
    """The first line of a post that says something: not a heading, a fence,
    a checkbox or a table row, cut to about one sentence."""

    lines = [line.strip() for line in body.splitlines() if line.strip()]
    for line in lines:
        if line.startswith(("#", "```", "|", "<", "- [", "* [")):
            continue
        line = re.sub(r"^(?:[-*+]|\d+[.)])\s+", "", line)
        if len(line.split()) < 3:
            continue
        sentence = re.match(r"(.+?[.!?])(?:\s|$)", line)
        line = sentence.group(1) if sentence and len(sentence.group(1)) >= 40 else line
        return line if len(line) <= _LEAD_CHARS else line[: _LEAD_CHARS - 1] + "…"
    first = lines[0] if lines else ""
    return first if len(first) <= _LEAD_CHARS else first[: _LEAD_CHARS - 1] + "…"


def _review_items(
    view: ThreadView,
    dedup: _Dedup,
    priority: float,
    body_chars: int = 500,
    section: str = "Review comments",
) -> list[_Item]:
    items = []
    comments = [e for e in view.events if e.kind == "review_comment" and not e.is_bot]
    for rank, event in enumerate(reversed(comments)):
        body = dedup(clean_body(event.body))
        if not body:
            continue
        where = event.meta.get("path", "")
        if event.meta.get("line"):
            where += f":{event.meta['line']}"
        # A review comment is about the lines it sits on; without them the
        # reader has to open the diff. The hunk ends at the commented line.
        hunk = [
            line[:160]
            for line in (event.meta.get("hunk") or "").splitlines()
            if not line.startswith("@@")
        ][-_REVIEW_CODE_LINES:]
        code = "".join(f"\n    | {line}" for line in hunk)
        items.append(
            _Item(
                section,
                priority + rank * 0.001,
                (view.number, event.at),
                f"[{short(event.address)}] {where} {_author(event)}:{code}\n"
                f"{elide(body, body_chars)}",
            )
        )
    return items


def _failure_signature(lines: str) -> set[str]:
    """Failing lines with run-specific detail removed, to compare two jobs."""

    signature = set()
    for line in lines.splitlines():
        line = re.sub(r"[A-Za-z]:[\\/]\S+|/\S+/", "", line)  # runner paths
        line = re.sub(r"\d+(\.\d+)?(s|ms|%)?", "N", line).strip()
        if len(line) > 12:
            signature.add(line)
    return signature


def failure_groups(
    failed: list[ThreadEvent],
) -> tuple[list[dict], list[ThreadEvent]]:
    """Failed checks whose logs say the same thing, as one group each.

    A group has the ``event`` whose log is shown, its failing ``lines`` and the
    names of the jobs that failed the ``same`` way. Checks without a log come
    second.
    """

    groups: list[dict] = []
    without_log: list[ThreadEvent] = []
    for event in failed:
        lines = failing_lines(event.meta.get("log", ""), cap=_CI_LINES)
        if not lines:
            without_log.append(event)
            continue
        signature = _failure_signature(lines)
        match = next(
            (
                g
                for g in groups
                if len(signature & g["signature"])
                >= 0.6 * min(len(signature), len(g["signature"]))
            ),
            None,
        )
        if match:
            match["same"].append(event.meta.get("name", "?"))
        else:
            groups.append(
                {"event": event, "lines": lines, "signature": signature, "same": []}
            )
    return groups, without_log


def _ci_items(view: ThreadView, priority: float) -> list[_Item]:
    """The checks of the latest commit: a count, then each distinct failure.

    Jobs that fail alike are shown once. A failed job whose log was not fetched
    is named with its id, and never stands in for one whose log is here.
    """

    checks = view.checks_by_outcome()
    failed = checks.get("failed", [])
    if not failed:
        return []  # the status line names what did not finish
    sha = str(failed[0].meta.get("sha", ""))[:8]
    unfinished = checks.get("did not finish", [])
    groups, without_log = failure_groups(failed)
    counts = [f"{len(failed)} failing", f"{len(checks.get('passed', []))} passing"]
    if unfinished:
        counts.append(f"{len(unfinished)} did not finish")
    summary = f"Checks at {sha}: {', '.join(counts + _other_counts(checks))}."
    if without_log:
        named = ", ".join(
            f"{e.meta.get('name')} [{short(e.address)}]" for e in without_log[:8]
        )
        summary += f" Failed, log not stored: {named}."
    if unfinished:
        names = [
            f"{c.meta.get('name', '?')} ({_ended(c)}) [{short(c.address)}]"
            for c in unfinished
        ]
        summary += f" Did not finish: {_listed(names, 8)}."
    items = [_Item("Failing CI", priority, (view.number, ""), summary)]
    for group in groups:
        event = group["event"]
        head = f"[{short(event.address)}] {event.meta.get('name')} failed"
        if group["same"]:
            head += f" (same failure in: {', '.join(group['same'])})"
        items.append(
            _Item(
                "Failing CI",
                priority + 0.01,
                (view.number, event.at),
                f"{head}\n{elide(group['lines'], 2600)}".rstrip(),
            )
        )
    return items


def _changes_item(view: ThreadView) -> _Item | None:
    """What a pull request changes, so that nobody has to ask for its diff."""

    diffs = [e for e in view.events if e.kind == "diff"]
    if not view.header.is_pr or not diffs:
        return None
    meta = diffs[-1].meta
    files = meta.get("files", [])
    listed = "\n".join(f"- {path}" for path in files[:25])
    more = f"\n- and {len(files) - 25} more" if len(files) > 25 else ""
    return _Item(
        "Changes in this pull request",
        1.5,
        (0,),
        f"[{short(diffs[-1].address)}] +{meta.get('additions', 0)}/"
        f"-{meta.get('deletions', 0)} in {len(files)} files at "
        f"{str(meta.get('sha', ''))[:8]}:\n{listed}{more}",
    )


_RELATION_LABEL = {
    "closed-by": "pull request for this issue",
    "closes": "issue this pull request closes",
    "mentions": "mentioned",
    "subscribed": "followed",
}


def _linked_header(view: ThreadView) -> str:
    """One line a reader can act on without opening the linked thread."""

    parts = [_status_line(view)]
    commits = sum(1 for e in view.events if e.kind == "commit")
    if commits:
        parts.append(f"{commits} commits")
    diffs = [e for e in view.events if e.kind == "diff"]
    if diffs:
        meta = diffs[-1].meta
        files = meta.get("files", [])
        shown = ", ".join(files[:6]) + (
            f" and {len(files) - 6} more" if files[6:] else ""
        )
        parts.append(
            f"changes +{meta.get('additions', 0)}/-{meta.get('deletions', 0)} in {shown}"
        )
    verdicts: dict[str, str] = {}
    for event in view.events:
        state = event.meta.get("state")
        if event.kind == "review" and state in ("approved", "changes_requested"):
            verdicts[event.actor] = state.replace("_", " ")
    if verdicts:
        parts.append(
            "reviews: " + ", ".join(f"{v} by {a}" for a, v in verdicts.items())
        )
    relation = _RELATION_LABEL.get(view.relation, view.relation)
    return f"- #{view.number} ({relation}) {view.header.title} — " + " · ".join(parts)


_SECTION_ORDER = [
    "Ask",
    "Changes in this pull request",
    "Code locations",
    "Code",
    "Also in progress on this code",
    "Failing CI",
    "Linked threads",
    "Discussion",
    "Review comments",
    "Linked thread content",
]


def _fit(items: list[_Item], budget: int) -> tuple[list[_Item], dict[str, int]]:
    """Keep items in priority order while they fit, skipping those that don't.

    An item's stand-in, when it has one, is a candidate of its own at its own
    (earlier) priority; the item itself then also gets the stand-in's room.
    """

    candidates = list(items) + [i.stand_in for i in items if i.stand_in]
    kept: list[_Item] = []
    omitted: dict[str, int] = {}
    left = budget
    for item in sorted(candidates, key=lambda i: i.priority):
        item.tokens = count_tokens(item.text) + 2
        stand_in = item.stand_in if item.stand_in in kept else None
        room = left + (stand_in.tokens if stand_in else 0)
        if item.tokens <= room:
            if stand_in:
                kept.remove(stand_in)
                left += stand_in.tokens
            kept.append(item)
            left -= item.tokens
        elif stand_in is None and not _stands_in(item, items):
            omitted[item.section] = omitted.get(item.section, 0) + 1
    return kept, omitted


def _stands_in(item: _Item, items: list[_Item]) -> bool:
    """Whether ``item`` is a stand-in; a dropped one is counted with its item."""

    return any(other.stand_in is item for other in items)


def _render(title: str, status: str, kept, omitted, footer: str) -> str:
    out = [title, status]
    for section in _SECTION_ORDER:
        rows = sorted((i for i in kept if i.section == section), key=lambda i: i.order)
        if rows:
            out.append(f"\n## {section}")
            out.extend(item.text for item in rows)
    if omitted:
        left_out = ", ".join(
            f"{section} {omitted[section]}"
            for section in _SECTION_ORDER
            if omitted.get(section)
        )
        out.append(f"\nOmitted for budget: {left_out}.")
    out.append(footer)
    return "\n".join(out).strip() + "\n"


@dataclass
class Packet:
    text: str
    tokens: int
    head: str
    anchors: list[CodeAnchor]
    omitted: dict[str, int]

    def to_json(self) -> dict:
        return {
            "text": self.text,
            "tokens": self.tokens,
            "head": self.head,
            "anchors": [a.to_json() for a in self.anchors],
            "omitted": self.omitted,
        }


def _since(bundle: Bundle, since: str) -> Bundle | None:
    """The bundle restricted to events after the one addressed by ``since``."""

    events = [e for view in bundle.views for e in view.events]
    wanted = short(since)
    cursor = next((e for e in events if short(e.address) == wanted), None)
    if cursor is None:
        return None
    key = (cursor.at, cursor.address)

    def after(view: ThreadView) -> ThreadView:
        kept = [e for e in view.events if (e.at, e.address) > key]
        return ThreadView(view.header, kept, view.relation)

    return Bundle(after(bundle.root), [after(v) for v in bundle.linked])


_MAX_EXCERPT_LINES = 60


def _code_items(
    anchors: list[CodeAnchor], resolver: AnchorResolver, budget: int
) -> list[_Item]:
    """Source of the symbols the thread points at, best anchors first."""

    items: list[_Item] = []
    left = budget
    seen: list[tuple[str, int, int]] = []
    for rank, anchor in enumerate(anchors):
        if not anchor.start_line or not is_source_path(anchor.path):
            continue
        start, end = anchor.start_line, anchor.end_line
        if any(p == anchor.path and s <= start and end <= e for p, s, e in seen):
            continue  # already shown inside an enclosing symbol
        shown_end = min(end, start + _MAX_EXCERPT_LINES - 1)
        source = resolver.source(anchor.path, start, shown_end)
        if not source.strip():
            continue
        note = f" (first {_MAX_EXCERPT_LINES} lines)" if shown_end < end else ""
        text = (
            f"### {anchor.path}:{start}-{end} `{anchor.symbol}`{note}\n"
            f"```\n{source}\n```"
        )
        tokens = count_tokens(text) + 2
        if tokens > left:
            continue
        left -= tokens
        seen.append((anchor.path, start, shown_end))
        items.append(_Item("Code", 2.2 + rank * 0.001, (rank,), text, tokens))
    return items


def _thread_items(bundle: Bundle, full: Bundle, delta: bool, caps: bool) -> list[_Item]:
    """Everything a packet can say about the threads, before the budget cut."""

    def cap(chars: int) -> int:
        return chars if caps else 10**9

    root = bundle.root
    dedup = _Dedup()
    items: list[_Item] = []
    if not delta:
        opened = next((e for e in root.events if e.kind == "opened"), None)
        if opened:
            body = dedup(clean_body(opened.body))
            items.append(
                _Item(
                    "Ask",
                    1.0,
                    (0, ""),
                    f"[{short(opened.address)}] {root.header.title}\n"
                    f"{elide(body, cap(3200))}",
                )
            )
    changes = None if delta else _changes_item(root)
    if changes:
        items.append(changes)
    items += _ci_items(root, 2.5)
    for view in bundle.linked:
        if view.events:
            shown = ThreadView(view.header, _all(full, view), view.relation)
            items.append(
                _Item("Linked threads", 3.0, (view.number,), _linked_header(shown))
            )
    items += _event_items(
        root,
        dedup,
        base_priority=4.0,
        section="Discussion",
        skip_opened=True,
        body_chars=cap(1400),
    )
    items += _review_items(root, dedup, 5.0, cap(500))
    for index, view in enumerate(bundle.linked):
        items += _ci_items(view, 5.5)
        items += _event_items(
            view,
            dedup,
            base_priority=6.0,
            section="Linked thread content",
            skip_opened=False,
            body_chars=cap(700),
            lead_priority=_LEAD_PRIORITY + index * 0.0001,
        )
        items += _review_items(
            view, dedup, 7.0, cap(500), section="Linked thread content"
        )
    return items


_ELIDED = " chars omitted ...]"


def _coverage(bundle: Bundle, kept: list[_Item], omitted: dict[str, int]) -> str:
    """Say whether the packet replaces reading the threads, or only starts it."""

    written = [
        e
        for view in bundle.views
        for e in view.events
        if e.kind in BODY_KINDS and e.body.strip()
    ]
    people = sum(1 for e in written if not e.is_bot)
    bots = len(written) - people
    own = ("Ask", "Discussion", "Review comments")
    linked = ("Linked thread content",)

    def cut(sections: tuple[str, ...]) -> tuple[int, int]:
        short_ = sum(1 for i in kept if i.section in sections and _ELIDED in i.text)
        return short_, sum(omitted.get(section, 0) for section in sections)

    own_short, own_dropped = cut(own)
    linked_short, linked_dropped = cut(linked)

    def shortened(n: int) -> str:
        return f"{n} {'is' if n == 1 else 'are'} shortened"

    left_out = f"left out: bot comments ({bots}), quoted replies, passing CI"
    # The status line names this thread's own unfinished checks and is never
    # cut. A linked thread's are named in its header, which the budget can drop.
    headers = {i.order[0] for i in kept if i.section == "Linked threads"}
    unnamed = sum(
        len(view.checks_by_outcome().get("did not finish", []))
        for view in bundle.linked
        if view.number not in headers
    )
    if unnamed:
        left_out += (
            f" and, for budget, {unnamed} {'check' if unnamed == 1 else 'checks'} "
            f"of linked threads that did not finish"
        )
    if not (own_short or own_dropped or linked_short or linked_dropped):
        return (
            f"Coverage: complete. Everything people wrote in these threads "
            f"({people} posts) is below in full; {left_out}. Reading "
            f"#{bundle.root.number} again with gh returns nothing more."
        )
    if not (own_short or own_dropped):
        return (
            f"Coverage: this thread complete, linked threads partial. Everything "
            f"people wrote in #{bundle.root.number} is below in full; of the "
            f"linked threads' posts, {shortened(linked_short)} and "
            f"{linked_dropped} omitted; {left_out}. Reading "
            f"#{bundle.root.number} again with gh returns nothing more."
        )
    return (
        f"Coverage: partial. Of {people} posts by people, "
        f"{shortened(own_short + linked_short)} and "
        f"{own_dropped + linked_dropped} omitted; {left_out}."
    )


def build_packet(
    bundle: Bundle,
    *,
    budget: int = DEFAULT_BUDGET,
    code_budget: int = DEFAULT_CODE_BUDGET,
    since: str | None = None,
    checkout: Path | None = None,
    rev: str = "HEAD",
    open_pulls: list | None = None,
    news: Bundle | None = None,
) -> Packet:
    """Project a bundle into ``budget`` tokens, or only what followed ``since``.

    ``code_budget`` is spent on top of ``budget``, on the source of the symbols
    the thread points at, and only when a checkout is given. ``open_pulls`` is
    the index of open pull requests; those that change the same code are named.
    """

    full = bundle
    delta = since is not None or news is not None
    if news is not None:
        # The caller already knows which events are new, such as a ticket that
        # tracks its position in each log.
        bundle = news
    elif delta:
        restricted = _since(bundle, since or "")
        if restricted is None:
            raise KeyError(f"no event {since!r} in this thread or its linked threads")
        bundle = restricted

    root = bundle.root
    repo = full.root.header.repo
    anchors: list[CodeAnchor] = []
    anchor_items: list[_Item] = []
    code_items: list[_Item] = []
    if checkout is not None:
        resolver = AnchorResolver(checkout, rev)
        anchors = resolver.resolve(_cited_mentions(bundle.views))
        for rank, anchor in enumerate(anchors[:_MAX_ANCHORS]):
            anchor_items.append(
                _Item(
                    "Code locations", 2.0 + rank * 0.001, (rank,), _anchor_line(anchor)
                )
            )
        if code_budget > 0:
            code_items = _code_items(anchors[:_MAX_ANCHORS], resolver, code_budget)
        if open_pulls and not delta:
            from .in_flight import match_in_flight

            known = {view.number for view in full.views}
            matches = match_in_flight(anchors, open_pulls, known)
            for rank, match in enumerate(matches[:_MAX_IN_FLIGHT]):
                anchor_items.append(
                    _Item(
                        "Also in progress on this code",
                        2.3 + rank * 0.001,
                        (rank,),
                        match.line(),
                    )
                )

    kind = "PR" if root.header.is_pr else "issue"
    if delta:
        after = f"since {short(since)}" if since else "since last read"
        title = f"# Thread update: {repo}#{root.number} {after}"
        changed = sum(len(v.events) for v in bundle.views)
        status = f"Status now: {_status_line(full.root)} · {changed} new events"
    else:
        title = f"# Thread context: {repo}#{root.number} ({kind})"
        events = sum(len(v.events) for v in bundle.views)
        status = (
            f"Status: {_status_line(root)} · {events} events across "
            f"{len(bundle.views)} threads"
        )
    head = full.head()
    footer = (
        f"\nCursor: {short(head)}. Bracketed ids cite thread events; fetch one "
        f"with `codenib threads events <id>`, or later changes with "
        f"`codenib threads show {root.number} --since {short(head)}`."
    )
    if not delta:
        # Agents given a prepared context explore the code less than agents
        # that read the thread themselves. Say where the context ends.
        footer = (
            "\nThis covers the threads, not the code. The locations above are "
            "only the ones the threads name; the change may reach further, so "
            "explore the code as you would without this context." + footer
        )
    coverage_room = 45
    fixed = count_tokens(title + status + footer) + coverage_room
    code_tokens = sum(item.tokens for item in code_items)
    limit = budget + code_tokens

    # The thread's own content comes first and whole: an agent that sees its
    # own thread cut reads all of it again, which costs more than the cut
    # saved. It may grow to a multiple of the budget before long posts are
    # shortened. Linked threads then fill what is left of the budget.
    ceiling = max(budget, budget * _CORE_CEILING) - fixed
    for caps in (False, True):
        items = anchor_items + _thread_items(bundle, full, delta, caps)
        core = [i for i in items if i.priority < _LINKED_PRIORITY]
        kept, omitted = _fit(core, max(0, ceiling))
        if not omitted:
            break
    used = sum(item.tokens for item in kept)
    for caps in (False, True):
        items = _thread_items(bundle, full, delta, caps)
        extras = [i for i in items if i.priority >= _LINKED_PRIORITY]
        more, left_out = _fit(extras, max(0, budget - fixed - used))
        if not left_out:
            break
    kept += more
    for section, count in left_out.items():
        omitted[section] = omitted.get(section, 0) + count
    # Headings and the omission note are not items. The hard limit is the
    # ceiling, so they never push the thread's own posts out.
    limit = max(budget, budget * _CORE_CEILING) + code_tokens
    kept += code_items

    def render() -> str:
        line = f"{status}\n{_coverage(bundle, kept, omitted)}"
        return _render(title, line, kept, omitted, footer)

    text = render()
    # Section headings and the omission note are not items, so a tight budget
    # can still be exceeded. Give up the least important item until it fits.
    while kept and count_tokens(text) > limit:
        dropped = max(kept, key=lambda item: item.priority)
        kept.remove(dropped)
        if dropped.stand_in is not None:
            # A whole opening post gives way to its one-line stand-in first.
            kept.append(dropped.stand_in)
        else:
            omitted[dropped.section] = omitted.get(dropped.section, 0) + 1
        text = render()
    return Packet(text, count_tokens(text), head, anchors, omitted)


def _all(full: Bundle, view: ThreadView) -> list[ThreadEvent]:
    for candidate in full.views:
        if candidate.number == view.number:
            return candidate.events
    return view.events


def render_raw(bundle: Bundle) -> str:
    """Every event of the bundle with nothing removed. A baseline, not a product."""

    out = []
    for view in bundle.views:
        out.append(f"# {bundle.root.header.repo}#{view.number} {view.header.title}")
        for event in view.events:
            meta = {k: v for k, v in event.meta.items() if k not in ("log", "hunk")}
            out.append(f"[{event.at}] {event.kind} by {event.actor} {meta or ''}")
            for part in (event.meta.get("hunk"), event.body, event.meta.get("log")):
                if part:
                    out.append(part)
    return "\n".join(out) + "\n"


__all__ = [
    "Bundle",
    "DEFAULT_BUDGET",
    "DEFAULT_CODE_BUDGET",
    "Packet",
    "ThreadView",
    "build_packet",
    "count_tokens",
    "failure_groups",
    "linked_numbers",
    "load_bundle",
    "render_raw",
    "resolve_anchors",
    "short",
]
