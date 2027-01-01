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
import logging
import re
from pathlib import Path

from render_contextbench_blog_figures import ROOT, Figure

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


FIGURES = {"thread-tokens": thread_tokens}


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
