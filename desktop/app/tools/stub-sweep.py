#!/usr/bin/env python3
"""Stand in for the Metal sweep where there is no GPU: the window check.

Says each point on the way and prints the sweep at the end, as
``codenib/lens/metal_sweep.swift`` does, from a sweep measured earlier. The
times are that sweep's, not this machine's.

    stub-sweep.py RECORDED.json KERNEL.metal [--runs N] [--largest N]
"""

import json
import os
import sys
import time


def three(value: object) -> object:
    """A time as the Metal program says it: best, median and worst. A recorded
    sweep may give one number for all three, as the test fixtures do."""

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return {"best": value, "median": value, "worst": value}
    return value


def main() -> int:
    recorded = json.loads(open(sys.argv[1], encoding="utf-8").read())
    pause = float(os.environ.get("STUB_SWEEP_PAUSE", "0.25"))
    points = recorded["points"]
    for point in points:
        for key in ("ns", "copy_ns"):
            if point.get(key) is not None:
                point[key] = three(point[key])

    def tell(word: str, value: object) -> None:
        sys.stderr.write(f"{word} {json.dumps(value)}\n")
        sys.stderr.flush()

    tell("sizes", [p["bytes"] for p in points])
    for point in points:
        time.sleep(pause)
        tell("point", point)
    for key in ("version", "measured"):
        recorded.pop(key, None)
    json.dump(recorded, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
