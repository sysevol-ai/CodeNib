# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The always-on agent post states what its record shows.

The post draws its figures in the page from
``landing/assets/blogs/what-memory-buys-an-always-on-agent.json``, which
``scripts/build_agent_memory_post_data.py`` writes from the published replay
rows and summary. These tests keep that record equal to its sources, and every
number the page writes out equal to the record.
"""

from __future__ import annotations

import csv
import html
import json
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from scripts.build_agent_memory_post_data import ROWS, SUMMARY, build, read_rows

SLUG = "what-memory-buys-an-always-on-agent"
PAGE = Path(f"landing/blogs/{SLUG}/index.html")
DATA = Path(f"landing/assets/blogs/{SLUG}.json")
SCRIPT = Path(f"landing/assets/blogs/{SLUG}.js")
POINTS = Path("docs/assets/threads_agent_review_points.csv")
FIRST_LOOK = Path("docs/assets/threads_agent_first_look.csv")
KIND_NAMES = {"idiom": "Idiom", "design": "Design", "test": "Tests",
              "question": "Question", "bug": "Bug"}  # fmt: skip


def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def _two(value: float) -> str:
    """Two decimals, half up: the record keeps three, so 0.475 is 0.48."""
    return str(Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def _pct(value: float) -> int:
    return int(Decimal(str(value * 100)).quantize(Decimal("1"), ROUND_HALF_UP))


def _signed(value: float) -> str:
    return f"{value:+}".replace("-", "−")


def _label(page: str, svg_class: str) -> str:
    opening = '<svg class="' + svg_class + '" role="img" aria-label="'
    match = re.search(re.escape(opening) + '([^"]+)"', page)
    assert match, svg_class
    return html.unescape(match.group(1))


def _measures(data: dict) -> dict:
    return {m["key"]: m for m in data["results"]["measures"]}


def _short(repo: str) -> str:
    return repo.split("/")[1]


def _read_by_code(repo: dict) -> float:
    return 1 - repo["passes_with_news_for_the_agent"] / repo["passes_with_a_change"]


def test_the_record_is_what_the_builder_writes():
    written = json.dumps(build(SUMMARY, ROWS), ensure_ascii=False, indent=1) + "\n"
    assert DATA.read_text(encoding="utf-8") == written


def test_the_rows_add_up_to_the_summary():
    summary = json.loads(SUMMARY.read_text(encoding="utf-8"))
    pooled = summary["codenib_vs_stateless_five_repositories"]
    rows = [
        r
        for r in read_rows(ROWS)
        if r["study"] in ("ruff-october", "four-repositories")
    ]
    for key in ("cost_usd", "drafts", "raised_first"):
        for arm in ("codenib", "stateless"):
            runs: dict[tuple, list] = {}
            for r in rows:
                if r["arm"] == arm:
                    runs.setdefault((r["repo"], r["pull"]), []).append(r[key])
            total = sum(sum(v) / len(v) for v in runs.values())
            assert round(total, 3) == pooled[key][arm], (key, arm)
            assert len(runs) == pooled["pull_requests"]

    with POINTS.open(newline="", encoding="utf-8") as handle:
        points = list(csv.DictReader(handle))
    kinds = summary["reviewer_points_by_kind"]
    assert len(points) == kinds["points"]
    for kind, counts in kinds["kinds"].items():
        mine = [p for p in points if p["kind"] == kind]
        assert len(mine) == counts["points"]
        assert sum(int(p["raised_first_codenib"]) for p in mine) == counts["codenib"]
        assert (
            sum(int(p["raised_first_stateless"]) for p in mine) == counts["stateless"]
        )

    with FIRST_LOOK.open(newline="", encoding="utf-8") as handle:
        looks = [r for r in csv.DictReader(handle) if r["point"]]
    sampling = summary["first_look_sampling"]
    assert len(looks) == sampling["reviewer_points"]
    assert sum(int(r["merged_of_1_to_3"]) for r in looks) == (
        sampling["raised_by_their_merge"]
    )
    union = sum(any(int(r[f"review_{i}"]) for i in (1, 2, 3)) for r in looks)
    assert union == sampling["raised_by_the_union_of_reviews_1_to_3"]
    one = sum(int(r[f"review_{i}"]) for r in looks for i in range(1, 5)) / 4
    assert one == sampling["raised_by_any_of_k_reviews"]["1"]


def test_the_band_and_the_deck_state_the_three_ratios():
    data, page = _data(), _page()
    m = _measures(data)
    band = re.search(r'<section class="band".*?</section>', page, re.S).group(0)
    stats = [
        f"{_text(value)} {_text(say)}"
        for value, say in re.findall(
            r'<div class="stat"><b>(.*?)</b><span>(.*?)</span></div>', band
        )
    ]
    cost, drafts, points = m["cost_usd"], m["drafts"], m["raised_first"]
    assert stats == [
        f"{_two(cost['ratio'])}× the cost, ${cost['codenib']:.2f} against "
        f"${cost['stateless']:.2f}",
        f"{_two(drafts['ratio'])}× the drafts filed, {drafts['codenib']:.0f} against "
        f"{drafts['stateless']:.0f}",
        f"{_two(points['ratio'])}× the reviewer points raised first, "
        f"{points['codenib']:g} against {points['stateless']:g}",
    ]
    assert f"over {data['results']['pull_requests']} merged pull requests" in band
    assert points["ratio"] < 1 and "The third is a loss" in band

    deck = _text(re.search(r'<p class="deck">(.*?)</p>', page, re.S).group(1))
    assert f"cut its drafts by {100 - _pct(drafts['ratio'])}%" in deck
    assert f"raised {100 - _pct(points['ratio'])}% fewer" in deck
    assert (
        f"We replayed {data['results']['pull_requests']} merged pull requests" in deck
    )

    text = _text(page)
    assert (
        f"it cost {_two(cost['ratio'])}× as much and filed {_two(drafts['ratio'])}× "
        f"as many drafts. It raised {_two(points['ratio'])}× as many"
    ) in text


def test_the_results_figure_and_text_state_the_totals():
    data, page = _data(), _page()
    m, n = _measures(data), data["results"]["pull_requests"]
    cost, drafts, points = m["cost_usd"], m["drafts"], m["raised_first"]
    label = _label(page, "ratios")
    for key, unit in (("cost_usd", "as much"), ("drafts", "as many")):
        lo, hi = m[key]["ratio_ci95"]
        assert f"{_two(m[key]['ratio'])} times {unit}" in label
        assert f"{_two(lo)} to {_two(hi)}" in label
    lo, hi = points["ratio_ci95"]
    assert (
        f"{_two(points['ratio'])} times as many, interval {_two(lo)} to {_two(hi)}"
        in (label)
    )
    assert f"${cost['codenib']:.2f} against ${cost['stateless']:.2f}" in label
    assert f"{drafts['codenib']:.0f} drafts against {drafts['stateless']:.0f}" in label
    assert f"{points['codenib']:g} reviewer points" in label
    assert f"{100 - _pct(points['ratio'])}% fewer points raised first" in label

    text = _text(page)
    assert (
        f"the {n} pull requests cost ${cost['codenib']:.2f} against "
        f"${cost['stateless']:.2f}, about {_pct(cost['codenib'] / n)} cents per pull "
        f"request over its whole life against {_pct(cost['stateless'] / n)}"
    ) in text
    assert (
        f"filed {drafts['codenib']:.0f} drafts against {drafts['stateless']:.0f}"
    ) in text


def test_the_text_states_the_drafts_in_ruff():
    many = _data()["many_drafts"]
    assert many["codenib"] == 1
    assert (
        f"{many['stateless']} of the {many['pull_requests']} pull requests got three "
        "or more drafts from the stateless agent, and one got that many"
    ) in _text(_page())


def test_the_wake_figure_and_text_state_the_passes():
    data, page = _data(), _page()
    w = data["wakes"]
    changed, news = w["passes_with_a_change"], w["passes_with_news_for_the_agent"]
    share = _pct(1 - news / changed)
    assert share == _pct(w["share_read_without_a_run"])
    repos = w["repositories"]
    assert [_read_by_code(r) for r in repos] == sorted(
        (_read_by_code(r) for r in repos), reverse=True
    )
    assert sum(r["pull_requests"] for r in repos) == w["pull_requests"]

    label = _label(page, "wakes")
    assert f"Of {changed} passes in which something changed, {news} had news" in label
    assert f"The other {changed - news}, {share}%, were read by code alone" in label
    shares = [f"{_pct(_read_by_code(r))}% in {_short(r['repo'])}" for r in repos]
    assert ", ".join(shares[:-1]) + " and " + shares[-1] in label

    text = _text(page)
    most, least = repos[0], repos[-1]
    ruff = next(r for r in repos if r["repo"] == "astral-sh/ruff")
    assert f"Across all five repositories, {share}% of the passes" in text
    assert (
        f"ranged from {_pct(_read_by_code(least))}% in {_short(least['repo'])} to "
        f"{_pct(_read_by_code(most))}% in {_short(most['repo'])}, and was "
        f"{_pct(_read_by_code(ruff))}% in ruff"
    ) in text
    assert round(share / 10) == 4 and "Four passes in ten had nothing" in text
    naive = data["naive_ruff_october"]
    assert (
        f"cost {_two(naive['cost_ratio'])}× as much as that one, and filed "
        f"{_two(naive['drafts_ratio'])}× as many drafts"
    ) in text


def test_the_text_and_table_state_what_memory_costs():
    data, page = _data(), _page()
    points = _measures(data)["raised_first"]
    drafts = _measures(data)["drafts"]
    lo, hi = points["ratio_ci95"]
    text = _text(page)
    assert (
        f"raised {points['codenib']:g} of the reviewers' points first, against "
        f"{points['stateless']:g} for the stateless agent: {_two(points['ratio'])}×, "
        f"with a 95% interval of {_two(lo)} to {_two(hi)}"
    ) in text
    assert (
        f"each CodeNib draft carried {_two(points['codenib'] / drafts['codenib'])} of "
        f"a reviewer's points, each stateless draft "
        f"{_two(points['stateless'] / drafts['stateless'])}"
    ) in text

    # "Most of it is in pandas"
    gaps = {
        r["repo"]: r["stateless"] - r["codenib"]
        for r in data["raised_first_by_repository"]
    }
    assert gaps["pandas-dev/pandas"] > sum(gaps.values()) / 2
    assert "Most of it is in pandas" in text

    kinds = data["reviewer_points_by_kind"]
    assert f"The {kinds['points']} reviewer points, by kind" in page
    table = re.search(r'<table class="res kinds">.*?<tbody>(.*?)</tbody>', page, re.S)
    rows = [
        re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table.group(1), re.S)
    ]
    assert [
        (r[0].split("<small>")[0], int(r[1]), int(r[2]), int(r[3])) for r in rows
    ] == [
        (KIND_NAMES[k["kind"]], k["points"], k["codenib"], k["stateless"])
        for k in kinds["kinds"]
    ]
    judgment = sum(k["points"] for k in kinds["kinds"] if k["kind"] in KIND_NAMES)
    design_idiom = sum(
        k["points"] for k in kinds["kinds"] if k["kind"] in ("design", "idiom")
    )
    assert judgment == kinds["points"]
    assert round(design_idiom / kinds["points"], 1) == 0.6
    assert "Six in ten points are about design and idiom" in text


def test_the_text_states_the_fixes_that_did_not_help():
    data, text = _data(), _text(_page())
    twice = data["same_arm_twice"]
    four, ruff = twice["four-repositories"], twice["ruff-november"]
    assert (
        f"raised {four['raised_first'][0]} points the first time and "
        f"{four['raised_first'][1]} the second"
    ) in text
    assert (
        f"it raised {ruff['raised_first'][0]} and then {ruff['raised_first'][1]}"
    ) in text

    rule = data["new_commit_rule_ruff_november"]
    assert (
        f"On the {rule['pull_requests']} November ruff pull requests, which we had "
        f"not used before, it cost {_pct(rule['cost_usd']['ratio'] - 1)}% more and "
        f"filed {rule['drafts']['codenib-commits']:.0f} drafts against "
        f"{rule['drafts']['codenib']:.0f}. It raised "
        f"{rule['raised_first']['codenib-commits']:.0f} points first against "
        f"{rule['raised_first']['codenib']:.0f}"
    ) in text
    assert (f"also raised {ruff['raised_first'][1]} on its second run") in text

    broad = data["broader_instructions_four_repositories"]["raised_first"]
    lo, hi = broad["difference_ci95"]
    assert (
        f"it raised {broad['difference']} points more, with an interval of "
        f"{_signed(lo)} to {_signed(hi)}, at the same cost"
    ) in text
    cost = data["broader_instructions_four_repositories"]["cost_usd"]
    assert cost["ratio"] == 1.0


def test_the_sampling_figure_and_text_state_the_reviews():
    data, page = _data(), _page()
    s = data["first_look_sampling"]
    k = s["raised_by_any_of_k_reviews"]
    lo, hi = s["merge_minus_one_review_ci95"]
    merged, union = (
        s["raised_by_their_merge"],
        s["raised_by_the_union_of_reviews_1_to_3"],
    )
    text = _text(page)
    assert (
        f"On {s['pull_requests']} pull requests none of the earlier replays had used"
    ) in text
    assert (
        f"One review raised {k['1']} of {s['reviewer_points']} reviewer points on "
        f"average, any of two {k['2']:.1f}, any of four {k['4']:.1f}"
    ) in text
    assert f"raised {merged} points, of the {union} the three found between them" in (
        text
    )
    assert (
        f"That is {s['merge_minus_one_review']} points more than one review, with an "
        f"interval of {_signed(lo)} to {_signed(hi)}"
    ) in text
    assert s["merge_minus_one_review"] == merged - k["1"]

    label = _label(page, "samples")
    assert (
        f"On {s['pull_requests']} pull requests with {s['reviewer_points']} reviewer "
        f"points, one first-look review raised {k['1']} of them"
    ) in label
    assert (
        f"Any of two reviews raised {k['2']:.1f}, any of three {k['3']:.1f} and any "
        f"of four {k['4']:.1f}"
    ) in label
    assert (
        f"raised {merged} of the {union} they found between them: "
        f"{s['merge_minus_one_review']} more than one review, with a 95% interval of "
        f"{_signed(lo)} to {_signed(hi)}"
    ) in label
    assert f"{s['pull_requests']} pull requests · {s['reviewer_points']} points" in page


def test_the_page_loads_its_own_assets_and_record():
    page, script = _page(), SCRIPT.read_text(encoding="utf-8")
    assert f'const SOURCE = "/{DATA.relative_to("landing").as_posix()}";' in script
    for href in (
        "/assets/blogs.css",
        "/assets/blogs/post.css",
        f"/assets/blogs/{SLUG}.css",
    ):
        link = '<link rel="stylesheet" href="' + href + '">'
        assert link in page
    assert (
        '<script src="/assets/blogs/post.js" defer></script>\n'
        f'  <script src="/assets/blogs/{SLUG}.js" defer></script>'
    ) in page
    assert f'<a href="/{DATA.relative_to("landing").as_posix()}">' in page
    for path in re.findall(r'(?:src|href)="(/assets/[^"#?]+)"', page):
        assert Path("landing" + path).is_file(), path
    ids = set(re.findall(r'id="([^"]+)"', page))
    for target in re.findall(r'href="#([^"]+)"', page):
        assert target in ids, target
    figures = re.findall(r"<figure [^>]*data-drawn[^>]*>.*?</figure>", page, re.S)
    assert len(figures) == 3
    for figure in figures:
        assert re.search(r'<svg class="\w+" role="img" aria-label="[^"]{80,}"', figure)
