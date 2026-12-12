#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the data the always-on agent post draws its figures from.

The post at ``landing/blogs/what-memory-buys-an-always-on-agent/`` draws every
figure in the page from ``landing/assets/blogs/what-memory-buys-an-always-on-
agent.json``. This script writes that file from the published replay record:

- ``docs/assets/threads_agent_replay_summary.json``: the pooled comparisons
  with their 95% intervals, the first-look sampling study and the reviewer
  points by kind;
- ``docs/assets/threads_agent_replay.csv``: one row per pull request, arm and
  run, for what the summary pools away: the passes read without waking the
  model in each repository, the pull requests that got three or more drafts,
  and the reviewer points each agent raised first in each repository.

Both come from ``scripts/summarize_threads_agent_replay.py``::

    python scripts/build_agent_memory_post_data.py
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUMMARY = ROOT / "docs/assets/threads_agent_replay_summary.json"
ROWS = ROOT / "docs/assets/threads_agent_replay.csv"
OUT = ROOT / "landing/assets/blogs/what-memory-buys-an-always-on-agent.json"
# The studies the summary pools for the five-repository comparison.
POOLED = ("ruff-october", "four-repositories")
MEASURES = (
    ("cost_usd", "Cost of all runs"),
    ("drafts", "Drafts filed"),
    ("raised_first", "Reviewer points raised first"),
)
INTEGERS = (
    "pull",
    "run",
    "passes_with_a_change",
    "passes_with_news_for_the_agent",
    "model_runs",
    "drafts",
    "agent_input_tokens",
    "reviewer_points",
    "raised_first",
)


def read_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        for key in INTEGERS:
            row[key] = int(row[key])
        row["cost_usd"] = float(row["cost_usd"])
    return rows


def _first_runs(rows: list[dict], arm: str, studies=POOLED) -> list[dict]:
    return [
        r for r in rows if r["study"] in studies and r["arm"] == arm and r["run"] == 1
    ]


def _wakes(summary: dict, rows: list[dict]) -> dict:
    """Passes with a change, and those with news for the agent, per repository.

    As in the summary: the first run of the agent with memory on every pooled
    pull request. The stateless agent is woken by the same news.
    """
    by_repo: dict[str, dict] = {}
    for r in _first_runs(rows, "codenib"):
        repo = by_repo.setdefault(
            r["repo"],
            {"repo": r["repo"], "pull_requests": 0, "passes_with_a_change": 0,
             "passes_with_news_for_the_agent": 0},
        )  # fmt: skip
        repo["pull_requests"] += 1
        repo["passes_with_a_change"] += r["passes_with_a_change"]
        repo["passes_with_news_for_the_agent"] += r["passes_with_news_for_the_agent"]
    pooled = summary["passes_read_without_waking_the_agent"]
    changed = sum(r["passes_with_a_change"] for r in by_repo.values())
    news = sum(r["passes_with_news_for_the_agent"] for r in by_repo.values())
    if (changed, news) != (
        pooled["passes_with_a_change"],
        pooled["passes_with_news_for_the_agent"],
    ):
        raise ValueError("the per pull request rows do not add up to the summary")

    def read_by_code(r: dict) -> float:
        return 1 - r["passes_with_news_for_the_agent"] / r["passes_with_a_change"]

    return {
        "pull_requests": sum(r["pull_requests"] for r in by_repo.values()),
        "passes_with_a_change": changed,
        "passes_with_news_for_the_agent": news,
        "share_read_without_a_run": pooled["share_read_without_a_run"],
        # Most read by code first.
        "repositories": sorted(
            by_repo.values(), key=lambda r: (-read_by_code(r), r["repo"])
        ),
    }


def _per_pull(rows: list[dict], arm: str, key: str) -> dict:
    """Mean over runs of ``key`` for each (repo, pull) of ``arm``."""
    found: dict[tuple, list] = {}
    for r in rows:
        if r["study"] in POOLED and r["arm"] == arm:
            found.setdefault((r["repo"], r["pull"]), []).append(r[key])
    return {k: sum(v) / len(v) for k, v in found.items()}


def _raised_first_by_repo(rows: list[dict]) -> list[dict]:
    codenib = _per_pull(rows, "codenib", "raised_first")
    stateless = _per_pull(rows, "stateless", "raised_first")
    repos = sorted({repo for repo, _ in codenib})
    return [
        {
            "repo": repo,
            "codenib": sum(v for (r, _), v in codenib.items() if r == repo),
            "stateless": sum(v for (r, _), v in stateless.items() if r == repo),
        }
        for repo in repos
    ]


def _many_drafts(rows: list[dict]) -> dict:
    """Pull requests in October ruff that got three or more drafts."""
    out = {"study": "ruff-october", "at_least": 3}
    for arm in ("codenib", "stateless"):
        runs = _first_runs(rows, arm, ("ruff-october",))
        out["pull_requests"] = len(runs)
        out[arm] = sum(r["drafts"] >= out["at_least"] for r in runs)
    return out


def build(summary_path: Path = SUMMARY, rows_path: Path = ROWS) -> dict:
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    rows = read_rows(rows_path)
    pooled = summary["codenib_vs_stateless_five_repositories"]
    naive = summary["codenib_vs_naive_ruff_october"]
    kinds = summary["reviewer_points_by_kind"]
    return {
        "about": (
            "The figures of landing/blogs/what-memory-buys-an-always-on-agent/, "
            "from the replays in docs/assets/threads_agent_replay_summary.json "
            "and docs/assets/threads_agent_replay.csv; written by "
            "scripts/build_agent_memory_post_data.py and checked by "
            "test/test_agent_memory_post_data.py."
        ),
        "model": summary["model"],
        "judge": summary["judge"],
        "results": {
            "pull_requests": pooled["pull_requests"],
            "repositories": pooled["repositories"],
            "measures": [
                {
                    "key": key,
                    "name": name,
                    "codenib": pooled[key]["codenib"],
                    "stateless": pooled[key]["stateless"],
                    "ratio": pooled[key]["ratio"],
                    "ratio_ci95": pooled[key]["ratio_ci95"],
                }
                for key, name in MEASURES
            ],
        },
        "wakes": _wakes(summary, rows),
        "naive_ruff_october": {
            "pull_requests": naive["pull_requests"],
            "cost_ratio": naive["cost_usd"]["ratio"],
            "drafts_ratio": naive["drafts"]["ratio"],
        },
        "many_drafts": _many_drafts(rows),
        "raised_first_by_repository": _raised_first_by_repo(rows),
        "reviewer_points_by_kind": {
            "points": kinds["points"],
            "note": kinds["note"],
            # Most points first, as the page's table lists them.
            "kinds": sorted(
                ({"kind": k, **v} for k, v in kinds["kinds"].items()),
                key=lambda k: (-k["points"], k["kind"]),
            ),
        },
        "same_arm_twice": summary["same_arm_twice"],
        "new_commit_rule_ruff_november": summary["new_commit_rule_ruff_november"],
        "broader_instructions_four_repositories": summary[
            "broader_instructions_four_repositories"
        ],
        "first_look_sampling": summary["first_look_sampling"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--summary", type=Path, default=SUMMARY)
    parser.add_argument("--rows", type=Path, default=ROWS)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    data = build(args.summary, args.rows)
    args.out.write_text(
        json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    print(f"wrote {args.out} ({args.out.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
