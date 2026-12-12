# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The CodeGraph architecture post states what its recorded results show.

The post draws its charts in the page from
``landing/assets/blogs/agent-ready-codegraph.json``. These tests keep that
record equal to what its builder reads from the result tables in ``docs/``,
keep every drawn number present in those tables, and keep every number the
page writes out equal to the record.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from scripts.build_codegraph_post_data import CORE, ROADMAP, build, render

PAGE = Path("landing/blogs/agent-ready-codegraph/index.html")
DATA = Path("landing/assets/blogs/agent-ready-codegraph.json")
SCRIPT = Path("landing/assets/blogs/agent-ready-codegraph.js")
MINUS = "−"


def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def _band(page: str) -> tuple[list[tuple[str, str]], str]:
    """The band's stats as (figure, label) pairs, and its note."""
    band = re.search(r'<section class="band".*?</section>', page, re.S)[0]
    stats = re.findall(r'<div class="stat"><b>(.*?)</b><span>(.*?)</span></div>', band)
    note = re.search(r'<p class="band-note">(.*?)</p>', band, re.S)[1]
    return [(_text(b), _text(span)) for b, span in stats], _text(note)


def _aria(page: str, svg_class: str) -> str:
    return html.unescape(
        re.search('<svg class="' + svg_class + '"[^>]*aria-label="([^"]+)"', page)[1]
    )


def _rows(page: str) -> list[list[str]]:
    """The body rows of the page's results table, one list of cells each."""
    body = re.search(r'<table class="res">.*?<tbody>(.*?)</tbody>', page, re.S)[1]
    return [
        [_text(cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", body, re.S)
    ]


def _change(value: float) -> float:
    return round(value * 100, 1)


def test_the_record_is_what_the_builder_reads_from_the_docs():
    assert DATA.read_text(encoding="utf-8") == render(build())


def test_every_drawn_number_is_in_a_result_table():
    core = CORE.read_text(encoding="utf-8")
    roadmap = ROADMAP.read_text(encoding="utf-8")
    data = _data()

    for w in data["clangd_gate"]["workloads"]:
        row = (
            f"| {w['name']} | {w['legacy_s']:.4f}s | {w['native_s']:.4f}s | "
            f"{w['improvement_pct']:.1f}% | {w['native_graphs']} |"
        )
        assert row in core, row
        assert f"{row} {w['result']} |" in roadmap, row
    for r in data["fact_batch_buffer"]["rows"]:
        sign = "+" if r["improvement_pct"] > 0 else ""
        row = (
            f"| {r['subject']}, {r['size']} | {r['consumer']} | "
            f"{r['legacy_s']:.4f}s | {r['buffer_s']:.4f}s | "
            f"{sign}{r['improvement_pct']:.1f}% | {r['result']} |"
        )
        assert row in roadmap, row
    for r in data["scip_fact_query"]["rows"]:
        row = (
            f"| {r['subject']}, {r['size']} | {r['parity_seeds']:,} | "
            f"{r['codegraph_s']:.4f}s | {r['fact_query_s']:.4f}s | "
            f"{r['index_build_s']:.4f}s | +{r['improvement_pct']:.1f}% |"
        )
        assert row in roadmap, row


def test_the_recorded_changes_follow_from_the_recorded_times():
    data = _data()
    for w in data["clangd_gate"]["workloads"]:
        change = (w["legacy_s"] - w["native_s"]) / w["legacy_s"]
        assert _change(change) == w["improvement_pct"], w["name"]
        assert w["native_graphs"] == 0 and w["result"] == "pass"
    for r in data["fact_batch_buffer"]["rows"]:
        change = (r["legacy_s"] - r["buffer_s"]) / r["legacy_s"]
        assert _change(change) == r["improvement_pct"], r
        assert r["improvement_pct"] < data["fact_batch_buffer"]["threshold_pct"]
    for r in data["scip_fact_query"]["rows"]:
        change = (r["codegraph_s"] - r["fact_query_s"]) / r["codegraph_s"]
        assert _change(change) == r["improvement_pct"], r
    reuse = data["fact_batch_reuse"]
    change = (reuse["clean_s"] - reuse["reuse_s"]) / reuse["clean_s"]
    assert _change(change) == reuse["improvement_pct"]
    assert reuse["reused"] == reuse["of"] == reuse["units"]
    assert reuse["republished"] == reuse["graphs"] == 0


def test_the_band_states_the_record():
    data = _data()
    (speed, speed_label), (graphs, graphs_label), (reuse_n, reuse_label) = _band(
        _page()
    )[0]
    note = _band(_page())[1]
    gate = data["clangd_gate"]
    symbol, reuse = gate["workloads"][0], data["fact_batch_reuse"]

    assert symbol["name"] == "symbol-only"
    assert speed == f"{MINUS}{symbol['improvement_pct']:.1f}%"
    assert speed_label.startswith("query-ready time for symbol lookups")
    assert speed_label.endswith(
        f"{symbol['legacy_s']:.4f} s to {symbol['native_s']:.4f} s"
    )
    assert {w["native_graphs"] for w in gate["workloads"]} == {int(graphs)} == {0}
    assert graphs_label.startswith("complete CodeGraphs built by the native path")
    assert reuse_n == f"{reuse['reused']}/{reuse['of']}"
    assert reuse_label.startswith("file units reused by an unchanged FactBatch")
    assert note.startswith(
        f"All three on {gate['subject']} and its {gate['shards']} existing"
    )
    assert reuse["subject"] == gate["subject"] and reuse["shards"] == gate["shards"]
    assert reuse["revision"] == gate["revision"]


def test_the_charts_say_what_they_draw():
    data, page = _data(), _page()
    gate = data["clangd_gate"]
    parts = [
        f"{w['name'].capitalize()}: {w['legacy_s']:.4f} s against "
        f"{w['native_s']:.4f} s, {w['improvement_pct']:.1f}% less."
        for w in gate["workloads"]
    ]
    assert _aria(page, "gate") == (
        f"Median query-ready time on {gate['subject']}, full graph against the "
        f"native path. {' '.join(parts)} The native path built 0 complete graphs "
        "in every workload."
    )

    buffer = data["fact_batch_buffer"]

    def signed(value: float) -> str:
        return f"{'+' if value > 0 else MINUS}{abs(value):.1f}%"

    parts = [
        f"{r['subject']}, {r['consumer']}: {r['legacy_s']:.4f} s to "
        f"{r['buffer_s']:.4f} s, {signed(r['improvement_pct'])}."
        for r in buffer["rows"]
    ]
    assert _aria(page, "buffer") == (
        "FactBatchBuffer against the legacy path on saved SCIP artifacts, change "
        "in median end-to-end time, against a "
        f"{buffer['threshold_pct']}% promotion gate. {' '.join(parts)} "
        "All four kept parity, and none cleared the gate."
    )


def test_the_text_states_the_record():
    data, text = _data(), _text(_page())
    gate = data["clangd_gate"]
    assert (
        f"on {gate['subject']}, over its {gate['shards']} shards "
        f"({gate['bytes']:,} bytes)" in text
    )
    assert (
        f"fmt 11.2.0 at commit {gate['revision']}, {gate['query_entries']} "
        "deterministic query entries, one query-only route, and three "
        "process-isolated measured rounds after warmup" in text
    )
    assert (gate["query_only_routes"], gate["measured_rounds"]) == (1, 3)
    mixed, symbol = gate["workloads"][-1], gate["workloads"][0]
    assert (
        f"from {mixed['improvement_pct']:.1f}% less time for the mixed workload "
        f"to {symbol['improvement_pct']:.1f}% less for symbol lookups" in text
    )

    python, rust = data["scip_fact_query"]["rows"]
    assert (
        f"cleared the {data['scip_fact_query']['threshold_pct']}% query-ready gate"
        in text
        and f"CodeNib Python moved from {python['codegraph_s']:.4f} s to "
        f"{python['fact_query_s']:.4f} s ({python['improvement_pct']:.1f}%), and "
        f"Ruff Rust from {rust['codegraph_s']:.4f} s to {rust['fact_query_s']:.4f} s "
        f"({rust['improvement_pct']:.1f}%)" in text
    )
    pairs = data["scip_fact_query"]["symbol_pairs"]
    assert f"plus {pairs} definition/reference symbol pairs" in text

    reuse = data["fact_batch_reuse"]
    assert (
        f"produced {reuse['units']} file units containing "
        f"{reuse['definitions']:,} definitions, {reuse['occurrences']:,} "
        f"occurrences, and {reuse['edges']:,} edges. An unchanged publication "
        f"reused all {reuse['units']} units, republished none" in text
    )
    assert _rows(_page()) == [
        ["Adapter + first publication", f"{reuse['clean_s']:.4f} s",
         f"0 / {reuse['units']}", str(reuse["units"])],
        ["No-upsert reuse publication", f"{reuse['reuse_s']:.4f} s",
         f"{reuse['reused']} / {reuse['of']}", str(reuse["republished"])],
    ]  # fmt: skip
    assert f"between these profiling arms is {reuse['improvement_pct']:.1f}%" in text

    buffer = data["fact_batch_buffer"]
    sizes = {r["subject"]: r["size"] for r in buffer["rows"]}
    assert (
        f"CodeNib Python was {sizes['CodeNib Python']} and Ruff Rust was "
        f"{sizes['Ruff Rust']}" in text
    )
    assert f"none of the paths cleared the {buffer['threshold_pct']}% gate" in text


def test_the_page_loads_its_own_assets_and_record():
    page, script = _page(), SCRIPT.read_text(encoding="utf-8")
    source = f"/{DATA.relative_to('landing').as_posix()}"
    quoted = '"' + source + '"'
    assert f"const SOURCE = {quoted};" in script
    assert f"<a href={quoted}>" in page
    for asset in ("/assets/blogs/post.css", "/assets/blogs/agent-ready-codegraph.css"):
        assert '<link rel="stylesheet" href="' + asset + '">' in page
    for asset in ("/assets/blogs/post.js", "/assets/blogs/agent-ready-codegraph.js"):
        assert '<script src="' + asset + '" defer></script>' in page
    for path in re.findall(r'(?:src|href)="(/assets/[^"#?]+)"', page):
        assert Path("landing" + path).is_file(), path
    ids = set(re.findall(r'id="([^"]+)"', page))
    for target in re.findall(r'href="#([^"]+)"', page):
        assert target in ids, target
    assert len(re.findall(r"<figure[^>]*data-drawn", page)) == 2
