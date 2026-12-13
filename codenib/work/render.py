# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Text for agents and people: the board, and the warning before an edit.

Agent text is short and concrete: which checkout, which symbols, and the git
command that shows the other change. It never tells the agent to stop; it
says what meets and leaves the decision to the agent and its user.
"""

from __future__ import annotations

from typing import Iterable, Optional

from .board import Board, Checkout, EditHit
from .changes import symbol_name, symbol_path
from .store import age

_AGENT_NAMES = {"claude": "Claude Code", "claude-code": "Claude Code", "codex": "Codex"}
MAX_CHECKOUTS = 6
MAX_SYMBOLS = 4
#: Merged work this recent is mentioned at session start.
BRIEF_MERGED_DAYS = 3


def quoted(text: str) -> str:
    """Text another agent or person wrote, set off in double quotes."""

    return '"' + text + '"'


def _names(symbols: Iterable[str], limit: int = MAX_SYMBOLS) -> str:
    symbols = list(symbols)
    shown = ", ".join(f"`{symbol_name(s)}`" for s in symbols[:limit])
    more = len(symbols) - limit
    return shown + (f" and {more} more" if more > 0 else "")


def _who(checkout: Checkout) -> str:
    parts = []
    if checkout.agent:
        parts.append(_AGENT_NAMES.get(checkout.agent, checkout.agent))
    if checkout.active:
        parts.append(f"active {age(checkout.active)}")
    return f" ({', '.join(parts)})" if parts else ""


def _what(checkout: Checkout) -> str:
    changes = checkout.changes
    files = changes.files
    if changes.symbols:
        touched = sorted({symbol_path(s) for s in changes.symbols})
        rest = len(set(files) - set(touched))
        text = f"changes {_names(changes.symbols)} in {', '.join(touched[:3])}"
        if len(touched) > 3:
            text += f" and {len(touched) - 3} more files"
        if rest > 0:
            text += f", plus {rest} other file{'s' if rest != 1 else ''}"
        return text
    shown = ", ".join(files[:4])
    return f"changes {shown}" + (
        f" and {len(files) - 4} more files" if len(files) > 4 else ""
    )


def _missing_merged(board: Board, days: int) -> list[dict]:
    """Recent merged work this checkout does not have yet, newest first."""

    from .git import content_merged

    here = board.here
    head = here.worktree.head if here is not None else ""
    found = []
    for record in reversed(board.store.merged(days=days)):
        if not record.get("head") or not record.get("symbols"):
            continue
        if head and content_merged(board.root, record["head"], head):
            continue
        found.append(record)
    return found


def session_brief(board: Board) -> str:
    """What other agents are doing, for the start of a session; "" if nothing."""

    others = board.others()[:MAX_CHECKOUTS]
    missing = _missing_merged(board, BRIEF_MERGED_DAYS)[:3]
    if not others and not missing:
        return ""
    lines = ["CodeNib work: other checkouts of this repository are changing code."]
    for other in others:
        lines.append(f"- `{other.label}` at {other.where}{_who(other)}")
        if other.intent:
            lines.append(f"  Working on: {quoted(other.intent)}")
        lines.append(f"  It {_what(other)}.")
    if missing:
        trunk = board.trunk[0] if board.trunk else "the trunk"
        lines.append(f"Merged into `{trunk}` and not in this checkout yet:")
        for record in missing:
            intent = f": {quoted(record['intent'])}" if record.get("intent") else ""
            lines.append(
                f"- `{record.get('label') or 'a branch'}` {age(str(record.get('at') or ''))}"
                f"{intent}; changed {_names(record['symbols'])}."
            )
    overlaps = board.overlaps()
    for overlap in overlaps[:3]:
        if overlap.symbols:
            lines.append(
                f"Your change and `{overlap.checkout.label}` both change "
                f"{_names(overlap.symbols)}."
            )
    lines.append(
        "To see another checkout's change, run `git -C <its path> diff <its base>`. "
        "If you are about to edit code another checkout is changing, you will be told then."
    )
    if any(o.remote for o in others):
        lines.append(
            "A `<machine>:<branch>` checkout is on another machine. Leave it a message "
            "with `codenib work send <machine>:<branch> <text>`; it arrives within "
            "about a minute, while that agent works."
        )
    return "\n".join(lines)


def edit_warning(
    file: str,
    hits: list[EditHit],
    board: Optional[Board] = None,
    *,
    after: bool = False,
) -> str:
    """The note shown when an edit meets another agent's work.

    Before an edit tool runs, or ``after`` a tool changed the checkout.
    """

    if not hits:
        return ""
    if after:
        lines = [f"CodeNib work: your change to {file} meets other work:"]
    else:
        lines = [f"CodeNib work: before you edit {file}:"]
    for hit in hits:
        what = f"{_names(hit.symbols)} in this file" if hit.symbols else "this file"
        if hit.kind == "in_progress":
            when = f", active {age(hit.when)}" if hit.when else ""
            lines.append(
                f"- Checkout `{hit.label}` ({hit.path}{when}) is also changing {what}."
            )
            if hit.intent:
                lines.append(f"  It is working on: {quoted(hit.intent)}")
            if hit.conflict_line is not None:
                lines.append(
                    "  `git merge` will stop on this file: your edits and theirs change "
                    f"the same or neighbouring lines (line {hit.conflict_line} of the "
                    "base file)."
                )
            elif after and hit.compared:
                lines.append(
                    "  Your edits and theirs are on different lines, so git will merge "
                    "them; check that the two still fit together."
                )
            if hit.show:
                lines.append(f"  Its change: `{hit.show}`")
            else:
                lines.append(
                    f"  It is on another machine; ask about it with "
                    f"`codenib work send {hit.label} <question>`."
                )
        else:
            trunk = board.trunk[0] if board is not None and board.trunk else "the trunk"
            lines.append(
                f"- `{hit.label}`, merged into `{trunk}` {age(hit.when)}, changed {what}, "
                "and this checkout does not have that work yet."
            )
            if hit.intent:
                lines.append(f"  It was: {quoted(hit.intent)}")
            lines.append(f"  The trunk's version: `git show {trunk}:{file}`")
    if any(hit.conflict_line is not None for hit in hits):
        lines.append(
            "Read their change first. Where you both need the same code, make your "
            "copy identical to theirs, since identical edits merge cleanly, or leave "
            "that code to them; otherwise move your edits off their lines."
        )
    else:
        lines.append("Keep your change compatible with theirs.")
    lines.append(
        "If the two cannot both stand, say so to the user instead of overwriting "
        "the other work."
    )
    return "\n".join(lines)


def status_text(board: Board) -> str:
    """The board for a person at a terminal."""

    lines = []
    trunk = board.trunk[0] if board.trunk else "(no trunk found)"
    busy = board.busy()
    lines.append(
        f"{len(busy)} of {len(board.checkouts)} checkouts have changes against {trunk}."
    )
    pages = board.pages()
    for checkout in board.checkouts:
        if not checkout.busy:
            continue
        marker = "*" if checkout.here else " "
        lines.append(f"{marker} {checkout.label}  {checkout.where}{_who(checkout)}")
        if checkout.intent:
            lines.append(f"    {quoted(checkout.intent)}")
        lines.append(f"    {_what(checkout)}")
        if pages is not None:
            from .board import pages_reached

            reached = pages_reached(pages, checkout.changes.ranges, limit=4)
            if reached:
                lines.append(
                    "    Wiki pages: " + ", ".join(p["title"] for p in reached)
                )
    here = board.here
    if here is not None:
        for overlap in board.overlaps(here):
            if overlap.symbols:
                lines.append(
                    f"overlap with {overlap.checkout.label}: {_names(overlap.symbols, 8)}"
                )
            else:
                lines.append(
                    f"same files as {overlap.checkout.label}: {', '.join(overlap.files[:6])}"
                )
    return "\n".join(lines)


__all__ = ["edit_warning", "quoted", "session_brief", "status_text"]
