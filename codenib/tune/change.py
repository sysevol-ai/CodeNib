# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Measures a change to a kernel that its agent did not measure itself.

How a kernel is called only its own project knows, so mostly an agent has to
say it (see ``cli``). There are two cases without one: the call is on record
already and the code went on since, or a Metal kernel reads one picture, writes
another and takes nothing else, which leaves nothing to say.
"""

from __future__ import annotations

import platform
import re
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from ..annotations.data_path import before_edits
from . import build
from .launch import read
from .loop import NAMES, Tune, TuneError, alone

#: Said of a change with no kernel to measure.
NOTHING = "This change has no kernel that can be measured here"
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_PICTURE = re.compile(r"texture2d\s*<\s*(float|half)\s*,\s*access::(read|write)\s*>")
_NUMBERED = re.compile(r"\[\[\s*texture\s*\(\s*(\d+)\s*\)\s*\]\]")


def _params(text: str, name: str) -> List[str]:
    """What a Metal kernel takes, each as it is written."""

    text = _COMMENT.sub(" ", text)
    found = re.search(rf"\bkernel\s+void\s+{re.escape(name)}\s*\(", text)
    if not found:
        return []
    params, depth, start = [], 0, found.end()
    for at in range(start, len(text)):
        char = text[at]
        if char in ",)" and depth == 0:
            params.append(" ".join(text[start:at].split()))
            start = at + 1
            if char == ")":
                return params
        depth += (char in "(<[") - (char in ")>]")
    return []


def picture_call(text: str, name: str, path: str) -> Optional[Dict[str, Any]]:
    """The launch of a kernel that turns one picture into another, or None."""

    pictures = []
    for param in _params(text, name):
        found = _PICTURE.match(param)
        if found:
            number = _NUMBERED.search(param)
            if number and int(number[1]) != len(pictures):
                return None
            pictures.append((found[1], found[2]))
        elif "thread_position_in_grid" not in param:
            return None
    if [way for _, way in pictures] != ["read", "write"]:
        return None
    size = {"texture": ["w", "h"]}
    (reads, _), (writes, _) = pictures
    return {
        "function": name,
        "file": path,
        # More than any GPU keeps close by, and one that is no square: a kernel
        # that takes the width for the height is right on every square.
        "sizes": {"w": 2048, "h": 2048},
        "also": [{"w": 1024, "h": 1024}, {"w": 257, "h": 130}],
        "args": [
            {"name": "in", "type": reads, **size, "fill": {"uniform": [0, 1]}},
            {"name": "out", "type": writes, **size, "role": "out"},
        ],
        "grid": ["(w+7)/8", "(h+7)/8"],
        "group": ["8", "8"],
        "tolerance": {"relative": 1e-4, "absolute": 1e-4},
    }


def _went_on(tune: Tune, hunks: Iterable[Mapping[str, Any]]) -> bool:
    """Whether the code of the kernel on record is one nobody measured yet."""

    tree = tune.folder / "v0" / "tree"
    if not (tune.folder / "launch.json").is_file() or tune.trials.get("now"):
        return False
    return any((tree / str(hunk["path"])).is_file() for hunk in hunks)


def _unmeasured(
    worktree: Path, hunks: Iterable[Mapping[str, Any]], named: Iterable[Mapping]
) -> Optional[Tuple[Dict[str, Any], str]]:
    """The call of the first kernel that needs nobody to say it, and its file
    as it was before the change."""

    if platform.system() != "Darwin":
        return None
    hunks = list(hunks)
    for kernel in named:
        path = str(kernel["path"])
        own = [hunk for hunk in hunks if hunk["path"] == path]
        if not path.endswith(".metal") or not own:
            continue
        try:
            now = (worktree / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        was = before_edits(now, own)
        call = picture_call(now, str(kernel["name"]), path)
        if was and call and picture_call(was, str(kernel["name"]), path) == call:
            return call, was
    return None


def can(
    tune: Tune,
    worktree: Path,
    hunks: List[Mapping[str, Any]],
    named: Iterable[Mapping[str, Any]],
) -> Optional[Dict[str, str]]:
    """The kernel ``measure`` would run and what on, or None."""

    if not hunks:
        return None
    known = tune.trials
    if known.get("before"):
        if not _went_on(tune, hunks):
            return None
        return {"kernel": known["kernel"]["function"], "on": known["chips"][0]["name"]}
    found = _unmeasured(worktree, hunks, named)
    return {"kernel": found[0]["function"], "on": NAMES["metal"]} if found else None


def measure(
    tune: Tune,
    worktree: Path,
    hunks: List[Mapping[str, Any]],
    named: Iterable[Mapping[str, Any]],
    title: str,
) -> None:
    """The change as it is now, as one more version of its kernel."""

    with alone():
        if tune.trials.get("before"):
            if not _went_on(tune, hunks):
                raise TuneError(NOTHING)
            tune.measure(worktree, title)
            return
        found = _unmeasured(worktree, hunks, named)
        if not found:
            raise TuneError(NOTHING)
        call, was = found
        with tempfile.TemporaryDirectory(prefix="codenib-before-") as folder:
            before = Path(folder).resolve()
            for name in build.snapshot(read(call, worktree), worktree, before):
                own = [hunk for hunk in hunks if hunk["path"] == name]
                if name == call["file"]:
                    (before / name).write_text(was, "utf-8")
                elif own:
                    text = before_edits((before / name).read_text("utf-8"), own)
                    if text is None:
                        raise TuneError(f"What {name} was before cannot be read")
                    (before / name).write_text(text, "utf-8")
            tune.start(before, call)
        tune.measure(worktree, title)


__all__ = ["NOTHING", "can", "measure", "picture_call"]
