# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A pull request's words, written for a change whose agent left none."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from codenib.annotations.model import AnnotationStore
from codenib.annotations.runner import dispatch, pull_request_words, run_task
from codenib.annotations.tasks import TaskStore
from codenib.web import pull_draft

FORM = "## Summary\n\n## Checklist\n\n- [ ] Tests pass"


def _change(repo: Path, fake_agent):
    asked = AnnotationStore(repo).create(
        kind="change", text="Make add add.", on={"page": "math"}
    )
    task = dispatch(repo, [asked.id])
    done = run_task(repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    assert done.status == "needs_review", done.error
    return done


def _with_form(done) -> None:
    folder = Path(done.worktree) / ".github"
    folder.mkdir()
    (folder / "PULL_REQUEST_TEMPLATE.md").write_text(FORM + "\n")


def test_words_are_written_from_the_change_and_kept(git_repo: Path, fake_agent) -> None:
    done = _change(git_repo, fake_agent)
    _with_form(done)
    asked = []

    def ask(agent: str, text: str) -> dict:
        asked.append(text)
        return {"title": " fix(calc):\n add ", "body": "## Summary\n\nIt adds.\n"}

    got = pull_draft.draft(git_repo, done.id, ask=ask)

    assert (got["title"], got["by"]) == ("fix(calc): add", "agent")
    assert got["body"] == "## Summary\n\nIt adds."
    assert FORM in asked[0] and "calc.py" in asked[0] and "a + b" in asked[0]
    # Opened again, it costs nothing.
    kept = pull_request_words(git_repo, done.id)
    assert (kept["title"], kept["body"]) == (got["title"], got["body"])
    assert pull_draft.draft(git_repo, done.id, ask=ask)["body"] == got["body"]
    assert len(asked) == 1


def test_the_name_the_person_gave_stays_the_title(git_repo: Path, fake_agent) -> None:
    done = _change(git_repo, fake_agent)
    TaskStore(git_repo).update(done.id, title="Mine")
    answer = {"title": "fix: add", "body": "It adds."}

    got = pull_draft.draft(git_repo, done.id, ask=lambda *_: answer)

    assert (got["title"], got["body"]) == ("Mine", "It adds.")


@pytest.mark.parametrize("answer", [{}, {"title": "fix", "body": " "}, None])
def test_without_an_answer_the_empty_template_is_given(
    git_repo: Path, fake_agent, answer
) -> None:
    done = _change(git_repo, fake_agent)
    _with_form(done)

    def ask(*_) -> dict:
        if answer is None:
            raise RuntimeError("Claude Code did not answer within 180 s")
        return answer

    got = pull_draft.draft(git_repo, done.id, ask=ask)

    assert (got["by"], got["body"]) == ("template", FORM)
    assert got["error"]
    # Not kept: the next time it is asked for again.
    assert pull_request_words(git_repo, done.id)["body"] == ""


def test_asked_twice_at_once_one_answer_serves_both(git_repo: Path, fake_agent) -> None:
    done = _change(git_repo, fake_agent)
    asked, go = [], threading.Event()

    def ask(*_) -> dict:
        asked.append(1)
        go.wait(10)
        return {"title": "fix: add", "body": "It adds."}

    got = []
    both = [
        threading.Thread(
            target=lambda: got.append(pull_draft.draft(git_repo, done.id, ask=ask))
        )
        for _ in range(2)
    ]
    for each in both:
        each.start()
    go.set()
    for each in both:
        each.join(20)
    assert [g["body"] for g in got] == ["It adds."] * 2 and len(asked) == 1


def test_a_template_is_found_where_github_looks(tmp_path: Path) -> None:
    assert pull_draft.template(tmp_path) == ""
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "pull_request_template.md").write_text("docs\n")
    assert pull_draft.template(tmp_path) == "docs"
    (tmp_path / ".github" / "PULL_REQUEST_TEMPLATE").mkdir(parents=True)
    assert pull_draft.template(tmp_path) == "docs"  # a folder of several is not one
    (tmp_path / ".github" / "PULL_REQUEST_TEMPLATE.md").write_text("form\n")
    assert pull_draft.template(tmp_path) == "form"


def test_a_template_outside_the_repository_is_not_read(tmp_path: Path) -> None:
    (tmp_path / "secret").write_text("not yours")
    root = tmp_path / "repo"
    root.mkdir()
    (root / "PULL_REQUEST_TEMPLATE.md").symlink_to(tmp_path / "secret")
    assert pull_draft.template(root) == ""


def test_only_the_agents_own_commands_are_told_with_how_they_ended() -> None:
    events = [
        {"kind": "run", "call": "1", "command": "pytest -q"},
        {"kind": "out", "call": "1", "exit": 1},
        {"kind": "run", "call": "2", "command": "make\n lint"},
        {"kind": "run", "call": "3", "command": "rg x", "within": "9"},
    ]
    assert pull_draft._ran(events) == [
        "- pytest -q (exit 1)",
        "- make lint (exit status not known)",
    ]
