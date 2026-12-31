# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Where a kernel's time goes, told by experiments on the chip itself.

- **Waiting for memory.** The kernel runs once more with every page of its
  data on one small piece of memory. It does the same work and touches the
  same addresses, but its data is always close by. What that saves is what it
  spends waiting for memory. The rest is not all computing: reads out of order
  cost time even when the data is close by. An agent tells the two apart with
  an experiment of its own (``probe`` in loop.py): the kernel with its
  arithmetic left out.
- **Least time.** Reading every input and writing every output once, on this
  chip, with nothing computed. A version cannot do much better than that.
- **By line.** Many times a second, which line it is on: once as it is, once
  with its data close by. NVIDIA's GPUs tell it of themselves.

Nothing here is read off the code or taken from a data sheet.
"""

from __future__ import annotations

import os
import secrets
import shutil
import statistics
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .judge import RunError, order, start
from .launch import Launch

#: Under it, a share of the time is not told from none.
LEAST_SHARE = 0.02
#: Under it, no second look is taken for which line waits.
LEAST_WAITING = 0.05
#: Up to this many times the least, little is left to win.
AT_LEAST = 1.1
LOOKS = 3


@dataclass
class Sight:
    chip: str
    ms: float
    #: With its data close by; None where this chip cannot be asked.
    near: Optional[float] = None
    #: Moving its data once and nothing else.
    least: Optional[float] = None
    #: ``{"path", "line", "share", "waiting"}``, the greatest share first;
    #: ``waiting`` is the part of the share that waits for memory.
    lines: List[Dict[str, Any]] = field(default_factory=list)
    #: Why there are none, where the chip says why.
    unseen: str = ""

    @property
    def waiting(self) -> Optional[float]:
        """The share of the time spent waiting for memory."""

        if self.near is None or self.ms <= 0:
            return None
        return min(1.0, max(0.0, 1 - self.near / self.ms))

    @property
    def done(self) -> bool:
        """Whether it takes about what moving its data once takes."""

        return self.least is not None and self.ms <= self.least * AT_LEAST


Place = Tuple[str, int]
LITTLE_LEFT = " It takes about that already: little is left to win."


def _lines(
    library: Path, frames: Sequence[Sequence[int]], base: int, tree: Path
) -> List[Optional[Place]]:
    """The file and line of ``tree`` each sample was on, None outside of it."""

    end = base + library.stat().st_size * 2
    # The first two frames are the handler and the way into it. The third is
    # where the kernel stood; those above it are where a call returns to.
    own = [
        [f - base - (i > 0) for i, f in enumerate(s[2:]) if base <= f < end]
        for s in frames
    ]
    every = sorted({f for s in own for f in s})
    if not every:
        return [None] * len(own)
    if sys.platform == "darwin":
        argv = ["atos", "-i", "-fullPath", "-o", str(library), "-l", "0x0"]
        ask = "\n".join(hex(f) for f in every)
    else:
        argv = ["addr2line", "-a", "-i", "-e", str(library)]
        ask = "\n".join(hex(f) for f in every)
    if not shutil.which(argv[0]):
        return [None] * len(own)
    got = subprocess.run(argv, input=ask, capture_output=True, text=True, timeout=60)
    at = _placed(got.stdout, every, tree.resolve())
    return [next((at[f] for f in s if f in at), None) for s in own]


def _placed(text: str, asked: Sequence[int], tree: Path) -> Dict[int, Place]:
    """By address, the innermost place there that is in ``tree``."""

    found: Dict[int, Place] = {}
    if sys.platform == "darwin":
        blocks = [b.splitlines() for b in text.split("\n\n")]
        if len(blocks) != len(asked):  # nothing inlined anywhere: one line each
            blocks = [[line] for line in text.splitlines()]
        pairs = zip(asked, blocks, strict=False)
    else:
        blocks = []
        for line in text.splitlines():
            if line.startswith("0x"):
                blocks.append([])
            elif blocks:
                blocks[-1].append(line)
        pairs = zip(asked, blocks, strict=False)
    for address, places in pairs:
        for place in places:
            where = place.rsplit("(", 1)[-1] if sys.platform == "darwin" else place
            where = where.split(" (")[0].strip(" )")
            name, _, line = where.rpartition(":")
            if name.startswith(f"{tree}/") and line.isdigit() and int(line):
                path = Path(os.path.normpath(name))
                found[address] = path.relative_to(tree).as_posix(), int(line)
                break
    return found


def _spent(looked: Dict[str, Any], library: Path, tree: Path) -> Tuple[Counter, int]:
    """How many samples each line has, and how many there are in all."""

    counted: Counter = Counter()
    for row in (looked.get("places") or "").splitlines():
        n, line, name = row.split(" ", 2)
        path = Path(os.path.normpath(name))
        inside = path.is_relative_to(tree.resolve()) and int(line)
        at = (
            (path.relative_to(tree.resolve()).as_posix(), int(line)) if inside else None
        )
        counted[at] += int(n)
    frames = looked.get("frames") or []
    if frames:
        counted.update(_lines(library, frames, looked["base"], tree))
    return counted, sum(counted.values())


def see(launch: Launch, root: Path, library: Path, tree: Path) -> Sight:
    """Look at one version, built from ``tree``."""

    def run(**more: Any) -> Dict[str, Any]:
        seed = secrets.randbits(48)
        return start(order(launch, root, library, seed=seed, **more))

    # One after the other, so that a busy moment falls on both; the turn in
    # the middle is the one believed.
    far, shares = [], []
    for _ in range(LOOKS):
        far.append(run(touch=True))
        try:
            close = statistics.median(run(near=True)["ms"])
        except RunError:
            continue  # this chip, or this much data, cannot be asked that way
        shares.append(close / statistics.median(far[-1]["ms"]))
    ms = statistics.median(statistics.median(r["ms"]) for r in far)
    least = min(statistics.median(r["touch"]) for r in far)
    near = statistics.median(shares) * ms if shares else None
    sight = Sight(far[0]["chip"], ms, near, least)
    long = max(400.0, min(4000.0, ms * 20))
    try:
        looked = run(samples=long)
    except RunError as exc:
        looked = {"unsampled": str(exc)}
    sight.unseen = looked.get("unsampled") or ""
    counted, every = _spent(looked, library, tree)
    if not every:
        return sight
    share = {at: n / every for at, n in counted.items()}
    waiting: Dict[Optional[Place], float] = {}
    if near is not None and sight.waiting is not None:
        close, all_close = {}, 0
        if sight.waiting >= LEAST_WAITING:
            try:
                looked = run(near=True, samples=long)
                close, all_close = _spent(looked, library, tree)
            except RunError:
                pass  # the lines still stand, without what they wait
        # With its data close by, a line keeps the time it computes for.
        for at in share if all_close or sight.waiting < LEAST_WAITING else ():
            left = close.get(at, 0) / all_close * near / ms if all_close else share[at]
            waiting[at] = max(0.0, share[at] - left)
        # The lines wait no longer than the whole does.
        over = sum(waiting.values()) / sight.waiting if sight.waiting else 1.0
        if over > 1:
            waiting = {at: part / over for at, part in waiting.items()}
    for at, part in sorted(share.items(), key=lambda x: -x[1]):
        if at and part >= LEAST_SHARE:
            row: Dict[str, Any] = {"path": at[0], "line": at[1]}
            row["share"] = round(part, 3)
            if at in waiting:
                row["waiting"] = round(min(part, waiting[at]), 3)
            sight.lines.append(row)
    return sight


def texts(sight: Sight, tree: Path) -> List[Dict[str, Any]]:
    """Its lines with what stands on them."""

    out = []
    for row in sight.lines:
        text = (tree / row["path"]).read_text("utf-8", "replace").splitlines()
        if row["line"] <= len(text):
            code = " ".join(text[row["line"] - 1].split())
            out.append({**row, "text": code[:160]})
    return out


def by_line(sight: Sight, tree: Path, most: int) -> List[str]:
    """The same, for the agent."""

    return [
        f"  {row['share']:>4.0%}  {row['path']}:{row['line']}  {row['text'][:90]}"
        + (
            f"  ({row['waiting'] / row['share']:.0%} of it waiting for memory)"
            if row.get("waiting", 0) >= LEAST_SHARE
            else ""
        )
        for row in texts(sight, tree)[:most]
    ]


def words(sight: Sight, tree: Path) -> str:
    """What was found, for the agent."""

    out = [f"{sight.ms:.4g} ms on {sight.chip}."]
    waiting = sight.waiting
    if waiting is not None:
        out.append(
            f"{waiting:.0%} of it is waiting for memory: with its data close by "
            f"it takes {sight.near:.4g} ms. The rest is computing, or reading in "
            "small pieces and out of order: this does not tell which."
        )
    if sight.least:
        out.append(
            f"Reading its inputs and writing its outputs once takes "
            f"{sight.least:.4g} ms here." + (LITTLE_LEFT if sight.done else "")
        )
    if sight.lines:
        out += ["By line:", *by_line(sight, tree, 8)]
    elif sight.unseen:
        out.append(f"Which lines take it is not known: {sight.unseen}")
    return "\n".join(out)


def split(sight: Sight) -> Tuple[float, float]:
    """The time that is not waiting for memory, and the time that is, in ms."""

    waiting = (sight.waiting or 0.0) * sight.ms
    return sight.ms - waiting, waiting
