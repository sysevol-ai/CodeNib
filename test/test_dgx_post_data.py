# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The DGX Spark post states what its sources record.

The post draws its figures in the page from
``landing/assets/blogs/local-code-intelligence-dgx-spark.json``, which
``scripts/build_dgx_post_data.py`` reads from the acceptance smoke note and the
DGX Spark reference deployment. These tests keep that record equal to what the
builder reads, every drawn number written in a source, and every number the
page writes out equal to the record.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from scripts.build_dgx_post_data import DEPLOYMENT, SMOKE, build

SLUG = "local-code-intelligence-dgx-spark"
PAGE = Path(f"landing/blogs/{SLUG}/index.html")
DATA = Path(f"landing/assets/blogs/{SLUG}.json")
SCRIPT = Path(f"landing/assets/blogs/{SLUG}.js")
SHORT = {
    "Python LRU cache": "the LRU cache",
    "Git three-way merge": "the merge",
    "Integer sequence": "the sequence",
}


def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def _label(page: str, svg_class: str) -> str:
    start = '<svg class="' + svg_class + '" role="img" aria-label="'
    return re.search(re.escape(start) + r'([^"]+)"', page)[1]


def _rounds_to(stated: float, low: float, high: float, digits: int) -> bool:
    """A value written to ``digits`` places can be one in ``[low, high]``."""
    half = 0.5 * 10**-digits
    return stated - half <= high and low <= stated + half


def _ratio(top: float, bottom: float, bottom_digits: int) -> tuple[float, float]:
    """The range of ``top / bottom``, ``top`` written to two places."""
    up, down = 0.005, 0.5 * 10**-bottom_digits
    return (top - up) / (bottom + down), (top + up) / (bottom - down)


def test_the_record_is_what_the_builder_reads_from_the_sources():
    built = build()
    assert _data() == built
    assert DATA.read_text(encoding="utf-8") == (
        json.dumps(built, ensure_ascii=False, indent=1) + "\n"
    )


def test_every_drawn_number_is_written_in_a_source():
    smoke = SMOKE.read_text(encoding="utf-8")
    deployment = DEPLOYMENT.read_text(encoding="utf-8")
    smoke_prose = " ".join(smoke.split())
    waits, decode = _data()["waits"], _data()["decode"]

    page = waits["page"]
    first = f"{page['first_lo_ms']:g}-{page['first_hi_ms']:g}ms cold"
    assert f"{first} and about {page['warm_ms']:g}ms warm" in smoke_prose
    dense = waits["dense"]
    assert f"Dense queries took {dense['lo_ms']:g}-{dense['hi_ms']:g}ms" in smoke_prose
    assert f"all {waits['repositories']} repositories" in smoke_prose
    for load in waits["view_load"]:
        assert f"| {load['repo']} | {load['s']:.2f}s |" in smoke
    ask = waits["ask"]
    assert f"| {ask['lo']:.2f}-{ask['hi']:.2f}s; p50 {ask['p50']:.2f}s |" in smoke
    for case, seconds in ask["cases"].items():
        assert f"{seconds:.2f}s ({case})" in smoke_prose

    for p in decode["prompts"]:
        assert (
            f"| {p['prompt']} | {p['a3b_tok_s']:.2f} tok/s | "
            f"{p['dflash2_tok_s']:.2f} tok/s | {p['a3b_total_s']:.2f} s | "
            f"{p['dflash2_total_s']:.2f} s |"
        ) in deployment
    assert f"at about {decode['ordinary_qwen38_tok_s']} tok/s" in " ".join(
        deployment.split()
    )


def test_the_stated_ratios_follow_from_the_decode_table():
    decode = _data()["decode"]
    prompts, stated = decode["prompts"], decode["stated"]

    def check(name: str, pairs: list[tuple[float, float]], digits: int) -> None:
        ranges = [_ratio(top, bottom, digits) for top, bottom in pairs]
        low, high = stated[name]
        assert _rounds_to(low, min(r[0] for r in ranges), min(r[1] for r in ranges), 2)
        assert _rounds_to(high, max(r[0] for r in ranges), max(r[1] for r in ranges), 2)

    check("a3b_decode_over_dflash2",
          [(p["a3b_tok_s"], p["dflash2_tok_s"]) for p in prompts], 2)  # fmt: skip
    check("a3b_latency_under_dflash2",
          [(p["dflash2_total_s"], p["a3b_total_s"]) for p in prompts], 2)  # fmt: skip
    # "about 7.9 tok/s" is written to one place.
    check("dflash2_over_ordinary",
          [(p["dflash2_tok_s"], decode["ordinary_qwen38_tok_s"]) for p in prompts],
          1)  # fmt: skip


def test_the_band_states_the_record():
    data, page = _data(), _page()
    band = re.search(r'<section class="band".*?</section>', page, re.S)[0]
    waits, decode, ask = data["waits"], data["decode"], data["ask"]
    a3b, dflash2 = ask
    low, high = decode["stated"]["a3b_decode_over_dflash2"]

    assert a3b["candidate"].startswith("Qwen3.6 A3B")
    assert dflash2["candidate"].startswith("Qwen3.8 + DFlash2")
    assert f"<b>{waits['dense']['lo_ms']:g}–{waits['dense']['hi_ms']:g} ms</b>" in band
    assert f"across <b>{waits['repositories']} repositories</b>" in band
    assert f"<b>{low:.2f}–{high:.2f}×</b>" in band
    assert f"<b>{a3b['wall']['p50']:.2f} s</b>" in band
    assert f"against {dflash2['wall']['p50']:.2f} s with Qwen3.8 + DFlash2" in band
    assert "on three prompts, and Ask on three fixed questions" in _text(band)
    assert len(decode["prompts"]) == len(waits["ask"]["cases"]) == 3


def test_the_waits_text_and_figure_state_the_smoke():
    data, page = _data(), _page()
    text = _text(page)
    waits = data["waits"]
    loads = sorted(waits["view_load"], key=lambda load: load["s"])
    fast, slow = loads[0], loads[-1]
    page_ms, dense, ask = waits["page"], waits["dense"], waits["ask"]

    assert (
        f"In one acceptance smoke across {waits['repositories']} repositories, "
        f"warm dense queries took {dense['lo_ms']:g}–{dense['hi_ms']:g} ms."
    ) in text
    assert (
        f"roughly {page_ms['first_lo_ms']:g}–{page_ms['first_hi_ms']:g} ms on their "
        f"first read after a backend restart and around {page_ms['warm_ms']:g} ms warm"
    ) in text
    # "0.5 seconds for Requests and 0.6 for bat to 16.2 seconds for Babel"
    assert (fast["repo"], loads[1]["repo"], slow["repo"]) == (
        "Requests",
        "bat",
        "Babel",
    )
    assert _rounds_to(0.5, fast["s"], fast["s"], 1)
    assert _rounds_to(0.6, loads[1]["s"], loads[1]["s"], 1)
    assert _rounds_to(16.2, slow["s"], slow["s"], 1)
    assert "0.5 seconds for Requests and 0.6 for bat to 16.2 seconds for Babel" in text
    assert _rounds_to(19.6, ask["lo"], ask["lo"], 1)
    assert _rounds_to(23.5, ask["hi"], ask["hi"], 1)
    assert "three fixed local Qwen3.6 Ask cases took 19.6–23.5 seconds" in text

    # "On one scale, these waits span more than four orders of magnitude."
    assert ask["hi"] * 1000 / page_ms["warm_ms"] > 10**4
    assert "these waits span more than four orders of magnitude" in text
    assert _label(page, "waits") == (
        "Four local waits on one log time scale. "
        f"An Overview page already on disk: {page_ms['warm_ms']:g} ms warm, "
        f"{page_ms['first_lo_ms']:g} to {page_ms['first_hi_ms']:g} ms on its first "
        f"read. A warm dense query: {dense['lo_ms']:g} to {dense['hi_ms']:g} ms, "
        f"across {waits['repositories']} repositories. Authorizing a repository and "
        f"loading its views: {fast['s']:.2f} s for {fast['repo']} to "
        f"{slow['s']:.2f} s for {slow['repo']}. A fixed local Qwen3.6 Ask, end to "
        f"end: {ask['lo']:.2f} to {ask['hi']:.2f} s. The waits span more than four "
        "orders of magnitude."
    )


def test_the_decode_text_and_figure_state_the_comparison():
    data, page = _data(), _page()
    text = _text(page)
    decode = data["decode"]
    stated = decode["stated"]
    s0, s1 = stated["dflash2_over_ordinary"]
    r0, r1 = stated["a3b_decode_over_dflash2"]
    l0, l1 = stated["a3b_latency_under_dflash2"]
    ordinary = decode["ordinary_qwen38_tok_s"]

    assert f"and {decode['output_tokens']} output tokens" in text
    assert (
        f"ordinary decoding of the same Qwen3.8 target at about {ordinary} tok/s, it "
        f"accelerated these prompts by {s0:.2f}–{s1:.2f}×"
    ) in text
    assert (
        f"still {r0:.2f}–{r1:.2f}× faster in decode and {l0:.2f}–{l1:.2f}× lower in "
        "end-to-end latency"
    ) in text

    first, *rest = decode["prompts"]
    rows = [
        f"{first['prompt']}: Qwen3.6 A3B with MTP {first['a3b_tok_s']:.2f}, "
        f"Qwen3.8 with DFlash2 {first['dflash2_tok_s']:.2f}."
    ] + [
        f"{p['prompt']}: {p['a3b_tok_s']:.2f} against {p['dflash2_tok_s']:.2f}."
        for p in rest
    ]
    assert _label(page, "decode") == (
        "Decode speed in tokens per second. "
        + " ".join(rows)
        + f" Ordinary Qwen3.8 decoding, about {ordinary}, is marked: DFlash2 made it "
        f"{s0:.2f} to {s1:.2f} times faster, and A3B was still {r0:.2f} to "
        f"{r1:.2f} times faster than DFlash2."
    )

    totals = [
        f"{p['a3b_total_s']:.2f} s against {p['dflash2_total_s']:.2f} s for "
        f"{SHORT[p['prompt']]}"
        for p in decode["prompts"]
    ]
    assert (
        f"Total time for the {decode['output_tokens']} tokens, A3B against DFlash2: "
        f"{totals[0]}, {totals[1]}, and {totals[2]}."
    ) in text


def test_the_ask_table_and_its_reading_state_the_record():
    data, page = _data(), _page()
    a3b, dflash2 = data["ask"]

    for row in data["ask"]:
        wall = row["wall"]
        assert (
            f"<tr><td>{row['candidate']}</td><td>{row['completed']}</td>"
            f'<td class="n"><b>{wall["p50"]:.2f} s</b>'
            f"<small>{wall['lo']:.2f}–{wall['hi']:.2f} s</small></td>"
            f"<td>{row['expected_files']}</td><td>{row['named_terms']}</td>"
            f'<td class="n">{row["citations"]}</td></tr>'
        ) in page

    # "The A3B path is the clear latency choice ... both models named every
    # required symbol and returned valid source ranges, while Qwen3.8 retrieved
    # more of the expected files."
    assert all(a3b["wall"][k] < dflash2["wall"][k] for k in ("lo", "hi", "p50"))
    assert a3b["named_terms"] == dflash2["named_terms"] == "1.000"
    assert a3b["citations"] == dflash2["citations"] == "3/3 valid"
    assert float(dflash2["expected_files"]) > float(a3b["expected_files"])
    text = _text(page)
    assert "The A3B path is the clear latency choice." in text
    assert "Qwen3.8 retrieved more of the expected files" in text


def test_the_page_loads_its_own_assets_and_record():
    page, script = _page(), SCRIPT.read_text(encoding="utf-8")

    assert f'const SOURCE = "/{DATA.relative_to("landing").as_posix()}";' in script
    for asset in (
        "blogs/post.css",
        "blogs/post.js",
        f"blogs/{SLUG}.js",
        f"blogs/{SLUG}.css",
    ):
        assert f'"/assets/{asset}"' in page, asset
    assert f'href="/assets/blogs/{SLUG}.json"' in page
    scripts = re.findall(r'<script src="([^"]+)" defer></script>', page)
    assert scripts == ["/assets/blogs/post.js", f"/assets/blogs/{SLUG}.js"]
    for path in re.findall(r'(?:src|href)="(/assets/[^"#?]+)"', page):
        assert Path("landing" + path).is_file(), path
    ids = set(re.findall(r'id="([^"]+)"', page))
    for target in re.findall(r'href="#([^"]+)"', page):
        assert target in ids, target
    assert len(re.findall(r"<figure class=\"fig\"[^>]* data-drawn", page)) == 2
