# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Recompute metrics from recorded ranks, without loading a model or graph."""
import json
import math
import sys
from pathlib import Path
from statistics import mean, median

from .callbacks import CHECK
from .extension import EXTRA
from .fixtures import DEV, HELD


def timings(values):
    return dict(
        n=len(values),
        p50=median(values),
        p95=sorted(values)[math.ceil(0.95 * len(values)) - 1],
    )


def graph_summary(rows, method):
    total = covered = first = cross = xc = abstain = 0
    times = []
    for row in rows:
        gold = set(row["gold"])
        data = row["runs"][method]
        ids = data["ids"]
        times.extend(data["ms"])
        first += int(bool(ids) and ids[0] in gold)
        total += len(gold)
        covered += len(gold.intersection(ids))
        external = {
            target
            for target in gold
            if target.partition(":")[0] != row["seed"].partition(":")[0]
        }
        cross += len(external)
        xc += len(external.intersection(ids))
        abstain += int(data["abstain"])
    ceiling = sum(min(5, len(r["gold"])) for r in rows)
    possible = sum(min(5, r["runs"][method].get("uncapped_hits", 0)) for r in rows)
    return dict(
        n=len(rows),
        ideal_with_k=ceiling,
        ideal_with_candidates=possible if method != "skill" else None,
        first=first,
        total=total,
        covered=covered,
        recall=covered / total,
        cross=cross,
        xc=xc,
        unresolved=abstain,
        ms=timings(times),
    )


def compare(rows, method, focus):
    wins = losses = 0
    for r in rows:
        gold = set(r["gold"])
        a = len(gold.intersection(r["runs"][focus]["ids"]))
        b = len(gold.intersection(r["runs"][method]["ids"]))
        wins += int(a > b)
        losses += int(a < b)
    return dict(seed_wins=wins, seed_losses=losses)


def search_summary(rows):
    summary = dict(
        n=len(rows),
        mismatched=sum(not r["same_response"] for r in rows),
        direct=sum(r["direct"] for r in rows),
    )
    arms = (
        ("main", "pr", "joint")
        if rows and rows[0]["kind"] == "behavior"
        else ("main", "pr", "graph", "exact_map", "joint")
    )
    for arm in arms:
        summary[arm] = sum(
            (
                set(r["expected"]) <= set(r[arm])
                if r["kind"] == "definition"
                else bool(set(r["expected"]).intersection(r[arm]))
            )
            for r in rows
        )
    if rows:
        for mode in ("main_ms", "pr_ms", "joint_ms"):
            summary[mode] = timings([x for r in rows for x in r[mode]])
    return summary


def summarize(reports, focus):
    data = {}
    for side in ("callees", "callers"):
        groups = {
            pkg: [r for r in report["navigation"] if r["direction"] == side]
            for pkg, report in reports.items()
        }
        rows = sum(groups.values(), [])
        scores = {}
        for arm in rows[0]["runs"]:
            overall = graph_summary(rows, arm)
            overall.update(compare(rows, arm, focus))
            packages = {p: graph_summary(g, arm) for p, g in groups.items()}
            scores[arm] = dict(
                overall,
                by_package=packages,
                macro=mean(v["recall"] for v in packages.values()),
            )
        best = max(
            ("skill", "unique", "impact", "composed"), key=lambda m: scores[m]["macro"]
        )
        delta = {
            p: scores[focus]["by_package"][p]["recall"]
            - scores[best]["by_package"][p]["recall"]
            for p in groups
        }
        data[side] = dict(
            scores=scores,
            best=best,
            deltas=delta,
            macro_delta=mean(delta.values()),
            passes=(
                mean(delta.values()) >= 0.03
                and min(delta.values()) >= -0.02
                and scores[focus]["ms"]["p50"] < scores["skill"]["ms"]["p50"]
            ),
        )
    search = [r for report in reports.values() for r in report["search"]]
    data["search"] = (
        {}
        if not search
        else {
            str(k): search_summary([r for r in search if r["k"] == k])
            for k in (1, 2, 10)
        }
    )
    data["construction"] = {pkg: report["costs"] for pkg, report in reports.items()}
    return data


def main(root):
    totals = {}
    for split, pkgs in [
        ("dev", DEV),
        ("held", HELD),
        ("extra", EXTRA),
        ("check", CHECK),
    ]:
        reports = {
            p: json.loads((root / "runs" / f"{p}.study.json").read_text()) for p in pkgs
        }
        focus = {"dev": "v2", "held": "v2", "extra": "v3", "check": "v4"}[split]
        data = summarize(reports, focus)
        data["focus"] = focus
        totals[split] = data
        print(split)
        for side in ("callees", "callers"):
            group = data[side]
            print(
                side,
                group["best"],
                round(100 * group["macro_delta"], 3),
                {k: round(100 * v, 1) for k, v in group["deltas"].items()},
            )
            for a, m in group["scores"].items():
                print(
                    a,
                    round(100 * m["macro"], 2),
                    *(
                        m[k]
                        for k in (
                            "covered",
                            "total",
                            "first",
                            "n",
                            "xc",
                            "cross",
                            "unresolved",
                            "seed_wins",
                            "seed_losses",
                        )
                    ),
                    round(m["ms"]["p50"] * 1000, 2),
                )
        for k, v in data["search"].items():
            print(
                k,
                {
                    a: round(x["p50"], 4) if isinstance(x, dict) else x
                    for a, x in v.items()
                },
            )
    (root / "summary.json").write_text(
        json.dumps(totals, indent=2, sort_keys=True) + "\n"
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
