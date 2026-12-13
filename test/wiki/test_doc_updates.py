# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What a thread taught becomes checked edits to the repository's own docs."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from codenib.wiki import doc_updates as core
from codenib.wiki import trajectories

RULES = "# Rules\n\n- Run `make test` before you push.\n- Keep lines short.\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    (path / "pkg").mkdir(parents=True)
    (path / "other").mkdir()
    (path / "CLAUDE.md").write_text(RULES)
    (path / "pkg" / "CLAUDE.md").write_text("# pkg\n\n- The cache keys on path.\n")
    (path / "other" / "AGENTS.md").write_text("# other\n\n- Unrelated rule.\n")
    (path / "README.md").write_text("# Demo\n\nA demo.\n")
    (path / "pkg" / "a.py").write_text("x = 1\n")
    return path


def _update(**fields) -> dict:
    return {
        "path": "CLAUDE.md",
        "kind": "gotcha",
        "why": "Saves a failed push.",
        "evidence": "person: tests failed on CI",
        "old": "- Run `make test` before you push.",
        "new": "- Run `make test` before you push; CI runs the same target.",
        "anchors": ["Makefile"],
        **fields,
    }


def test_a_replacement_applies_with_its_diff(repo: Path) -> None:
    edits, dropped = core.check_updates(repo, [_update()])
    assert dropped == []
    [edit] = edits
    assert edit["path"] == "CLAUDE.md"
    assert "-- Run `make test` before you push.\n" in edit["diff"]
    assert (
        "+- Run `make test` before you push; CI runs the same target.\n" in edit["diff"]
    )
    # Nothing is written until the person applies it.
    assert (repo / "CLAUDE.md").read_text() == RULES
    assert core.apply_edits(repo, edits) == ["CLAUDE.md"]
    assert "CI runs the same target" in (repo / "CLAUDE.md").read_text()


@pytest.mark.parametrize(
    "fields, reason",
    [
        ({"old": "- Not in the file."}, "not in the file"),
        ({"old": "- "}, "more than once"),
        ({"path": "../outside.md"}, "inside the repository"),
        ({"path": ".codenib/notes.md", "old": ""}, "not a document"),
        ({"path": "pkg/a.py"}, "Markdown"),
        ({"path": "docs/new.md", "old": ""}, "no such document"),
        ({"new": "  "}, "empty"),
        ({"new": "- Run `make test` before you push."}, "changes nothing"),
    ],
)
def test_updates_that_cannot_apply_are_dropped(
    repo: Path, fields: dict, reason: str
) -> None:
    edits, [dropped] = core.check_updates(repo, [_update(**fields)])
    assert edits == []
    assert reason in dropped["reason"]


def test_a_folder_may_get_its_own_agent_file_and_appends_go_last(repo: Path) -> None:
    (repo / "lib").mkdir()
    edits, dropped = core.check_updates(
        repo,
        [
            _update(path="lib/CLAUDE.md", old="", new="# lib\n\n- Rule.\n"),
            _update(path="README.md", old="", new="## Running\n\n`demo run`"),
        ],
    )
    assert dropped == []
    assert edits[0]["creates"] is True
    core.apply_edits(repo, edits)
    assert (repo / "lib" / "CLAUDE.md").read_text() == "# lib\n\n- Rule.\n"
    assert (
        repo / "README.md"
    ).read_text() == "# Demo\n\nA demo.\n\n## Running\n\n`demo run`\n"


def test_edits_to_one_file_build_on_each_other(repo: Path) -> None:
    edits, dropped = core.check_updates(
        repo,
        [
            _update(),
            _update(old="- Keep lines short.", new="- Keep lines under 88 characters."),
        ],
    )
    assert dropped == []
    core.apply_edits(repo, edits)
    text = (repo / "CLAUDE.md").read_text()
    assert "CI runs the same target" in text and "88 characters" in text


def test_at_most_three_updates(repo: Path) -> None:
    many = [_update(path="README.md", old="", new=f"Note {n}") for n in range(5)]
    edits, dropped = core.check_updates(repo, many)
    assert len(edits) == core.MAX_UPDATES
    assert all("more updates" in d["reason"] for d in dropped)


def test_nothing_is_written_when_a_file_changed_underneath(repo: Path) -> None:
    edits, _ = core.check_updates(
        repo,
        [
            _update(path="README.md", old="A demo.", new="A small demo."),
            _update(),
        ],
    )
    (repo / "CLAUDE.md").write_text("# Rules\n\nRewritten by hand.\n")
    with pytest.raises(core.DocConflict):
        core.apply_edits(repo, edits)
    assert (repo / "README.md").read_text() == "# Demo\n\nA demo.\n"


def test_the_prompt_shows_the_rules_that_govern_the_touched_files(repo: Path) -> None:
    thread = trajectories.Thread(
        "claude-code",
        "s1",
        title="Cache",
        turns=[
            trajectories.Turn("person", "fix the cache"),
            trajectories.Turn("agent", "done", final=True),
        ],
        edited=["pkg/a.py"],
    )
    prompt = core.build_prompt(repo, thread, 0)
    assert "=== CLAUDE.md ===" in prompt
    assert "=== pkg/CLAUDE.md ===\n# pkg" in prompt
    assert "Unrelated rule" not in prompt
    assert "Other agent instruction files: other/AGENTS.md" in prompt
    assert "- README.md: Demo" in prompt
    assert "fix the cache" in prompt


def _thread() -> trajectories.Thread:
    return trajectories.Thread(
        "claude-code",
        "s1",
        title="Push",
        turns=[trajectories.Turn("person", "push it")],
    )


def test_a_proposal_goes_from_thread_to_review_to_files(repo: Path) -> None:
    store = core.ProposalStore(repo)
    seen: list = []

    def ask(agent, system, prompt, where):
        seen.append((agent, system))
        return {
            "updates": [_update(), _update(old="- Nope.")],
            "summary": "CI runs make test.",
        }

    proposal = core.begin(store, _thread(), "claude-code")
    assert store.ledger()["threads"]["claude-code:s1"]["status"] == "working"
    done = core.finish(store, proposal, _thread(), ask=ask)
    assert done["status"] == "needs_review"
    assert len(done["edits"]) == 1 and len(done["dropped"]) == 1
    assert "You can read the repository" in seen[0][1]
    assert store.get(done["id"])["status"] == "needs_review"

    applied = core.decide(store, done["id"], "accept", [0])
    assert applied["status"] == "applied" and applied["written"] == ["CLAUDE.md"]
    assert store.ledger()["threads"]["claude-code:s1"]["status"] == "applied"
    with pytest.raises(ValueError):
        core.decide(store, done["id"], "reject")


def test_a_thread_that_taught_nothing_proposes_nothing(repo: Path) -> None:
    store = core.ProposalStore(repo)
    proposal = core.begin(store, _thread(), "codex")
    done = core.finish(
        store,
        proposal,
        _thread(),
        ask=lambda *a: {"updates": [], "summary": "Routine fix."},
    )
    assert done["status"] == "nothing"
    with pytest.raises(ValueError):
        core.decide(store, done["id"], "accept")


def test_an_agent_failure_is_recorded(repo: Path) -> None:
    store = core.ProposalStore(repo)

    def ask(*_):
        raise RuntimeError("Claude Code is not installed on this Mac")

    done = core.finish(
        store, core.begin(store, _thread(), "claude-code"), _thread(), ask=ask
    )
    assert done["status"] == "failed"
    assert "not installed" in done["error"]


def test_reject_leaves_the_files_alone(repo: Path) -> None:
    store = core.ProposalStore(repo)
    done = core.finish(
        store,
        core.begin(store, _thread(), "claude-code"),
        _thread(),
        ask=lambda *a: {"updates": [_update()], "summary": ""},
    )
    assert core.decide(store, done["id"], "reject")["status"] == "rejected"
    assert (repo / "CLAUDE.md").read_text() == RULES


def test_names_the_checkout_lacks_are_flagged(repo: Path) -> None:
    import subprocess

    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "pkg" / "a.py").write_text("def real_helper():\n    return 1\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    edits, _ = core.check_updates(
        repo,
        [
            _update(
                path="pkg/CLAUDE.md",
                old="",
                new="- Call `real_helper()` from `pkg/a.py`, never `ghostHelper`"
                " or `pkg/gone.py`.",
            )
        ],
    )
    assert edits[0]["unverified"] == ["ghostHelper", "pkg/gone.py"]


def test_a_module_or_a_name_in_a_file_not_committed_yet_is_found(
    repo: Path,
) -> None:
    import subprocess

    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    # The session wrote these and did not commit them.
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n")
    (repo / "pkg" / "a.py").write_text("def fresh_helper():\n    return 1\n")
    edits, _ = core.check_updates(
        repo,
        [
            _update(
                path="CLAUDE.md",
                old="",
                new="- Plain pytest imports the installed `calc`; call "
                "`fresh_helper()`, not `ghostHelper`.",
            )
        ],
    )
    assert edits[0]["unverified"] == ["ghostHelper"]


def test_every_store_of_a_repository_shares_one_ledger_lock(repo: Path) -> None:
    reader, request = core.ProposalStore(repo), core.ProposalStore(repo)
    assert reader.lock is request.lock
    request.ledger()

    with reader.lock:
        noting = threading.Thread(
            target=request.note_thread, args=("claude-code:s1",), kwargs={"x": 1}
        )
        noting.start()
        noting.join(0.2)
        # The other store waits while one is changing the ledger.
        assert noting.is_alive()
        data = reader.ledger()
        data["watching"] = False
        reader.save_ledger(data)
    noting.join(5)

    ledger = core.ProposalStore(repo).ledger()
    assert ledger["watching"] is False
    assert ledger["threads"]["claude-code:s1"]["x"] == 1


def test_seen_in_keeps_only_the_sessions_that_were_shown(repo: Path) -> None:
    shown = {"s:b": {"key": "s:b", "agent": "codex", "started": "", "title": "B"}}
    [edit], _ = core.check_updates(
        repo, [_update(seen_in=["s:b", "`s:b`", "s:made-up"])], shown
    )
    assert edit["recurs"] == [shown["s:b"]]
    [plain], _ = core.check_updates(repo, [_update()])
    assert plain["recurs"] == []


# --- Other sessions on the same code, from the session memory ---------------

RETRY = """\
class Retrier:
    def run(self, func):
        for attempt in range(7):
            try:
                return func(attempt)
            except ValueError:
                continue


def unrelated_helper():
    return 1
"""


def _git(repo: Path, *args: str) -> None:
    import subprocess

    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@t",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        check=True,
        capture_output=True,
    )


def _session(repo: Path, name: str, asked: str, answer: str, at: str) -> None:
    import json
    import os

    folder = (
        Path(os.environ["CLAUDE_CONFIG_DIR"])
        / "projects"
        / trajectories.claude_slug(repo.resolve())
    )
    folder.mkdir(parents=True, exist_ok=True)
    records = [
        {
            "type": "user",
            "sessionId": name,
            "timestamp": at,
            "cwd": str(repo),
            "origin": {"kind": "human"},
            "message": {"role": "user", "content": asked},
        },
        {
            "type": "assistant",
            "sessionId": name,
            "timestamp": at,
            "message": {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "Read",
                        "input": {"file_path": str(repo / "retryx" / "retry.py")},
                    },
                    {"type": "text", "text": answer},
                ],
            },
        },
    ]
    (folder / f"{name}.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in records)
    )


@pytest.fixture
def remembered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    path = (tmp_path / "shop").resolve()
    (path / "retryx").mkdir(parents=True)
    (path / "retryx" / "retry.py").write_text(RETRY)
    (path / "CLAUDE.md").write_text(RULES)
    _git(path, "init", "-q")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "retry")
    _session(
        path,
        "earlier",
        "Why does Retrier.run stop at seven attempts?",
        "Seven is the cap the payment API allows; a higher cap gets us blocked.",
        "2026-11-01T10:00:00Z",
    )
    _session(
        path,
        "today",
        "Raise the attempts in Retrier.run to ten",
        "Ten attempts got the client blocked again; kept seven.",
        "2026-12-01T10:00:00Z",
    )
    return path


def _loaded(repo: Path, name: str) -> trajectories.Thread:
    thread = trajectories.load(repo, f"claude-code:{name}")
    assert thread is not None
    return thread


def test_other_sessions_on_the_same_code_are_found_but_not_the_thread(
    remembered: Path,
) -> None:
    text, shown = core.other_sessions(remembered, _loaded(remembered, "today"))
    assert list(shown) == ["s:earlier"]
    assert shown["s:earlier"]["agent"] == "claude-code"
    assert shown["s:earlier"]["title"].startswith("Why does Retrier.run stop")
    assert "record s:earlier" in text
    assert "the cap the payment API allows" in text
    assert "Raise the attempts" not in text  # the thread itself
    assert "codenib memory show" not in text  # the reading agent cannot run it


def test_finish_shows_the_other_sessions_and_keeps_where_the_lesson_recurs(
    remembered: Path,
) -> None:
    thread = _loaded(remembered, "today")
    store = core.ProposalStore(remembered)
    proposal = core.begin(store, thread, "claude-code")
    prompts: list = []

    def ask(agent, system, prompt, repo):
        prompts.append(prompt)
        return {
            "summary": "The cap is the API's.",
            "updates": [
                _update(
                    kind="decision",
                    old="",
                    new="- `Retrier.run` stops at seven attempts: the payment API blocks more.",
                    seen_in=["s:earlier"],
                )
            ],
        }

    done = core.finish(store, proposal, thread, ask=ask)
    assert "Other sessions in this repository on the same code" in prompts[0]
    assert "record s:earlier" in prompts[0]
    assert done["others"] == 1
    [edit] = done["edits"]
    assert [r["key"] for r in edit["recurs"]] == ["s:earlier"]


def test_outside_git_no_other_sessions_are_looked_for(repo: Path) -> None:
    thread = trajectories.Thread("claude-code", "x", turns=[])
    assert core.other_sessions(repo, thread) == ("", {})


def test_a_session_that_shares_no_code_is_not_shown(remembered: Path) -> None:
    _session(
        remembered,
        "chatter",
        "Could you merge the PR and tidy the release notes?",
        "Merged; the release notes are tidy.",
        "2026-11-15T10:00:00Z",
    )
    thread = trajectories.Thread(
        "claude-code",
        "elsewhere",
        turns=[trajectories.Turn("person", "Merge the PR and tidy the release notes")],
    )
    assert core.other_sessions(remembered, thread) == ("", {})


# --- References that no longer hold ------------------------------------------


@pytest.fixture
def tracked(repo: Path) -> Path:
    _git(repo, "init", "-q")
    (repo / "pkg" / "caches.py").write_text("def warm():\n    return 1\n")
    (repo / "README.md").write_text(
        "# Demo\n\nThe cache lives in `pkg/cache.py`; see [the rules](CLAUDE.md).\n"
    )
    _git(repo, "add", "-A")
    return repo


def test_an_edit_is_checked_against_the_code_where_its_document_is(
    tracked: Path,
) -> None:
    [edit], _ = core.check_updates(
        tracked,
        [
            _update(
                path="pkg/CLAUDE.md",
                old="",
                new="- `caches.py` warms it; the old notes were [here](notes.md).",
            )
        ],
    )
    # A path is read from the document's own folder; a dead link is caught.
    assert edit["unverified"] == ["notes.md"]


def test_documents_with_references_that_no_longer_hold_are_found(
    tracked: Path,
) -> None:
    (tracked / "build").mkdir()
    (tracked / ".gitignore").write_text("build/\n")
    (tracked / "build" / "cache.py").write_text("")  # ignored: not the repository
    [doc] = core.broken_docs(tracked)
    assert doc["path"] == "README.md"
    assert [(b["kind"], b["text"]) for b in doc["broken"]] == [("path", "pkg/cache.py")]
    assert doc["hash"]


def test_a_fix_edits_only_its_document_and_says_what_still_breaks(
    tracked: Path,
) -> None:
    store = core.ProposalStore(tracked)
    [doc] = core.broken_docs(tracked)
    proposal = core.begin_fix(store, doc, "claude-code")
    assert proposal["thread"]["key"] == "docs:README.md"
    assert core.next_doc_fix(store, [doc]) is None  # proposed for as it reads
    prompts: list = []

    def ask(agent, system, prompt, repo):
        prompts.append((system, prompt))
        return {
            "summary": "The cache moved to caches.py.",
            "updates": [
                _update(
                    path="README.md",
                    old="`pkg/cache.py`",
                    new="`pkg/caches.py`",
                    anchors=["pkg/caches.py"],
                    seen_in=[],
                ),
                _update(),  # CLAUDE.md: not this document
            ],
        }

    done = core.finish_fix(store, proposal, ask=ask)
    system, prompt = prompts[0]
    assert "Change nothing else" in system
    assert "`pkg/cache.py` (path)" in prompt
    assert "files with close names: pkg/caches.py" in prompt
    assert done["status"] == "needs_review"
    assert [e["path"] for e in done["edits"]] == ["README.md"]
    assert done["dropped"][0]["reason"] == "a fix edits only the document it fixes"
    assert done["still_broken"] == []
    core.decide(store, done["id"], "accept")
    assert core.broken_docs(tracked) == []


def test_a_document_changed_since_its_proposal_is_proposed_for_again(
    tracked: Path,
) -> None:
    store = core.ProposalStore(tracked)
    [doc] = core.broken_docs(tracked)
    core.begin_fix(store, doc, "claude-code")
    (tracked / "README.md").write_text(
        "# Demo\n\nSee `pkg/cache.py` and `pkg/old.py`.\n"
    )
    [again] = core.broken_docs(tracked)
    assert core.next_doc_fix(store, [again]) == again


def test_the_same_text_broken_anew_is_proposed_for_again(tracked: Path) -> None:
    store = core.ProposalStore(tracked)
    [doc] = core.broken_docs(tracked)
    core.begin_fix(store, doc, "claude-code")
    (tracked / "pkg" / "cache.py").write_text("")  # the reference holds again
    assert core.broken_docs(tracked) == []
    (tracked / "pkg" / "cache.py").unlink()
    (tracked / "CLAUDE.md").unlink()  # and now the link breaks too
    [again] = core.broken_docs(tracked)
    assert core.next_doc_fix(store, [again]) == again


# --- Whether a written lesson works -------------------------------------------


def _work(name: str, started: str, edited=("Makefile",)) -> trajectories.Thread:
    return trajectories.Thread(
        "claude-code",
        name,
        title=f"Thread {name}",
        started=started,
        updated=started,
        edited=list(edited),
        turns=[
            trajectories.Turn("person", "push it"),
            trajectories.Turn("agent", "CI failed: make test was never run first."),
        ],
    )


def _written(store: core.ProposalStore, name: str = "first") -> dict:
    """A thread whose gotcha about the Makefile the person wrote into the docs."""

    proposal = core.begin(store, _work(name, "2026-12-01T10:00:00Z"), "claude-code")
    core.finish(
        store,
        proposal,
        _work(name, "2026-12-01T10:00:00Z"),
        ask=lambda *a: {"summary": "", "updates": [_update()], "hit_again": []},
    )
    return core.decide(store, proposal["id"], "accept")


def _read_later(store, name, started, *, hit=(), edited=("Makefile",)):
    thread = _work(name, started, edited)
    prompts: list = []

    def ask(agent, system, prompt, repo):
        prompts.append(prompt)
        return {"summary": "", "updates": [], "hit_again": list(hit)}

    done = core.finish(store, core.begin(store, thread, "claude-code"), thread, ask)
    return done, prompts[0]


def test_a_later_thread_on_the_code_is_shown_the_lesson_and_says_it_hit_it(
    repo: Path,
) -> None:
    store = core.ProposalStore(repo)
    written = _written(store)
    lesson = core.lesson_id(written["id"], 0)
    done, prompt = _read_later(
        store,
        "later",
        "2099-01-01T00:00:00Z",
        hit=[
            {"id": f"[{lesson}]", "evidence": "CI failed:  make test was never run"},
            {"id": "l:made:up", "evidence": "CI failed"},
        ],
    )
    assert "Lessons already written into the docs" in prompt
    assert f"[{lesson}] gotcha in `CLAUDE.md`, about Makefile" in prompt
    assert "CI runs the same target" in prompt
    assert done["lessons_shown"] == [lesson]
    assert done["hit_again"] == [lesson]  # an id it was not shown is dropped
    [outcome] = core.lesson_outcomes(repo, store.list())
    assert outcome["threads"] == 1
    [hit] = outcome["hit_again"]
    assert hit["title"] == "Thread later"
    assert hit["evidence"] == "CI failed:  make test was never run"
    assert outcome["in_docs"] is True


def test_a_hit_whose_quote_is_not_in_the_thread_does_not_count(repo: Path) -> None:
    store = core.ProposalStore(repo)
    lesson = core.lesson_id(_written(store)["id"], 0)
    done, _ = _read_later(
        store,
        "later",
        "2099-01-01T00:00:00Z",
        hit=[{"id": lesson, "evidence": "the agent rebuilt the app to test it"}],
    )
    assert done["hit_again"] == []
    assert done["unproven_hits"][0]["id"] == lesson
    [outcome] = core.lesson_outcomes(repo, store.list())
    assert (outcome["threads"], outcome["hit_again"]) == (1, [])


def test_only_threads_after_the_lesson_on_its_code_count(repo: Path) -> None:
    store = core.ProposalStore(repo)
    _written(store)
    _, before = _read_later(store, "before", "2000-01-01T00:00:00Z")
    _, elsewhere = _read_later(
        store, "elsewhere", "2099-01-01T00:00:00Z", edited=["pkg/a.py"]
    )
    _, same = _read_later(store, "first", "2099-01-01T00:00:00Z")  # its own thread
    for prompt in (before, elsewhere, same):
        assert "Lessons already written" not in prompt
    [outcome] = core.lesson_outcomes(repo, store.list())
    assert outcome["threads"] == 0


def test_a_thread_read_twice_counts_once_and_a_removed_lesson_is_noted(
    repo: Path,
) -> None:
    store = core.ProposalStore(repo)
    _written(store)
    _read_later(store, "later", "2099-01-01T00:00:00Z")
    _read_later(store, "later", "2099-01-01T00:00:00Z")
    (repo / "CLAUDE.md").write_text(RULES)  # the person took it out again
    [outcome] = core.lesson_outcomes(repo, store.list())
    assert outcome["threads"] == 1
    assert outcome["hit_again"] == []
    assert outcome["in_docs"] is False


def test_a_rejected_proposal_or_a_doc_fix_is_no_lesson(repo: Path) -> None:
    store = core.ProposalStore(repo)
    proposal = core.begin(store, _work("x", "2026-12-01T10:00:00Z"), "claude-code")
    core.finish(
        store,
        proposal,
        _work("x", "2026-12-01T10:00:00Z"),
        ask=lambda *a: {"summary": "", "updates": [_update()], "hit_again": []},
    )
    core.decide(store, proposal["id"], "reject")
    fix = {**store.get(proposal["id"]), "status": "applied", "applied": [0]}
    fix["thread"] = {**fix["thread"], "source": "docs"}
    assert core.written_lessons([store.get(proposal["id"]), fix]) == []


def test_a_folder_rules_lesson_covers_its_folder_but_the_top_one_only_its_anchors(
    repo: Path,
) -> None:
    store = core.ProposalStore(repo)
    proposal = core.begin(store, _work("first", "2026-12-01T10:00:00Z"), "claude-code")
    core.finish(
        store,
        proposal,
        _work("first", "2026-12-01T10:00:00Z"),
        ask=lambda *a: {
            "summary": "",
            "hit_again": [],
            "updates": [
                _update(
                    path="pkg/CLAUDE.md",
                    old="- The cache keys on path.",
                    new="- The cache keys on path; clear it after a rename.",
                    anchors=["pkg/a.py"],
                ),
                _update(),  # top CLAUDE.md, about the Makefile
            ],
        },
    )
    core.decide(store, proposal["id"], "accept")
    later = _work("later", "2099-01-01T00:00:00Z", edited=["pkg/b.py", "other/c.py"])
    [shown] = core.lessons_for(later, store.list())
    assert shown["path"] == "pkg/CLAUDE.md"
