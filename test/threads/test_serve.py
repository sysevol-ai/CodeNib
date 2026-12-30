# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import subprocess

import pytest

from codenib.threads.events import (
    ThreadEvent,
    ThreadHeader,
    check_outcome,
    event_address,
)
from codenib.threads.extract import clean_body, failing_lines, mentions
from codenib.threads.github_source import connect, fetch_thread
from codenib.threads.log_store import ThreadStore
from codenib.threads.serve import build_packet, count_tokens, load_bundle, short
from codenib.threads.sync import sync_thread

REPO = "acme/widget"
SOURCE = """\
def parse_config(path):
    return open(path).read()


def render(value):
    return str(value)
"""


def _event(number, kind, ident, at, body="", actor="ann", bot=False, **meta):
    return ThreadEvent(
        event_address(REPO, number, kind, ident),
        number,
        kind,
        actor,
        at,
        bot,
        body,
        meta,
    )


def _header(number, is_pr=False, title="t", links=None):
    return ThreadHeader(REPO, number, is_pr, title, "open", "ann", "2026-01-01T00:00:00Z",
                        links=links or {})  # fmt: skip


@pytest.fixture()
def checkout(tmp_path):
    repo = tmp_path / "checkout"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "config.py").write_text(SOURCE)
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"],
    ):
        subprocess.run(["git", "-C", str(repo), *args], check=True)
    return repo


@pytest.fixture()
def store(tmp_path):
    store = ThreadStore(REPO, tmp_path / "store")
    shared = "The config loader crashes on an empty file. " * 3
    store.write_header(
        _header(7, title="Crash on empty config", links={"9": "mentions"})
    )
    store.append(
        7,
        [
            _event(7, "opened", 7, "2026-01-01T00:00:00Z",
                   f"{shared}\n\nSee `parse_config` in src/config.py:2", title="Crash"),
            _event(7, "labeled", 1, "2026-01-01T00:01:00Z", label="bug"),
            _event(7, "comment", 2, "2026-01-02T00:00:00Z",
                   "> quoted earlier text\n\nWe decided to return an empty dict."),
            _event(7, "comment", 3, "2026-01-02T00:05:00Z", "coverage 91%",
                   actor="cov[bot]", bot=True),
            _event(7, "cross_reference", "9-0", "2026-01-03T00:00:00Z", **{"from": 9}),
            _event(7, "comment", 4, "2026-01-05T00:00:00Z", "Any update on this?"),
        ],
    )  # fmt: skip
    store.write_header(_header(9, is_pr=True, title="Handle empty config",
                               links={"7": "closes"}))  # fmt: skip
    store.append(
        9,
        [
            _event(9, "opened", 9, "2026-01-03T00:00:00Z", f"{shared}\n\nFixes #7."),
            _event(9, "check", 50, "2026-01-03T01:00:00Z", bot=True, name="unit",
                   conclusion="failure", sha="abc12345",
                   log="ok line\nAssertionError: expected {} in src/config.py:2\nbye"),
            _event(9, "review_comment", 60, "2026-01-04T00:00:00Z", "Use a guard here.",
                   actor="rev", path="src/config.py", line=2),
        ],
    )  # fmt: skip
    return store


def test_clean_body_and_failing_lines():
    assert clean_body("> old\n\nnew <!-- hidden -->") == "new"
    log = "\n".join(["step"] * 10 + ["error: boom"] + ["after"] * 10)
    kept = failing_lines(log, context=1)
    assert "error: boom" in kept and kept.count("\n") == 2


def test_mentions_find_paths_frames_and_symbols():
    found = mentions(
        'File "/x/src/config.py", line 2, in parse_config\n'
        "see src/app.rs:10 and `Widget::render_all` or call load_cfg()"
    )
    kinds = {(m.kind, m.path, m.line, m.symbol) for m in found}
    assert ("frame", "/x/src/config.py", 2, "parse_config") in kinds
    assert ("path", "src/app.rs", 10, "") in kinds
    assert ("symbol", "", 0, "render_all") in kinds
    assert ("symbol", "", 0, "load_cfg") in kinds


def test_append_is_idempotent_and_keeps_latest_edit(store):
    events = store.events(7)
    assert store.append(7, events) == 0
    edited = _event(7, "comment", 4, "2026-01-05T00:00:00Z", "Edited question")
    assert store.append(7, [edited]) == 1
    bodies = [e.body for e in store.events(7) if e.address.endswith("/comment/4")]
    assert bodies == ["Edited question"]


def test_packet_is_filtered_deduplicated_anchored_and_cited(store, checkout):
    packet = build_packet(load_bundle(store, 7), budget=2000, checkout=checkout)
    text = packet.text
    assert "open issue" in text and "labels: bug" in text
    assert "We decided to return an empty dict." in text
    assert "quoted earlier text" not in text  # quoted reply removed
    assert "coverage 91%" not in text  # bot removed
    assert text.count("The config loader crashes") == 3  # PR copy of the ask dropped
    assert "src/config.py:1-2 `parse_config()`" in text  # resolved to the symbol
    assert "#9 (pull request for this issue)" in text and "CI: 1 failing (unit)" in text
    assert "AssertionError" not in text.split("## Failing CI")[0]
    assert "[#9/review_comment/60] src/config.py:2 rev:\nUse a guard here." in text
    assert packet.head == event_address(REPO, 7, "comment", 4)
    assert "Coverage: complete." in text and "bot comments (1)" in text
    code = text.split("## Code\n")[1]
    assert "### src/config.py:1-2 `parse_config()`" in code
    assert "return open(path).read()" in code
    without_code = build_packet(
        load_bundle(store, 7), budget=2000, code_budget=0, checkout=checkout
    )
    assert "## Code\n" not in without_code.text
    assert without_code.tokens <= 2000 < 2000 + 1500 >= packet.tokens


def test_budget_cuts_linked_threads_before_the_thread_itself(store, checkout):
    packet = build_packet(
        load_bundle(store, 7), budget=260, code_budget=0, checkout=checkout
    )
    text = packet.text
    # The budget is a target: the thread's own posts stay whole up to three
    # times it, and linked threads give way first.
    assert packet.tokens <= 3 * 260
    assert "We decided to return an empty dict." in text and "Any update" in text
    assert "Coverage: this thread complete, linked threads partial." in text
    assert "Omitted for budget:" in text and "Linked thread content" in packet.omitted

    tiny = build_packet(load_bundle(store, 7), budget=70, code_budget=0)
    assert "Coverage: partial." in tiny.text and tiny.tokens <= 3 * 70


def test_delta_returns_only_what_followed_the_cursor(store, checkout):
    cursor = short(event_address(REPO, 9, "opened", 9))
    delta = build_packet(load_bundle(store, 7), since=cursor, checkout=checkout)
    assert "Thread update" in delta.text
    assert "Any update on this?" in delta.text
    assert "Use a guard here." in delta.text
    assert "We decided to return an empty dict." not in delta.text
    assert "## Ask" not in delta.text
    full = build_packet(load_bundle(store, 7), checkout=checkout)
    assert delta.tokens < full.tokens
    with pytest.raises(KeyError):
        build_packet(load_bundle(store, 7), since="#7/comment/999")


def test_as_of_hides_later_events_and_threads(store):
    bundle = load_bundle(store, 7, at="2026-01-02T12:00:00Z")
    assert [v.number for v in bundle.views] == [7]
    assert "Any update" not in build_packet(bundle).text


def test_as_of_hides_a_pull_request_opened_later_with_earlier_commits(store):
    # The fix's commit is dated before the pull request that carries it opens.
    store.write_header(ThreadHeader(REPO, 9, True, "Handle empty config", "open", "ann",
                                    "2026-01-03T00:00:00Z", links={"7": "closes"}))  # fmt: skip
    store.append(9, [_event(9, "commit", "c1", "2026-01-02T06:00:00Z", sha="c1")])
    cut = "2026-01-02T12:00:00Z"
    assert [v.number for v in load_bundle(store, 7, at=cut).views] == [7]
    assert load_bundle(store, 9, at=cut) is None
    opened = load_bundle(store, 7, at="2026-01-03T00:00:00Z")
    assert [v.number for v in opened.views] == [7, 9]


class _FakeClient:
    def __init__(self):
        self.calls = []

    def get(self, path):
        self.calls.append(path)
        number = int(path.rsplit("/", 1)[-1])
        if "/pulls/" in path:
            return {"merged_at": None, "base": {"sha": "b"}, "head": {"sha": "h"}}
        issue = {
            "title": f"thread {number}", "state": "open", "user": {"login": "ann"},
            "created_at": "2026-01-01T00:00:00Z", "body": "Fixes #7" if number == 9 else "x",
        }  # fmt: skip
        if number == 9:
            issue["pull_request"] = {}
        return issue if number in (7, 9) else None

    def pages(self, path, key=None):
        self.calls.append(path)
        if path.endswith("issues/7/timeline"):
            return [
                {"event": "subscribed", "created_at": "2026-01-01T00:00:01Z"},
                {"event": "commented", "id": 2, "user": {"login": "bo", "type": "Bot"},
                 "created_at": "2026-01-02T00:00:00Z", "body": "hi"},
                {"event": "cross-referenced", "created_at": "2026-01-03T00:00:00Z",
                 "actor": {"login": "ann"},
                 "source": {"issue": {"number": 9, "title": "fix", "pull_request": {}}}},
            ]  # fmt: skip
        return []

    def text(self, path):
        return None


def test_fetch_and_sync_follow_links_once(tmp_path):
    client = _FakeClient()
    header, events = fetch_thread(client, REPO, 7)
    assert [e.kind for e in events] == ["opened", "comment", "cross_reference"]
    assert events[1].is_bot and header.links == {"9": "mentions"}
    assert fetch_thread(client, REPO, 404) is None

    store = ThreadStore(REPO, tmp_path)
    written = sync_thread(client, store, 7)
    assert written == {7: 3, 9: 1}
    assert store.header(9).links == {"7": "closes"}
    assert sync_thread(client, store, 7) == {7: 0}  # nothing new, link not refetched


def test_store_rejects_paths_outside_the_root(tmp_path):
    with pytest.raises(ValueError):
        ThreadStore("../evil", tmp_path)


def test_count_tokens_is_positive():
    assert count_tokens("hello world") > 0


def test_jobs_failing_alike_are_shown_once(store):
    log = "ok\n--- FAIL: TestGuard (1.61s)\n    /home/runner/w/config_test.go:7: boom"
    other = log.replace("1.61s", "2.03s").replace("/home/runner/w/", "D:/a/w/")
    store.append(
        9,
        [
            _event(9, "check", 51, "2026-01-03T01:00:01Z", bot=True, name="linux",
                   conclusion="failure", sha="abc12345", log=log),
            _event(9, "check", 52, "2026-01-03T01:00:02Z", bot=True, name="windows",
                   conclusion="failure", sha="abc12345", log=other),
        ],
    )  # fmt: skip
    text = build_packet(load_bundle(store, 9)).text
    assert text.count("--- FAIL: TestGuard") == 1
    assert "Checks at abc12345: 3 failing, 0 passing." in text
    assert "linux failed (same failure in: windows)" in text
    assert "] unit failed\n" in text  # a different failure stays separate


def test_a_failed_job_without_a_log_never_stands_in_for_one_with_a_log(store):
    store.append(
        9,
        [
            _event(9, "check", 53, "2026-01-03T01:00:03Z", bot=True, name="required",
                   conclusion="failure", sha="abc12345", log="", log_missing=True),
        ],
    )  # fmt: skip
    text = build_packet(load_bundle(store, 9)).text
    assert "Failed, log not stored: required [#9/check/53]." in text
    assert "AssertionError: expected {}" in text  # the stored log is still shown
    assert "log no longer available" not in text


def test_pull_request_context_lists_its_own_changes_and_commented_code(store):
    store.append(
        9,
        [
            _event(9, "diff", "abc12345", "2026-01-03T00:30:00Z", bot=True,
                   sha="abc12345", files=["src/config.py", "tests/test_config.py"],
                   additions=12, deletions=3),
            _event(9, "review_comment", 61, "2026-01-04T01:00:00Z", "Name this.",
                   actor="rev", path="src/config.py", line=2,
                   hunk="@@ -1,2 +1,3 @@\n def parse_config(path):\n+    data = {}"),
        ],
    )  # fmt: skip
    text = build_packet(load_bundle(store, 9)).text
    changes = text.split("## Changes in this pull request\n")[1].split("\n##")[0]
    assert "+12/-3 in 2 files at abc12345:" in changes
    assert "- src/config.py\n- tests/test_config.py" in changes
    assert "src/config.py:2 rev:\n    |  def parse_config(path):\n" in text
    assert "    | +    data = {}\nName this." in text


def test_client_waits_out_a_rate_limit(monkeypatch):
    import io
    import urllib.error

    from codenib.threads.github_source import GitHubClient

    client = GitHubClient("token")
    waits, calls = [], []

    class _Opener:
        def open(self, request, timeout):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(
                    request.full_url, 403, "limited", {"Retry-After": "7"}, io.BytesIO()
                )
            return io.BytesIO(b'{"ok": true}')

    client._opener = _Opener()
    client._sleep = waits.append
    assert client.get("repos/acme/widget/issues/1") == {"ok": True}
    assert waits == [7] and len(calls) == 2


def test_open_pulls_on_the_same_code_are_named(store, checkout):
    from codenib.threads.in_flight import OpenPull, base_ranges, read_index, write_index

    assert base_ranges("@@ -2 +2,3 @@ def parse_config\n-x\n+y\n@@ -9,2 +11 @@") == [
        [2, 2],
        [9, 10],
    ]
    pulls = [
        OpenPull(21, "Cache parsed config", "bo", "2026-01-04T00:00:00Z",
                 files={"src/config.py": [[2, 2]]}),
        OpenPull(22, "Tidy render", "cy", "2026-01-06T00:00:00Z", draft=True,
                 files={"src/config.py": [[6, 6]]}),
        OpenPull(23, "Docs", "di", "2026-01-07T00:00:00Z", files={"README.md": [[1, 1]]}),
        OpenPull(9, "Handle empty config", "ann", "2026-01-03T00:00:00Z",
                 files={"src/config.py": [[2, 2]]}),
    ]  # fmt: skip
    write_index(store, pulls)
    packet = build_packet(
        load_bundle(store, 7), checkout=checkout, open_pulls=read_index(store)
    )
    section = packet.text.split("## Also in progress on this code\n")[1].split("\n##")[
        0
    ]
    lines = section.strip().splitlines()
    assert lines[0].startswith("- #21 (open PR by bo, updated 2026-01-04) Cache parsed")
    assert "changes `parse_config()`" in lines[0]  # same symbol ranks first
    assert (
        lines[1].startswith("- #22 (draft open PR by cy") and "also edits" in lines[1]
    )
    assert len(lines) == 2  # unrelated #23 and the linked #9 are not repeated


def test_repeated_log_errors_are_folded_so_the_summary_fits():
    log = "\n".join(
        [
            f"##[error]  #{n}: pkg/a{n}.go:{n}:3: a.F calls net.Dial"
            for n in range(1, 301)
        ]
        + ["Vulnerability #1: GO-2026-0001", "error: 1 vulnerability found"]
    )
    kept = failing_lines(log, context=0, cap=20)
    assert kept.count("calls net.Dial") == 2
    assert "[... 298 more lines like the two above ...]" in kept
    assert "error: 1 vulnerability found" in kept
    assert kept.count("\n") < 20


def test_jobs_sharing_a_name_are_all_checked(store):
    store.append(
        9,
        [
            _event(9, "check", 70, "2026-01-03T02:00:00Z", bot=True, name="test",
                   conclusion="failure", sha="def45678", log="error: matrix leg a"),
            _event(9, "check", 71, "2026-01-03T02:00:01Z", bot=True, name="test",
                   conclusion="success", sha="def45678"),
        ],
    )  # fmt: skip
    text = build_packet(load_bundle(store, 9)).text
    assert "Checks at def45678: 1 failing, 1 passing." in text
    assert "error: matrix leg a" in text


def _check(ident, name, conclusion, status="completed"):
    return {"id": ident, "name": name, "status": status, "conclusion": conclusion,
            "started_at": "2026-01-03T01:00:02Z", "app": {"slug": "actions"}}  # fmt: skip


def _synced(tmp_path, number):
    store = ThreadStore(REPO, tmp_path / "synced")
    sync_thread(connect(), store, number)
    return load_bundle(store, number)


def _status(text):
    return next(line for line in text.splitlines() if line.startswith("Status"))


@pytest.mark.parametrize(
    ("conclusion", "outcome"),
    [
        ("success", "passed"),
        ("failure", "failed"),
        ("timed_out", "failed"),
        ("cancelled", "did not finish"),
        ("action_required", "did not finish"),
        ("stale", "did not finish"),
        ("a conclusion GitHub adds later", "did not finish"),
        ("skipped", "skipped"),
        ("neutral", "neutral"),
        ("in_progress", "still running"),
        ("waiting", "still running"),
        ("?", "still running"),
        (None, "still running"),
    ],
)
def test_only_success_is_a_pass(conclusion, outcome):
    assert check_outcome(conclusion) == outcome


def test_a_check_that_did_not_finish_is_named_when_none_failed(github, tmp_path):
    github.check_conclusion = "success"
    github.extra_checks = [
        _check(502, "Build the macOS app", "cancelled"),
        _check(503, "deploy", "action_required"),
        _check(504, "publish", "skipped"),
        _check(505, "scan", "neutral"),
        _check(506, "docs", None, status="waiting"),
    ]
    text = build_packet(_synced(tmp_path, 9)).text
    assert (
        "CI: 7 checks, none failing, 2 did not finish (Build the macOS app: "
        "cancelled, deploy: action required), 1 running, 1 neutral, 1 skipped"
    ) in _status(text)
    # Everything but the passing checks is in that line, so this stays true.
    assert "quoted replies, passing CI. Reading #9" in text


def test_checks_that_all_passed_read_as_before(github, tmp_path):
    github.check_conclusion = "success"
    text = build_packet(_synced(tmp_path, 9)).text
    assert _status(text).split("CI: ")[1].startswith("2 checks, none failing · ")
    assert "did not finish" not in text


def test_unfinished_and_skipped_checks_are_not_counted_as_passing(github, tmp_path):
    github.extra_checks = [
        _check(502, "Build the macOS app", "cancelled"),
        _check(503, "publish", "skipped"),
        _check(504, "docs", None, status="in_progress"),
    ]
    text = build_packet(_synced(tmp_path, 9)).text
    assert (
        "Checks at head111: 1 failing, 1 passing, 1 did not finish, 1 running, "
        "1 skipped. Did not finish: Build the macOS app (cancelled) [#9/check/502]."
    ) in text
    assert (
        "CI: 1 failing (unit), 1 did not finish (Build the macOS app: cancelled)"
        in _status(text)
    )


def test_a_long_list_of_unfinished_checks_says_how_many_it_leaves_out(github, tmp_path):
    github.extra_checks = [_check(510 + n, f"leg {n}", "cancelled") for n in range(11)]
    text = build_packet(_synced(tmp_path, 9)).text
    assert "11 did not finish (leg 0: cancelled, " in _status(text)
    assert "leg 3: cancelled and 7 more)" in _status(text)
    assert "leg 7 (cancelled) [#9/check/517] and 3 more." in text


def test_coverage_says_when_the_budget_drops_an_unfinished_check(github, tmp_path):
    github.check_conclusion = "cancelled"
    bundle = _synced(tmp_path, 7)
    seen = set()
    for budget in range(20, 400, 20):
        text = build_packet(bundle, budget=budget).text
        named = "1 did not finish (unit: cancelled)" in text
        left_out = (
            "passing CI and, for budget, 1 check of linked threads that did not finish"
            in text
        )
        assert named != left_out, budget
        seen.add(named)
    assert seen == {True, False}  # the range covers both cases


def _linked_store(tmp_path):
    """#812 links an issue (#790) whose bug report is its oldest post, and the
    pull request (#801) that fixed it."""

    store = ThreadStore(REPO, tmp_path / "linked")
    store.write_header(_header(812, title="Config reload loses the last line",
                               links={"790": "mentions", "801": "mentions"}))  # fmt: skip
    store.append(812, [
        _event(812, "opened", 812, "2026-03-01T00:00:00Z",
               "Reloading the config drops its last line. " * 30),
        _event(812, "comment", 1, "2026-03-02T00:00:00Z",
               "Same root cause as #790, I think. " * 10),
    ])  # fmt: skip
    store.write_header(_header(790, title="Parser drops the trailing newline"))
    report = (
        "The parser drops the trailing newline when a file does not end with one. "
        "Steps to reproduce: write `a = 1` without a newline, then print it back. "
        + "More detail on the reproduction. " * 60
    )
    store.append(790, [
        _event(790, "opened", 790, "2026-01-01T00:00:00Z", report),
        _event(790, "comment", 1, "2026-01-02T00:00:00Z",
               "I can reproduce this on 3.12 with a longer file. " * 25, actor="bo"),
        _event(790, "comment", 2, "2026-01-03T00:00:00Z",
               "It happens in the tokenizer, not the printer. " * 30, actor="cy"),
        _event(790, "comment", 3, "2026-01-05T00:00:00Z", "Fixed, see #801.",
               actor="mae"),
    ])  # fmt: skip
    store.write_header(_header(801, is_pr=True, title="Keep the trailing newline"))
    store.append(801, [
        _event(801, "opened", 801, "2026-01-05T00:00:00Z",
               "## Summary\n\n- [x] Bug fix\n\nKeeps the newline the tokenizer used "
               "to strip, so a file without one round-trips. Fixes #790.\n\n"
               + "Notes on the approach. " * 40),
    ])  # fmt: skip
    return store


def test_a_linked_threads_opening_post_keeps_its_first_line(tmp_path, monkeypatch):
    from codenib.threads import serve

    # The same counts with or without tiktoken installed.
    monkeypatch.setattr(serve, "count_tokens", lambda text: (len(text) + 3) // 4)
    store = _linked_store(tmp_path)
    bundle = load_bundle(store, 812)

    tight = build_packet(bundle, budget=800, code_budget=0).text
    linked = tight.split("## Linked thread content")[1]
    # Newest first alone kept "Fixed, see #801." and dropped the report it
    # answers, the oldest post. Each opening post now keeps its first line.
    assert "Fixed, see #801." in linked
    assert (
        "[#790/opened/790] 2026-01-01 ann:\nParser drops the trailing newline — "
        "The parser drops the trailing newline when a file does not end with one."
    ) in linked
    assert "More detail on the reproduction." not in linked
    # A pull request's template headings and checkboxes are not its summary.
    assert (
        "Keep the trailing newline — Keeps the newline the tokenizer used to "
        "strip, so a file without one round-trips." in linked
    )
    assert "chars omitted ...]" in linked
    assert "linked threads partial" in tight

    # One shortened post is counted in the singular.
    one = build_packet(bundle, budget=700, code_budget=0).text
    assert "linked threads' posts, 1 is shortened and" in one

    roomy = build_packet(bundle, budget=20_000, code_budget=0).text
    # With room, the whole post is there once, and no stand-in beside it.
    assert "More detail on the reproduction." in roomy
    assert "Parser drops the trailing newline — The parser" not in roomy
    assert "Coverage: complete." in roomy


def test_linked_order_puts_the_closed_issue_first():
    from codenib.threads.serve import linked_numbers

    # caddyserver/caddy#8024 fixed #8023, then mentioned two newer pull
    # requests. Most recent first put #8023 last, and the issue the pull
    # request exists to fix lost its one-line stand-in when the budget ran out.
    header = _header(30, is_pr=True,
                     links={"10": "closes", "20": "mentions", "25": "mentions"})  # fmt: skip
    events = [
        _event(30, "cross_reference", "10-0", "2026-01-01T00:00:00Z", **{"from": 10}),
        _event(30, "cross_reference", "20-0", "2026-01-05T00:00:00Z", **{"from": 20}),
        _event(30, "cross_reference", "25-0", "2026-01-09T00:00:00Z", **{"from": 25}),
    ]
    assert linked_numbers(header, events) == [10, 25, 20]
    # Without a closing link the order is unchanged: most recent first.
    plain = _header(50, links={"20": "mentions", "25": "mentions"})
    events = [
        _event(50, "cross_reference", "20-0", "2026-01-05T00:00:00Z", **{"from": 20}),
        _event(50, "cross_reference", "25-0", "2026-01-09T00:00:00Z", **{"from": 25}),
    ]
    assert linked_numbers(plain, events) == [25, 20]
