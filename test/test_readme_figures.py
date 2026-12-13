# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0
"""The README's drawn figures follow the rules in AGENTS.md."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
RAW = "https://raw.githubusercontent.com/sysevol-ai/CodeNib/main/"
MIN_TEXT = 13
WIDTH_ATTR = 'width="830"'

PICTURES = re.findall(r"<picture>(.*?)</picture>", README, re.S)
# The README of the v0.2.7 tag, which its PyPI page shows, still links to these.
# Delete them once a later release is out.
KEPT = {"caller-path-dark.svg", "caller-path-light.svg"}
DRAWN = sorted(
    path for path in (ROOT / "assets/readme").glob("*.svg") if path.name not in KEPT
)


def test_each_drawn_figure_ships_in_both_themes_and_is_used() -> None:
    assert DRAWN, "expected drawn figures in assets/readme"
    names = {path.name for path in DRAWN}
    for name in names:
        stem, _, theme = name.removesuffix(".svg").rpartition("-")
        assert theme in {"light", "dark"}, name
        assert {f"{stem}-light.svg", f"{stem}-dark.svg"} <= names, name
        assert f"{RAW}assets/readme/{name}" in README, f"{name} is not in the README"


def test_each_picture_follows_the_reader_theme() -> None:
    themed = [picture for picture in PICTURES if re.search(r"readme/.*\.svg", picture)]
    assert len(themed) == len(DRAWN) / 2
    for picture in themed:
        dark = re.search(
            r'<source media="\(prefers-color-scheme: dark\)" srcset="([^"]+)"',
            picture,
        )
        light = re.search(r'<img src="([^"]+)"', picture)
        assert dark and light, picture
        assert dark.group(1).endswith("-dark.svg")
        assert light.group(1).endswith("-light.svg")
        assert WIDTH_ATTR in picture
        alt = re.search(r'alt="([^"]*)"', picture)
        assert alt and len(alt.group(1)) > 60, "alt text states the point"


@pytest.mark.parametrize("path", DRAWN, ids=lambda path: path.name)
def test_drawn_figure_is_readable_at_the_column_width(path: Path) -> None:
    svg = path.read_text(encoding="utf-8")
    root = re.search(r"<svg\b[^>]*>", svg).group(0)
    assert WIDTH_ATTR in root
    sizes = [float(size) for size in re.findall(r"font-size:([\d.]+)px", svg)]
    assert sizes and min(sizes) >= MIN_TEXT
    # No surface of its own: the figure sits on the reader's page.
    assert not re.search(r'<rect width="\d+" height="\d+" fill=', svg)
    assert "@font-face" in svg


def test_the_logo_is_readable_in_both_themes() -> None:
    assert (
        '<source media="(prefers-color-scheme: dark)" '
        f'srcset="{RAW}assets/codenib_logo_dark.svg">' in README
    )
    assert f'<img src="{RAW}assets/codenib_logo.svg"' in README
    # The same drawing, with the letters lightened for a dark page.
    light = (ROOT / "assets/codenib_logo.svg").read_text(encoding="utf-8")
    dark = (ROOT / "assets/codenib_logo_dark.svg").read_text(encoding="utf-8")
    assert dark == light.replace("#25292C", "#E8EAED") != light


def test_each_moving_image_has_a_still_one() -> None:
    moving = re.findall(r'src="([^"]+)\.webp"', README)
    assert moving
    for name in moving:
        assert (
            '<source media="(prefers-reduced-motion: reduce)" '
            f'srcset="{name}.png">' in README
        )


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_change_impact_shows_the_recorded_guard_report(theme: str) -> None:
    record = json.loads(
        (ROOT / "landing/assets/demos/guard-requests.json").read_text("utf-8")
    )
    svg = (ROOT / f"assets/readme/change-impact-{theme}.svg").read_text("utf-8")
    tests = record["guard"]["tests"]
    names = {test["path"][0].rpartition(".")[2] for test in tests}
    assert set(re.findall(r">(test_\w+)</text>", svg)) == names
    (failed,) = record["run"]["listed"]["failed"]
    assert re.search(rf'class="failed">{failed.rpartition("::")[2]}</text>', svg)
    for hop in {name for test in tests for name in test["path"][1:]}:
        assert f">{hop.rpartition('.')[2]}()</text>" in svg
    run = record["run"]
    for shown in (
        f">{len(tests)}</text>",
        f">of {record['guard']['total_tests']} test functions reach the change<",
        f">{run['listed']['seconds']:.1f} s</text>",
        f">to find the failure, not {run['full_suite']['seconds']:.0f} s</text>",
    ):
        assert shown in svg
    # The same failure, and no other, in the whole suite.
    assert run["full_suite"]["failed"] == [failed]


def test_readme_images_are_the_two_wiki_captures_and_drawn_figures() -> None:
    used = set(re.findall(rf"{re.escape(RAW)}assets/readme/([\w.-]+)", README))
    shipped = {path.name for path in (ROOT / "assets" / "readme").iterdir()}
    assert used == shipped - KEPT
