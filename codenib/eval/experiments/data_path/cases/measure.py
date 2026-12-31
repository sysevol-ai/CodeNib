# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Measure a case's kernel: which stage the time goes to, and at which lines.

Prints one measurement in the form the app's Data path screen reads
(``codenib.datapath/1``). A part here is a stage of the kernel and its share
is the share of the run's time, so the fullest part is the stage that sets the
speed. The answer is checked against a slow reference that does not use the
kernel's own code.

    python measure.py <folder with kernel.py> [--name baseline] [--from parent]
"""

from __future__ import annotations

import argparse
import importlib.util
import inspect
import json
import platform
import sys
import time
from pathlib import Path

RUNS = 7


def load(folder: Path):
    spec = importlib.util.spec_from_file_location("kernel", folder / "kernel.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def timed(kernel) -> tuple:
    """The best time of each stage over the runs, and the last answer."""

    best = {name: float("inf") for name, _ in kernel.STAGES}
    answer = None
    for _ in range(RUNS):
        state = kernel.given()
        for name, stage in kernel.STAGES:
            began = time.perf_counter()
            state = stage(state)
            best[name] = min(best[name], time.perf_counter() - began)
        answer = state
    return best, answer


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--name", default="baseline")
    parser.add_argument("--from", dest="parent", default="")
    args = parser.parse_args()
    kernel = load(args.folder)
    best, answer = timed(kernel)
    total = sum(best.values()) or 1e-12
    wanted = kernel.reference(kernel.given())
    wrong = kernel.distance(answer, wanted)
    path = []
    for name, stage in kernel.STAGES:
        lines, first = inspect.getsourcelines(stage)
        path.append(
            {
                "name": name,
                "used": round(best[name] / total, 4),
                "of": "the time",
                "at": [
                    {"file": "kernel.py", "line": first, "end": first + len(lines) - 1}
                ],
            }
        )
    version = {"name": args.name}
    if args.parent:
        version["from"] = args.parent
    json.dump(
        {
            "schema": "codenib.datapath/1",
            "kernel": kernel.NAME,
            "chip": platform.machine() or "this machine",
            "version": version,
            "speed": {"value": round(total * 1000, 4), "unit": "ms", "runs": RUNS},
            "error": {"value": wrong, "limit": kernel.LIMIT},
            "environment": {"python": platform.python_version()},
            "tool": "cases/measure.py: best of %d runs for each stage" % RUNS,
            "path": path,
        },
        sys.stdout,
        indent=2,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
