#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""Render the README's figures as self-contained SVG files.

Each figure makes one point and is written twice to ``assets/readme/``, as
``NAME-light.svg`` and ``NAME-dark.svg``, for the ``<picture>`` element that
follows the reader's GitHub theme. The rules these figures follow are in
``AGENTS.md`` under "Figures and Images".

A figure is drawn at the width GitHub shows it, so a font size here is the
size the reader sees. It has no background of its own, and its colours are
GitHub's text colours for each theme, so it sits on the page.

Uses the ``Figure`` helper of ``render_contextbench_blog_figures.py`` and
needs the same fontTools with WOFF2 support::

    python scripts/render_readme_figures.py
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from pathlib import Path

from render_contextbench_blog_figures import ROOT, Figure, element

OUT = ROOT / "assets" / "readme"

# The width of the README column on github.com.
WIDTH = 830

# GitHub's own text and border colours, so a figure reads as part of the page.
THEMES = {
    "light": {
        "ink": "#1f2328",
        "muted": "#59636e",
        "base": "#afb8c1",
        "rule": "#d1d9e0",
        "accent": "#0969da",
        "fail": "#d1242f",
    },
    "dark": {
        "ink": "#f0f6fc",
        "muted": "#9198a1",
        "base": "#656c76",
        "rule": "#3d444d",
        "accent": "#4493f8",
        "fail": "#f85149",
    },
}

# Change in input tokens with the prepared context against the agent reading
# the thread with gh, and its 95% interval, from docs/threads.md:
# (agent, model and tasks, change, low, high).
TAKEOVERS = [
    ("Codex", "gpt-6.1-sol · 76 pull requests", -21, -27, -14),
    ("Codex", "gpt-6.1-sol · 47 issues", -25, -31, -19),
    ("Claude Code", "Claude Opus 5.5 · 76 pull requests", -45, -57, -30),
]
# The scale of that figure runs from this change to zero, with these ticks.
SCALE_MIN = -70
TICKS = (-60, -40, -20, 0)

# The guard's report on a real change to Requests, which the homepage also draws.
RECORD = ROOT / "landing" / "assets" / "demos" / "guard-requests.json"

_BACKGROUND = re.compile(r'<rect width="\d+" height="\d+" fill="#[0-9a-fA-F]+"/>\n?')


def _percent(value: int) -> str:
    return f"−{-value}%" if value < 0 else f"{value}%" if value else "0"


def thread_tokens(c: dict[str, str]) -> str:
    """Change in input tokens with the prepared context, per agent and task."""
    styles = {
        "agent": {"size": 16, "weight": 620, "fill": c["ink"]},
        "tasks": {"size": 13, "fill": c["muted"]},
        "change": {"size": 36, "weight": 600, "spacing": -0.03, "fill": c["ink"]},
        "unit": {"size": 18, "weight": 500, "fill": c["muted"]},
        "tick": {"size": 13, "fill": c["muted"]},
    }
    x0, x1, row = 272, 674, 78
    bottom = row * len(TAKEOVERS)
    fig = Figure(WIDTH, bottom + 34, styles)

    def at(value: float) -> float:
        return x1 - (x1 - x0) * value / SCALE_MIN

    for i, (agent, tasks, change, low, high) in enumerate(TAKEOVERS):
        top = i * row
        y = top + row / 2
        fig.path(f"M 0 {top + 0.5} H {WIDTH}", stroke=c["rule"], sw=1)
        fig.text(0, y - 4, agent, "agent")
        fig.text(0, y + 17, tasks, "tasks")
        fig.path(f"M {at(low):.1f} {y} H {at(high):.1f}", stroke=c["accent"], sw=3)
        fig.circle(at(change), y, 8, c["accent"])
        fig.text(WIDTH - 20, y + 13, _percent(change)[:-1], "change", anchor="end")
        fig.text(WIDTH, y + 13, "%", "unit", anchor="end")
    fig.path(f"M 0 {bottom + 0.5} H {WIDTH}", stroke=c["rule"], sw=1)
    # Zero is the agent reading the thread itself: the line each row is read
    # against.
    fig.path(f"M {x1} 0.5 V {bottom + 6}", stroke=c["base"], sw=1)
    for tick in TICKS:
        if tick:
            fig.path(f"M {at(tick):.1f} {bottom} v 6", stroke=c["base"], sw=1)
        fig.text(at(tick), bottom + 25, _percent(tick), "tick", anchor="middle")
    fig.text(0, bottom + 25, "Change in input tokens", "tick")
    return fig.svg(
        "Change in input tokens when the agent is handed the thread context",
        "Three results, each a dot with its 95% interval on a scale from "
        "−70% to 0, where 0 is the agent reading the thread with gh. "
        + " ".join(
            f"{agent}, {tasks.replace(' · ', ', ')}: {_percent(change)} "
            f"({_percent(low)} to {_percent(high)})."
            for agent, tasks, change, low, high in TAKEOVERS
        ),
    )


def _bare(name: str) -> str:
    return name.rpartition(".")[2]


def _pulse(fig: Figure, track: str, color: str, span: float) -> None:
    """A point of light along ``track`` for the first ``span`` of each cycle.

    It is drawn only where animation runs and the reader has not turned motion
    off; without it the figure says the same thing.
    """
    cycle = {"dur": "4.5s", "repeatCount": "indefinite"}
    move = element(
        "animateMotion",
        path=track,
        calcMode="linear",
        keyPoints="0;1;1",
        keyTimes=f"0;{span};1",
        **cycle,
    )
    fade = element(
        "animate",
        attributeName="opacity",
        values="0;1;1;0;0",
        keyTimes=f"0;0.04;{span - 0.04:.2f};{span};1",
        **cycle,
    )
    fig.parts.append(
        element("circle", move + fade, class_="pulse", r=4, fill=color, opacity=0)
    )


def change_impact(c: dict[str, str]) -> str:
    """The tests that reach one change, and the calls they reach it through."""
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    change, tests = record["change"], record["guard"]["tests"]
    listed, full = record["run"]["listed"], record["run"]["full_suite"]
    failed = {_bare(test.rpartition("::")[2]) for test in listed["failed"]}
    direct = [test for test in tests if test["depth"] == 1]
    through = [test for test in tests if test["depth"] > 1]
    routes = {tuple(test["path"][1:]) for test in through}
    if len(direct) + len(through) != len(tests) or len(routes) != 1:
        raise ValueError("the figure draws one call path to the changed function")
    # From the change out: what calls it, then what calls that.
    hops = [_bare(name) for name in reversed(routes.pop())]
    if len(hops) != 3:
        raise ValueError("the figure is laid out for a path of three functions")

    styles = {
        "change": {"family": "mono", "size": 15, "weight": 680, "fill": c["ink"]},
        "hop": {"family": "mono", "size": 14, "weight": 500, "fill": c["ink"]},
        "where": {"size": 13, "fill": c["muted"]},
        "test": {"family": "mono", "size": 13, "fill": c["muted"]},
        "failed": {"family": "mono", "size": 13, "weight": 680, "fill": c["fail"]},
        "result": {"size": 13, "fill": c["fail"]},
        "number": {"size": 36, "weight": 600, "spacing": -0.03, "fill": c["ink"]},
        "says": {"size": 14, "fill": c["muted"]},
    }
    # The change and the last hop each head a column of tests.
    xs, line, rows, pitch = [9, 256, 446], 42, 106, 27
    last_row = rows + (max(len(direct), len(through)) - 1) * pitch
    rule = last_row + 34
    fig = Figure(WIDTH, rule + 58, styles)
    still = "@media (prefers-reduced-motion: reduce) { .pulse { display: none } }"
    fig.parts.append(f"<style>{still}</style>")

    def arrow(x: float, y: float, dx: int, dy: int) -> None:
        """An arrowhead at a point, along a call, towards the function called."""
        fig.path(
            f"M {x - 6 * dx - 5 * dy} {y - 6 * dy - 5 * dx} L {x} {y} "
            f"L {x - 6 * dx + 5 * dy} {y - 6 * dy + 5 * dx}",
            stroke=c["muted"],
            sw=1.5,
        )

    fig.path(f"M {xs[0]} {line} H {xs[-1]}", stroke=c["muted"], sw=1.5)
    arrow(xs[0] + 13, line, -1, 0)
    arrow(xs[1] + 9, line, -1, 0)
    where = f"{Path(change['file']).name}:{change['line']}"
    lines = f"{change['deleted_lines']} lines removed"
    for x, group, label in (
        (xs[0], direct, f"{where}, {lines}"),
        (xs[-1], through, ""),
    ):
        end = rows + (len(group) - 1) * pitch
        fig.path(f"M {x} {line} V {end - 6}", stroke=c["base"], sw=1.25)
        arrow(x, line + (13 if x == xs[0] else 9), 0, -1)
        if label:
            fig.text(x + 17, line + 29, label, "where")
        for i, test in enumerate(group):
            y = rows + i * pitch
            name = _bare(test["path"][0])
            bad = name in failed
            fig.path(
                f"M {x} {y - 8} Q {x} {y} {x + 8} {y} H {x + 22}",
                stroke=c["fail"] if bad else c["base"],
                sw=1.25,
            )
            fig.circle(x + 26, y, 5 if bad else 3.5, c["fail"] if bad else c["muted"])
            fig.text(x + 38, y + 4.5, name, "failed" if bad else "test")
            if bad:
                width = fig.measure(name, "failed")
                fig.text(x + 38 + width + 10, y + 4.5, "failed", "result")
    # Light runs from the change out to the tests, the way its effect spreads.
    for x, span in ((xs[0], 0.3), (xs[-1], 0.6)):
        _pulse(fig, f"M {xs[0]} {line} H {x} V {last_row - 6}", c["accent"], span)
    for x, hop in zip(xs, hops, strict=True):
        first = x == xs[0]
        fig.circle(x, line, 8 if first else 5, c["accent"] if first else c["muted"])
        fig.text(x - 9, 17, f"{hop}()", "change" if first else "hop")
    fig.path(f"M 0 {rule + 0.5} H {WIDTH}", stroke=c["rule"], sw=1)
    total = record["guard"]["total_tests"]
    for x, number, says in (
        (0, f"{len(tests)}", f"of {total} test functions reach the change"),
        (
            xs[-1] - 9,
            f"{listed['seconds']:.1f} s",
            f"to find the failure, not {full['seconds']:.0f} s",
        ),
    ):
        fig.text(x, rule + 48, number, "number")
        fig.text(x + fig.measure(number, "number") + 12, rule + 48, says, "says")
    names = [_bare(test["path"][0]) for test in tests]
    return fig.svg(
        f"The tests that reach a change to {hops[0]}() in Requests",
        f"{len(tests)} of {total} test functions reach the change. "
        f"{len(direct)} call {hops[0]}() directly and {len(through)} call it through "
        f"{hops[2]}() and {hops[1]}(): {', '.join(names)}. "
        f"Running them takes {listed['seconds']:.1f} seconds and finds the failure, "
        f"{', '.join(sorted(failed))}; the full suite takes {full['seconds']:.0f}.",
    )


FIGURES = {"thread-tokens": thread_tokens, "change-impact": change_impact}


def on_page(svg: str) -> str:
    """Drop the figure's own background, so it sits on the reader's page."""
    return _BACKGROUND.sub("", svg, count=1)


def main() -> None:
    logging.getLogger("fontTools").setLevel(logging.ERROR)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    for name, render in FIGURES.items():
        for theme, colors in THEMES.items():
            path = args.out / f"{name}-{theme}.svg"
            path.write_text(on_page(render(colors)), encoding="utf-8")
            shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
            print(f"{shown}  {path.stat().st_size // 1024} KiB")


if __name__ == "__main__":
    main()
