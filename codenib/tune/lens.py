# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Where a kernel's time goes, told by experiments on the chip itself.

- **Waiting for memory.** The kernel runs once more with every page of its
  data on one small piece of memory. It does the same work and touches the
  same addresses, but its data is always close by. What that saves is what it
  spends waiting for data.
- **Least time.** Reading every input and writing every output once, on this
  chip, with nothing computed. A version cannot do much better than that.
- **By line.** A thousand times a second, which line it is on.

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


@dataclass
class Sight:
    chip: str
    ms: float
    #: With its data close by; None where this chip cannot be asked.
    near: Optional[float] = None
    #: Moving its data once and nothing else.
    least: Optional[float] = None
    #: ``{"path", "line", "share"}``, the greatest share first.
    lines: List[Dict[str, Any]] = field(default_factory=list)
    samples: int = 0

    @property
    def waiting(self) -> Optional[float]:
        """The share of the time spent waiting for memory."""

        if self.near is None or self.ms <= 0:
            return None
        return min(1.0, max(0.0, 1 - self.near / self.ms))


Place = Tuple[str, int]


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


def see(launch: Launch, root: Path, library: Path, tree: Path) -> Sight:
    """Look at one version, built from ``tree``."""

    def run(**more: Any) -> Dict[str, Any]:
        seed = secrets.randbits(48)
        return start(order(launch, root, library, seed=seed, **more))

    far = [run(touch=True), run(touch=True)]
    ms = statistics.median(t for r in far for t in r["ms"])
    least = statistics.median(t for r in far for t in r.get("touch", [])) or None
    near: Optional[float] = None
    try:
        close = [run(near=True), run(near=True)]
        near = statistics.median(t for r in close for t in r["ms"])
    except RunError:
        pass  # this chip, or this much data, cannot be asked that way
    sight = Sight(far[0]["chip"], ms, near, least)
    looked = run(samples=max(400.0, min(4000.0, ms * 20)))
    frames = looked.get("frames") or []
    if frames:
        on = _lines(library, frames, looked["base"], tree)
        sight.samples = len(on)
        counted = Counter(n for n in on if n)
        sight.lines = [
            {"path": p[0], "line": p[1], "share": round(c / len(on), 3)}
            for p, c in counted.most_common()
            if c / len(on) >= LEAST_SHARE
        ]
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
        for row in texts(sight, tree)[:most]
    ]


def words(sight: Sight, tree: Path) -> str:
    """What was found, for the agent."""

    out = [f"{sight.ms:.4g} ms on {sight.chip}."]
    waiting = sight.waiting
    if waiting is not None:
        out.append(
            f"{waiting:.0%} of it is waiting for memory: with its data close by "
            f"it takes {sight.near:.4g} ms. The rest is computing."
        )
    if sight.least:
        out.append(
            f"Reading its inputs and writing its outputs once takes "
            f"{sight.least:.4g} ms here."
        )
    if sight.lines:
        out += ["By line:", *by_line(sight, tree, 8)]
    return "\n".join(out)


def split(sight: Sight) -> Tuple[float, float]:
    """Computing and waiting, in milliseconds."""

    waiting = (sight.waiting or 0.0) * sight.ms
    return sight.ms - waiting, waiting
