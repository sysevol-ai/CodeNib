# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Looking at, and asking about, another worktree or a branch."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from codenib.annotations import AnnotationError, AnnotationStore, TaskStore
from codenib.annotations.agents import AgentRun
from codenib.annotations.anchoring import follow
from codenib.annotations.places import PlaceError, branches, files, resolve
from codenib.annotations.runner import FinishConflict, accept, dispatch, run_task


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def other(git_repo: Path, tmp_path: Path) -> Path:
    """A worktree on ``feat``, one commit ahead, with a new file on disk."""

    folder = tmp_path / "feat-tree"
    _git(git_repo, "worktree", "add", "-q", "-b", "feat", str(folder))
    (folder / "calc.py").write_text("# feat\ndef add(a, b):\n    return a - b\n")
    _git(folder, "commit", "-qam", "Say feat")
    (folder / "new.py").write_text("x = 1\n")
    return folder


@pytest.fixture
def parked(git_repo: Path) -> str:
    """A branch no worktree has checked out."""

    _git(git_repo, "checkout", "-q", "-b", "parked")
    (git_repo / "calc.py").write_text("# parked\ndef add(a, b):\n    return a - b\n")
    (git_repo / "only.py").write_text("y = 2\n")
    _git(git_repo, "add", ".")
    _git(git_repo, "commit", "-qm", "Say parked")
    _git(git_repo, "checkout", "-q", "main")
    return "branch:parked"


class Reader:
    """An agent that answers with what ``calc.py`` holds where it runs."""

    name, label = "fake", "Fake"

    def __init__(self) -> None:
        self.cwd: Path | None = None
        self.prompt = ""

    def run(self, prompt, *, cwd, **_):
        self.cwd, self.prompt = Path(cwd), prompt
        first = (Path(cwd) / "calc.py").read_text().splitlines()[0]
        found = prompt.split("## Annotation ", 1)[1][:26]
        return AgentRun(
            structured={"results": [{"annotation": found, "answer": first}]}
        )


def _ask(repo: Path, at: str, kind: str = "question"):
    on = {"path": "calc.py", "start_line": 1, "end_line": 1}
    return AnnotationStore(repo).create(
        kind=kind, text="What is this?", on={**on, **({"at": at} if at else {})}
    )


def test_a_worktree_and_a_branch_are_places_and_nothing_else_is(
    git_repo: Path, other: Path, parked: str, tmp_path: Path
) -> None:
    assert resolve(git_repo).is_source
    assert resolve(git_repo, str(git_repo)).is_source
    assert resolve(git_repo, str(other)).folder.resolve() == other.resolve()
    place = resolve(git_repo, parked)
    assert place.folder is None and place.branch == "parked"
    for bad in (
        str(tmp_path),
        "/etc",
        "branch:none",
        "branch:--help",
        "branch:main..feat",
        "branch:main^{tree}",
        "branch:",
    ):
        with pytest.raises(PlaceError):
            resolve(git_repo, bad)


def test_files_are_the_places_own(git_repo: Path, other: Path, parked: str) -> None:
    (other / "README.md").unlink()
    assert files(resolve(git_repo, str(other))) == ["calc.py", "new.py"]
    assert files(resolve(git_repo, parked)) == ["README.md", "calc.py", "only.py"]


def test_branches_say_which_worktree_has_them(
    git_repo: Path, other: Path, parked: str
) -> None:
    _git(git_repo, "branch", "codenib/task-x")
    found = {b["name"]: b for b in branches(git_repo)}
    assert set(found) == {"main", "feat", "parked"}
    assert Path(found["feat"]["worktree"]).resolve() == other.resolve()
    assert found["parked"]["worktree"] == ""
    assert found["parked"]["subject"] == "Say parked"


def test_a_question_is_asked_of_the_worktree_it_was_asked_in(
    git_repo: Path, other: Path
) -> None:
    question = _ask(git_repo, str(other))
    agent = Reader()
    task = dispatch(git_repo, [question.id])
    done = run_task(git_repo, task.id, agent=agent, page_lookup=lambda _: None)
    assert done.status == "done", done.error
    assert agent.cwd.resolve() == other.resolve()
    assert AnnotationStore(git_repo).get(done.results[0]).text == "# feat"
    assert "another worktree" in agent.prompt


def test_a_question_on_a_branch_reads_it_and_leaves_no_worktree(
    git_repo: Path, parked: str
) -> None:
    before = _git(git_repo, "worktree", "list")
    agent = Reader()
    task = dispatch(git_repo, [_ask(git_repo, parked).id])
    done = run_task(git_repo, task.id, agent=agent, page_lookup=lambda _: None)
    assert done.status == "done", done.error
    assert AnnotationStore(git_repo).get(done.results[0]).text == "# parked"
    assert "the branch parked" in agent.prompt
    assert not agent.cwd.exists()
    assert _git(git_repo, "worktree", "list") == before
    assert _git(git_repo, "branch", "--show-current").strip() == "main"


def test_a_task_is_of_one_place(git_repo: Path, other: Path, parked: str) -> None:
    ids = [_ask(git_repo, str(other)).id, _ask(git_repo, "").id]
    with pytest.raises(AnnotationError, match="different worktrees"):
        dispatch(git_repo, ids)
    with pytest.raises(AnnotationError, match="no branch gone"):
        dispatch(git_repo, [_ask(git_repo, "branch:gone").id])


def test_a_change_starts_from_the_worktree_and_goes_back_to_it(
    git_repo: Path, other: Path, fake_agent
) -> None:
    change = _ask(git_repo, str(other), "change")
    task = dispatch(git_repo, [change.id])
    done = run_task(git_repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    assert done.status == "needs_review", done.error
    # It starts from the worktree's files, on top of the worktree's commit.
    head = _git(other, "rev-parse", "HEAD").strip()
    assert head in (done.base, _git(other, "rev-parse", f"{done.base}^").strip())
    accept(git_repo, task.id)
    assert "a + b" in (other / "calc.py").read_text()
    assert "a - b" in (git_repo / "calc.py").read_text()


def test_a_change_merges_into_the_worktrees_branch(
    git_repo: Path, other: Path, fake_agent
) -> None:
    task = dispatch(git_repo, [_ask(git_repo, str(other), "change").id])
    run_task(git_repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    done = accept(git_repo, task.id, mode="merge")
    assert done.diff["merged_into"] == "feat"
    assert "a + b" in _git(git_repo, "show", "feat:calc.py")
    assert "a - b" in _git(git_repo, "show", "main:calc.py")


def test_a_change_on_a_branch_waits_for_a_worktree_to_be_applied(
    git_repo: Path, parked: str, fake_agent, tmp_path: Path
) -> None:
    task = dispatch(git_repo, [_ask(git_repo, parked, "change").id])
    done = run_task(git_repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    assert done.base == _git(git_repo, "rev-parse", "parked").strip()
    with pytest.raises(FinishConflict, match="no worktree has checked out"):
        accept(git_repo, task.id)
    folder = tmp_path / "parked-tree"
    _git(git_repo, "worktree", "add", "-q", str(folder), "parked")
    accept(git_repo, task.id)
    assert "a + b" in (folder / "calc.py").read_text()
    assert "a - b" in (git_repo / "calc.py").read_text()


def test_an_annotation_follows_its_own_worktrees_code(
    git_repo: Path, other: Path, parked: str
) -> None:
    store = AnnotationStore(git_repo)
    on = {"path": "new.py", "start_line": 1, "end_line": 1, "quote": "x = 1"}
    kept = store.create(kind="note", text="one", on={**on, "at": str(other)})
    still = store.create(kind="note", text="two", on={**on, "at": parked})
    (other / "new.py").write_text("# moved down\nx = 1\n")
    found = {a.id: a for a in follow(store, store.list())}
    assert found[kept.id].on["start_line"] == 2
    assert found[kept.id].anchor_state == "moved"
    assert found[still.id].anchor_state != "detached"


@pytest.fixture
def remote(git_repo: Path, parked: str) -> str:
    """The branch ``parked``, only on the remote."""

    commit = _git(git_repo, "rev-parse", "parked").strip()
    _git(git_repo, "remote", "add", "origin", "https://example.invalid/x.git")
    _git(git_repo, "update-ref", "refs/remotes/origin/deps/parked", commit)
    _git(git_repo, "branch", "-D", "parked")
    return "branch:origin/deps/parked"


@pytest.mark.parametrize("mode", ["apply", "merge"])
def test_a_change_on_a_remote_branch_goes_to_the_worktree_made_from_it(
    git_repo: Path, remote: str, fake_agent, tmp_path: Path, mode: str
) -> None:
    task = dispatch(git_repo, [_ask(git_repo, remote, "change").id])
    done = run_task(git_repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    assert done.status == "needs_review", done.error
    with pytest.raises(FinishConflict, match="no worktree has checked out"):
        accept(git_repo, task.id, mode=mode)
    folder = tmp_path / "deps"
    made = ("worktree", "add", "-q", "-b", "deps/parked", str(folder))
    _git(git_repo, *made, "origin/deps/parked")
    accept(git_repo, task.id, mode=mode)
    assert "a + b" in (folder / "calc.py").read_text()
    assert "a - b" in (git_repo / "calc.py").read_text()


def test_a_merged_change_asked_on_a_branch_takes_no_message(
    git_repo: Path, remote: str, fake_agent, tmp_path: Path
) -> None:
    from codenib.annotations.runner import start_follow_up

    task = dispatch(git_repo, [_ask(git_repo, remote, "change").id])
    run_task(git_repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    folder = tmp_path / "deps"
    made = ("worktree", "add", "-q", "-b", "deps/parked", str(folder))
    _git(git_repo, *made, "origin/deps/parked")
    accept(git_repo, task.id, mode="merge")
    TaskStore(git_repo).update(task.id, session="kept")

    # It went to whichever worktree had the branch: none is its own to go on
    # from, as the checkout is for a change asked there.
    with pytest.raises(AnnotationError, match="worktree is gone"):
        start_follow_up(git_repo, task.id, "More")


def test_a_change_waits_for_a_worktree_behind_the_remote_branch(
    git_repo: Path, remote: str, fake_agent, tmp_path: Path
) -> None:
    folder = tmp_path / "deps"
    _git(git_repo, "worktree", "add", "-q", "-b", "deps", str(folder), "main")
    _git(git_repo, "branch", "-q", "-u", "origin/deps/parked", "deps")
    task = dispatch(git_repo, [_ask(git_repo, remote, "change").id])
    run_task(git_repo, task.id, agent=fake_agent, page_lookup=lambda _: None)
    with pytest.raises(FinishConflict, match="pull there first"):
        accept(git_repo, task.id, mode="merge")
    assert "only.py" not in _git(git_repo, "ls-tree", "--name-only", "deps")
