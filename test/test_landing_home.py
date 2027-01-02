# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""codenib.ai leads with the Mac app; the Wiki's page moved to /wiki/."""

import json
import re
from collections import Counter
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
        local = re.findall(r'(?:src|href)="(/assets/[^"?#]+)"', text)
        # A srcset lists one file per candidate: "/a.webp 1x, /a@2x.webp 2x".
        for each in re.findall(r'srcset="([^"]+)"', text):
            local += [
                c.split()[0]
                for c in each.split(",")
                if c.strip().startswith("/assets/")
            ]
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
        assert label.replace("&nbsp;", " ") == answer["label"], v
        said = said.replace("&nbsp;", " ")
        assert said == answer["tag"] and said.startswith(answer["word"]), v
        assert answer["cls"] == tone.get(answer["word"].split(" ")[0], ""), v
        assert cls == ("r r-" + answer["cls"] if answer["cls"] else "r"), v
        for name in (f"{v}.webp", f"{v}@2x.webp"):
            assert (LANDING / "assets" / "home" / "deck" / name).is_file(), name


def test_a_mixed_answer_tag_counts_its_sizes_not_one_ratio():
    # A mixed answer is faster at some sizes and slower at others: one ratio
    # beside "Mixed" reads as its result. Its tag counts the sizes each way,
    # in the board's own numbers; every other tag keeps its ratio.
    home = HOME.read_text(encoding="utf-8")
    data, panes = _deck(home)
    mixed = 0
    for v, _, _, said in panes:
        answer, said = data[v], said.replace("&nbsp;", " ")
        if answer["word"] != "Mixed":
            assert answer["ratio"] in said, v
            continue
        mixed += 1
        faster, slower = re.search(
            r"Faster at (\d+) sizes?, slower at (\d+) sizes?", answer["short"]
        ).groups()
        assert said == f"Mixed · {faster} faster, {slower} slower", v
        assert "×" not in said, v
    assert mixed >= 1


def test_every_answer_can_be_brought_forward():
    # Most panes sit off screen or under the words at common widths: a step
    # under the plane, and the arrow keys, reach every one of the twelve.
    script = (LANDING / "assets" / "home" / "deck.js").read_text(encoding="utf-8")
    assert 'aria-label="Previous answer"' in script
    assert 'aria-label="Next answer"' in script
    assert "% panes.length" in script and "ArrowRight" in script


def test_each_question_shows_the_first_words_of_its_own_answer():
    # A row reads as the System ADE reads, a question and its answer; the
    # short answer says nothing the full answer does not.
    home = HOME.read_text(encoding="utf-8")
    rows = re.findall(
        r'<details>\s*<summary><span class="q">([^<]+)</span>'
        r'<span class="a">([^<]+)</span></summary>\s*<p>(.*?)</p>',
        home,
        re.S,
    )

    def words(s: str) -> set[str]:
        text = re.sub(r"<[^>]+>", " ", s).lower()
        return {w.rstrip(".") for w in re.findall(r"[\w.+]+", text)}

    assert len(rows) == home.count("<details>") >= 6
    for question, short, answer in rows:
        assert words(short) <= words(answer), question
        assert len(short) <= 26, question


def test_hero_no_longer_carries_the_screen_wall():
    home = HOME.read_text(encoding="utf-8")
    script = (LANDING / "assets" / "home" / "home.js").read_text(encoding="utf-8")

    assert "/assets/home/deck.css" in home and "/assets/home/deck.js" in home
    assert "hero-wall" not in home + script and "wall-tile" not in home
    assert not (LANDING / "assets" / "home" / "wall").exists()


def test_hero_caption_states_the_answer_in_front_in_its_own_words():
    # The caption under the plane says the answer in front as the board says
    # it: the same verdict, and no number that answer does not carry.
    home = HOME.read_text(encoding="utf-8")
    data, panes = _deck(home)
    caption = re.search(r'<p class="deck-say">(.*?)</p>', home, re.S)
    assert caption, "the caption is in the page"
    front = data[panes[0][0]]

    assert f"<b>{front['label']}:</b> {front['short']}" in caption.group(1)
    for v, answer in data.items():
        said = next(p["say"] for p in answer["pieces"] if p["k"] == "answer")
        assert answer["short"].startswith(answer["word"].split(" ")[0]), v
        numbers = set(re.findall(r"\d+", answer["short"]))
        assert numbers <= set(re.findall(r"\d+", said)), v


def test_hero_says_the_download_does_not_measure_kernels_yet():
    # The download is 0.1.0, which does not measure kernels: say so beside
    # both download buttons, not only in the questions. Change this when a
    # release carries it.
    home = HOME.read_text(encoding="utf-8")
    for where in ("hero-note", "install-note"):
        note = re.search('<p class="' + where + '">(.*?)</p>', home, re.S)
        assert note, "the page has its " + where
        said = note.group(1)
        assert "comes with the next release" in said, where
        assert "easur" in said, where
        assert "desktop/README.md#develop" in said, where


def test_the_page_never_calls_the_board_a_screen_of_the_app():
    # The board draws the recorded runs of one example. In the app a kernel's
    # readings stand in the thread that measured them (#1330), so no sentence
    # may say the board is in the app or comes with a release.
    home = HOME.read_text(encoding="utf-8")
    for said in (
        "System ADE from the app",
        "the app's board",
        "come from the System ADE",
        "The System ADE comes with",
        '<span class="a">Not in 0.1.0</span>',
    ):
        assert said not in home, said
    for where in ("hero-note", "sub"):
        said = re.search('<p class="' + where + '">(.*?)</p>', home, re.S).group(1)
        assert "recorded runs" in said, where


def test_narrow_screens_get_the_answer_as_text_and_recorded_stems():
    # Below 861px the board is not usable, so the answer is drawn as text and
    # one stem per size from the board's own numbers, for every answer the
    # hero can open; padded.cu's is in the page.
    home = HOME.read_text(encoding="utf-8")
    data, panes = _deck(home)
    card = re.search(r'<div class="sysade-card">(.*?)</div>\n', home, re.S)
    assert card, "the page draws padded.cu's answer for narrow screens"
    front = data[panes[0][0]]["card"]

    assert f'<p class="sc-a">{front["a"]}</p>' in card.group(1)
    assert card.group(1).count('class="sc-stem') == len(front["stems"]) == 17
    assert "system-ade-answer" not in home
    for v, answer in data.items():
        c = answer["card"]
        assert c["a"] and c["q"].startswith("Does "), v
        assert 0 <= c["at"] < len(c["stems"]) and len(c["stems"]) >= 15, v
        tallies = {
            k: int(n)
            for n, k in re.findall(r"(\d+) (faster|slower|even|unclear)", c["plot"])
        }
        assert Counter(row[-1] for row in c["stems"]) == tallies, v
        for x, low, high, up, verdict in c["stems"]:
            if verdict in ("faster", "slower"):
                assert up == (verdict == "faster"), v
            assert 0 <= x <= 100 and 0 <= low <= high <= 100 and up in (0, 1), v
        picked = [s for _, s, at in c["sizes"] if at]
        assert len(picked) == 1 and picked[0] in c["sub"], v


def test_social_card_is_the_heros_headline_and_answer():
    home = HOME.read_text(encoding="utf-8")
    image = re.search(
        r'<meta property="og:image" content="https://codenib\.ai(/[^"]+)">', home
    )
    assert image and image.group(1) == "/assets/home/card.png"
    png = (LANDING / image.group(1).lstrip("/")).read_bytes()
    width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
    said = re.search(r'<meta property="og:image:width" content="(\d+)">', home).group(1)

    assert png[:8] == b"\x89PNG\r\n\x1a\n" and (width, height) == (1600, 840)
    assert said == str(width)
    assert re.search(r'og:image:alt" content="Make kernels faster\. Prove it\.', home)


def test_each_lifted_number_links_a_recorded_file_that_exists():
    # A named number says where it was read: a file of the transpose example,
    # linked on GitHub.
    home = HOME.read_text(encoding="utf-8")
    script = (LANDING / "assets" / "home" / "deck.js").read_text(encoding="utf-8")
    data, _ = _deck(home)
    read = re.compile(r"measurements/([\w.-]+\.json) → experiment\.json · ")
    files = {read.match(p["src"]).group(1) for a in data.values() for p in a["pieces"]}
    examples = LANDING.parent / "desktop" / "examples" / "transpose" / "measurements"

    assert files and all((examples / f).is_file() for f in files), files
    assert (
        "github.com/sysevol-ai/CodeNib/blob/main/desktop/examples/transpose/measurements/"
        in script
    )


def test_page_text_uses_three_weights():
    # Four near-identical weights (400, 500, 560, 600) read as noise; the
    # page's own text keeps three. The drawn window and the board keep theirs.
    css = "\n".join(
        re.findall(r"<style>(.*?)</style>", HOME.read_text(encoding="utf-8"), re.S)
    )
    css = re.sub(r"@font-face\s*\{[^}]*\}", "", css)  # the files' own ranges
    weights = set(re.findall(r"font-weight:\s*(\d+)", css))
    weights |= set(re.findall(r"font:\s*(\d{3})\s", css))
    assert weights <= {"400", "500", "600"}, sorted(weights)


def test_long_code_lines_end_in_an_ellipsis_not_a_fade():
    # The recording cut some lines at its window's edge. A line that runs past
    # its panel ends in an ellipsis, not mid-letter and not in a fade.
    css = WINDOW_CSS.read_text(encoding="utf-8")
    for rule in (
        r"\.diff > div > span:last-child \{([^}]*)\}",
        r"\.ed-code li > span:last-child, \.ed-code button > span:last-child \{([^}]*)\}",
    ):
        body = re.search(rule, css)
        assert body, rule
        assert "text-overflow: ellipsis" in body.group(1), rule
        assert "mask-image" not in body.group(1), rule


def test_full_width_sections_keep_their_intro_beside_the_heading():
    # Where a section's content runs full width below its head, the heading
    # wraps in the left-hand column and the intro stands beside it on the
    # right-hand column the other sections start on: no half-width is left
    # empty next to a heading, and every intro starts on one line.
    home = HOME.read_text(encoding="utf-8")
    for title in ("sysade-title", "own-title"):
        assert re.search(
            r'<div class="section-head is-beside">\s*<h2 id="' + title + '"', home
        ), title
    assert re.search(r'<div class="tour-head">\s*<h2 id="tour-title"', home)
    rule = ":is(.section-head.is-beside, .tour-head) > h2 { grid-column: 1;"
    assert rule in home
    assert ":is(.section-head.is-beside, .tour-head) > .sub { grid-column: 2;" in home
    assert "fit-content(62%)" not in home


def test_a_mixed_answer_lifts_no_single_ratio():
    # A mixed answer is faster at some sizes and slower at others: no one
    # ratio stands for it, so only its answer lifts, and its name counts the
    # sizes before it gives the best one.
    data, _ = _deck(HOME.read_text(encoding="utf-8"))
    mixed = {v: a for v, a in data.items() if a["cls"] == "mixed"}
    assert mixed
    for v, a in mixed.items():
        assert [p["k"] for p in a["pieces"]] == ["answer"], v
        assert re.search(r": Mixed, \d+ faster, \d+ slower; ", a["aria"]), a["aria"]


def test_questions_keep_the_chevron_beside_the_question_on_phones():
    # On a phone the short answer goes under its question; the chevron stays
    # on the question's line instead of falling to a row of its own.
    home = HOME.read_text(encoding="utf-8")
    phone = re.search(
        r"@media \(max-width: 600px\) \{\n  \.questions-list summary \{([^}]*)\}", home
    )
    assert phone and "display: grid" in phone.group(1)
    assert ".questions-list summary::after { grid-column: 2; grid-row: 1;" in home


def test_the_install_command_breaks_only_at_slashes():
    home = HOME.read_text(encoding="utf-8")
    command = re.search(r'<code id="install-command">(.*?)</code>', home, re.S).group(1)
    for at in re.finditer(r"<wbr>", command):
        assert command[at.start() - 1] == "/", command[at.start() - 12 : at.end()]


def test_hero_words_name_each_comparison_once():
    # The label names what is compared and how it was timed ("Fused vs Split ·
    # Graph"); the line after it does not say the timing again.
    data, _ = _deck(HOME.read_text(encoding="utf-8"))
    for v, a in data.items():
        assert re.fullmatch(r"\S+ vs \S+( · \S+)?", a["label"]), (v, a["label"])
        assert not re.search(r" in (Graph|Eager) mode", a["short"]), (v, a["short"])


def test_the_plane_is_never_faded_itself():
    # Opacity below 1 on the plane would flatten its 3D, and the numbers it
    # lifts would be measured lying down: the plane fades in on its stage.
    css = (LANDING / "assets" / "home" / "deck.css").read_text(encoding="utf-8")
    # It hides at once while it waits, so Safari does not show it and then
    # blink it out when it gets to a fade out.
    assert ".deck.is-pending .deck-stage {\n  opacity: 0;\n  transition: none;" in css
    world = re.search(r"\n\.deck-world \{([^}]*)\}", css).group(1)
    assert "opacity" not in world
    assert not re.search(r"\.deck-world\s*\{[^}]*opacity", css)


def test_the_facts_bar_shows_only_what_the_facts_explain():
    home = HOME.read_text(encoding="utf-8")
    bar = re.search(
        r'<div class="own-bar" aria-hidden="true">(.*?)</div>\s*</div>', home, re.S
    )
    assert bar
    parts = re.findall(r'<span data-part="(\w+)"', bar.group(1))
    assert parts == ["agent", "files", "machine"]
    assert "Effort" not in bar.group(1) and "3%" not in bar.group(1)


def test_the_closing_heading_is_sized_to_its_column():
    # Its two sentences keep one line each at every width: the longer one is
    # 8.6em wide, so the heading is at most its column's width over 8.7.
    home = HOME.read_text(encoding="utf-8")
    assert ".cta-grid > div:first-child { container-type: inline-size; }" in home
    assert "font-size: min(var(--t-h2), calc(100cqi / 8.7))" in home


def test_a_small_answers_label_may_break_before_its_dot():
    # Near the window's edge a long label wraps before the "·" rather than
    # running past the edge, where its answer could not be chosen.
    home = HOME.read_text(encoding="utf-8")
    tags = re.findall(
        r'<span class="deck-tag" aria-hidden="true"><span>(.*?)</span>', home
    )
    assert len(tags) == 12
    assert "padded.cu vs tiled.cu ·&nbsp;transpose_scaled" in tags
    assert not any("&nbsp;·" in t for t in tags)


def _tokens(css):
    return dict(re.findall(r"--([a-z0-9-]+):\s*([^;]+);", css))


def test_the_drawn_window_wears_the_apps_colours():
    # The window on the homepage is the app: each colour it shares with the
    # app is the app's own token (desktop/app/src/themes, #1328).
    themes = LANDING.parent / "desktop" / "app" / "src" / "themes"
    app = _tokens((themes / "tokens.css").read_text(encoding="utf-8"))
    app.update(_tokens((themes / "code.css").read_text(encoding="utf-8")))
    css = (LANDING / "assets" / "home" / "window.css").read_text(encoding="utf-8")
    block = re.search(r":where\(\.appwin, \.ed, \.own-bar\) \{(.*?)\n\}", css, re.S)
    win = _tokens(block.group(1))
    same = {
        "desk": "desk",
        "sheet": "sheet",
        "well": "well",
        "raised": "raised",
        "hover": "hover",
        "plate": "plate",
        "w-ink": "ink",
        "w-ink-2": "ink-2",
        "w-muted": "muted-ink",
        "w-line": "line",
        "w-line-soft": "line-soft",
        "w-line-strong": "line-strong",
        "w-faint": "faint",
        "nib": "nib",
        "ok": "ok",
        "danger": "danger",
        "add-bg": "add-bg",
        "add-fg": "add-fg",
        "del-bg": "del-bg",
        "del-fg": "del-fg",
        "code-bg": "code-bg",
        "gutter-ink": "gutter-ink",
        "hl-kw": "hl-kw",
        "hl-str": "hl-str",
    }
    for mine, theirs in same.items():
        assert win[mine].lower() == app[theirs].lower(), (mine, win[mine], app[theirs])


def test_the_drawn_window_keeps_the_apps_sizes_and_keys():
    # Bars 36px, no 15px type, keys 24px with corners of 4, and the main key
    # filled with ink: blue only lights a key that is armed.
    css = (LANDING / "assets" / "home" / "window.css").read_text(encoding="utf-8")
    assert "grid-template-rows: 36px minmax(0, 1fr) 36px;" in css
    assert not re.search(r"font(-size)?:[^;]*\b1(5|4\.5|3\.5)px", css)
    assert "border-radius: 5px" not in css
    key = re.search(r"\n\.w-btn \{([^}]*)\}", css).group(1)
    assert "min-height: 24px" in key and "border-radius: 4px" in key
    main = re.search(r"\n\.w-btn\.is-main \{([^}]*)\}", css).group(1)
    assert "background: var(--w-ink)" in main


def test_the_facts_bar_is_not_shown_twice_where_the_facts_stack():
    # Below 861px each fact carries its own part of the status bar, so the
    # bar above them would say the same words a second time.
    css = (LANDING / "assets" / "home" / "window.css").read_text(encoding="utf-8")
    narrow = re.findall(r"@media \(max-width: 860px\) \{(.*?)\n\}", css, re.S)
    assert any(re.search(r"\.own-bar \{ display: none; \}", m) for m in narrow)


def test_the_download_answer_says_when_not_what_is_missing():
    # "Not as a board" read as "partly": nothing of it is in 0.1.0.
    home = HOME.read_text(encoding="utf-8")
    q = re.search(
        r'<span class="q">Is the System ADE in the download\?</span>'
        r'<span class="a">([^<]*)</span>',
        home,
    )
    assert q and q.group(1) == "Next release"


def test_the_board_can_be_passed_by_keyboard():
    # The live board is some twenty Tab stops: a skip link, like the app
    # window's, goes past it to the next section's heading.
    home = HOME.read_text(encoding="utf-8")
    frame = re.search(r'<div class="sysade-frame">\s*(<a[^>]*>[^<]*</a>)', home)
    assert frame and 'href="#tour-title"' in frame.group(1)
    assert '<h2 id="tour-title" tabindex="-1">' in home


def test_the_wiki_map_labels_stay_off_the_tab_order():
    # The map's area labels come before its tabs in the page but sit below
    # them, so Tab jumped down into the map and back up.
    js = (LANDING / "assets" / "home" / "home.js").read_text(encoding="utf-8")
    assert re.search(
        r'a\.nf-area:not\(\[tabindex\]\).*setAttribute\("tabindex", "-1"\)', js
    )


def test_wide_headings_take_their_sentence_width_beside_their_intro():
    # At the full heading size a heading wrapped into the 5/12 column ran
    # four lines beside an intro of three.
    home = HOME.read_text(encoding="utf-8")
    wide = re.search(r"@media \(min-width: 1280px\) \{(.*?)\n\}", home, re.S)
    assert (
        wide
        and "grid-template-columns: fit-content(64%) minmax(0, 1fr)" in wide.group(1)
    )


def test_the_tour_caption_keeps_the_column_of_the_tour_intro():
    # With the tour heading at its sentence width, its intro began 207px
    # right of the caption under the window, two columns in one section.
    home = HOME.read_text(encoding="utf-8")
    wide = re.search(r"@media \(min-width: 1280px\) \{(.*?)\n\}", home, re.S)
    assert wide
    rule = re.search(
        r":is\(\.tour-head, \.tour-say\) \{ grid-template-columns: ([^;]+);",
        wide.group(1),
    )
    assert rule and "var(--t-h2)" in rule.group(1)
    assert ".tour-head)" not in wide.group(1).replace(":is(.tour-head, .tour-say)", "")


def test_phone_sections_end_on_the_same_space():
    # The hero and the Wiki map ended 24px short of the section space on a
    # phone, so their next sections came 80px after them, not 112-120px.
    home = HOME.read_text(encoding="utf-8")
    narrow = "\n".join(
        re.findall(r"@media \(max-width: 860px\) \{(.*?)\n\}", home, re.S)
    )
    assert ".hero { padding-bottom: 24px; }" not in narrow
    assert ".wiki-band .nf-grid { padding-block: 36px var(--section); }" in narrow


def test_the_hero_picture_loads_first():
    # The plane waits for its big picture; start fetching it in the head.
    home = HOME.read_text(encoding="utf-8")
    head = home[: home.index("</head>")]
    assert re.search(
        r'<link rel="preload" href="/assets/home/deck/padded@2x\.webp" as="image"', head
    )


def test_a_pane_is_not_cut_for_a_wrap_that_adds_no_line():
    # Safari keeps its tags further from the window's edge; the wrap that
    # causes must not count as a taller tag, or a pane Chromium offers is
    # dead in Safari (round 18, WebKit 1288x760).
    js = (LANDING / "assets" / "home" / "deck.js").read_text(encoding="utf-8")
    assert "const was = tag.getBoundingClientRect().height;" in js
    assert "Math.max(q.getBoundingClientRect().height * 0.68, was + 2)" in js


def test_the_board_says_what_it_is_in_the_app():
    # The board is not a screen of the app (#1330): under it, one line says
    # where a kernel's readings stand in the app instead.
    home = HOME.read_text(encoding="utf-8")
    cap = re.search(
        r"<figcaption>The System ADE board.*?</figcaption>", home, re.S
    ).group(0)
    said = (
        "In the app, from the next release, a kernel's readings stand at the end"
        " of the thread that measured them."
    )
    assert said in cap
