# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""`codenib threads page`: one thread as an HTML file for someone else to read."""

from datetime import datetime, timezone
from html.parser import HTMLParser

import pytest

from codenib.cli import run
from codenib.threads import page as pages
from codenib.threads.events import ThreadEvent, ThreadHeader
from codenib.threads.page import Place, ThreadPage, diff_rows, parse_target, web_root
from codenib.threads.page_text import render
from codenib.threads.serve import ThreadView

REPO = "acme/widget"
WEB = f"https://github.com/{REPO}"
_VOID = {"br", "hr", "meta"}


class Outline(HTMLParser):
    """Every element with its attributes, and whether each one is closed."""

    def __init__(self, source):
        super().__init__()
        self.tags, self.open, self.balanced = [], [], True
        self.feed(source)
        self.close()
        self.balanced = self.balanced and not self.open

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in _VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.balanced = False


# ---------------------------------------------------------- what people wrote


@pytest.mark.parametrize(
    "hostile",
    [
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "<a href='javascript:alert(1)' onclick=alert(1)>a</a>",
        "[a](javascript:alert(1)) [b](data:text/html,<script>)",
        "<svg onload=alert(1)><style>body{display:none}</style></svg>",
        "<iframe src=https://evil.example></iframe><form action=x><input></form>",
        "</div></section></main><h1 style=position:fixed>mine</h1>",
        "<details><summary>never closed\n\n- <table><tr><td>",
        "<td>a stray cell</td><tr><li>",
        "<plaintext>the rest",
        "<!-- never closed",
        "<style>*{display:none}",
    ],
)
def test_a_post_cannot_leave_its_place_run_or_load(hostile):
    outline = Outline(render(hostile, WEB))
    assert outline.balanced
    for tag, attrs in outline.tags:
        assert tag not in {"script", "style", "img", "iframe", "svg", "form", "input"}
        assert tag not in {"div", "section", "h1", "h2", "h3"}
        assert set(attrs) <= {"href", "rel", "style", "start", "open"}
        assert attrs.get("href", "https://").startswith(("https://", "http://"))
        assert "position" not in attrs.get("style", "")


def test_ordinary_github_text_keeps_its_shape():
    html = render(
        "First line\nsecond, see #12 and other/repo#3.\n\n"
        "- [x] done\n- [ ] `#4` to do\n\n"
        "| a | b |\n|---|--:|\n| 1 | x |\n\n"
        "> [!NOTE]\n> careful\n\n"
        "![a chart](https://example.com/c.png) https://example.com/x_(y).",
        WEB,
    )
    assert "First line<br>" in html
    assert f'href="{WEB}/issues/12"' in html
    assert 'href="https://github.com/other/repo/issues/3"' in html
    assert "☑ done" in html and "☐ <code>#4</code> to do" in html
    assert '<td style="text-align:right">x</td>' in html
    assert "<strong>Note</strong>" in html
    assert ">Image: a chart</a>" in html
    assert 'href="https://example.com/x_(y)"' in html


def test_a_badge_is_the_word_it_shows():
    html = render(
        "<sub><sub>![P2 Badge](https://img.shields.io/badge/P2-yellow)</sub></sub>", WEB
    )
    assert html == "<p><sub>P2</sub></p>"


# --------------------------------------------------------------- which thread


def test_a_thread_is_named_by_link_or_number():
    link = "https://github.com/acme/widget/pull/9/files#diff-1"
    assert parse_target(link) == ("github.com", REPO, 9)
    assert parse_target("github.com/acme/widget/issues/7?x=1") == (
        "github.com",
        REPO,
        7,
    )
    assert parse_target("acme/widget#9") == ("", REPO, 9)
    assert parse_target("#9") == parse_target("9") == ("", "", 9)
    for wrong in ("https://github.com/acme/widget", "nine", ""):
        with pytest.raises(ValueError, match="not a pull request or issue"):
            parse_target(wrong)


def test_a_token_goes_only_to_the_host_the_api_serves():
    assert web_root("https://api.github.com", "github.com") == "https://github.com"
    enterprise = "https://git.corp.example/api/v3"
    assert web_root(enterprise, "git.corp.example") == "https://git.corp.example"
    with pytest.raises(ValueError, match="pass --api-url"):
        web_root("https://api.github.com", "git.corp.example")


# -------------------------------------------------------------- the whole page


@pytest.fixture()
def page(github, tmp_path, capsys):
    def make(target=f"{WEB}/pull/9", code=0):
        capsys.readouterr()
        out = tmp_path / "page.html"
        status = run(["threads", "page", target, "--output", str(out)])
        said = capsys.readouterr()
        assert status == code, said.err
        make.err = said.err
        return out.read_text(encoding="utf-8") if code == 0 else ""

    make.github = github
    return make


def answers(github, changes):
    """Have the stand-in answer some paths differently."""

    before = github.routes

    def routes(path, query, base):
        found = before(path, query, base)
        change = changes.get(path.removeprefix(f"/repos/{REPO}/"))
        return change(found) if change else found

    github.routes = routes


def test_a_pull_request_becomes_one_page_that_loads_nothing(page):
    html = page()
    outline = Outline(html)
    assert outline.balanced
    assert not [t for t, a in outline.tags if t in {"script", "img", "link"}]
    assert not [a for _, a in outline.tags if "src" in a]
    assert "default-src 'none'" in html
    # Where it stands, before anything else.
    top = html[: html.index("<main>")]
    assert "Handle empty config" in top and '<span class="state open">Open' in top
    assert "Changes asked for</span> by rev" in top
    assert "1 with no reply</a>" in top
    assert '<span class="bad">1 failed</span> (unit), 1 passed' in top
    assert "Crash on empty config" in top  # the issue it closes
    # The failure, the change and what was said.
    assert "--- FAIL: TestParse" in html
    assert "<b>rev</b> <span>member</span> asked for changes" in html
    assert "Please add a test." in html
    assert "It crashes in <code>parse_config</code>" in html
    assert "test-token" not in html


def test_a_review_comment_stands_under_the_line_it_is_on(page):
    html = page()
    line = html.index("data-n=2>+b")
    assert line < html.index("Guard here.")
    assert "earlier version" not in html
    assert f'href="{WEB}/pull/9#discussion_r60"' in html


def test_a_comment_on_a_removed_line_and_its_reply(page):
    def comments(found):
        reply = {
            **found[0],
            "id": 61,
            "in_reply_to_id": 60,
            "user": {"login": "ann", "type": "User"},
            "body": "Done.",
            "created_at": "2026-01-05T00:00:00Z",
        }
        return [{**found[0], "side": "LEFT"}, reply]

    answers(page.github, {"pulls/9/comments": comments})
    html = page()
    removed, added = html.index("data-n=2>-a"), html.index("data-n=2>+b")
    assert removed < html.index("Guard here.") < html.index("Done.") < added
    assert "1 comment on the code</a>, each with a reply" in html


def test_a_comment_whose_line_has_changed_brings_its_own_lines(page):
    def moved(found):
        return [{**found[0], "line": None, "original_line": 2}]

    answers(page.github, {"pulls/9/comments": moved})
    html = page()
    note = html.index("On an earlier version of this file")
    assert note < html.index("+    x = 1") < html.index("Guard here.")


def test_a_comment_on_a_file_that_left_the_change_is_kept(page):
    def gone(found):
        return [{**found[0], "path": "src/gone.py"}]

    answers(page.github, {"pulls/9/comments": gone})
    html = page()
    assert "no longer part of the change" in html and "Guard here." in html


def test_what_bots_said_is_folded_and_not_dropped(page):
    html = page(f"{REPO}#7")
    assert "What was reported" in html and "Return an empty dict." in html
    assert "1 post by bots" in html
    fold = html.index("1 post by bots")
    assert html.index("triaged") > fold > html.index("Return an empty dict.")
    # The pull request that would close it is still open.
    assert "<dt>Open pull request</dt>" in html and "Handle empty config" in html
    assert "Closed by" not in html


def test_links_past_the_most_a_page_shows_are_counted(page):
    user = {"login": "ann", "type": "User"}

    def many(found):
        return found + [
            {
                "event": "cross-referenced",
                "actor": user,
                "created_at": "2026-01-05T00:00:00Z",
                "source": {"issue": {"number": 100 + n, "title": "x"}},
            }
            for n in range(10)
        ]

    answers(page.github, {"issues/9/timeline": many})
    # Ten that mention it and the one it closes; a page shows eight.
    assert "3 more linked threads</a> on GitHub" in page()


def test_a_cancelled_check_is_not_counted_as_passed(page):
    page.github.check_conclusion = "cancelled"
    html = page()
    assert '<span class="warn">1 did not finish</span> (unit), 1 passed' in html
    assert "What fails" not in html


def test_only_a_check_that_succeeded_is_counted_as_passed(page):
    page.github.check_conclusion = "success"
    page.github.extra_checks = [
        {"id": 510 + n, "name": name, "status": status, "conclusion": conclusion,
         "started_at": "2026-01-03T01:00:02Z", "app": {"slug": "actions"}}
        for n, (name, status, conclusion) in enumerate([
            ("scan", "completed", "neutral"),
            ("publish", "completed", "skipped"),
            ("docs", "waiting", None),
        ])
    ]  # fmt: skip
    assert "1 still running, 2 passed, 1 neutral, 1 skipped" in page()


def test_a_private_repository_is_marked(page):
    def private(found):
        repo = {"full_name": "Acme/Widget", "private": True}
        return {
            **found,
            "draft": True,
            "base": {"sha": "b", "ref": "main", "repo": repo},
        }

    answers(page.github, {"pulls/9": private})
    html = page()
    assert "Private repository" in html and "Acme/Widget" in html
    assert '<span class="state draft">Draft' in html
    assert "send it only to people who may read them" in page.err


def test_errors_say_what_to_do(page):
    page(f"{WEB}/pull/404", code=2)
    assert "acme/widget#404 was not found, or your token cannot read it" in page.err
    page("https://github.com/acme", code=2)
    assert "not a pull request or issue" in page.err


def test_the_file_is_named_after_the_thread(page, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert run(["threads", "page", "9", "--repo", REPO]) == 0
    assert (tmp_path / "widget-pr-9.html").exists()
    assert run(["threads", "page", "#7", "--repo", REPO, "--output", "-"]) == 0
    assert capsys.readouterr().out.rstrip().endswith("</html>")
    assert run(["threads", "page", f"{WEB}/pull/9", "--repo", "acme/other"]) == 2


# ---------------------------------------------------------------- long changes


def long_page(lines, files=1, comment_at=0):
    patch = f"@@ -0,0 +1,{lines} @@\n" + "\n".join(f"+line {n}" for n in range(lines))
    events, places = [], {}
    if comment_at:
        address = f"gh:{REPO}#9/review_comment/60"
        events.append(
            ThreadEvent(
                address,
                9,
                "review_comment",
                "rev",
                "2026-01-04T00:00:00Z",
                body="Here.",
            )
        )
        places[60] = Place("f0.py", comment_at)
    header = ThreadHeader(REPO, 9, True, "Long", "open", "ann", "2026-01-03T00:00:00Z")
    return ThreadPage(
        ThreadView(header, events),
        f"{WEB}/pull/9",
        REPO,
        datetime(2026, 1, 5, tzinfo=timezone.utc),
        files=[
            {
                "filename": f"f{n}.py",
                "patch": patch,
                "additions": lines,
                "changes": lines,
            }
            for n in range(files)
        ],
        places=places,
    )


def test_a_long_diff_is_folded_down_to_the_commented_lines():
    html = pages.render_page(long_page(900, comment_at=700))
    fold = html.index("692 lines of the diff")
    assert fold < html.index("+line 690") < html.index("</details>", fold)
    assert html.index("</details>", fold) < html.index("+line 699")
    assert html.index("+line 699") < html.index("Here.")
    assert html.index("Here.") < html.index("200 lines of the diff")
    assert Outline(html).balanced


def test_a_change_too_long_for_a_page_says_what_is_left(monkeypatch):
    monkeypatch.setattr(pages, "MAX_FILE_LINES", 100)
    monkeypatch.setattr(pages, "MAX_DIFF_LINES", 150)
    html = pages.render_page(long_page(500, files=45, comment_at=300))
    assert html.count("<span class=a ") == 148  # two of the 150 are headings
    assert "401 more lines of this file" in html  # its heading was shown too
    assert "On a line that is not shown here" in html and "Here." in html
    assert "5 more files</summary>" in html


def test_characters_that_reorder_code_are_shown_by_name():
    changed = long_page(1)
    changed.files[0]["patch"] = "@@ -0,0 +1,1 @@\n+if ok:\u202e # deny"
    html = pages.render_page(changed)
    assert "+if ok:[U+202E] # deny" in html and "\u202e" not in html


def test_diff_rows_number_both_sides():
    rows = diff_rows("@@ -3,2 +3,2 @@ def f\n keep\n-old\n+new\n\\ No newline at end")
    assert [(r.sign, r.old, r.new) for r in rows] == [
        ("@", 0, 0),
        (" ", 3, 3),
        ("-", 4, 0),
        ("+", 0, 4),
        ("\\", 0, 0),
    ]
