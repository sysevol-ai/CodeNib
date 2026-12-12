#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the data the ContextBench post draws its figures from.

The post at ``landing/blogs/contextbench-500-tasks/`` draws every figure in the
page from ``landing/assets/blogs/contextbench-500-tasks.json``. This script
writes that file from the recorded results in the repository:

- ``docs/assets/contextbench_final_context_500_summary.json``: the submitted
  500 tasks, with line scores before and after repair, tasks resolved, the
  task sources and the recorded model usage of search and repair together;
- ``docs/assets/contextbench_search_pair_verified_summary.json``: the search
  stage on the same 500 tasks, with its own model usage and the frozen Opus
  search it was compared with;
- ``docs/assets/contextbench_search_pair_heldout_summary.json``: the search
  stage on all 559 held-out tasks, against one Haiku search and one Opus
  search;
- ``docs/assets/contextbench_search_pair_independent_summary.json``: the
  earlier 32-task study outside the 500;
- ``docs/assets/contextbench_search_pair_verified_500.csv`` and
  ``docs/assets/contextbench_independent_32.csv``: the per-task rows, for the
  32 tasks inside the 500 that were not used in development;
- the constants ``scripts/render_contextbench_blog_figures.py`` copied from
  the pinned submission's ``RESULTS.md`` (outcomes and model usage by task
  source) and from the leaderboard snapshot (its date).

Values are kept as recorded; the page rounds them. Run it with no arguments::

    python scripts/build_contextbench_post_data.py
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "docs" / "assets"
FINAL = ASSETS / "contextbench_final_context_500_summary.json"
SEARCH500 = ASSETS / "contextbench_search_pair_verified_summary.json"
HELDOUT = ASSETS / "contextbench_search_pair_heldout_summary.json"
INDEPENDENT = ASSETS / "contextbench_search_pair_independent_summary.json"
ROWS500 = ASSETS / "contextbench_search_pair_verified_500.csv"
INSIDE32 = ASSETS / "contextbench_independent_32.csv"
RENDER = ROOT / "scripts" / "render_contextbench_blog_figures.py"
OUT = ROOT / "landing" / "assets" / "blogs" / "contextbench-500-tasks.json"

HELDOUT_SEARCHES = (
    ("haiku_native", "One Haiku search"),
    ("haiku_scout_pair", "CodeNib Haiku pair"),
    ("opus_native", "Opus search"),
)
STUDY_SEARCHES = (
    ("haiku_native", "One Haiku search"),
    ("haiku_repeat_pair", "Two independent Haiku searches"),
    ("haiku_scout_pair", "Haiku pair"),
    ("opus_native", "Opus search"),
)


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def _line(macro: dict) -> dict:
    return {key: macro["line"][key] for key in ("recall", "precision", "f1")}


def _difference(entry: dict) -> dict:
    low, high = entry["paired_repo_alias_percentile95"]
    return {"value": entry["difference"], "low": low, "high": high}


def render_constants(path: Path) -> dict:
    """The values the figure script copied from the pinned sources.

    Read from the script's source, so the builder needs none of its
    font dependencies.
    """
    text = path.read_text(encoding="utf-8")
    found: dict = {}
    for node in ast.parse(text).body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                if target.id in {"TASK_SOURCES", "LEADERBOARD_DATE"}:
                    found[target.id] = ast.literal_eval(node.value)
            elif isinstance(target, ast.Tuple):
                names = [t.id for t in target.elts]
                if names == ["ALL_RESOLVED", "ALL_TASKS", "ALL_USD"]:
                    found.update(zip(names, ast.literal_eval(node.value), strict=True))
    snapshot = re.search(r"agent_results\.json\n# at ([0-9a-f]{40})\.", text)
    found["LEADERBOARD_SNAPSHOT"] = snapshot.group(1)
    return found


def _submitted(final: dict, search: dict, constants: dict) -> dict:
    outcomes = final["source_native_outcomes"]
    sources = []
    for name, resolved, tasks, usd in constants["TASK_SOURCES"]:
        recorded = outcomes[name]
        if (recorded["resolved"], recorded["cases"]) != (resolved, tasks):
            raise ValueError(f"{name}: figure constants differ from the summary")
        sources.append(
            {"name": name, "resolved": resolved, "tasks": tasks, "usage_per_task": usd}
        )
    sources.sort(key=lambda s: -s["resolved"] / s["tasks"])
    if (constants["ALL_RESOLVED"], constants["ALL_TASKS"]) != (
        final["resolved"],
        final["cases"],
    ):
        raise ValueError("figure constants differ from the summary in all tasks")
    total = final["modeled_search_plus_repair_usage_usd"]
    search_usd = float(search["known_new_API_usage_decimal"])
    opus = search["paired_differences_vs_frozen_native500"]["recall"]
    return {
        "tasks": final["cases"],
        "resolved": final["resolved"],
        "pass_at_1": final["native_pass_at_1"],
        "search": _line(final["same500_search_reference_macro"]),
        "final": _line(final["macro"]),
        "usage": {
            "total": total,
            "search": search_usd,
            "repair": total - search_usd,
            "per_task": constants["ALL_USD"],
        },
        "search_sessions": final["search_sessions"],
        "opus_search_line_recall": search["frozen_native500_macro"]["line"]["recall"],
        "pair_minus_opus_recall": _difference(opus),
        "sources": sources,
    }


def _heldout(heldout: dict) -> dict:
    summary, diffs = heldout["summary"], heldout["paired_line_differences"]
    diagnostics = heldout["precision_diagnostics"]
    unavailable = heldout["unavailable_tasks_retained_as_zero"]
    return {
        "tasks": heldout["population"],
        "ran": heldout["accepted_cases"],
        "searches_sealed": heldout["actual_worker_sessions"],
        "unavailable": len(unavailable),
        "searches": [
            {
                "key": key,
                "name": name,
                "line": _line(summary[key]["macro"]),
                "usage": summary[key]["SDK_reported_usd"],
            }
            for key, name in HELDOUT_SEARCHES
        ],
        "pair_minus_opus": {
            "recall": _difference(
                diffs["haiku_scout_pair-minus-opus_native"]["recall"]
            ),
            "f1": _difference(diffs["haiku_scout_pair-minus-opus_native"]["f1"]),
        },
        "pair_minus_haiku": {
            "recall": _difference(
                diffs["haiku_scout_pair-minus-haiku_native"]["recall"]
            )
        },
        "scout_added_lines_per_task": diagnostics["scout_added_lines_per_task"],
        "scout_added_precision": diagnostics["scout_added_lines_pooled_precision"],
        "first_search_precision": diagnostics["pooled_line_precision"]["haiku_native"],
    }


def _runtime(heldout: dict, independent: dict) -> dict:
    """The search budgets, unchanged from the 32-task study to the 559."""
    keys = ("navigation_token_budget", "max_turns_per_worker")
    if any(heldout[key] != independent[key] for key in keys):
        raise ValueError("the search budgets differ between the two runs")
    return {
        "navigation_tokens": heldout["navigation_token_budget"],
        "max_turns": heldout["max_turns_per_worker"],
    }


def _study(independent: dict) -> dict:
    summary, diffs = independent["summary"], independent["paired_differences"]
    return {
        "tasks": independent["selected"],
        "searches": [
            {
                "key": key,
                "name": name,
                "recall": summary[key]["macro"]["line"]["recall"],
            }
            for key, name in STUDY_SEARCHES
        ],
        "pair_minus_repeat": _difference(
            diffs["haiku_scout_pair-minus-haiku_repeat_pair"]["recall"]
        ),
    }


def _inside(rows: Path, inside: Path) -> dict:
    """Line recall on the 32 tasks inside the 500 not used in development."""
    with inside.open(encoding="utf-8", newline="") as handle:
        ids = {row["instance_id"] for row in csv.DictReader(handle)}
    recall: dict[str, list[float]] = {}
    with rows.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["instance_id"] in ids:
                recall.setdefault(row["arm"], []).append(float(row["line_recall"]))
    if {len(values) for values in recall.values()} != {len(ids)}:
        raise ValueError("the 32 tasks are not all in the 500-task rows")
    return {
        "tasks": len(ids),
        "pair": sum(recall["haiku_scout_pair"]) / len(ids),
        "opus": sum(recall["frozen_opus_native"]) / len(ids),
    }


def build(
    final: Path = FINAL,
    search500: Path = SEARCH500,
    heldout: Path = HELDOUT,
    independent: Path = INDEPENDENT,
    rows500: Path = ROWS500,
    inside32: Path = INSIDE32,
    render: Path = RENDER,
) -> dict:
    constants = render_constants(render)
    return {
        "about": (
            "The figures of landing/blogs/contextbench-500-tasks/, from the "
            "recorded ContextBench results; written by "
            "scripts/build_contextbench_post_data.py and checked by "
            "test/test_contextbench_post_data.py."
        ),
        "sources": {
            "final": _rel(final),
            "search500": _rel(search500),
            "heldout": _rel(heldout),
            "independent": _rel(independent),
            "rows500": _rel(rows500),
            "inside32": _rel(inside32),
            "render": _rel(render),
        },
        "leaderboard": {
            "date": constants["LEADERBOARD_DATE"],
            "snapshot": constants["LEADERBOARD_SNAPSHOT"],
        },
        "submitted": _submitted(_load(final), _load(search500), constants),
        "runtime": _runtime(_load(heldout), _load(independent)),
        "heldout": _heldout(_load(heldout)),
        "study32": _study(_load(independent)),
        "inside500_32": _inside(rows500, inside32),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--final", type=Path, default=FINAL)
    parser.add_argument("--search500", type=Path, default=SEARCH500)
    parser.add_argument("--heldout", type=Path, default=HELDOUT)
    parser.add_argument("--independent", type=Path, default=INDEPENDENT)
    parser.add_argument("--rows500", type=Path, default=ROWS500)
    parser.add_argument("--inside32", type=Path, default=INSIDE32)
    parser.add_argument("--render", type=Path, default=RENDER)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    data = build(
        args.final,
        args.search500,
        args.heldout,
        args.independent,
        args.rows500,
        args.inside32,
        args.render,
    )
    args.out.write_text(dumps(data), encoding="utf-8")
    print(f"wrote {args.out} ({args.out.stat().st_size:,} bytes)")


def dumps(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    main()
