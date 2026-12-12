# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The ContextBench post states what its recorded results show.

The post draws its figures in the page from
``landing/assets/blogs/contextbench-500-tasks.json``. These tests keep that
record equal to what the builder writes from the recorded results, trace every
number in it to one of those results, and keep every number the page writes
out equal to it.
"""

from __future__ import annotations

import ast
import csv
import html
import json
import math
import re
from pathlib import Path

from scripts.build_contextbench_post_data import (
    FINAL,
    HELDOUT,
    INDEPENDENT,
    INSIDE32,
    RENDER,
    ROWS500,
    SEARCH500,
    build,
    dumps,
)

PAGE = Path("landing/blogs/contextbench-500-tasks/index.html")
DATA = Path("landing/assets/blogs/contextbench-500-tasks.json")
SCRIPT = Path("landing/assets/blogs/contextbench-500-tasks.js")
STYLE = Path("landing/assets/blogs/contextbench-500-tasks.css")


def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


# Tags that end a block of text, a table cell, or a band number set apart.
BREAK = re.compile(
    r"</?(?:td|th|tr|p|div|li|h\d|section|figure|figcaption|table)\b[^>]*>"
    r"|</b>(?=<span>)"
)


def _text(fragment: str) -> str:
    spaced = BREAK.sub(" ", fragment)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", spaced)).split())


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _pts(value: float) -> str:
    return ("−" if value < 0 else "+") + f"{abs(value) * 100:.2f}"


def _usd(value: float) -> str:
    return f"${value:,.2f}"


def _interval(entry: dict) -> str:
    return f"[{_pts(entry['low'])}, {_pts(entry['high'])}]"


def _numbers(node) -> list[float]:
    """Every number in a recorded source, including numbers kept as strings."""
    if isinstance(node, dict):
        return [n for value in node.values() for n in _numbers(value)]
    if isinstance(node, (list, tuple)):
        return [n for value in node for n in _numbers(value)]
    if isinstance(node, bool):
        return []
    if isinstance(node, (int, float)):
        return [float(node)]
    if isinstance(node, str) and re.fullmatch(r"-?\d+(\.\d+)?", node):
        return [float(node)]
    return []


def _leaves(node, path: str = "") -> list[tuple[str, float]]:
    if isinstance(node, dict):
        return [leaf for k, v in node.items() for leaf in _leaves(v, f"{path}.{k}")]
    if isinstance(node, list):
        return [leaf for i, v in enumerate(node) for leaf in _leaves(v, f"{path}[{i}]")]
    if isinstance(node, (int, float)) and not isinstance(node, bool):
        return [(path, float(node))]
    return []


def _render_constants() -> list[float]:
    """The outcomes and usage the figure script copied from ``RESULTS.md``."""
    found = []
    for node in ast.parse(RENDER.read_text(encoding="utf-8")).body:
        if not isinstance(node, ast.Assign):
            continue
        names = {
            n.id for t in node.targets for n in ast.walk(t) if isinstance(n, ast.Name)
        }
        if names & {"TASK_SOURCES", "ALL_RESOLVED"}:
            found += _numbers(ast.literal_eval(node.value))
    assert len(found) == 15
    return found


def _inside32() -> dict[str, float]:
    with INSIDE32.open(encoding="utf-8", newline="") as handle:
        ids = {row["instance_id"] for row in csv.DictReader(handle)}
    recall: dict[str, list[float]] = {}
    with ROWS500.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row["instance_id"] in ids:
                recall.setdefault(row["arm"], []).append(float(row["line_recall"]))
    return {arm: sum(values) / len(values) for arm, values in recall.items()}


def test_the_record_is_what_the_builder_writes():
    assert DATA.read_text(encoding="utf-8") == dumps(build())


def test_every_number_in_the_record_traces_to_a_recorded_result():
    data = _data()
    recorded = [
        n
        for source in (FINAL, SEARCH500, HELDOUT, INDEPENDENT)
        for n in _numbers(json.loads(source.read_text(encoding="utf-8")))
    ] + _render_constants()
    usage = data["submitted"]["usage"]
    inside = _inside32()
    derived = {
        ".submitted.usage.repair": usage["total"] - usage["search"],
        ".heldout.unavailable": len(
            json.loads(HELDOUT.read_text(encoding="utf-8"))[
                "unavailable_tasks_retained_as_zero"
            ]
        ),
        ".inside500_32.pair": inside["haiku_scout_pair"],
        ".inside500_32.opus": inside["frozen_opus_native"],
        ".inside500_32.tasks": 32,
    }
    leaves = _leaves(data)
    assert len(leaves) > 60
    for path, value in leaves:
        if path in derived:
            assert math.isclose(value, derived[path], rel_tol=1e-12), path
        else:
            assert any(math.isclose(value, n, rel_tol=1e-12) for n in recorded), path


def test_the_figure_constants_agree_with_the_summaries():
    data = _data()
    final = json.loads(FINAL.read_text(encoding="utf-8"))
    search = json.loads(SEARCH500.read_text(encoding="utf-8"))
    submitted = data["submitted"]

    # The search stage is the same run in both summaries.
    assert final["same500_search_reference_macro"]["line"] == {
        **search["candidate_macro"]["line"],
        "f1": final["same500_search_reference_macro"]["line"]["f1"],
    }
    assert final["search_sessions"] == search["actual_worker_sessions"]
    # Sources add up to the run, and are drawn sorted by Pass@1.
    sources = submitted["sources"]
    assert sum(s["tasks"] for s in sources) == submitted["tasks"]
    assert sum(s["resolved"] for s in sources) == submitted["resolved"]
    rates = [s["resolved"] / s["tasks"] for s in sources]
    assert rates == sorted(rates, reverse=True)
    # The lowest resolution rate also cost the most per task.
    assert sources[-1]["usage_per_task"] == max(s["usage_per_task"] for s in sources)
    # The per-task usage the figure script copied is the summary's, rounded.
    assert (
        round(final["modeled_usage_per_case_usd"], 4) == submitted["usage"]["per_task"]
    )
    assert submitted["resolved"] / submitted["tasks"] == submitted["pass_at_1"]


def test_the_band_states_the_record():
    data, page = _data(), _page()
    s, h = data["submitted"], data["heldout"]
    band = _text(re.search(r'<section class="band".*?</section>', page, re.S).group())
    pair = next(x for x in h["searches"] if x["key"] == "haiku_scout_pair")
    opus = next(x for x in h["searches"] if x["key"] == "opus_native")
    share = pair["usage"] / opus["usage"]

    assert f"{_pct(s['search']['recall'])} line recall from search alone" in band
    assert f"before repair, on {s['tasks']} tasks" in band
    assert f"{s['resolved']} of {s['tasks']} tasks resolved" in band
    assert f"{_pct(s['pass_at_1'])} Pass@1" in band
    assert (
        f"{_pct(pair['line']['recall'])} line recall on {h['tasks']} held-out" in band
    )
    assert (
        f"against {_pct(opus['line']['recall'])} for Opus at {share * 100:.1f}% "
        "of its search usage"
    ) in band
    # Both facts the post states: the rank, and that the 500 are not held out.
    assert (
        f"#1 in line recall ({_pct(s['final']['recall'])}) and Pass@1 "
        f"({_pct(s['pass_at_1'])}) among Agent systems"
    ) in band
    assert data["leaderboard"]["date"] == "2026-10-23 UTC"
    assert "as of October 23, 2026 (UTC)" in band
    assert "We developed it on about 105 of the 500 tasks" in band
    assert "the 500-task score is not a held-out result" in band
    assert "only used by the scorer" not in _text(page)


def test_the_text_states_the_500_tasks():
    data, text = _data(), _text(_page())
    s = data["submitted"]
    u = s["usage"]

    assert f"about ${u['search'] / s['tasks']:.4f} per task" in text
    assert f"resolved {s['resolved']} of {s['tasks']} tasks" in text
    for stage, name in (("search", "Search pair, before repair"),
                        ("final", "Final selected context")):  # fmt: skip
        line = s[stage]
        assert (
            f"{name} {_pct(line['recall'])} {_pct(line['precision'])} "
            f"{_pct(line['f1'])}"
        ) in text
    gain = s["final"]["recall"] - s["search"]["recall"]
    assert f"increases recall by {gain * 100:.2f} percentage points" in text
    assert (
        f"search-only line precision is {_pct(s['search']['precision'])} "
        f"and F1 is {_pct(s['search']['f1'])}"
    ) in text
    assert f"All {s['tasks'] - s['resolved']} unresolved attempts" in text
    assert f"overall resolution rate is {_pct(s['pass_at_1'])}" in text
    by_name = {x["name"]: x for x in s["sources"]}
    for name in ("SWE-Bench-Verified", "SWE-Bench-Pro"):
        x = by_name[name]
        assert f"{x['resolved']} of {x['tasks']} {name} tasks" in text
    worst = s["sources"][-1]
    assert (
        f"{worst['name']} resolved {_pct(worst['resolved'] / worst['tasks'])} of "
        f"attempts at {_usd(worst['usage_per_task'])} per task"
    ) in text
    assert f"Final line recall is high at {_pct(s['final']['recall'])}" in text
    assert f"line precision is {_pct(s['final']['precision'])}" in text
    assert f"F1 remains {_pct(s['final']['f1'])}" in text
    # Cost.
    assert f"totals {_usd(u['total'])}, or ${u['per_task']:.4f} per task" in text
    assert f"account for {_usd(u['search'])} across the run" in text
    assert (
        f"repair accounts for {_usd(u['repair'])}, or "
        f"{u['repair'] / u['total'] * 100:.2f}% of recorded model usage"
    ) in text
    # The 32 tasks inside the 500 not used in development.
    assert f"the pair reached {_pct(data['inside500_32']['pair'])} in this run" in text
    assert data["runtime"] == {"navigation_tokens": 2048, "max_turns": 20}
    assert "At most 2,048 tokens of this navigation" in text
    assert "with up to 20 worker turns" in text


def test_the_text_states_the_held_out_and_32_task_checks():
    data, text = _data(), _text(_page())
    h, study = data["heldout"], data["study32"]
    searches = {x["key"]: x for x in h["searches"]}
    pair, opus = searches["haiku_scout_pair"], searches["opus_native"]
    vs_opus, vs_haiku = h["pair_minus_opus"], h["pair_minus_haiku"]

    assert f"all {h['searches_sealed']:,} searches were sealed" in text
    assert h["searches_sealed"] == 3 * (h["ran"])
    assert (
        f"The pair’s recall is {vs_opus['recall']['value'] * 100:.2f} points above "
        f"Opus, with a 95% repository-cluster interval of "
        f"{_interval(vs_opus['recall'])}, at "
        f"{pair['usage'] / opus['usage'] * 100:.1f}% of Opus’s recorded search usage"
    ) in text
    assert (
        f"It is {vs_haiku['recall']['value'] * 100:.2f} points above one Haiku search "
        f"{_interval(vs_haiku['recall'])}"
    ) in text
    assert vs_opus["recall"]["low"] < 0 < vs_opus["recall"]["high"]
    assert "Because the interval crosses zero, this run does not show" in text
    margin500 = data["submitted"]["pair_minus_opus_recall"]["value"]
    assert f"smaller than the {_pts(margin500)} points on the 500 tasks" in text
    assert (
        f"The scout adds about {h['scout_added_lines_per_task']:.0f} selected lines "
        f"per task, and only about {h['scout_added_precision'] * 100:.0f}% of them "
        f"are annotated, against {h['first_search_precision'] * 100:.0f}% for the "
        "first search"
    ) in text
    f1 = vs_opus["f1"]
    assert (
        f"Line F1 is {abs(f1['value']) * 100:.2f} points below Opus {_interval(f1)}"
    ) in text
    opus500 = data["submitted"]["opus_search_line_recall"]
    assert (
        f"Opus included ({_pct(opus500)} on the 500, "
        f"{_pct(opus['line']['recall'])} here)"
    ) in text
    assert h["unavailable"] == 4 and h["tasks"] - h["ran"] == 4
    assert "Four tasks could not run" in text
    # The 32-task study outside the 500.
    s32 = {x["key"]: x["recall"] for x in study["searches"]}
    assert (
        f"one Haiku worker reached {_pct(s32['haiku_native'])} line recall, two "
        f"independent searches reached {_pct(s32['haiku_repeat_pair'])}, and the "
        f"complementary pair reached {_pct(s32['haiku_scout_pair'])}"
    ) in text
    gain = study["pair_minus_repeat"]
    assert (
        f"advantage over a plain repeat was {_pts(gain['value'])} points, with a 95% "
        f"repository-cluster interval of {_interval(gain)}"
    ) in text
    assert (
        f"the pair reached {_pct(s32['haiku_scout_pair'])} line recall, against "
        f"{_pct(s32['opus_native'])} for native Opus and "
        f"{_pct(s32['haiku_native'])} for one Haiku worker"
    ) in text


def test_the_figures_say_their_point_with_the_record_values():
    data, page = _data(), _page()
    s, h = data["submitted"], data["heldout"]
    u = s["usage"]
    labels = re.findall(r'<svg class="(\w+)" role="img" aria-label="([^"]+)"', page)
    labels = dict(labels)
    assert set(labels) == {"stages", "sources", "searches", "diffs"}

    assert (
        f"found {_pct(s['search']['recall'])} of the annotated lines for "
        f"{_usd(u['search'])} of model usage, {u['search'] / u['total'] * 100:.2f}% "
        f"of the {_usd(u['total'])} total"
    ) in labels["stages"]
    gain = s["final"]["recall"] - s["search"]["recall"]
    assert (
        f"added {gain * 100:.2f} points of line recall, to {_pct(s['final']['recall'])}, "
        f"for {_usd(u['repair'])}, {u['repair'] / u['total'] * 100:.2f}% of the total, "
        f"and resolved {s['resolved']} of {s['tasks']} tasks"
    ) in labels["stages"]

    parts = [
        f"{x['name']} {x['resolved']} of {x['tasks']}"
        f"{' resolved' if i == 0 else ''}, {_pct(x['resolved'] / x['tasks'])}, "
        f"{_usd(x['usage_per_task'])}{' per task' if i == 0 else ''}"
        for i, x in enumerate(s["sources"])
    ]
    assert "; ".join(parts) in labels["sources"]
    assert (
        f"All {s['tasks']} tasks: {s['resolved']} resolved, {_pct(s['pass_at_1'])}, "
        f"{_usd(u['per_task'])} per task"
    ) in labels["sources"]

    names = {"haiku_native": "one Haiku search", "haiku_scout_pair":
             "the CodeNib Haiku pair", "opus_native": "Opus search"}  # fmt: skip
    for x in h["searches"]:
        assert (
            f"{names[x['key']]} {_pct(x['line']['recall'])} for {_usd(x['usage'])}"
        ) in labels["searches"]
    for metric, word in (("precision", "Line precision"), ("f1", "line F1")):
        values = [_pct(x["line"][metric]) for x in h["searches"]]
        assert f"{word}: {values[0]}, {values[1]} and {values[2]}" in (
            labels["searches"]
        )
    for name, entry in (("Opus search", h["pair_minus_opus"]["recall"]),
                        ("one Haiku search", h["pair_minus_haiku"]["recall"])):  # fmt: skip
        assert (
            f"The pair minus {name}: {_pts(entry['value'])} points, interval "
            f"{_pts(entry['low'])} to {_pts(entry['high'])}"
        ) in labels["diffs"]
    assert "which crosses zero" in labels["diffs"]


def _quoted(value: str) -> str:
    return '"' + value + '"'


def test_the_page_loads_its_own_assets_and_record():
    page, code = _page(), SCRIPT.read_text(encoding="utf-8")
    record = "/" + DATA.relative_to("landing").as_posix()
    script = "/" + SCRIPT.relative_to("landing").as_posix()
    style = "/" + STYLE.relative_to("landing").as_posix()
    assert "const SOURCE = " + _quoted(record) + ";" in code
    assert "href=" + _quoted(record) in page
    for asset in ("/assets/blogs/post.css", "/assets/blogs/post.js", script, style):
        assert _quoted(asset) in page, asset
    post_js = page.index("src=" + _quoted("/assets/blogs/post.js"))
    assert post_js < page.index("src=" + _quoted(script))
    for path in re.findall(r'(?:src|href)="(/assets/[^"#?]+)"', page):
        assert Path("landing" + path).is_file(), path
    ids = set(re.findall(r'id="([^"]+)"', page))
    for target in re.findall(r'href="#([^"]+)"', page):
        assert target in ids, target
    assert page.count("data-drawn") == 3
    assert 'content="2026-12-12T12:00:00Z"' in page
    assert '"dateModified": "2026-12-12T12:00:00Z"' in page
