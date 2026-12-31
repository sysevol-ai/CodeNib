# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The size sweep: one kernel, run on little data and on much.

A chip keeps what it works on near by while it fits; past that the data comes
from further away and each element costs more. Where that happens is not
written in the kernel and, for a Mac's GPU, not published either. The sweep
finds it: the kernel runs on a range of sizes, and beside it runs a kernel
that only copies each element, the least a kernel can do with one read and
one write. Two things can then be read off:

- the size at which an element comes to cost more (a *step*), and by how much;
- on each side of it, how much longer the kernel takes than the plain copy.
  Where the two take the same time, moving the data sets the speed and less
  work in the kernel will not show; where the kernel takes longer, its own
  work does.

Nothing here is a model of the chip: every number is a time that was measured,
and the words say only what the times show.

    python -m codenib.lens.sweep kernels/blur.metal --name baseline

writes ``measurements/<kernel>-<name>-sweep.json`` (``codenib.sweep/1``), which
the app's Data path screen draws. Metal kernels on a Mac only, for now.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shlex
import shutil
import statistics
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

SCHEMA = "codenib.sweep/1"
RUNNER = Path(__file__).with_name("metal_sweep.swift")
MAX_POINTS = 200
#: An element costs this much more than at its cheapest before it is said to.
RISE = 1.3
#: The kernel takes this much longer than the copy before its own work shows.
OWN_WORK = 1.15
_TIMEOUT_SECONDS = 900


class Unreadable(ValueError):
    """A sweep that cannot be shown, with the reason in plain words."""


class CannotRun(RuntimeError):
    """The lens cannot run here, with the reason in plain words."""


def _three(value: Any, what: str) -> Dict[str, float]:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = {"best": value}
    if not isinstance(value, dict):
        raise Unreadable(f"{what} needs a time")
    out = {}
    for key in ("best", "median", "worst"):
        number = value.get(key, value.get("best"))
        if isinstance(number, bool) or not isinstance(number, (int, float)):
            raise Unreadable(f"{what} needs a time, in nanoseconds")
        if not 0 < number < 1e12:
            raise Unreadable(f"{what} is not a time: {number}")
        out[key] = float(number)
    return out


def read(value: Any, fallback: str = "") -> Dict[str, Any]:
    """One sweep as the screen draws it, or why it cannot be drawn."""

    if not isinstance(value, dict):
        raise Unreadable("a sweep is a JSON object")
    kernel = str(value.get("kernel") or "").strip()
    chip = str(value.get("chip") or "").strip()
    if not kernel or not chip:
        raise Unreadable("a sweep names its `kernel` and its `chip`")
    raw = value.get("points")
    if not isinstance(raw, list) or len(raw) < 3:
        raise Unreadable("a sweep has at least three `points`")
    points = []
    for n, point in enumerate(raw[:MAX_POINTS], 1):
        if not isinstance(point, dict):
            raise Unreadable(f"point {n} is not an object")
        size = point.get("bytes")
        if isinstance(size, bool) or not isinstance(size, (int, float)) or size <= 0:
            raise Unreadable(f"point {n} needs `bytes`, the data it works on")
        one = {"bytes": int(size), "ns": _three(point.get("ns"), f"point {n}")}
        if point.get("copy_ns") is not None:
            one["copy_ns"] = _three(point["copy_ns"], f"the copy at point {n}")
        for key in ("side", "elements", "repeats"):
            if isinstance(point.get(key), int):
                one[key] = point[key]
        points.append(one)
    points.sort(key=lambda p: p["bytes"])
    version = value.get("version")
    version = version if isinstance(version, dict) else {"name": version}
    environment = value.get("environment")
    return {
        "kernel": kernel[:120],
        "chip": chip[:120],
        "name": str(version.get("name") or fallback or "measured")[:120],
        "from": str(version.get("from") or "")[:120],
        "file": str(value.get("file") or "")[:400],
        "element": str(value.get("element") or "element")[:40],
        "runs": value.get("runs") if isinstance(value.get("runs"), int) else None,
        "environment": {
            str(k)[:40]: str(v)[:200]
            for k, v in (environment.items() if isinstance(environment, dict) else [])
        },
        "measured": str(value.get("measured") or "")[:40],
        "tool": str(value.get("tool") or "")[:300],
        "points": points,
    }


def _level(points: List[Dict[str, Any]], key: str) -> Optional[float]:
    times = [p[key]["best"] for p in points if key in p]
    return statistics.median(times) if times else None


def found(sweep: Dict[str, Any]) -> Dict[str, Any]:
    """What the times of one sweep show.

    ``floor``: where an element is cheapest. ``step``: the range of sizes over
    which it comes to cost more, and how many times as much, when it does.
    ``small`` and ``large``: on each side, the kernel's time over the copy's.
    ``spread``: how far the runs of one size lie apart, as a share.
    """

    points = sweep["points"]
    best = [p["ns"]["best"] for p in points]
    low = min(range(len(points)), key=lambda n: best[n])
    out: Dict[str, Any] = {
        "floor": {"bytes": points[low]["bytes"], "ns": best[low]},
        "spread": round(
            statistics.median(p["ns"]["worst"] / p["ns"]["best"] - 1 for p in points), 3
        ),
    }
    # Before the cheapest size, what an element costs is mostly the cost of
    # starting the kernel at all, shared among few.
    start = next((n for n in range(low + 1) if best[n] <= RISE * best[low]), low)
    if start > 0:
        out["start"] = {"bytes": points[start]["bytes"]}
    after = points[low:]
    tail = after[-3:] if len(after) >= 4 else []
    top = statistics.median(p["ns"]["best"] for p in tail) if tail else best[low]
    small = [p for p in points[start:] if p["ns"]["best"] <= RISE * best[low]]
    large = tail
    if (
        tail
        and top >= RISE * best[low]
        and best[-1] >= 0.8 * top
        and best[-1] > 1.15 * best[low]
    ):
        # The last size still at the cheap level, the first at the dear one.
        last = max(n for n in range(low, len(points)) if best[n] <= 1.15 * best[low])
        first = next(n for n in range(last, len(points)) if best[n] >= 0.8 * top)
        out["step"] = {
            "from": points[last]["bytes"],
            "to": points[max(first, last + 1) if last + 1 < len(points) else last][
                "bytes"
            ],
            "times": round(top / best[low], 2),
            "ns": round(top, 4),
        }
        small = [p for p in points[start : last + 1]]
        large = [p for p in points[first:]]
    else:
        large = []
    for name, part in (("small", small), ("large", large)):
        mine, plain = _level(part, "ns"), _level(part, "copy_ns")
        if mine and plain:
            over = round(mine / plain, 2)
            out[name] = {"over_copy": over, "own_work": over >= OWN_WORK}
    return out


def against(now: Dict[str, Any], before: Dict[str, Any]) -> Dict[str, Any]:
    """One version beside the one it came from, below and above the step of
    the earlier one: how many times as fast, or that the runs cannot tell."""

    was = {p["bytes"]: p for p in before["points"]}
    shared = [(p, was[p["bytes"]]) for p in now["points"] if p["bytes"] in was]
    if not shared:
        return {}
    step = found(before).get("step")
    noise = max(found(now)["spread"], found(before)["spread"], 0.03)
    out: Dict[str, Any] = {"against": before["name"], "noise": round(noise, 3)}
    parts = {"all": shared}
    if step:
        parts = {
            "small": [(a, b) for a, b in shared if a["bytes"] <= step["from"]],
            "large": [(a, b) for a, b in shared if a["bytes"] >= step["to"]],
        }
    for name, pairs in parts.items():
        if not pairs:
            continue
        faster = statistics.median(b["ns"]["best"] / a["ns"]["best"] for a, b in pairs)
        out[name] = {
            "faster": round(faster, 2),
            # Closer than the runs of one size lie apart: no difference to tell.
            "same": abs(faster - 1) <= noise,
        }
    return out


def program() -> List[str]:
    """The command that runs a sweep here, or why there is none."""

    other = os.environ.get("CODENIB_SWEEP_PROGRAM")
    if other:  # another runner, as the window check uses in place of a GPU
        return shlex.split(other)
    if platform.system() != "Darwin":
        raise CannotRun("The size sweep runs Metal kernels, on a Mac only")
    swift = shutil.which("swift")
    if not swift:
        raise CannotRun(
            "The size sweep needs `swift`, from Apple's command line tools: "
            "run `xcode-select --install`"
        )
    return [swift, str(RUNNER)]


def run(
    kernel: Path,
    *,
    function: str = "",
    name: str = "baseline",
    parent: str = "",
    runs: int = 7,
    largest: int = 8192,
    cwd: Optional[Path] = None,
    heard: Optional[Callable[[str, Any], None]] = None,
) -> Dict[str, Any]:
    """Sweep a Metal kernel on this Mac's GPU; the sweep as it is written down.

    ``heard`` is told of the sweep as it goes: ``("sizes", [bytes, ...])``
    once, then ``("point", {...})`` as each size is measured.
    """

    argv = program() + [str(kernel), "--runs", str(runs)]
    argv += ["--largest", str(largest)]
    if function:
        argv += ["--function", function]
    proc = subprocess.Popen(
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd
    )
    said: List[str] = []

    def listen() -> None:
        assert proc.stderr is not None
        for line in proc.stderr:
            word, _, rest = line.strip().partition(" ")
            if word in ("sizes", "point"):
                try:
                    value = json.loads(rest)
                except ValueError:
                    continue
                if heard:
                    heard(word, value)
            elif line.strip():
                said.append(line.strip())

    ear = threading.Thread(target=listen, daemon=True)
    ear.start()
    late = threading.Timer(_TIMEOUT_SECONDS, proc.kill)
    late.start()
    try:
        assert proc.stdout is not None
        printed = proc.stdout.read()
        code = proc.wait()
    finally:
        overran = not late.is_alive()
        late.cancel()
    ear.join(timeout=5)
    if code and overran:
        raise CannotRun("The sweep did not finish in fifteen minutes")
    if code:
        raise CannotRun(said[-1] if said else "The sweep stopped without a word")
    sweep = json.loads(printed)
    sweep["version"] = {"name": name, **({"from": parent} if parent else {})}
    from datetime import date

    sweep["measured"] = date.today().isoformat()
    read(sweep)  # what is written down can be read again
    return sweep


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("kernel", type=Path, help="a .metal file")
    parser.add_argument(
        "--function", default="", help="the kernel in it, if not the first"
    )
    parser.add_argument("--name", default="baseline", help="what to call this version")
    parser.add_argument(
        "--from", dest="parent", default="", help="the version it came from"
    )
    parser.add_argument("--runs", type=int, default=7)
    parser.add_argument(
        "--largest", type=int, default=8192, help="the largest picture's side"
    )
    parser.add_argument(
        "--out", type=Path, help="default: measurements/<kernel>-<name>-sweep.json"
    )
    args = parser.parse_args(argv)
    try:
        sweep = run(
            args.kernel,
            function=args.function,
            name=args.name,
            parent=args.parent,
            runs=args.runs,
            largest=args.largest,
        )
    except CannotRun as exc:
        print(exc, file=sys.stderr)
        return 2
    slug = "-".join(
        "".join(c if c.isalnum() else " " for c in f"{sweep['kernel']} {args.name}")
        .lower()
        .split()
    )
    out = args.out or Path("measurements") / f"{slug}-sweep.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(sweep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
