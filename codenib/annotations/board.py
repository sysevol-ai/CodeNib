# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The board's *To do*: work that is written down and not started.

A card is not a task. No agent, worktree or session belongs to it, so it can be
rewritten, moved and thrown away, and nothing that looks after tasks has to
know it. Once started it becomes a change like any other, and is gone from
here: the other columns of the board are the tasks themselves.

The cards are in ``.codenib/board.json``, the first at the top.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import limits, takes, workspace
from .model import (
    AnnotationError,
    AnnotationStore,
    _atomic_write,
    is_id,
    new_id,
    repo_lock,
    utc_now,
)
from .runner import _task_base, dispatch
from .tasks import Task, TaskStore

BOARD_FILE = Path(".codenib") / "board.json"
MOST_CARDS = 500


@dataclass
class Card:
    id: str
    text: str
    agent: str = "claude-code"
    model: str = ""
    effort: str = ""
    mode: str = ""
    #: What its change may touch and has to pass (see ``limits``).
    limits: Dict[str, Any] = field(default_factory=dict)
    #: Who else does it, each from the same files, for the person to pick one:
    #: ``{"agent", "model", "effort", "mode"}``; none for a card done once.
    takes: List[Dict[str, str]] = field(default_factory=list)
    #: Who reads the results against each other once all are done, in the same
    #: form; none to leave that to the person.
    compare: Dict[str, str] = field(default_factory=dict)
    created: str = ""


#: What the person can change of a card.
_THEIRS = ("text", "agent", "model", "effort", "mode", "limits", "takes", "compare")


def cards(repo: Path) -> List[Card]:
    try:
        kept = json.loads((repo / BOARD_FILE).read_text(encoding="utf-8"))
        kept = kept["cards"]
    except FileNotFoundError:
        return []
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AnnotationError(f"{BOARD_FILE} cannot be read") from exc
    known = set(Card.__dataclass_fields__)
    return [
        Card(**{k: v for k, v in one.items() if k in known})
        for one in kept
        if isinstance(one, dict) and is_id(str(one.get("id"))) and one.get("text")
    ]


def _save(repo: Path, found: List[Card]) -> None:
    text = json.dumps(
        {"cards": [asdict(card) for card in found]}, indent=2, ensure_ascii=False
    )
    _atomic_write(repo / BOARD_FILE, text + "\n")


def _at(found: List[Card], card_id: str) -> int:
    for index, card in enumerate(found):
        if card.id == card_id:
            return index
    raise AnnotationError("that card is gone: it was started or deleted")


def add(repo: Path, text: str, **how: Any) -> Card:
    """A new card, at the end."""

    if not text.strip():
        raise AnnotationError("say what is to be done")
    card = Card(id=new_id(), text=text.strip(), created=utc_now(), **how)
    with repo_lock(repo):
        found = cards(repo)
        if len(found) >= MOST_CARDS:
            raise AnnotationError(f"the board holds {MOST_CARDS} cards at most")
        _save(repo, [*found, card])
    return card


def change(repo: Path, card_id: str, index: Optional[int] = None, **how: Any) -> Card:
    """Rewrite a card, move it to ``index``, or both."""

    unknown = set(how) - set(_THEIRS)
    if unknown:
        raise AnnotationError(f"cannot change {', '.join(sorted(unknown))}")
    if "text" in how:
        how["text"] = how["text"].strip()
        if not how["text"]:
            raise AnnotationError("say what is to be done")
    with repo_lock(repo):
        found = cards(repo)
        at = _at(found, card_id)
        card = replace(found.pop(at), **how)
        found.insert(at if index is None else max(0, index), card)
        _save(repo, found)
    return card


def remove(repo: Path, card_id: str) -> None:
    with repo_lock(repo):
        found = cards(repo)
        found.pop(_at(found, card_id))
        _save(repo, found)


def start(repo: Path, card_id: str) -> List[Task]:
    """Make the card a thread of its own, queued for the caller to run; one for
    each of its ``takes`` too.

    It is a request: its agent finds out whether files have to change. A card
    that led to no change was a question, and ends with its answer."""

    store, tasks = AnnotationStore(repo), TaskStore(repo)
    with repo_lock(repo):
        found = cards(repo)
        card = found.pop(_at(found, card_id))
        held = limits.clean(
            card.limits.get("only") or (), card.limits.get("command") or ""
        )
        first = {k: getattr(card, k) for k in ("agent", "model", "effort", "mode")}
        makers = [first, *card.takes][: takes.MOST]
        several = len(makers) > 1
        # Recorded once: the last may start long after the first.
        base = _task_base(repo, card.id) if several else ""
        staged = workspace.staged_in(repo) if several else ""
        made: List[Task] = []
        asked: List[str] = []
        try:
            for n, how in enumerate(makers, 1):
                asked.append(store.create(kind="request", text=card.text).id)
                take = {"card": card.id, "n": n, "of": len(makers), "staged": staged}
                if card.compare:
                    take["compare"] = card.compare
                made.append(
                    dispatch(
                        repo,
                        asked[-1:],
                        wait=True,
                        limits=held,
                        take=take if several else None,
                        base=base,
                        **how,
                    )
                )
        except BaseException:
            for task in made:
                tasks.path(task.id).unlink(missing_ok=True)
            for each in asked:
                store.delete(each)
            raise
        _save(repo, found)
    return made
