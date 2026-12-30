# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The Wiki page's agent and thread figures show recorded values."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

PAGE = Path("landing/wiki/index.html")
RECORD = Path("landing/assets/demos/guard-requests.json")
THREAD_RECORD = Path("landing/assets/demos/thread-caddy-8024.json")


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _record() -> dict:
    return json.loads(RECORD.read_text(encoding="utf-8"))


def _section(text: str, marker: str) -> str:
    start = text.index(marker)
    return text[text.rindex("<section", 0, start) : text.index("</section>", start)]


def _text(fragment: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", fragment)).strip()


def _listed(figure: str, via: str) -> list[str]:
    pattern = '<li data-via="' + re.escape(via) + r'"[^>]*>(.*?)</li>'
    rows = re.findall(pattern, figure, re.S)
    return [_text(re.search(r"<code>(.*?)</code>", row, re.S).group(1)) for row in rows]


def test_guard_figure_lists_the_recorded_tests_in_order():
    record = _record()
    figure = _section(_page(), "data-guard")
    tests = record["guard"]["tests"]
    name = lambda test: test["test"].split("::")[-1]  # noqa: E731

    assert _listed(figure, "change") == [name(t) for t in tests if t["depth"] == 1]
    assert _listed(figure, "resolve") == [name(t) for t in tests if t["depth"] > 1]


def test_guard_figure_draws_the_recorded_call_chain():
    record = _record()
    figure = _section(_page(), "data-guard")
    chains = {
        tuple(t["path"][1:-1]) for t in record["guard"]["tests"] if t["depth"] > 1
    }

    assert len(chains) == 1
    (chain,) = chains
    hops = [
        _text(code)
        for code in re.findall(r'class="guard-hop"[^>]*><code>(.*?)</code>', figure)
    ]
    # Drawn from the change outwards, the reverse of the call path.
    assert hops == [symbol.split(".")[-1] + "()" for symbol in reversed(chain)]
    function = record["change"]["symbol"].split(".")[-1]
    assert f"<code>{function}()</code>" in figure
    assert f"sessions.py:{record['change']['line']}" in figure
    assert f"−{record['change']['deleted_lines']} lines" in figure


def test_guard_figure_numbers_and_result_come_from_the_record():
    record = _record()
    figure = _section(_page(), "data-guard")
    text = _text(figure)
    failed = {test.split("::")[-1] for test in record["run"]["listed"]["failed"]}
    marked = set(
        re.findall(
            r'<li data-via="\w+" class="is-fail">.*?<code>(.*?)</code>', figure, re.S
        )
    )

    assert {_text(name) for name in marked} == failed
    assert record["run"]["full_suite"]["failed"] == record["run"]["listed"]["failed"]
    assert (
        f"{len(record['guard']['tests'])} of {record['guard']['total_tests']} test functions"
        in text
    )
    assert f"{record['run']['listed']['seconds']:.1f} s to run those" in text
    assert (
        f"The full suite takes {record['run']['full_suite']['seconds']:.0f} s" in text
    )
    assert record["tag"] in figure


def test_thread_figure_shows_the_recorded_run():
    record = json.loads(THREAD_RECORD.read_text(encoding="utf-8"))
    figure = _section(_page(), "data-thread-read")
    blocks = figure.split('<div class="read-block"')[1:]
    number = lambda text: int(text.replace(",", ""))  # noqa: E731

    assert len(blocks) == 2
    for block, arm in zip(blocks, ("gh", "codenib_threads"), strict=True):
        turns = record[arm]["turns"]
        rows = re.findall(r'class="read-n"[^>]*data-again="(\d+)">([\d,]+)<', block)
        assert [(number(sent), int(again)) for again, sent in rows] == [
            (turn["sent"], turn["again"]) for turn in turns
        ]
        (total,) = re.findall(r"<b data-total>([\d,]+)</b>", block)
        assert number(total) == record[arm]["sent"]
        assert record[arm]["sent"] == sum(turn["sent"] for turn in turns)
        assert record[arm]["again"] == sum(turn["again"] for turn in turns)
        assert f"--turns: {len(turns)}" in block
    assert f"The grey {record['gh']['again']:,} had been sent before" in _text(figure)
    assert record["pull_request"] in figure
    # "For the same answer": both runs name the same place to change.
    assert record["gh"]["answer"] == record["codenib_threads"]["answer"]
