# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A changed kernel beside itself before the change, on little data and much.

A chip keeps what it works on near by while it fits; past that the data comes
from further away and each element costs more. A change can gain on one side
of that and nothing on the other, and the source says neither. So both are run
on the size where an element is cheapest and on the largest, each by itself, and
beside them a kernel that only copies each element: the least a kernel can do
that reads and writes each one once.

Their answers are compared first; a kernel whose answer is another one is not
timed. Every number is a time that was measured. Metal on a Mac only, and only
kernels that read one picture and write another: what else a kernel is given,
its buffers and its settings, only its own project knows.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shlex
import shutil
import statistics
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

RUNNER = Path(__file__).with_name("metal_sweep.swift")
#: Another command to run instead, given the same arguments: for tests on a
#: machine without a Mac's GPU.
STAND_IN = "CODENIB_SWEEP_COMMAND"
#: Pairs of runs of each size. The middle of what 7 or more of them show lies
#: between their least and most 98 times of 100, whatever way they scatter.
RUNS = 7
_TIMEOUT_SECONDS = 900
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)


class CannotRun(RuntimeError):
    """The sweep cannot run here, with the reason in plain words."""


def _command() -> Optional[List[str]]:
    stand_in = os.environ.get(STAND_IN)
    if stand_in:
        return shlex.split(stand_in)
    return None if platform.system() != "Darwin" else ["swift", str(RUNNER)]


def here() -> bool:
    """Whether this machine can run a sweep at all."""

    return _command() is not None


def _params(text: str, name: str) -> Optional[List[str]]:
    """What a kernel takes, each as it is written."""

    text = _COMMENT.sub(" ", text)
    found = re.search(rf"\bkernel\s+void\s+{re.escape(name)}\s*\(", text)
    if not found:
        return None
    params, depth, start = [], 0, found.end()
    for at in range(start, len(text)):
        char = text[at]
        if char in ",)" and depth == 0:
            params.append(" ".join(text[start:at].split()))
            start = at + 1
            if char == ")":
                return params
        depth += (char in "(<[") - (char in ")>]")
    return None


def fits(text: str, name: str) -> bool:
    """Whether a kernel is one the sweep can feed: it reads one picture, writes
    another and takes nothing else but the place it is at."""

    params = _params(text, name) or []
    pictures = [one for one in params if re.match(r"texture2d\s*<", one)]
    others = [one for one in params if one not in pictures]
    return (
        len(pictures) == 2
        and "write" not in pictures[0]
        and "write" in pictures[1]
        and all("thread_position_in_grid" in one for one in others)
    )


def sides(known: List[Dict[str, Any]], kernel: str) -> List[int]:
    """The sizes an earlier version of a kernel was told by."""

    ids = [str(chip["id"]).split("/") for chip in known]
    return [int(one[-1]) for one in ids if one[-2] == kernel and one[-1]]


def run(
    before: str,
    now: str,
    function: str,
    at: Optional[List[int]] = None,
    stop: Optional[threading.Event] = None,
) -> Dict[str, Any]:
    """Runs a kernel beside what it was, both as Metal source; what the runner
    measured, as it wrote it down. ``at`` are the sizes, where they are known;
    it ends early once ``stop`` is set."""

    command = _command()
    if command is None:
        raise CannotRun("Metal kernels can be measured on a Mac only")
    if shutil.which(command[0]) is None:
        raise CannotRun(
            "Measuring needs Apple's command line tools: run `xcode-select --install`"
        )
    with tempfile.TemporaryDirectory(prefix="codenib-sweep-") as folder:
        # Copies, so that an agent may go on with the file meanwhile.
        old, new = Path(folder, "before.metal"), Path(folder, "now.metal")
        old.write_text(before, encoding="utf-8")
        new.write_text(now, encoding="utf-8")
        argv = [*command, str(new), "--against", str(old)]
        argv += ["--function", function, "--runs", str(RUNS)]
        if at:
            argv += ["--sides", ",".join(map(str, at))]
        ran = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=folder,
        )
        until = time.monotonic() + _TIMEOUT_SECONDS
        try:
            while True:
                try:
                    out, err = ran.communicate(timeout=0.5)
                    break
                except subprocess.TimeoutExpired as exc:
                    if stop is not None and stop.is_set():
                        raise CannotRun("It was stopped") from exc
                    if time.monotonic() > until:
                        raise CannotRun("It did not finish in fifteen minutes") from exc
        finally:
            if ran.poll() is None:
                ran.kill()
                ran.communicate()
    if ran.returncode:
        # The compiler of the runner may have said something before it.
        said = re.search(r"^lens: (.+)$", err or "", re.M)
        words = said.group(1) if said else "The measurement stopped without a word"
        raise CannotRun(words[:1].upper() + words[1:])
    try:
        return json.loads(out)
    except json.JSONDecodeError as exc:
        raise CannotRun("What was measured could not be read") from exc


def _number(value: float) -> str:
    return f"{value:.1g}"


def _picked(points: List[Dict[str, Any]], sides: List[int]) -> List[Dict[str, Any]]:
    """Two sizes tell the two sides apart: where an element was cheapest before
    the change, and the largest. ``sides`` were taken for an earlier version."""

    known = [point for point in points if point["side"] in sides]
    if known:
        return known
    cheapest = min(points, key=lambda point: point["before_ns"]["median"])
    return [cheapest] if cheapest is points[-1] else [cheapest, points[-1]]


def results(
    sweep: Mapping[str, Any],
    known: Optional[List[Dict[str, Any]]] = None,
    several: bool = False,
) -> List[Dict[str, Any]]:
    """What a sweep says of a change, at each size it is told by:
    ``{"chip", "result"}``, as the window's list of versions has them
    (``desktop/app/src/lib/trials.ts``). ``known`` are the chips it has;
    with ``several`` kernels to tell apart, each is named."""

    kernel, device = str(sweep["kernel"]), str(sweep["chip"])
    start = f"{device}/{kernel}/"
    named = f"{kernel} on {device}" if several else device
    mine = [chip for chip in known or [] if chip["id"].startswith(start)]
    answers = sweep.get("answers") or {}
    if not answers.get("right", True):
        broken, apart = answers.get("broken"), float(answers.get("apart") or 0)
        note = (
            "Its answer is not a number in places"
            if broken
            else f"Its answer is off by up to {_number(apart)}, "
            f"where the largest was {_number(float(answers['most']))}"
        )
        chips = mine or [{"id": start, "name": named, "stops": []}]
        return [
            {"chip": chip, "result": {"state": "wrong", "note": note}} for chip in chips
        ]
    points = sorted(sweep["points"], key=lambda point: point["side"])
    if not points:
        raise CannotRun("Nothing was measured")
    told = []
    sides = [int(chip["id"].rpartition("/")[2] or 0) for chip in mine]
    for point in _picked(points, sides):
        side, elements = int(point["side"]), int(point["elements"])
        saved = [1 - now / was for was, now in point["turns"]]
        took = point["before_ns"]["median"] * elements / 1e6
        least = point["copy_ns"]["median"] * elements / 1e6
        chip: Dict[str, Any] = {
            "id": f"{start}{side}",
            "name": f"{named}, {side}×{side}",
            "told": {"kernel": kernel, "device": device, "size": f"{side}×{side}"},
            "stops": [],
            "before": took,
            "input": f"a picture of {side}×{side}",
        }
        if least < took:
            chip["limit"] = {
                "ms": least,
                "name": "Plain copy",
                "why": "A kernel that only copies each pixel, on the same picture",
            }
        result: Dict[str, Any] = {
            "state": "timed",
            "saved": statistics.median(saved),
            "range": [min(saved), max(saved)],
        }
        if answers.get("apart"):
            result["note"] = (
                f"Its answer is off by up to {_number(float(answers['apart']))}"
            )
        told.append({"chip": chip, "result": result})
    return told
