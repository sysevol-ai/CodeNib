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
