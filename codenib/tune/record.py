# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The record of a kernel being made faster, as the window draws it.

Whoever measures fills the same record: ``loop`` for a kernel CodeNib measures
itself, and a measuring service for one it does not (``service``). This is
what a record from outside has to be before it is shown. It names the chips,
the baseline every version is timed beside, and each version tried with what
was found of it. Nothing in it is run, and nothing unknown gets through: a key
this does not name is dropped, so that the window draws no reading nobody
looked at here.

A record says what was measured. It does not say how to draw it.

What its words mean, whoever writes them:

- ``before`` of a chip is what its baseline takes, in ms, and ``baseline``
  names it where it is not the code before: a trusted reference, say. A chip
  may lack it until the baseline is timed, and no version is ``timed`` on a
  chip that lacks it: every time shown is a share of that one.
- A version whose result is ``timed`` had its answer checked against the
  baseline first. One whose answer is wrong is ``wrong`` and has no time; one
  that could not be measured at all is ``failed``, with the ``stage`` it
  stopped at.
- ``saved`` is the share of the baseline's time a version saves, as the
  measurer compared the two itself: 0.31 for 31% less, below zero for more.
  ``over`` says the same beside the best version until then, and ``at`` at
  each other size.
- ``evidence`` is the measurer's own name for a measurement, for a person to
  look it up there.

The field by field description, and how a measuring service sends one, is in
``.claude/design/measuring-service.md``.
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Dict, List, Optional

#: The record this reads. A service says which it writes; another is refused.
SCHEMA = 1
#: Versions of one record. A search with more sends those that took the lead
#: and the newest, and says how many there are in ``total``.
MOST_VERSIONS = 400
MOST_CHIPS = 4
MOST_LINES = 40
MOST_FILES = 50
MOST_TURNS = 64
MOST_SIZES = 8
#: Characters of one diff. A longer one is not a kernel's change.
MOST_DIFF = 400_000

STATES = ("timed", "wrong", "measuring", "none", "failed")
VERDICTS = ("faster", "same", "slower")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class RecordError(ValueError):
    """Why a record is not shown, in words for whoever looks."""


def _words(value: Any, most: int, what: str) -> str:
    if not isinstance(value, str):
        raise RecordError(f"{what} is not text")
    text = value.replace("\x00", "")
    return text if len(text) <= most else text[: most - 1].rstrip() + "…"


def _number(value: Any, what: str, least: Optional[float] = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecordError(f"{what} is not a number")
    if not math.isfinite(value) or (least is not None and value < least):
        raise RecordError(f"{what} is {value}")
    return value


def _time(value: Any, what: str) -> float:
    """A time in ms. The window divides by it."""

    took = _number(value, what)
    if took <= 0:
        raise RecordError(f"{what} is {took} ms")
    return took


def _saved(value: Any, what: str) -> float:
    """The share of the baseline's time a version saves: below 1, since
    nothing takes no time, and below 0 for one that takes longer."""

    saved = _number(value, what)
    if saved >= 1:
        raise RecordError(f"{what} is {saved}: nothing saves all of the time")
    return saved


def _count(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise RecordError(f"{what} is not a count")
    return value


def _id(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _ID.match(value):
        raise RecordError(f"{what} is not a name: letters, digits, . _ and -")
    return value


def _path(value: Any, what: str) -> str:
    """A file of the repository, as git names it. The window opens it."""

    path = _words(value, 400, what)
    parts = path.split("/")
    if (
        not path
        or path.startswith(("/", "~"))
        or "\\" in path
        or ":" in parts[0]
        or any(part in ("", ".", "..") for part in parts)
    ):
        raise RecordError(f"{what} is not a file of the repository: {path!r}")
    return path


def _dict(value: Any, what: str) -> Dict[str, Any]:
    if not isinstance(value, dict):
        raise RecordError(f"{what} is not an object")
    return value


def _list(value: Any, what: str, most: int) -> List[Any]:
    if not isinstance(value, list):
        raise RecordError(f"{what} is not a list")
    if len(value) > most:
        raise RecordError(f"{what} has {len(value)} entries, more than {most}")
    return value


def _pair(value: Any, what: str, one: Callable[[Any, str], Any]) -> List[Any]:
    two = _list(value, what, 2)
    if len(two) != 2:
        raise RecordError(f"{what} is not a pair")
    return [one(two[0], what), one(two[1], what)]


def _given(
    data: Dict[str, Any], out: Dict[str, Any], readers: Dict[str, Callable[[Any], Any]]
) -> Dict[str, Any]:
    """Each key that is there and not null, read by its reader."""

    for key, read in readers.items():
        if data.get(key) is not None:
            out[key] = read(data[key])
    return out


def _held(value: Any, what: str) -> Dict[str, Any]:
    row = _dict(value, what)
    out: Dict[str, Any] = {
        "path": _path(row.get("path"), f"{what}'s path"),
        "line": _count(row.get("line"), f"{what}'s line"),
        "share": _number(row.get("share"), f"{what}'s share", 0),
        "text": _words(row.get("text", ""), 400, f"{what}'s text"),
    }
    return _given(
        row, out, {"waiting": lambda v: _number(v, f"{what}'s waiting share", 0)}
    )


def _seen(data: Dict[str, Any], what: str) -> Dict[str, Any]:
    """Where the time goes: computing and waiting for memory, and the lines."""

    return _given(
        data,
        {},
        {
            "split": lambda v: _pair(
                v, f"{what}'s split", lambda n, w: _number(n, w, 0)
            ),
            "lines": lambda v: [
                _held(row, f"a line of {what}")
                for row in _list(v, f"{what}'s lines", MOST_LINES)
            ],
        },
    )


def _beside(value: Any, what: str) -> Dict[str, Any]:
    """What was found against the best version there was."""

    row = _dict(value, what)
    out: Dict[str, Any] = {"id": _id(row.get("id"), f"{what}'s version")}
    return _given(row, out, _compared(what))


def _compared(what: str) -> Dict[str, Callable[[Any], Any]]:
    return {
        "verdict": lambda v: _one_of(v, VERDICTS, f"{what}'s verdict"),
        "saved": lambda v: _saved(v, f"{what}'s saving"),
        "won": lambda v: _pair(v, f"{what}'s turns won", _count),
    }


def _one_of(value: Any, known: tuple, what: str) -> str:
    if value not in known:
        raise RecordError(f"{what} is {value!r}, not one of {', '.join(known)}")
    return value


def _there(value: Any, what: str) -> Dict[str, Any]:
    row = _dict(value, what)
    out: Dict[str, Any] = {"at": _words(row.get("at"), 80, f"{what}'s size")}
    return _given(row, out, _compared(what))


def _result(value: Any, what: str, nested: bool = False) -> Dict[str, Any]:
    row = _dict(value, what)
    out: Dict[str, Any] = {}
    if not nested or row.get("state") is not None:
        out["state"] = _one_of(row.get("state"), STATES, f"{what}'s state")
    readers: Dict[str, Callable[[Any], Any]] = {
        **_compared(what),
        "ms": lambda v: _time(v, f"{what}'s time"),
        "range": lambda v: _pair(v, f"{what}'s range", _number),
        "turns": lambda v: _pair(v, f"{what}'s turns", _count),
        "pairs": lambda v: [
            _pair(pair, f"a turn of {what}", lambda n, w: _number(n, w, 0))
            for pair in _list(v, f"{what}'s turns", MOST_TURNS)
        ],
        "checked": lambda v: _count(v, f"{what}'s checks"),
        "note": lambda v: _words(v, 3000, f"{what}'s note"),
        "stage": lambda v: _words(v, 80, f"{what}'s stage"),
        "evidence": lambda v: _words(v, 120, f"{what}'s evidence"),
        "over": lambda v: _beside(v, f"{what} beside the best"),
        "at": lambda v: [
            _there(row, f"{what} at another size")
            for row in _list(v, f"{what}'s other sizes", MOST_SIZES)
        ],
        "timing": lambda v: _words(v, 80, f"{what}'s size now"),
    }
    if not nested:
        readers["again"] = lambda v: _result(v, f"{what}, kept", nested=True)
    _given(row, out, readers)
    out.update(_seen(row, what))
    if out.get("state") == "timed" and "saved" not in out:
        raise RecordError(f"{what} is timed and does not say what it saves")
    return out


def _file(value: Any, what: str) -> Dict[str, Any]:
    row = _dict(value, what)
    return {
        "path": _path(row.get("path"), f"{what}'s path"),
        "diff": _diff(row.get("diff", ""), what),
    }


def _diff(value: Any, what: str) -> str:
    if not isinstance(value, str):
        raise RecordError(f"{what}'s change is not text")
    if len(value) > MOST_DIFF:
        raise RecordError(f"{what}'s change is {len(value):,} characters long")
    return value.replace("\x00", "")


def _version(value: Any, chips: List[str]) -> Dict[str, Any]:
    row = _dict(value, "a version")
    what = f"version {_id(row.get('id'), 'a version')}"
    on = _dict(row.get("on"), f"what was found of {what}")
    unknown = sorted(set(on) - set(chips))
    if unknown:
        raise RecordError(f"{what} is on {unknown[0]!r}, which is no chip of this")
    out: Dict[str, Any] = {
        "id": row["id"],
        "title": _words(row.get("title") or f"Version {row['id']}", 200, what),
        "why": _words(row.get("why", ""), 2000, f"{what}'s reason"),
        "path": _path(row.get("path"), f"{what}'s file"),
        "diff": _diff(row.get("diff", ""), what),
        "on": {chip: _result(found, f"{what} on {chip}") for chip, found in on.items()},
    }
    return _given(
        row,
        out,
        {
            "files": lambda v: [
                _file(one, f"a file of {what}")
                for one in _list(v, f"{what}'s files", MOST_FILES)
            ],
            "parent": lambda v: _id(v, f"what {what} was made from"),
            "by": lambda v: _words(v, 80, f"who made {what}"),
        },
    )


def _limit(value: Any, what: str) -> Dict[str, Any]:
    row = _dict(value, what)
    return {
        "ms": _time(row.get("ms"), f"{what}'s time"),
        "name": _words(row.get("name", ""), 40, f"{what}'s name"),
        "why": _words(row.get("why", ""), 300, f"{what}'s reason"),
    }


def _chip(value: Any) -> Dict[str, Any]:
    row = _dict(value, "a chip")
    what = f"chip {_id(row.get('id'), 'a chip')}"
    out: Dict[str, Any] = {
        "id": row["id"],
        "name": _words(row.get("name") or row["id"], 80, f"{what}'s name"),
    }
    return _given(
        row,
        out,
        {
            "before": lambda v: _time(v, f"the time before on {what}"),
            "input": lambda v: _words(v, 200, f"{what}'s input"),
            "limit": lambda v: _limit(v, f"the least time on {what}"),
            "also": lambda v: [
                {"at": _words(_dict(o, "a size").get("at"), 80, "a size")}
                for o in _list(v, f"{what}'s other sizes", MOST_SIZES)
            ],
            "machine": lambda v: _words(v, 80, f"{what}'s machine"),
            "how": lambda v: _words(v, 300, f"how {what} is timed"),
            "baseline": lambda v: _words(v, 60, f"what {what} is timed beside"),
        },
    )


def _probe(value: Any) -> Dict[str, Any]:
    row = _dict(value, "an experiment")
    out: Dict[str, Any] = {
        "title": _words(row.get("title", ""), 200, "an experiment"),
        "of": _id(row.get("of"), "an experiment's version"),
    }
    return _given(
        row,
        out,
        {
            "share": lambda v: _number(v, "an experiment's share", 0),
            "ms": lambda v: _number(v, "an experiment's time", 0),
        },
    )


MOST_SEARCHES = 200
SEARCH_STATES = ("running", "ended")


def listed(data: Any) -> List[Dict[str, str]]:
    """The searches a service holds, from its list of them."""

    got = _dict(data, "The list of searches")
    if got.get("schema") != SCHEMA:
        raise RecordError(
            f"The list of searches is written as schema {got.get('schema')!r}; "
            f"this CodeNib reads schema {SCHEMA}"
        )
    out = []
    for one in _list(got.get("searches"), "The searches", MOST_SEARCHES):
        name = _id(_dict(one, "A search").get("id"), "A search's name")
        out.append(
            {
                "id": name,
                "title": _words(one.get("title") or name, 200, "A search's title"),
                "state": _one_of(
                    one.get("state") or "ended", SEARCH_STATES, "A search's state"
                ),
            }
        )
    return out


def check(data: Any) -> Dict[str, Any]:
    """The record with only what the window reads, or why it is not one."""

    record = _dict(data, "The record")
    if record.get("schema") != SCHEMA:
        raise RecordError(
            f"The record is written as schema {record.get('schema')!r}; "
            f"this CodeNib reads schema {SCHEMA}"
        )
    chips = [_chip(c) for c in _list(record.get("chips"), "The chips", MOST_CHIPS)]
    ids = [chip["id"] for chip in chips]
    if not chips or len(set(ids)) != len(ids):
        raise RecordError("The record names no chip, or one chip twice")
    versions = [
        _version(v, ids)
        for v in _list(record.get("versions", []), "The versions", MOST_VERSIONS)
    ]
    known = [v["id"] for v in versions]
    if len(set(known)) != len(known) or "0" in known:
        raise RecordError("Two versions have one name, or one is named 0")
    # A saving is a share of the baseline's time: without that time the
    # window has nothing to draw it against.
    timed = {chip["id"] for chip in chips if "before" in chip}
    for version in versions:
        for chip, found in version["on"].items():
            if found.get("state") == "timed" and chip not in timed:
                raise RecordError(
                    f"Version {version['id']} is timed on {chip}, which says no "
                    "time for what it was timed beside (before)"
                )
    out: Dict[str, Any] = {"schema": SCHEMA, "chips": chips, "versions": versions}
    before = _dict(record.get("before") or {}, "What was seen before")
    if set(before) - set(ids):
        raise RecordError("What was seen before is on a chip the record does not name")
    if before:
        out["before"] = {
            chip: _seen(_dict(seen, f"what was seen before on {chip}"), chip)
            for chip, seen in before.items()
        }
    kernel = record.get("kernel")
    if kernel is not None:
        kernel = _dict(kernel, "The kernel")
        out["kernel"] = {
            "function": _words(kernel.get("function"), 200, "The kernel's name"),
            "path": _path(kernel.get("path"), "The kernel's file"),
        }
    return _given(
        record,
        out,
        {
            "now": lambda v: v if v == "" else _id(v, "The version held now"),
            "best": lambda v: v if v == "" else _id(v, "The best version"),
            "probes": lambda v: [_probe(p) for p in _list(v, "The experiments", 200)],
            "looking": lambda v: bool(v),
            "total": lambda v: _count(v, "How many versions there are"),
            "state": lambda v: _one_of(v, SEARCH_STATES, "The search's state"),
            "title": lambda v: _words(v, 200, "The search's title"),
        },
    )
