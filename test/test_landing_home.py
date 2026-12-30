# SPDX-FileCopyrightText: 2026 CodeNib Contributors
# SPDX-License-Identifier: Apache-2.0

"""codenib.ai leads with the Mac app; the Wiki's page moved to /wiki/."""

import re
from pathlib import Path

LANDING = Path(__file__).resolve().parents[1] / "landing"
HOME = LANDING / "index.html"
WIKI = LANDING / "wiki" / "index.html"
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
    for page in (HOME, WIKI):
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
