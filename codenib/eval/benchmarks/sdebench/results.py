# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Compare two sdebench arms task by task, from the harness's result files.

The harness writes one ``result.json`` per (task, arm, run) with ``solved``,
``interventions`` (the corrections it fed back), ``cost_usd``, ``wall_s`` and
``tokens``. Runs are laid out as ``<root>/<tag>/<arm>/<task_id>.json``, one tag
per replicate. Each task's metric is averaged over its replicates in each arm;
the two arms are then compared on the tasks both ran: the mean paired
difference, a paired bootstrap 95% interval over tasks, and a two-sided sign
test.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

METRICS = ("interventions", "solved", "cost_usd", "wall_s")


def load_runs(root: Path | str, tags: Iterable[str], arms: Iterable[str]) -> dict:
    """``{task_id: {arm: [result, ...]}}`` for every result file found."""

    runs: dict = defaultdict(lambda: defaultdict(list))
    for tag in tags:
        for arm in arms:
            folder = Path(root) / tag / arm
            if not folder.is_dir():
                continue
            for path in sorted(folder.glob("*.json")):
                if path.name.endswith(".trace.json"):
                    continue
                result = json.loads(path.read_text())
                result["_tag"] = tag
                runs[result["task_id"]][arm].append(result)
    return runs


def _value(result: dict, metric: str) -> float:
    if metric == "solved":
        return float(bool(result.get("solved")))
    return float(result.get(metric) or 0)


def per_task(runs: dict, arm: str, metric: str = "interventions") -> dict[str, float]:
    """Each task's mean ``metric`` over its replicates in ``arm``."""

    return {
        task: statistics.mean(_value(r, metric) for r in by_arm[arm])
        for task, by_arm in runs.items()
        if by_arm.get(arm)
    }


def bootstrap(
    diffs: list[float], n: int = 10_000, seed: int = 0
) -> tuple[float, float]:
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(diffs, k=len(diffs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def sign_test(diffs: list[float]) -> tuple[int, int, float]:
    """(higher, lower, two-sided p), ties dropped."""

    higher = sum(d > 0 for d in diffs)
    lower = sum(d < 0 for d in diffs)
    n = higher + lower
    if n == 0:
        return higher, lower, 1.0
    k = min(higher, lower)
    p = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return higher, lower, min(1.0, 2 * p)


@dataclass
class Comparison:
    metric: str
    tasks: list[str]
    a: float  # mean over tasks, arm a
    b: float  # mean over tasks, arm b
    diff: float  # mean of b - a
    ci95: tuple[float, float]
    higher: int  # tasks where b > a
    lower: int  # tasks where b < a
    p: float
    by_task: dict[str, float] = field(default_factory=dict)

    def line(self, a: str, b: str) -> str:
        lo, hi = self.ci95
        return (
            f"{self.metric}: {a} {self.a:.3f}  {b} {self.b:.3f}  "
            f"diff {self.diff:+.3f} [{lo:+.3f}, {hi:+.3f}]  "
            f"{b} higher on {self.higher}, lower on {self.lower} of {len(self.tasks)} "
            f"(sign test p={self.p:.2g})"
        )


def compare(
    runs: dict,
    a: str,
    b: str,
    metric: str = "interventions",
    tasks: Optional[Iterable[str]] = None,
) -> Comparison:
    """Arm ``b`` against arm ``a`` on the tasks both ran (or ``tasks``)."""

    va, vb = per_task(runs, a, metric), per_task(runs, b, metric)
    keys = sorted(set(va) & set(vb) & (set(tasks) if tasks is not None else set(va)))
    if not keys:
        raise ValueError(f"no task ran in both {a} and {b}")
    diffs = [vb[k] - va[k] for k in keys]
    higher, lower, p = sign_test(diffs)
    return Comparison(
        metric,
        keys,
        statistics.mean(va[k] for k in keys),
        statistics.mean(vb[k] for k in keys),
        statistics.mean(diffs),
        bootstrap(diffs),
        higher,
        lower,
        p,
        dict(zip(keys, diffs, strict=True)),
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compare two sdebench arms task by task.")
    ap.add_argument("root", help="directory holding <tag>/<arm>/<task_id>.json")
    ap.add_argument("--tags", required=True, help="comma-separated replicate tags")
    ap.add_argument("--a", default="full", help="the reference arm")
    ap.add_argument("--b", default="codenib", help="the arm compared with it")
    ap.add_argument("--tasks", help="file listing the task ids to compare")
    args = ap.parse_args(argv)
    runs = load_runs(args.root, args.tags.split(","), (args.a, args.b))
    tasks = Path(args.tasks).read_text().split() if args.tasks else None
    for metric in METRICS:
        print(compare(runs, args.a, args.b, metric, tasks).line(args.a, args.b))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
