# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Recompute the cross-file scores using only recorded results and the stdlib."""
import json
import sys
from pathlib import Path
from statistics import mean, median

from .cross_cases import PACKAGES
from .summarize import compare, graph_summary

STATIC = ("skill", "unique", "impact", "composed", "v4")
TRANSFER = (*STATIC, "v5", "profile", "promote", "promote_v5")


def group(reports, split, side):
    groups = {
        name: [r for r in report[split] if r["direction"] == side]
        for name, report in reports.items()
    }
    rows = [r for batch in groups.values() for r in batch]
    empty = [name for name, batch in groups.items() if not batch]
    if not rows:
        return dict(empty=empty, scores={}, passes=False)
    scores = {}
    focus, controls = ("v5", STATIC) if split == "union" else ("v6", TRANSFER)
    if "v7" in rows[0]["runs"]:
        focus, controls = (
            ("v7", (*STATIC, "v5"))
            if split == "union"
            else ("v7_profile", (*TRANSFER, "v6", "v7", "spare"))
        )
    for label in rows[0]["runs"]:
        overall = graph_summary(rows, label)
        per_pkg = {
            p: graph_summary(batch, label) for p, batch in groups.items() if batch
        }
        scores[label] = dict(
            overall,
            returned=sum(len(row["runs"][label]["ids"]) for row in rows),
            by_package=per_pkg,
            macro=mean(m["recall"] for m in per_pkg.values()),
            **compare(rows, label, focus),
        )
    best = max(controls, key=lambda name: scores[name]["macro"])
    deltas = {
        p: measures["recall"] - scores[best]["by_package"][p]["recall"]
        for p, measures in scores[focus]["by_package"].items()
    }
    passes = (
        split != "unseen"
        and not empty
        and min(deltas.values()) >= -0.02
        and mean(deltas.values()) >= 0.03
        and scores[focus]["ms"]["p50"] < scores["skill"]["ms"]["p50"]
    )
    return dict(
        scores=scores,
        best=best,
        focus=focus,
        deltas=deltas,
        macro_delta=mean(deltas.values()),
        empty=empty,
        passes=passes,
    )


def check_targets(report, first, second):
    """Reject stale splits even if the source identity still matches."""
    for split, expected in (
        ("union", first | second),
        ("second", second),
        ("unseen", second - first),
    ):
        for side in ("callees", "callers"):
            rows = [r for r in report[split] if r["direction"] == side]
            pairs = [
                (r["seed"], k) if side == "callees" else (k, r["seed"])
                for r in rows
                for k in r["gold"]
            ]
            if len(pairs) != len(expected) or set(pairs) != expected:
                raise ValueError(f"mismatched labels for {split} {side}")


def summarize(base, names):
    def load(pkg, suffix):
        return json.loads((base / "runs" / f"{pkg}.{suffix}.json").read_text())

    reports = {p: load(p, "cross") for p in names}
    totals = {}
    for split in ("union", "second", "unseen"):
        totals[split] = {}
        for side in ("callees", "callers"):
            metrics = group(reports, split, side)
            totals[split][side] = metrics
            if metrics["scores"]:
                print(
                    split,
                    side,
                    metrics["best"],
                    round(metrics["macro_delta"] * 100, 3),
                    {
                        k: round(v["macro"] * 100, 2)
                        for k, v in metrics["scores"].items()
                    },
                )
    totals["packages"] = {}
    for p, report in reports.items():
        captures = [load(p, i) for i in range(2)]
        if any(c["digest"] != report["digest"] for c in captures):
            raise ValueError(f"inconsistent source identity in {p}")
        first, second = [set(map(tuple, c["pairs"])) for c in captures]
        check_targets(report, first, second)
        totals["packages"][p] = dict(
            version=report["version"],
            source=report["digest"],
            first=len(first),
            second=len(second),
            repeat=len(first & second),
            unseen=len(second - first),
            events=[c["events"] for c in captures],
            duplicate_calls=[
                e.get("internal", 0)
                - e.get("unmapped", 0)
                - e.get("self", 0)
                - len(c["pairs"])
                for c in captures
                for e in [c["events"]]
            ],
            capture_ms=[c.get("capture_ms") for c in captures],
            graph_ms=report["graph_ms"],
            costs=report["costs"],
            counts=report["counts"],
            signals={k: len(v) for k, v in report["channels"].items()},
        )
    totals["cost_medians_ms"] = {
        k: median(d["costs"][k] for d in reports.values())
        for k in ("prior_ms", "extra_ms", "profile_ms")
    }
    return totals


if __name__ == "__main__":
    root = Path(sys.argv[1])
    from .refill_cases import FRESH

    packages = FRESH if sys.argv[2:] == ["--complete"] else sys.argv[2:] or PACKAGES
    result = summarize(root, packages)
    (root / "cross-summary.json").write_text(
        json.dumps(result, sort_keys=True, indent=2) + "\n"
    )
