#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Build the record the Jev retrieval post draws its figures from.

The post at ``landing/blogs/jev-model-grep-reranking/`` draws every figure in
the page from ``landing/assets/blogs/jev-model-grep-reranking.json``. This
script writes that file from the recorded results of the two experiments the
post reports, both in ``docs/experiments/``:

- ``jev_candidates_results.json`` and ``jev_candidates_cases.csv``: BM25 and
  model-planned grep with Qwen 0.6B, Qwen 4B and Jev, the BM25 depth audit,
  the planner, and the label-coordinate audit;
- ``jev_dense_results.json`` and ``jev_dense_cases.csv``: the four-route
  comparison (BM25, dense, hybrid, grep) with each route's own order, Qwen 4B
  and Jev, the paired intervals, and the warm stage sums.

Every quality number uses labels aligned to each issue's ``base_commit``: the
``base_aligned_sensitivity`` frame of the candidates results and the dense
results, which are aligned throughout. Percentages are rounded to the two
decimals the page prints, seconds to three::

    python scripts/build_jev_post_data.py
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXPERIMENTS = ROOT / "docs/experiments"
CANDIDATES = EXPERIMENTS / "jev_candidates_results.json"
CANDIDATE_CASES = EXPERIMENTS / "jev_candidates_cases.csv"
DENSE = EXPERIMENTS / "jev_dense_results.json"
DENSE_CASES = EXPERIMENTS / "jev_dense_cases.csv"
OUT = ROOT / "landing/assets/blogs/jev-model-grep-reranking.json"

Q06 = "Qwen/Qwen3-Reranker-0.6B"
Q4 = "Qwen/Qwen3-Reranker-4B"
JEV = "typesafe/jev-1.13"
RERANKERS = (("qwen06", Q06), ("qwen4b", Q4), ("jev", JEV))
ROUTES = (
    ("bm25", "BM25", "top {n:.0f}"),
    ("dense", "Dense", "CodeRankEmbed + FAISS"),
    ("hybrid", "Hybrid", "BM25 + dense, RRF"),
    ("grep", "Model-planned grep", "{n:.2f} candidates on average"),
)
DEPTHS = (50, 100, 200, 500, 1000)
# Every quality number is code-block Recall@k at this cutoff (span_recall@5).
CUTOFF = 5


def pct(value: float) -> float:
    """A share as the percentage the page prints: 0.714 -> 71.4."""
    return round(value * 100, 2)


def secs(ms: float) -> float:
    return round(ms / 1000, 3)


def usd(value: float) -> float:
    return round(value, 6)


def interval(paired: dict) -> dict:
    low, high = paired["ci95"]
    return {"difference": pct(paired["difference"]), "ci95": [pct(low), pct(high)]}


def _source(path: Path) -> str:
    path = path.resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.name


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _routes(dense: dict) -> list[dict]:
    """Each route's pool, its own order and both rerankers, from the dense run."""
    out = []
    for key, name, how in ROUTES:
        route = dense["routes"][key]
        arms = route["arms"]
        out.append(
            {
                "key": key,
                "name": name,
                "how": how.format(n=route["candidate_count"]["mean"]),
                "candidates_mean": route["candidate_count"]["mean"],
                "coverage": pct(route["coverage"]["metrics"]["span_recall"]),
                "issues_without_target": route["coverage"][
                    "instances_without_target_block"
                ],
                "recall5": {
                    "none": pct(route["unreranked"]["span_recall@5"]),
                    "qwen4b": pct(arms[Q4]["metrics"]["span_recall@5"]),
                    "jev": pct(arms[JEV]["metrics"]["span_recall@5"]),
                },
                "retrieval_p50_s": secs(route["retrieval_ms"]["p50"]),
                "stage_sum_p50_s": {
                    "qwen4b": secs(arms[Q4]["stage_sum_ms"]["p50"]),
                    "jev": secs(arms[JEV]["stage_sum_ms"]["p50"]),
                },
                "jev_rerank_cost_usd": usd(arms[JEV]["recorded_rerank_cost_usd"]),
                "retrieval_cost_usd": usd(route["planner_reported_cost_usd"]),
            }
        )
    return out


def _paired(dense: dict, left: str, right: str) -> dict:
    entry = dense["paired_comparisons"][f"{left} minus {right}"]
    return {**interval(entry["metrics"]["span_recall@5"]), **entry["win_tie_loss"]}


def _bm25_depth(aligned: dict) -> list[dict]:
    curve = aligned["bm25_coverage_curve"]
    return [
        {
            "k": k,
            "coverage": pct(curve[str(k)]["metrics"]["span_recall"]),
            "issues_without_target": curve[str(k)]["instances_without_target_block"],
        }
        for k in DEPTHS
    ]


def _grep(candidates: dict, dense: dict, cases: list[dict], by_case: dict) -> dict:
    """The grep pool, and how its own order compares with each reranker."""
    aligned = candidates["base_aligned_sensitivity"]["routes"]["grep"]
    counts = dense["routes"]["grep"]["candidate_count"]
    own = dense["routes"]["grep"]["unreranked"]["span_recall@5"]
    order = [{"key": "none", "recall5": pct(own), "gain": None}]
    for key, model in RERANKERS:
        value = aligned["arms"][model]["span_recall@5"]
        order.append({"key": key, "recall5": pct(value), "gain": pct(value - own)})

    def cover(row: dict, route: str) -> float:
        return float(row[f"base_aligned/{route}/candidate_span_coverage"])

    rescued = [c for c in cases if cover(c, "grep") > 0 and cover(c, "bm25") == 0]
    missed = [c for c in cases if cover(c, "grep") == 0 and cover(c, "bm25") > 0]
    small = [
        case
        for case, arms in by_case.items()
        if int(arms["grep", "unreranked"]["candidate_count"]) <= 5
    ]
    tied = [
        case
        for case in small
        if float(by_case[case]["grep", "unreranked"]["span_recall@5"])
        == float(by_case[case]["grep", JEV]["span_recall@5"])
    ]
    jev = _paired(dense, f"grep/{JEV}", "grep/unreranked")
    raw = dense["paired_comparisons"][f"grep/{JEV} minus grep/unreranked"]
    jev["relative"] = round(
        raw["metrics"]["span_recall@5"]["difference"] / own * 100, 1
    )
    return {
        "candidates": {
            "mean": counts["mean"],
            "median": counts["p50"],
            "p95": round(counts["p95"], 2),
            "max": counts["max"],
            "empty_pools": sum(1 for c in cases if int(c["grep_candidate_count"]) == 0),
        },
        "coverage": pct(aligned["candidate_coverage"]["metrics"]["span_recall"]),
        "issues_without_target": aligned["candidate_coverage"][
            "instances_without_target_block"
        ],
        "issues_rescued_from_bm25": len(rescued),
        "issues_bm25_found_grep_missed": len(missed),
        "pools_of_five_or_fewer": len(small),
        "pools_of_five_or_fewer_tied": len(tied),
        "order": order,
        "jev_over_own_order": jev,
    }


def _route_gain(candidates: dict) -> list[dict]:
    """Recall@5 on BM25 top 100 and on grep, per reranker, and the paired gain."""
    aligned = candidates["base_aligned_sensitivity"]
    out = []
    for key, model in RERANKERS:
        out.append(
            {
                "key": key,
                "bm25": pct(aligned["routes"]["bm25"]["arms"][model]["span_recall@5"]),
                "grep": pct(aligned["routes"]["grep"]["arms"][model]["span_recall@5"]),
                **interval(aligned["paired_grep_minus_bm25"][model]),
            }
        )
    return out


def _labels(candidates: dict, dense: dict) -> dict:
    """The coordinate audit, and how much it moved the grep results."""
    aligned = candidates["base_aligned_sensitivity"]
    published = candidates["routes"]["grep"]
    pub_own = published["baseline"]["span_recall@5"]
    pub_jev = published["arms"][JEV]["summary"]["metrics"]["span_recall@5"]
    own = dense["routes"]["grep"]["unreranked"]["span_recall@5"]
    jev = aligned["routes"]["grep"]["arms"][JEV]["span_recall@5"]
    return {
        "blocks": aligned["blocks"],
        "changed_ranges": aligned["blocks_with_changed_range"],
        "changed_instances": aligned["instances_with_changed_range"],
        "ambiguous_symbols": len(aligned["ambiguous_symbols"]),
        "published_grep_jev_minus_qwen4b": interval(
            published["paired_jev_minus"][Q4]["span_recall@5"]
        ),
        "aligned_grep_jev_minus_qwen4b": interval(
            aligned["routes"]["grep"]["paired_jev_minus"][Q4]
        ),
        "published_grep_recall5": {"none": pct(pub_own), "jev": pct(pub_jev)},
        "shift": {"none": pct(pub_own - own), "jev": pct(pub_jev - jev)},
    }


def _latency(candidates: dict, dense: dict) -> dict:
    """Rerank medians and stage sums by reranker, and the planner's share."""
    routes = candidates["routes"]
    rerank = {
        route: {
            key: secs(routes[route]["arms"][model]["summary"]["rerank_p50_ms"])
            for key, model in RERANKERS
        }
        for route in ("bm25", "grep")
    }
    stage = {
        route: {
            key: secs(routes[route]["arms"][model]["offline_stage_sum_ms"]["p50"])
            for key, model in RERANKERS
        }
        for route in ("bm25", "grep")
    }
    # The dense follow-up remeasured BM25 search at top 100 and recorded the
    # 4B and Jev sums with it. Qwen 0.6B was not part of that follow-up, so
    # its BM25 sum is the one recorded with the first search measurement.
    remeasured = {
        key: secs(dense["routes"]["bm25"]["arms"][model]["stage_sum_ms"]["p50"])
        for key, model in RERANKERS[1:]
    }
    planner = candidates["planner"]
    return {
        "rerank_p50_s": rerank,
        "stage_sum_p50_s": {
            "bm25": {**stage["bm25"], **remeasured},
            "grep": stage["grep"],
        },
        "bm25_first_search_stage_sum_p50_s": stage["bm25"],
        "planning_p50_s": secs(planner["final_planning_latency_ms"]["p50"]),
        "grep_search_p50_ms": round(planner["grep_and_context_latency_ms"]["p50"]),
        "bm25_qwen4b_rerank_max_s": round(
            routes["bm25"]["arms"][Q4]["summary"]["rerank_max_ms"] / 1000, 2
        ),
    }


def _cost(candidates: dict, dense: dict) -> dict:
    planner = candidates["planner"]
    routes = candidates["routes"]

    def api(route: str) -> dict:
        arm = routes[route]["arms"][JEV]
        return {
            "requests": arm["api"]["requests"],
            "http_403": arm["api"]["errors_by_status"].get("403", 0),
            "cost_usd": usd(arm["summary"]["recorded_cost_usd"]),
        }

    grep, bm25 = api("grep"), api("bm25")
    hybrid = dense["routes"]["hybrid"]["arms"][JEV]["recorded_rerank_cost_usd"]
    return {
        "planner": {
            "attempts": planner["requests"],
            "plans": planner["statuses"]["200"],
            "first_run_ok": planner["successful_plans_reused"],
            "http_429": planner["statuses"]["429"],
            "cost_usd": usd(planner["reported_cost_usd"]),
        },
        "bm25_jev": bm25,
        "grep_jev": grep,
        "per_100_issues_usd": {
            "grep_jev": round(planner["reported_cost_usd"] + grep["cost_usd"], 3),
            "bm25_jev": round(bm25["cost_usd"], 3),
            "hybrid_jev": round(hybrid, 3),
        },
    }


def build(
    candidates_path: Path = CANDIDATES,
    candidate_cases_path: Path = CANDIDATE_CASES,
    dense_path: Path = DENSE,
    dense_cases_path: Path = DENSE_CASES,
) -> dict:
    candidates, dense = _read(candidates_path), _read(dense_path)
    # The post's quality numbers are all in the base-aligned label frame.
    if candidates["primary_quality_frame"] != "base_aligned_sensitivity":
        raise ValueError("the candidates results' quality frame is not base-aligned")
    if dense["label_frame"] != "base-aligned":
        raise ValueError("the dense results are not in the base-aligned frame")
    cases = _rows(candidate_cases_path)
    by_case: dict[str, dict] = {}
    for row in _rows(dense_cases_path):
        by_case.setdefault(row["instance_id"], {})[row["route"], row["arm"]] = row
    aligned = candidates["base_aligned_sensitivity"]
    jev = dense["routes"]["grep"]["arms"][JEV]["config"]
    return {
        "frame": "base_aligned",
        "sources": [
            _source(path)
            for path in (
                candidates_path,
                candidate_cases_path,
                dense_path,
                dense_cases_path,
            )
        ],
        "sample": {
            "issues": dense["instances"],
            "repositories": dense["repositories"],
            "target_blocks": aligned["blocks"],
        },
        "controls": {
            "candidate_cap": jev["candidate_count"],
            "jev_batch_size": jev["batch_size"],
            "cutoff": CUTOFF,
        },
        "routes": _routes(dense),
        "complete_paths": {
            "grep_jev_minus_dense_qwen4b": _paired(dense, f"grep/{JEV}", f"dense/{Q4}"),
            "grep_jev_minus_hybrid_qwen4b": _paired(
                dense, f"grep/{JEV}", f"hybrid/{Q4}"
            ),
        },
        "same_pool_jev_minus_qwen4b": {
            route: _paired(dense, f"{route}/{JEV}", f"{route}/{Q4}")
            for route in ("bm25", "dense", "hybrid", "grep")
        },
        "bm25_depth": _bm25_depth(aligned),
        "grep": _grep(candidates, dense, cases, by_case),
        "route_gain": _route_gain(candidates),
        "union_top100_coverage": pct(
            aligned["interleaved_union_top100_coverage_only"]["metrics"]["span_recall"]
        ),
        "labels": _labels(candidates, dense),
        "latency": _latency(candidates, dense),
        "cost": _cost(candidates, dense),
        "embedding": {
            "max_query_tokens": round(
                dense["offline_preparation"]["query_tokens"]["max"]
            ),
            "truncated_chunk_occurrences": dense["offline_preparation"][
                "truncated_document_occurrences_across_snapshots"
            ],
            "document_encode_s": secs(
                dense["offline_preparation"]["document_encode_ms"]
            ),
        },
    }


def render(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=1) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--candidates", type=Path, default=CANDIDATES)
    parser.add_argument("--candidate-cases", type=Path, default=CANDIDATE_CASES)
    parser.add_argument("--dense", type=Path, default=DENSE)
    parser.add_argument("--dense-cases", type=Path, default=DENSE_CASES)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    data = build(args.candidates, args.candidate_cases, args.dense, args.dense_cases)
    args.out.write_text(render(data), encoding="utf-8")


if __name__ == "__main__":
    main()
