# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The Jev retrieval post states what its record shows.

The post draws its figures in the page from
``landing/assets/blogs/jev-model-grep-reranking.json``, which
``scripts/build_jev_post_data.py`` builds from the recorded results in
``docs/experiments/``. These tests keep the committed record equal to what the
builder writes from those results, check its numbers against the per-issue
rows, and keep every number the page writes out equal to the record or, for
the few that only the experiment write-ups hold, to those write-ups.
"""

from __future__ import annotations

import csv
import html
import json
import re
import statistics
from pathlib import Path

from scripts.build_jev_post_data import build, render

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "landing/blogs/jev-model-grep-reranking/index.html"
DATA = ROOT / "landing/assets/blogs/jev-model-grep-reranking.json"
SCRIPT = ROOT / "landing/assets/blogs/jev-model-grep-reranking.js"
EXPERIMENTS = ROOT / "docs/experiments"
JEV = "typesafe/jev-1.13"
Q4 = "Qwen/Qwen3-Reranker-4B"
RERANKER = {
    "qwen06": "Qwen3-Reranker-0.6B",
    "qwen4b": "Qwen3-Reranker-4B",
    "jev": "Jev 1.13",
}


def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def _rows(name: str) -> list[dict]:
    with (EXPERIMENTS / name).open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def pc(value: float) -> str:
    return f"{value:.2f}%"


def signed(value: float) -> str:
    """+1.23 or −1.23, with the minus sign the page prints."""
    return ("+" if value >= 0 else "−") + f"{abs(value):.2f}"


def span(paired: dict) -> str:
    low, high = paired["ci95"]
    return f"[{signed(low)}, {signed(high)}]"


def _table(page: str, name: str) -> list[list[str]]:
    quoted = '"' + name + '"'
    table = re.search(
        rf"<table class=\"res\" data-table={quoted}>(.*?)</table>", page, re.S
    )
    body = re.search(r"<tbody>(.*?)</tbody>", table.group(1), re.S).group(1)
    return [
        [_text(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
    ]


def _label(page: str, svg_class: str) -> str:
    match = re.search(
        rf'<svg class="chart {svg_class}" role="img" aria-label="([^"]+)"', page
    )
    return html.unescape(match.group(1))


def test_the_record_is_what_the_builder_writes_from_the_results():
    assert DATA.read_text(encoding="utf-8") == render(build())


def test_the_record_uses_labels_aligned_to_base_commit():
    data = _data()
    candidates = json.loads((EXPERIMENTS / "jev_candidates_results.json").read_text())
    dense = json.loads((EXPERIMENTS / "jev_dense_results.json").read_text())

    assert data["frame"] == "base_aligned"
    assert candidates["primary_quality_frame"] == "base_aligned_sensitivity"
    assert dense["label_frame"] == "base-aligned"
    # The two frames differ, so reading the wrong one would show.
    grep = next(r for r in data["routes"] if r["key"] == "grep")
    published = data["labels"]["published_grep_recall5"]
    assert published["jev"] != grep["recall5"]["jev"]
    assert published["none"] != grep["recall5"]["none"]
    assert data["sources"] == [
        "docs/experiments/jev_candidates_results.json",
        "docs/experiments/jev_candidates_cases.csv",
        "docs/experiments/jev_dense_results.json",
        "docs/experiments/jev_dense_cases.csv",
    ]


def test_the_routes_match_the_per_issue_rows():
    data = _data()
    by_route: dict[tuple[str, str], list[dict]] = {}
    for row in _rows("jev_dense_cases.csv"):
        by_route.setdefault((row["route"], row["arm"]), []).append(row)

    def mean(route: str, arm: str, field: str) -> float:
        return round(
            statistics.mean(float(r[field]) for r in by_route[route, arm]) * 100, 2
        )

    def median_s(route: str, arm: str, field: str) -> float:
        return round(
            statistics.median(float(r[field]) for r in by_route[route, arm]) / 1000, 3
        )

    for route in data["routes"]:
        key = route["key"]
        assert len(by_route[key, "unreranked"]) == data["sample"]["issues"]
        assert route["coverage"] == mean(key, "unreranked", "candidate_span_coverage")
        assert route["recall5"] == {
            "none": mean(key, "unreranked", "span_recall@5"),
            "qwen4b": mean(key, Q4, "span_recall@5"),
            "jev": mean(key, JEV, "span_recall@5"),
        }
        assert route["retrieval_p50_s"] == median_s(key, "unreranked", "retrieval_ms")
        assert route["stage_sum_p50_s"] == {
            "qwen4b": median_s(key, Q4, "stage_sum_ms"),
            "jev": median_s(key, JEV, "stage_sum_ms"),
        }
        counts = [int(r["candidate_count"]) for r in by_route[key, "unreranked"]]
        assert route["candidates_mean"] == statistics.mean(counts)


def test_the_grep_and_bm25_numbers_match_the_per_issue_rows():
    data, cases = _data(), _rows("jev_candidates_cases.csv")

    def mean(column: str) -> float:
        return round(statistics.mean(float(c[column]) for c in cases) * 100, 2)

    # The per-issue depth columns are in the published frame; K=100 is the one
    # depth with a base-aligned column. The aligned curve is the results file's.
    assert data["bm25_depth"][1] == {
        "k": 100,
        "coverage": mean("base_aligned/bm25/candidate_span_coverage"),
        "issues_without_target": sum(
            float(c["base_aligned/bm25/candidate_span_coverage"]) == 0 for c in cases
        ),
    }
    grep = data["grep"]
    assert grep["coverage"] == mean("base_aligned/grep/candidate_span_coverage")
    for step in grep["order"][1:]:
        model = {"qwen06": "Qwen/Qwen3-Reranker-0.6B", "qwen4b": Q4, "jev": JEV}
        column = f"base_aligned/grep/{model[step['key']]}/span_recall@5"
        assert step["recall5"] == mean(column)
    counts = [int(c["grep_candidate_count"]) for c in cases]
    assert grep["candidates"]["mean"] == statistics.mean(counts)
    assert grep["candidates"]["median"] == statistics.median(counts)
    assert grep["candidates"]["empty_pools"] == counts.count(0) == 1


def test_the_band_and_the_opening_state_the_record():
    data, page = _data(), _page()
    grep = next(r for r in data["routes"] if r["key"] == "grep")
    bm25, dense, hybrid = (
        next(r for r in data["routes"] if r["key"] == key)
        for key in ("bm25", "dense", "hybrid")
    )
    gain = data["grep"]["jev_over_own_order"]

    assert f"<b>{pc(grep['recall5']['jev'])}</b>" in page
    assert f"<b>{grep['candidates_mean']:.2f}</b>" in page
    assert f"<b>{signed(gain['difference'])}</b>" in page
    band = _text(re.search(r'<section class="band".*?</section>', page, re.S).group(0))
    assert f"{pc(bm25['recall5']['jev'])} for BM25 top-100 → Jev" in band
    assert f"against BM25's {bm25['candidates_mean']:.0f}" in band
    assert (
        f"{data['sample']['issues']} CodeNib Base issues from "
        f"{data['sample']['repositories']} repositories"
    ) in band

    text = _text(page)
    sums = [r["stage_sum_p50_s"] for r in (dense, hybrid)]
    for phrase in (
        f"model-planned grep → Jev reached {pc(grep['recall5']['jev'])} code-block "
        f"Recall@5, compared with {pc(bm25['recall5']['jev'])} for BM25 top-100 → Jev",
        f"only {grep['candidates_mean']:.2f} candidates on average",
        f"Jev raised Recall@5 from {pc(grep['recall5']['none'])} in grep's own order "
        f"to {pc(grep['recall5']['jev'])}",
        f"dense → Qwen 4B reached {pc(dense['recall5']['qwen4b'])}, hybrid → Qwen 4B "
        f"{pc(hybrid['recall5']['qwen4b'])}, and grep → Jev "
        f"{pc(grep['recall5']['jev'])}",
        f"Median stage sums were {sums[0]['qwen4b']:.2f}, {sums[1]['qwen4b']:.2f} "
        f"and {grep['stage_sum_p50_s']['jev']:.2f} seconds",
    ):
        assert phrase in text, phrase


def test_the_figures_say_what_they_draw():
    data, page = _data(), _page()
    routes = data["routes"]
    parts = [
        f"{r['name']}, {r['how']}: candidate coverage {pc(r['coverage'])}; "
        f"no reranker {pc(r['recall5']['none'])}, Qwen 4B {pc(r['recall5']['qwen4b'])}, "
        f"Jev {pc(r['recall5']['jev'])}."
        for r in routes
    ]
    assert _label(page, "routes") == (
        f"Code-block Recall@5 on {data['sample']['issues']} CodeNib Base issues, by "
        "retrieval route. " + " ".join(parts) + " Grep → Jev is the highest, and no "
        "route's Recall@5 passes its own candidate coverage."
    )
    best = max((v, r["key"], k) for r in routes for k, v in r["recall5"].items())
    assert best[1:] == ("grep", "jev")
    assert all(v <= r["coverage"] for r in routes for v in r["recall5"].values())

    grep, depth = data["grep"], {d["k"]: d for d in data["bm25_depth"]}
    mean = grep["candidates"]["mean"]
    assert _label(page, "depth") == (
        f"Candidate coverage on {data['sample']['issues']} issues. Model-planned grep, "
        f"with {mean:.2f} candidates on average, covers {pc(grep['coverage'])} of the "
        f"target blocks. BM25 covers {pc(depth[50]['coverage'])} with its top 50 "
        f"candidates, {pc(depth[100]['coverage'])} with its top 100, and "
        f"{pc(depth[1000]['coverage'])} with its top 1,000. Grep covers more than "
        "BM25's top 100 with about a sixth of the candidates."
    )
    assert depth[100]["coverage"] < grep["coverage"] < depth[1000]["coverage"]
    assert round(100 / mean) == 6
    assert f"The dashed line carries grep's {pc(grep['coverage'])} down" in page

    steps = [f"Grep's own order, with no reranker: {pc(grep['order'][0]['recall5'])}."]
    steps += [
        f"{RERANKER[s['key']]}: {pc(s['recall5'])}, {s['gain']:.2f} points more."
        for s in grep["order"][1:]
    ]
    assert _label(page, "order") == (
        "Recall@5 on the same grep candidates. " + " ".join(steps)
    )


def test_the_tables_state_the_record():
    data, page = _data(), _page()

    assert _table(page, "paths") == [
        [
            r["name"],
            f"{r['retrieval_p50_s']:.3f} s",
            f"{r['stage_sum_p50_s']['qwen4b']:.3f} s",
            f"{r['stage_sum_p50_s']['jev']:.3f} s",
        ]
        for r in data["routes"]
    ]
    assert _table(page, "gain") == [
        [
            RERANKER[g["key"]],
            pc(g["bm25"]),
            pc(g["grep"]),
            f"{signed(g['difference'])} pp",
        ]
        for g in data["route_gain"]
    ]
    latency = data["latency"]
    names = {"qwen06": "Qwen 0.6B", "qwen4b": "Qwen 4B", "jev": "Jev"}
    assert _table(page, "latency") == [
        [
            name,
            f"{latency['rerank_p50_s']['bm25'][key]:.3f} s",
            f"{latency['rerank_p50_s']['grep'][key]:.3f} s",
            f"{latency['stage_sum_p50_s']['bm25'][key]:.3f} s",
            f"{latency['stage_sum_p50_s']['grep'][key]:.3f} s",
        ]
        for key, name in names.items()
    ]
    cost = data["cost"]
    assert _table(page, "cost") == [
        [
            "Sonnet grep planning",
            f"{cost['planner']['attempts']} attempts, yielding "
            f"{cost['planner']['plans']} plans",
            f"${cost['planner']['cost_usd']:.6f}",
        ],
        [
            "BM25 top-100 → Jev",
            str(cost["bm25_jev"]["requests"]),
            f"${cost['bm25_jev']['cost_usd']:.6f}",
        ],
        [
            "Grep → Jev",
            str(cost["grep_jev"]["requests"]),
            f"${cost['grep_jev']['cost_usd']:.6f}",
        ],
    ]
    controls = data["controls"]
    limits = re.search(r'<table class="res limits">(.*?)</table>', page, re.S).group(1)
    settings = [_text(c) for c in re.findall(r'<td class="n">(.*?)</td>', limits)]
    assert settings == [
        f"at most {controls['candidate_cap']}",
        str(controls["jev_batch_size"]),
        str(controls["cutoff"]),
    ]


def test_the_text_states_the_record():
    data, text = _data(), _text(_page())
    routes = {r["key"]: r for r in data["routes"]}
    grep, bm25, dense, hybrid = (routes[k] for k in ("grep", "bm25", "dense", "hybrid"))
    pool, depth = data["grep"], {d["k"]: d for d in data["bm25_depth"]}
    paths, same = data["complete_paths"], data["same_pool_jev_minus_qwen4b"]
    gain = {g["key"]: g for g in data["route_gain"]}
    own, labels, latency, cost = (
        pool["jev_over_own_order"],
        data["labels"],
        data["latency"],
        data["cost"],
    )
    cov_vs_bm25 = grep["coverage"] - bm25["coverage"]
    cov_vs_hybrid = grep["coverage"] - hybrid["coverage"]
    below_hybrid = (
        1 - grep["stage_sum_p50_s"]["jev"] / hybrid["stage_sum_p50_s"]["qwen4b"]
    ) * 100
    phrases = [
        # The sample
        f"{data['sample']['issues']} issues, {data['sample']['repositories']} "
        "repositories, and five language groups",
        f"There are {data['sample']['target_blocks']} target code blocks.",
        # Dense and hybrid
        f"grep adds {cov_vs_bm25:.2f} percentage points of candidate coverage",
        f"the difference is only {cov_vs_hybrid:.2f} points",
        "grep → Jev exceeds dense → Qwen 4B by "
        f"{paths['grep_jev_minus_dense_qwen4b']['difference']:.2f} percentage points",
        f"interval of {span(paths['grep_jev_minus_dense_qwen4b'])}",
        "the point estimate is "
        f"{signed(paths['grep_jev_minus_hybrid_qwen4b']['difference'])} points, "
        f"but the interval is {span(paths['grep_jev_minus_hybrid_qwen4b'])}",
        f"Jev minus Qwen 4B is {signed(same['dense']['difference'])} points on dense "
        f"and {signed(same['hybrid']['difference'])} on hybrid",
        f"took only {dense['retrieval_p50_s'] * 1000:.0f} ms at p50",
        f"median stage sums, {grep['stage_sum_p50_s']['jev']:.3f} and "
        f"{dense['stage_sum_p50_s']['qwen4b']:.3f} seconds",
        f"{below_hybrid:.1f}% below hybrid → Qwen 4B's "
        f"{hybrid['stage_sum_p50_s']['qwen4b']:.3f} seconds",
        f"hybrid → Jev reached {pc(hybrid['recall5']['jev'])} Recall@5 at "
        f"{hybrid['stage_sum_p50_s']['jev']:.3f} seconds, versus grep → Jev's "
        f"{pc(grep['recall5']['jev'])} at {grep['stage_sum_p50_s']['jev']:.3f} seconds",
        f"${cost['per_100_issues_usd']['hybrid_jev']:.3f} versus "
        f"${cost['per_100_issues_usd']['grep_jev']:.3f} per 100 issues",
        f"a maximum of {data['embedding']['max_query_tokens']:,} tokens",
        "save their 18 ms warm lookup",
        # How deep BM25 goes
        f"The first 50 candidates contained {pc(depth[50]['coverage'])} of the target "
        f"blocks and the first 100 contained {pc(depth[100]['coverage'])}",
        f"It took 1,000 candidates to reach {pc(depth[1000]['coverage'])}",
        f"At K=100, {depth[100]['issues_without_target']} of the 100 issues still had "
        "no target block",
        f"It returned {pool['candidates']['mean']:.2f} candidates on average (median "
        f"{pool['candidates']['median']:.0f}, p95 {pool['candidates']['p95']:.0f}) and "
        f"still covered {pc(pool['coverage'])} of the target blocks",
        f"Qwen 4B took {latency['bm25_qwen4b_rerank_max_s']:.2f} seconds to rerank 100 "
        "BM25 candidates",
        # Grep
        f"It recovered {pool['issues_rescued_from_bm25']} issues that BM25 missed "
        "completely, while missing six that BM25 had found",
        "one issue had no candidates",
        f"The union reached {pc(data['union_top100_coverage'])} target-block coverage",
        # Route against reranker
        f"[{signed(gain['jev']['ci95'][0])}, {signed(gain['jev']['ci95'][1])}] "
        "percentage points",
        f"Jev exceeded 4B by {same['grep']['difference']:.2f} percentage points, with "
        f"an interval of {span(same['grep'])}",
        f"the difference was {same['bm25']['difference']:.2f} percentage points",
        # Grep's own order
        f"Jev's gain over grep's own order is {own['difference']:.2f} percentage "
        f"points, a {own['relative']:.1f}% relative improvement, with a 95% interval "
        f"of {span(own)}",
        f"Jev improved Recall@5 on {own['win']} issues, tied on {own['tie']}, and "
        "regressed on two",
        f"All {pool['pools_of_five_or_fewer']} issues with at most five raw candidates "
        "tied in this run",
        f"Jev scored the grep candidates in {latency['rerank_p50_s']['grep']['jev']:.3f} "
        f"seconds at p50, for ${cost['grep_jev']['cost_usd']:.3f}",
        f"took {latency['planning_p50_s']:.3f} seconds at p50 and cost "
        f"${cost['planner']['cost_usd']:.3f}",
        f"moved grep's own order by only {labels['shift']['none']:.2f} points but Jev "
        f"by {labels['shift']['jev']:.2f}",
        # Labels
        f"We relocated all {labels['blocks']} target symbols",
        f"{labels['changed_ranges']} line ranges changed across "
        f"{labels['changed_instances']} issues.",
        "Jev's advantage over 4B on grep candidates was "
        f"{signed(labels['published_grep_jev_minus_qwen4b']['difference'])} "
        "percentage points, with a 95% interval of "
        f"{span(labels['published_grep_jev_minus_qwen4b'])}",
        f"After alignment, it became "
        f"{signed(labels['aligned_grep_jev_minus_qwen4b']['difference'])}, with an "
        f"interval of {span(labels['aligned_grep_jev_minus_qwen4b'])}",
        # Latency and cost
        f"Jev's median fell from {latency['rerank_p50_s']['bm25']['jev']:.3f} to "
        f"{latency['rerank_p50_s']['grep']['jev']:.3f} seconds, and 4B's from "
        f"{latency['rerank_p50_s']['bm25']['qwen4b']:.3f} to "
        f"{latency['rerank_p50_s']['grep']['qwen4b']:.3f} seconds",
        f"Successful planning calls had a p50 of {latency['planning_p50_s']:.3f} seconds",
        f"took about {latency['grep_search_p50_ms']} milliseconds at p50",
        f"{cost['planner']['first_run_ok']} succeeded and "
        f"{cost['planner']['http_429']} returned HTTP 429",
        f"about ${cost['per_100_issues_usd']['grep_jev']:.3f} per 100 issues for grep → "
        f"Jev, versus ${cost['per_100_issues_usd']['bm25_jev']:.3f} for BM25 → Jev",
        f"had {cost['bm25_jev']['http_403']} and one HTTP 403 responses",
        # Reproduction
        f"Document encoding took {data['embedding']['document_encode_s']:.3f} seconds",
    ]
    for phrase in phrases:
        assert phrase in text, phrase
    assert pool["issues_bm25_found_grep_missed"] == 6
    assert own["loss"] == 2 and cost["grep_jev"]["http_403"] == 1
    assert pool["pools_of_five_or_fewer_tied"] == pool["pools_of_five_or_fewer"]
    assert data["embedding"]["truncated_chunk_occurrences"] == 20
    assert "Twenty occurrences of five long SymPy chunks" in text
    assert round(dense["retrieval_p50_s"] * 1000) == 18


def test_the_numbers_only_the_write_ups_hold_are_theirs():
    # These come from the experiment write-ups beside the results files, not
    # from the results themselves.
    text = _text(_page())
    candidates = (EXPERIMENTS / "jev_candidates.md").read_text(encoding="utf-8")
    dense = (EXPERIMENTS / "jev_dense.md").read_text(encoding="utf-8")
    for page_phrase, source, source_phrase in (
        ("issue with 14,854 characters", candidates, "14,854 issue characters"),
        ("For 13 of those 19 recovered issues", candidates, "For 13 of the 19 rescued"),
        ("contained an invalid NUL-matching regex", candidates, "invalid NUL-matching"),
        ("5,000 bootstrap samples", candidates, "5,000 paired repository-cluster"),
        ("All 20,000 new Qwen pairs", dense, "All 20,000 new pairs fit"),
        ("12,288-token limit", dense, "12,288-token input limit"),
        ("five long SymPy chunks", dense, "five unusually long SymPy chunks"),
        ("one 30-second timeout", dense, "timed out at 30 seconds"),
        ("native 8,192-token context", dense, "native context is 8,192 tokens"),
        ("rank constant 60", dense, "rank constant 60"),
        ("400 dense/hybrid observations", dense, "There are 400 new observations"),
    ):
        assert page_phrase in text, page_phrase
        assert source_phrase in " ".join(source.split()), source_phrase


def test_the_page_loads_its_own_assets_and_record():
    page, script = _page(), SCRIPT.read_text(encoding="utf-8")
    record = '"/' + DATA.relative_to(ROOT / "landing").as_posix() + '"'

    assert f"const SOURCE = {record};" in script
    assert f"<a href={record}>" in page
    for asset in (
        "/assets/blogs.css",
        "/assets/blogs/post.css",
        "/assets/blogs/jev-model-grep-reranking.css",
    ):
        assert '<link rel="stylesheet" href="' + asset + '">' in page
    assert page.index('src="/assets/blogs/post.js" defer') < page.index(
        'src="/assets/blogs/jev-model-grep-reranking.js" defer'
    )
    for path in re.findall(r'(?:src|href)="(/assets/[^"#?]+)"', page):
        assert (ROOT / "landing" / path.lstrip("/")).is_file(), path
    ids = set(re.findall(r'id="([^"]+)"', page))
    for target in re.findall(r'href="#([^"]+)"', page):
        assert target in ids, target
    drawn = re.findall(r'<figure class="fig" id="(\w+)" data-drawn', page)
    assert drawn == ["routes", "depth", "order"]
    assert "['routes', 'depth', 'order'].forEach" in script
