# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Comments on the lines of a change, and the agent's answer to each.

A comment is an annotation like the others, one file under ``.codenib/notes``.
It belongs to a change (``task``) and sits on a line of it: ``on`` holds the
file, the line's own words (``quote``) and its ``side``, ``new`` for a line as
the change leaves it, ``old`` for one it took out, which has no number.

Several go to the agent in one message. Each has a *mark*, the end of its id,
and the agent starts its answer to a comment with that comment's mark. The
answer is then stored as the reply to that comment, however the agent words
the rest, and wherever the line has moved to. An answer without a mark is
never given to a comment by guess: the conversation still has it.

A comment is ``draft`` until the agent has it, ``dispatched`` while it works on
it and ``answered`` once it is done, with a reply where it gave one. One it had
when its run failed or was stopped is ``failed``, and can be sent again.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from .model import COMMENT_KIND, MAX_TEXT, Annotation, AnnotationError, AnnotationStore
from .tasks import TaskStore

#: Which side of the change a line is on.
SIDES = ("new", "old")
#: The states in which a comment has not reached the agent, or not to any end.
UNSENT = ("draft", "failed")

_MARK_LENGTH = 6
_MARK = re.compile(r"\[c:([0-9A-HJKMNP-TV-Z]{6})\]", re.I)
#: One still being written, at the end of what an agent is saying.
_HALF_MARK = re.compile(r"[*_`]*\[(?:c(?::[0-9A-Z]{0,6})?)?\Z", re.I)
#: What may stand before a mark that opens an answer: a heading, a quote, a
#: list item, bold or code.
_OPENS = re.compile(r"[\s>#+\-*_`]*(?:\d{1,3}[.)]\s*[*_`]*)?")
_BETWEEN = re.compile(r"[\s,&*_`]*(?:and\s+)?[*_`]*(?=\[c:)", re.I)
#: Between a mark and the words after it.
_THEN = r"[ \t]*(?:[:\u2014\u2013]|-(?=\s))?[ \t]*"


def _short(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1].rstrip() + "\u2026"


def _key(comment: Annotation) -> str:
    return comment.id[-_MARK_LENGTH:]


def mark(comment: Annotation) -> str:
    return f"[c:{_key(comment)}]"


def place(comment: Annotation) -> str:
    """Where it sits, as ``path:line``; the path alone for a removed line."""

    path, line = comment.on.get("path") or "", comment.on.get("start_line")
    return f"{path}:{line}" if line else str(path)


def _again(where: str, wraps: str = "`") -> str:
    """Matches the place where an agent wrote it once more beside a mark."""

    return rf"{_THEN}[{wraps}(]*{re.escape(where)}(?![\w:])[{wraps})]*"


def write(
    repo: Path,
    task_id: str,
    text: str,
    on: Mapping[str, Any],
    state: Optional[Path] = None,
) -> Annotation:
    """Save a comment on a line of the change ``task_id``."""

    task = TaskStore(repo, state).get(task_id)
    if task.kind != "change":
        raise AnnotationError("only the lines of a change take comments")
    side = on.get("side")
    if side not in SIDES:
        raise AnnotationError(f"on.side must be one of {', '.join(SIDES)}")
    if not on.get("path"):
        raise AnnotationError("a comment needs the file it is in")
    kept = {key: on.get(key) for key in ("path", "side", "quote")}
    if side == "new":
        if not on.get("start_line"):
            raise AnnotationError("a comment needs the line it is on")
        kept["start_line"] = kept["end_line"] = on["start_line"]
    return AnnotationStore(repo, state).create(
        kind=COMMENT_KIND, text=text, on=kept, task=task.id
    )


def of_task(store: AnnotationStore, task_id: str) -> List[Annotation]:
    """Every comment on a change, oldest first."""

    return [a for a in store.list() if a.kind == COMMENT_KIND and a.task == task_id]


def under_way(store: AnnotationStore, task_id: str) -> List[Annotation]:
    """The comments the change's agent has and is not done with."""

    return [c for c in of_task(store, task_id) if c.status == "dispatched"]


def sendable(
    store: AnnotationStore, task_id: str, ids: Sequence[str]
) -> List[Annotation]:
    """Those of ``ids`` that can go to the agent now. One deleted or sent
    meanwhile, from another window, is left out; its words still go."""

    known = {c.id: c for c in of_task(store, task_id)} if ids else {}
    found = []
    for ident in dict.fromkeys(ids):
        comment = known.get(ident)
        if comment is None:
            try:
                store.get(ident)
            except AnnotationError:
                continue
            raise AnnotationError(f"{ident} is not a comment on this change")
        if comment.status in UNSENT:
            found.append(comment)
    return found


def reached(store: AnnotationStore, task_id: str, ids: Sequence[str]) -> None:
    """The agent has these now."""

    with store.lock:
        for comment in sendable(store, task_id, ids):
            store.update(comment.id, status="dispatched")


def note_for(comments: Sequence[Annotation]) -> str:
    """What tells the agent how to answer these, for the end of its message."""

    if not comments:
        return ""
    listed = []
    for comment in comments:
        where = place(comment)
        if comment.on.get("side") == "old":
            line = _short(str(comment.on.get("quote") or ""), 120)
            where += f", the line you removed: `{line}`" if line else ", a removed line"
        listed.append(f"{mark(comment)} on {where}\n    {_short(comment.text, 160)}")
    one = len(comments) == 1
    return "\n".join(
        [
            (
                "This is a comment on a line of your change. It has a mark:"
                if one
                else f"These are {len(comments)} comments on lines of your change. "
                "Each has a mark:"
            ),
            "",
            *listed,
            "",
            (
                "In your final message, start your answer to it with its mark, "
                if one
                else "In your final message, answer each on its own, also where two "
                "have the same answer, and start each answer with its mark, "
            )
            + "written exactly as above and alone on a line. CodeNib shows the person "
            "that answer under the line. What is about the whole change goes before "
            "the first mark.",
        ]
    )


def _opened(line: str, known: Mapping[str, Annotation]) -> Optional[tuple]:
    """The comments a line starts an answer to, and its words after the marks;
    None for a line that goes on with the answer before it."""

    lead = _OPENS.match(line)
    at = lead.end() if lead else 0
    before = line[:at]
    found = _MARK.match(line, at)
    if found is None:
        return None
    of: List[Annotation] = []
    while found is not None:
        comment = known.get(found.group(1).upper())
        if comment is not None:
            of.append(comment)
        at = found.end()
        gap = _BETWEEN.match(line, at)
        at = gap.end() if gap else at
        found = _MARK.match(line, at)
    rest = line[at:]
    bold = next((b for b in ("**", "__") if b in before), "")
    if "`" in before and rest.startswith("`"):
        rest = rest[1:]
    closed = bool(bold) and rest.startswith(bold)
    if closed:
        rest = rest[len(bold) :]
    # The place written again beside the mark says nothing new.
    for comment in of:
        cut = re.match(_again(place(comment), "*_`"), rest)
        if cut:
            closed = closed or (bool(bold) and bold in cut.group())
            rest = rest[cut.end() :]
    rest = re.sub(rf"\A{_THEN}", "", rest).rstrip()
    if bold and not closed and rest.count(bold) % 2:
        # The whole line was bold: its end is left with nothing to close.
        rest = rest[: -len(bold)] if rest.endswith(bold) else bold + rest
    return of, rest


def answers(texts: Sequence[str], comments: Sequence[Annotation]) -> Dict[str, str]:
    """What an agent answered to each comment, by its id: the words from the
    comment's mark to the next one. A comment it gave no mark has none.
    ``comments`` is all there are, so that each mark ends the answer before."""

    known = {_key(c): c for c in comments}
    if len(known) < len(comments):  # two marks alike: neither tells which
        alike = [_key(c) for c in comments]
        known = {k: c for k, c in known.items() if alike.count(k) == 1}
    parts: Dict[str, List[str]] = {}

    def keep(of: Sequence[Annotation], lines: List[str]) -> None:
        text = re.sub(r"(?:\n\s*(?:-{3,}|\*{3,}|_{3,})\s*)+\Z", "", "\n".join(lines))
        for comment in of:
            had = parts.setdefault(comment.id, [])
            if text.strip() and text.strip() not in had:
                had.append(text.strip())

    for text in texts:
        of: Sequence[Annotation] = ()
        lines: List[str] = []
        for line in text.splitlines():
            opened = _opened(line, known)
            if opened is None:
                lines.append(line)
                continue
            keep(of, lines)
            of, lines = opened[0], [opened[1]]
        keep(of, lines)
    return {ident: "\n\n".join(said) for ident, said in parts.items() if said}


def marks_in(text: str) -> List[str]:
    return [found.upper() for found in _MARK.findall(text)]


def names(comments: Sequence[Annotation]) -> Dict[str, str]:
    """How a person reads each mark: the place of its comment."""

    return {
        _key(c): f"`{place(c)}`"
        + (" (removed line)" if c.on.get("side") == "old" else "")
        for c in comments
    }


def readable(text: str, named: Mapping[str, str], unfinished: bool = False) -> str:
    """The text with places for marks, as the conversation shows it.
    ``unfinished``: it is still being written, and may end inside a mark."""

    out: List[str] = []
    at = 0
    for found in _MARK.finditer(text):
        name = named.get(found.group(1).upper())
        if name is None:
            continue
        start, end = found.span()
        if text[max(start - 1, 0) : start] == "`" == text[end : end + 1]:
            start, end = start - 1, end + 1
        again = re.compile(_again(name.split("`")[1])).match(text, end)
        out += [text[at:start], name]
        at = again.end() if again else end
    text = "".join([*out, text[at:]])
    return _HALF_MARK.sub("", text) if unfinished else text


def is_all_of(message: str, comment: Annotation) -> bool:
    """Whether a message says this comment and nothing else."""

    def said(text: str) -> str:
        return "\n".join(x for x in text.splitlines() if not x.startswith("> ")).strip()

    return message.startswith("> ") and said(message) == said(comment.text)


def settle(
    store: AnnotationStore,
    task_id: str,
    texts: Sequence[str],
    *,
    error: str = "",
    message: str = "",
) -> List[Annotation]:
    """An agent's run is over: store its answer to each comment it had.

    ``texts`` is what it answered, ``error`` why it ended early, and
    ``message`` the only thing the person said to it, if it was one: a comment
    that was all of it is answered by the whole reply, marked or not.
    """

    replies = []
    with store.lock:
        everything = store.list()
        mine = [a for a in everything if a.kind == COMMENT_KIND and a.task == task_id]
        replied = {a.reply_to for a in everything if a.author == "agent"}
        waiting = [c for c in mine if c.status == "dispatched"]
        # One passed over in an earlier turn may be answered in this one.
        open_ = waiting + [
            c for c in mine if c.status == "answered" and c.id not in replied
        ]
        if not open_:
            return []
        found = answers(texts, mine)
        whole = "\n\n".join(t.strip() for t in texts if t.strip())
        if (
            whole
            and not found
            and not error
            and len(waiting) == 1
            and is_all_of(message, waiting[0])
        ):
            found = {waiting[0].id: whole}
        named = names(mine)
        for comment in open_:
            text = found.get(comment.id, "")
            if text:
                replies.append(
                    store.create(
                        kind="answer",
                        text=readable(text, named)[:MAX_TEXT],
                        on=dict(comment.on),
                        author="agent",
                        status="open",
                        reply_to=comment.id,
                        task=task_id,
                    )
                )
            done = "answered" if text or not error else "failed"
            if comment.status != done and comment.status == "dispatched":
                store.update(comment.id, status=done)
    return replies


def give_back(store: AnnotationStore, task_id: str) -> None:
    """The run that had these is gone: they can be sent again."""

    with store.lock:
        for comment in under_way(store, task_id):
            store.update(comment.id, status="failed")
