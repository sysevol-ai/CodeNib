# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""codenib.ai leads with the Mac app; the Wiki's page moved to /wiki/."""

import json
import re
from pathlib import Path

LANDING = Path(__file__).resolve().parents[1] / "landing"
HOME = LANDING / "index.html"
WIKI = LANDING / "wiki" / "index.html"
WINDOW_CSS = LANDING / "assets" / "home" / "window.css"
WINDOW_JS = LANDING / "assets" / "home" / "window.js"
RELEASES = "https://github.com/sysevol-ai/CodeNib/releases?q=%22CodeNib+for+macOS%22"


def _ids(page: Path) -> set[str]:
    return set(re.findall(r'\sid="([^"]+)"', page.read_text(encoding="utf-8")))


def test_old_wiki_links_on_the_homepage_reach_the_wiki_page():
    home = HOME.read_text(encoding="utf-8")
    moved = re.search(r"var moved = \[([^\]]*)\]", home)
    assert moved, "the homepage forwards the Wiki's old sections"
    names = set(re.findall(r'"([\w-]+)"', moved.group(1)))

    assert names, "the list of moved sections is empty"
    assert names <= _ids(WIKI), "every forwarded section exists on the Wiki page"
    assert not names & _ids(HOME), "a section the homepage has is not forwarded"


def test_homepage_offers_the_download_and_the_wiki():
    home = HOME.read_text(encoding="utf-8")
    hero = home[home.index('class="hero-ctas"') :]
    hero = hero[: hero.index("</div>")]

    assert 'class="btn btn-primary btn-lg" href="' + RELEASES + '"' in hero
    assert home.count('href="/wiki/"') >= 3  # header, the Wiki section, footer


def test_both_pages_load_only_files_that_exist():
    for page in (HOME, WIKI, WINDOW_CSS):
        text = page.read_text(encoding="utf-8")
        local = re.findall(r'(?:src|href|srcset)="(/assets/[^"?#]+)"', text)
        local += re.findall(r'url\("(/assets/[^"?#]+)"\)', text)
        assert local, page
        missing = [path for path in local if not (LANDING / path[1:]).is_file()]
        assert missing == [], f"{page.relative_to(LANDING)} links missing files"


def test_wiki_page_links_assets_from_the_site_root():
    # A relative "assets/..." resolves under /wiki/ there and finds nothing.
    text = WIKI.read_text(encoding="utf-8")

    assert not re.findall(r'(?:src|href)="assets/', text)
    assert not re.findall(r'url\("assets/', text)


def test_every_scene_of_the_window_can_be_shown():
    # A tab names a scene; the first is drawn in the page, the rest come from
    # templates, and the script knows each by the same name.
    home = HOME.read_text(encoding="utf-8")
    script = WINDOW_JS.read_text(encoding="utf-8")
    tabs = re.findall(r'role="tab"[^>]*data-scene="([\w-]+)"', home)
    known = re.search(r"const SCENES = \{(.*?)\n\};", script, re.S)

    assert tabs[0] == "talk" and 'data-stage="talk"' in home
    assert known, "the script lists its scenes"
    assert tabs == re.findall(r"^  ([\w]+): \{", known.group(1), re.M)
    for name in tabs[1:]:
        assert f'<template id="stage-{name}">' in home, name


def test_window_icons_are_all_drawn():
    # An icon the sprite lacks draws nothing and says nothing.
    home = HOME.read_text(encoding="utf-8")
    script = WINDOW_JS.read_text(encoding="utf-8")
    drawn = set(re.findall(r'<symbol id="(i-[\w-]+)"', home))
    used = set(re.findall(r'href="#(i-[\w-]+)"', home + script))

    assert used and used <= drawn, sorted(used - drawn)


def _deck(home: str) -> tuple[dict, list[tuple[str, str, str, str]]]:
    data = re.search(
        r'<script type="application/json" id="deck-data">(.*?)</script>', home, re.S
    )
    assert data, "the hero carries its answers' data"
    panes = re.findall(
        r'<div class="deck-pane" data-v="([\w-]+)">.*?'
        r'<span class="deck-tag" aria-hidden="true"><span>([^<]*)</span> '
        r'<b class="([^"]*)">([^<]*)</b>',
        home,
    )
    return json.loads(data.group(1)), panes


def test_hero_shows_twelve_recorded_answers_with_their_own_words():
    # Each pane is one answer the System ADE gave; its tag repeats that answer
    # and is coloured the way the app colours it.
    home = HOME.read_text(encoding="utf-8")
    data, panes = _deck(home)
    layout = json.loads(re.search(r"data-layout='([^']+)'", home).group(1))
    tone = {"Yes": "yes", "Mixed": "mixed", "No": "no"}

    assert len(panes) == 12 and {v for v, *_ in panes} == set(data)
    assert panes[0][0] == "padded"  # the big pane, padded.cu against tiled.cu
    assert len(layout["slots"]) == len(panes) - 1
    for v, label, cls, said in panes:
        answer = data[v]
        assert label == answer["label"], v
        assert said == f"{answer['word']} {answer['ratio']}", v
        assert answer["cls"] == tone.get(answer["word"].split(" ")[0], ""), v
        assert cls == ("r r-" + answer["cls"] if answer["cls"] else "r"), v
        for name in (f"{v}.webp", f"{v}@2x.webp"):
            assert (LANDING / "assets" / "home" / "deck" / name).is_file(), name


def test_hero_no_longer_carries_the_screen_wall():
    home = HOME.read_text(encoding="utf-8")
    script = (LANDING / "assets" / "home" / "home.js").read_text(encoding="utf-8")

    assert "/assets/home/deck.css" in home and "/assets/home/deck.js" in home
    assert "hero-wall" not in home + script and "wall-tile" not in home
    assert not (LANDING / "assets" / "home" / "wall").exists()
