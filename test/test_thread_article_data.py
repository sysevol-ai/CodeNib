# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""The thread context article states what its record shows.

The article draws its figures in the page from
``landing/assets/blogs/thread-context-8024.json``. These tests keep that record
consistent with the recorded run and with itself, and keep every number the
page writes out equal to it.
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from codenib.threads.events import ThreadEvent, ThreadHeader
from codenib.threads.serve import Bundle, ThreadView, _since, count_tokens

PAGE = Path("landing/blogs/thread-context-for-coding-agents/index.html")
DATA = Path("landing/assets/blogs/thread-context-8024.json")
RUN = Path("landing/assets/demos/thread-caddy-8024.json")
SCRIPT = Path("landing/assets/blogs/thread-article.js")
OMITTED = re.compile(r"\[\.\.\. \d+ chars omitted \.\.\.\]")


def _data() -> dict:
    return json.loads(DATA.read_text(encoding="utf-8"))


def _run() -> dict:
    return json.loads(RUN.read_text(encoding="utf-8"))


def _page() -> str:
    return PAGE.read_text(encoding="utf-8")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def _document(data: dict) -> str:
    return "\n".join(part["text"] for part in data["doc"])


def _part(data: dict, name: str) -> str:
    return next(part["text"] for part in data["doc"] if part["name"] == name)


def _date(at: str) -> str:
    month = ["January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December"]  # fmt: skip
    return f"{month[int(at[5:7]) - 1]} {int(at[8:10])}"


def test_the_run_is_the_recorded_one():
    data, run = _data(), _run()

    assert data["pull_request"] == run["pull_request"]
    assert data["head"] == run["head"]
    for arm, key in (("gh", "gh"), ("ctx", "codenib_threads")):
        drawn, recorded = data["run"][arm], run[key]
        assert (drawn["sent"], drawn["again"]) == (recorded["sent"], recorded["again"])
        assert len(drawn["turns"]) == len(recorded["turns"])
        for turn, source in zip(drawn["turns"], recorded["turns"], strict=True):
            assert (turn["sent"], turn["again"]) == (source["sent"], source["again"])
            assert turn["calls"] == [
                {"tool": c["tool"], "input": c["input"][:400],
                 "denied": bool(c.get("denied"))}  # fmt: skip
                for c in source.get("calls", [])
            ]


def test_the_page_states_the_run():
    data, page = _data(), _page()
    run = data["run"]
    text = _text(page)

    for arm, name in (("gh", "Reading with gh"), ("ctx", "Starting from the document")):
        turns = run[arm]["turns"]
        assert f"<b data-total>{run[arm]['sent']:,}</b>" in page
        assert f"<span data-again>{run[arm]['again']:,}</span>" in page
        assert f"{name}: {len(turns)} turns, {run[arm]['sent']:,} input tokens" in page
    assert f"{run['gh']['again']:,} of its {run['gh']['sent']:,} input tokens" in text
    assert "the agent read for seven turns" in text
    assert len(run["gh"]["turns"]) == 7


def test_the_page_says_what_the_agents_did():
    run, text = _run(), _text(_page())
    answers = {run[arm]["answer"]["symbols"][0] for arm in ("gh", "codenib_threads")}
    assert answers == {"Handler.ServeHTTP"}
    assert "Both runs named the same function to change, Handler.ServeHTTP" in text

    # "read two threads with gh: #8023 and #8443. It never read #8024 again."
    ran = [
        c["input"]
        for turn in run["codenib_threads"]["turns"]
        for c in turn.get("calls", [])
        if c["tool"] == "Bash" and not c.get("denied")
    ]
    viewed = {
        int(n) for cmd in ran for n in re.findall(r"gh (?:issue|pr) view (\d+)", cmd)
    }
    assert viewed == {8023, 8443}
    assert (
        "read two threads with gh: #8023 and #8443. It never read #8024 again" in text
    )

    # "opened it at line 645 in its third turn"
    third = run["codenib_threads"]["turns"][2]["calls"]
    assert any(
        c["tool"] == "Read" and "reverseproxy.go offset=645" in c["input"]
        for c in third
    )
    assert "opened it at line 645 in its third turn" in text


def test_the_document_parts_add_up_to_the_recorded_document():
    data, page = _data(), _page()
    total = sum(part["tokens"] for part in data["doc"])

    assert total == data["context_tokens"] == _run()["thread_context_tokens"]
    assert f"<span data-doc-total>{total:,}</span>" in page
    assert data["coverage_line"] in _document(data)
    excerpt = re.search(
        r'<pre class="excerpt wrap-text">(Coverage:.*?)</pre>', page, re.S
    )
    assert _text(excerpt.group(1)) == data["coverage_line"]
    assert data["doc"][-1]["text"].startswith(f"Cursor: {data['cursor']}")


def test_what_the_document_kept_of_each_post():
    data = _data()
    document = _document(data)
    linked = {"short": 0, "omitted": 0}
    for thread in data["threads"]:
        for post in thread["posts"]:
            if post["status"] == "omitted":
                assert f"[{post['addr']}]" not in document
                assert post["kept"] == 0
                continue
            segment = document.split(f"[{post['addr']}]", 1)[1].split("\n[#", 1)[0]
            assert bool(OMITTED.search(segment)) == (post["status"] == "short")
            assert 0 < post["kept"] <= post["tokens"]
            if post["status"] == "full":
                assert post["kept"] == post["tokens"]
        if thread["n"] != "8024":
            for post in thread["posts"]:
                if post["status"] in linked:
                    linked[post["status"]] += 1

    own = data["threads"][0]
    assert own["n"] == "8024"
    assert {post["status"] for post in own["posts"]} == {"full"}
    stated = re.search(r"(\d+) are shortened and (\d+) omitted", data["coverage_line"])
    assert (linked["short"], linked["omitted"]) == tuple(map(int, stated.groups()))

    # "#8443 and #8285 kept their first lines, and #8023 ... kept only its title"
    opening = {t["n"]: t["posts"][0] for t in data["threads"]}
    assert {n: opening[n]["kind"] for n in opening} == dict.fromkeys(opening, "opened")
    assert opening["8443"]["status"] == opening["8285"]["status"] == "short"
    assert opening["8023"]["status"] == "omitted"
    assert "#8023" in _part(data, "Linked threads")


def test_the_logs_are_folded_as_the_document_shows_them():
    data, page = _data(), _page()
    failing = _part(data, "Failing CI")
    labels = []
    for log in data["logs"]:
        assert len(log["status"]) == log["lines"]
        assert log["status"].count("s") == log["shown"]
        assert log["status"].count("c") == log["counted"]
        assert count_tokens(log["excerpt"]) == log["excerpt_tokens"]
        assert all(line in failing for line in log["excerpt"].splitlines() if line)
        assert f"[#8024/check/{log['job']}] {log['name']} failed" in failing
        counted = f" and {log['counted']} counted" if log["counted"] else ""
        labels.append(
            f"{log['name']}: {log['lines']:,} lines, {log['shown']} kept{counted}."
        )
    label = " ".join(labels)
    assert 'aria-label="' + label + '"' in page


def test_the_logged_line_falls_in_the_function_the_runs_named():
    data, page = _data(), _page()
    anchor = data["anchor"]
    (hit,) = [f for f in anchor["funcs"] if f[0] <= anchor["line"] <= f[1]]

    assert hit[2] == "Handler.ServeHTTP()"
    assert f"{anchor['file']}:{anchor['line']}:24" in _part(data, "Failing CI")
    assert {
        "path": anchor["file"], "start": hit[0], "end": hit[1],
        "symbol": hit[2], "kind": "path",
    } in data["locations"]  # fmt: skip
    assert (
        f"reverseproxy.go has {len(anchor['funcs'])} functions over "
        f"{anchor['lines']:,} lines; line {anchor['line']} falls in "
        f"Handler.ServeHTTP, lines {hit[0]} to {hit[1]}"
    ) in page
    assert f"<code>reverseproxy.go</code> · {anchor['lines']:,} lines" in page
    assert f"The {len(data['locations'])} places in the document" in page
    assert len(re.findall(r"^- ", _part(data, "Code locations"), re.M)) == len(
        data["locations"]
    )


def test_the_timeline_is_every_stored_event():
    data, page = _data(), _page()
    events = data["events"]

    assert events[-1]["a"] == data["cursor"]
    assert (
        f"<code>{data['cursor']}</code>, the newest of its {len(events)} records"
        in page
    )
    assert f"{len(events)} events · 4 threads" in page
    assert (
        f"Timeline of {len(events)} events from {_date(events[0]['at'])} to "
        f"{_date(events[-1]['at'])}, {events[-1]['at'][:4]}"
    ) in page
    assert f"with the {len(events)} events stored for the thread" in _text(page)
    assert {e["t"] for e in events} == {t["n"] for t in data["threads"]}


def test_the_timeline_counts_unread_events_as_a_cursor_does():
    # The figure sends an agent every event after the cursor's position in the
    # list; codenib threads sends those after it by (time, address).
    events = _data()["events"]
    repo = "caddyserver/caddy"
    views = [
        ThreadView(
            ThreadHeader(repo, int(n), True, "", "open", "", ""),
            [
                ThreadEvent(f"gh:{repo}{e['a']}", int(n), e["k"], "", e["at"])
                for e in events
                if e["t"] == n
            ],
        )
        for n in dict.fromkeys(e["t"] for e in events)
    ]
    bundle = Bundle(views[0], views[1:])

    assert bundle.head() == f"gh:{repo}{events[-1]['a']}"
    assert len({(e["at"], e["a"]) for e in events}) == len(events)
    for index, event in enumerate(events):
        later = _since(bundle, event["a"])
        unread = [e.address for view in later.views for e in view.events]
        assert len(unread) == len(events) - index - 1, event["a"]


def test_the_page_loads_its_own_assets_and_record():
    page, script = _page(), SCRIPT.read_text(encoding="utf-8")
    assert f'const SOURCE = "/{DATA.relative_to("landing").as_posix()}";' in script
    for path in re.findall(r'(?:src|href)="(/assets/[^"#?]+)"', page):
        assert Path("landing" + path).is_file(), path
    ids = set(re.findall(r'id="([^"]+)"', page))
    for target in re.findall(r'href="#([^"]+)"', page):
        assert target in ids, target
