# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A local change keeps a visible worktree until the person finishes it."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from codenib.annotations import AnnotationError, AnnotationStore, TaskStore
from codenib.annotations.model import new_id
from codenib.annotations.runner import (
    COMMIT_FILE,
    PULL_FILE,
    FinishConflict,
    _make_workspace,
    _open_pull_request,
    _pull_title,
    accept,
    branch_name,
    compare_url,
    dispatch,
    drop_worktree,
    follow_up,
    pull_request_words,
    reject,
    run_task,
    task_patch,
    task_worktree,
)

PAGE = {"id": "math", "title": "Math", "markdown": "# Math\n", "citations": []}


def lookup(page_id: str):
    return PAGE if page_id == "math" else None


def git(repo: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "maintenance.auto=false", *args],
        check=check,
        capture_output=True,
        text=True,
    ).stdout


def _commit(repo: Path, message: str, *paths: str) -> None:
    git(repo, "add", "--", *paths)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", message)


def _change(repo: Path, fake_agent, text: str = "Make add add.", **kwargs):
    store = AnnotationStore(repo)
    change = store.create(kind="change", text=text, on={"page": "math"})
    task = dispatch(repo, [change.id])
    done = run_task(repo, task.id, agent=fake_agent, page_lookup=lookup, **kwargs)
    assert done.status == "needs_review", done.error
    return done, change


def test_a_change_works_in_a_visible_worktree_that_stays(
    git_repo: Path, fake_agent, _task_worktrees: Path
) -> None:
    done, _ = _change(git_repo, fake_agent)

    folder = _task_worktrees / "repo" / done.id.lower()
    assert done.worktree == str(folder) == str(task_worktree(git_repo, done.id))
    assert folder.is_dir() and "a + b" in (folder / "calc.py").read_text()
    assert done.branch == branch_name(done.id)
    assert done.base == git(git_repo, "rev-parse", "HEAD").strip()
    assert done.session, "the agent session is kept for follow-ups"
    assert "a - b" in (git_repo / "calc.py").read_text()
    log = git(folder, "log", "-1", "--format=%s%n%b")
    assert log.startswith("Change calc.py\n") and f"CodeNib task {done.id}" in log

    applied = accept(git_repo, done.id)

    assert applied.status == "done" and applied.worktree == ""
    assert not folder.exists()
    assert "a + b" in (git_repo / "calc.py").read_text()


def test_the_folder_is_named_after_the_github_origin(
    git_repo: Path, _task_worktrees: Path
) -> None:
    git(git_repo, "remote", "add", "origin", "git@github.com:Acme/calc.git")
    assert task_worktree(git_repo, "01ABC") == _task_worktrees / "Acme/calc/01abc"


def test_worktrees_made_at_the_same_time_do_not_undo_each_other(git_repo: Path) -> None:
    base = git(git_repo, "rev-parse", "HEAD").strip()
    ids = [new_id() for _ in range(8)]

    def make(ident: str) -> None:
        _make_workspace(git_repo, task_worktree(git_repo, ident), base, ident, False)

    with ThreadPoolExecutor(len(ids)) as pool:
        list(pool.map(make, ids))  # raises what one of them raised

    tracked = git(git_repo, "ls-files").split()
    assert all((task_worktree(git_repo, i) / tracked[0]).is_file() for i in ids)


def test_a_failed_run_with_no_change_leaves_nothing(
    git_repo: Path, fake_agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_AGENT_MODE", "error")
    store = AnnotationStore(git_repo)
    change = store.create(kind="change", text="x", on={"page": "math"})
    task = dispatch(git_repo, [change.id])

    done = run_task(git_repo, task.id, agent=fake_agent, page_lookup=lookup)

    assert done.status == "failed"
    assert done.worktree == "" and done.branch == ""
    assert not task_worktree(git_repo, task.id).exists()


def test_merge_commits_the_worktree_and_merges_it(git_repo: Path, fake_agent) -> None:
    done, change = _change(git_repo, fake_agent)
    folder = Path(done.worktree)
    # The person finishes the change by hand in the visible folder.
    (folder / "NOTES.md").write_text("why\n")

    merged = accept(git_repo, done.id, mode="merge")

    assert merged.status == "done"
    assert merged.diff["merged"] == git(git_repo, "rev-parse", "HEAD").strip()
    assert merged.diff["merged_into"] == "main"
    parents = git(git_repo, "rev-list", "--parents", "-n1", "HEAD").split()
    assert len(parents) == 3, "a merge commit"
    assert "a + b" in (git_repo / "calc.py").read_text()
    assert (git_repo / "NOTES.md").read_text() == "why\n"
    assert merged.worktree == "" and not folder.exists()
    assert merged.branch == "" and branch_name(done.id) not in git(git_repo, "branch")
    assert AnnotationStore(git_repo).get(change.id).status == "applied"
    assert git(git_repo, "status", "--porcelain", "--untracked-files=no") == ""


def test_merge_keeps_edits_that_are_not_committed(git_repo: Path, fake_agent) -> None:
    done, _ = _change(git_repo, fake_agent)
    (git_repo / "README.md").write_text("# edited\n")

    merged = accept(git_repo, done.id, mode="merge")

    assert merged.diff["merged_into"] == "main"
    assert "a + b" in git(git_repo, "show", "HEAD:calc.py")
    assert "a + b" in (git_repo / "calc.py").read_text()
    assert (git_repo / "README.md").read_text() == "# edited\n"
    status = git(git_repo, "status", "--porcelain", "--untracked-files=no")
    assert status == " M README.md\n"


def test_merge_keeps_what_is_staged(git_repo: Path, fake_agent) -> None:
    (git_repo / "other.py").write_text("A = 1\n")
    (git_repo / "calc.py").write_text("X = 1\n\n\ndef add(a, b):\n    return a - b\n")
    _commit(git_repo, "more", "other.py", "calc.py")
    done, _ = _change(git_repo, fake_agent)
    # One file staged and edited again, a new one, and the changed file itself.
    (git_repo / "other.py").write_text("A = 2\n")
    (git_repo / "new.py").write_text("N = 1\n")
    (git_repo / "calc.py").write_text("X = 9\n\n\ndef add(a, b):\n    return a - b\n")
    git(git_repo, "add", "other.py", "new.py", "calc.py")
    (git_repo / "other.py").write_text("A = 3\n")

    accept(git_repo, done.id, mode="merge")

    status = git(git_repo, "status", "--porcelain", "-uno").splitlines()
    assert sorted(status) == ["A  new.py", "M  calc.py", "MM other.py"]
    assert git(git_repo, "show", ":other.py") == "A = 2\n"
    assert (git_repo / "other.py").read_text() == "A = 3\n"
    staged = git(git_repo, "show", ":calc.py")
    assert "X = 9" in staged and "a + b" in staged
    assert "X = 1" in git(git_repo, "show", "HEAD:calc.py")


def test_merge_refuses_what_only_the_staged_version_edits(
    git_repo: Path, fake_agent
) -> None:
    done, _ = _change(git_repo, fake_agent)
    was = (git_repo / "calc.py").read_text()
    (git_repo / "calc.py").write_text(was.replace("a - b", "a * b"))
    git(git_repo, "add", "calc.py")
    (git_repo / "calc.py").write_text(was)
    before = git(git_repo, "rev-parse", "HEAD")

    with pytest.raises(FinishConflict, match="uncommitted changes .*calc.py"):
        accept(git_repo, done.id, mode="merge")

    assert git(git_repo, "rev-parse", "HEAD") == before
    assert "a * b" in git(git_repo, "show", ":calc.py")
    assert (git_repo / "calc.py").read_text() == was


def test_merge_refuses_to_touch_an_edit_and_aborts_a_conflict(
    git_repo: Path, fake_agent
) -> None:
    done, _ = _change(git_repo, fake_agent)
    (git_repo / "calc.py").write_text("mine\n")
    before = git(git_repo, "rev-parse", "HEAD")

    with pytest.raises(FinishConflict, match="uncommitted changes .*calc.py"):
        accept(git_repo, done.id, mode="merge")

    assert (git_repo / "calc.py").read_text() == "mine\n"
    assert git(git_repo, "rev-parse", "HEAD") == before
    git(git_repo, "checkout", "--", "calc.py")
    (git_repo / "calc.py").write_text("def add(a, b):\n    return b - a\n")
    _commit(git_repo, "elsewhere", "calc.py")
    head = git(git_repo, "rev-parse", "HEAD")

    with pytest.raises(FinishConflict, match="conflicts in calc.py"):
        accept(git_repo, done.id, mode="merge")

    assert git(git_repo, "rev-parse", "HEAD") == head
    assert git(git_repo, "status", "--porcelain", "--untracked-files=no") == ""
    assert "b - a" in (git_repo / "calc.py").read_text()
    kept = TaskStore(git_repo).get(done.id)
    assert kept.status == "needs_review" and Path(kept.worktree).is_dir()


def test_merge_needs_the_whole_change_and_a_local_wiki(
    git_repo: Path, fake_agent
) -> None:
    done, _ = _change(git_repo, fake_agent)
    with pytest.raises(AnnotationError, match="whole change"):
        accept(git_repo, done.id, hunks=["calc.py.1"], mode="merge")
    with pytest.raises(FinishConflict, match="hosted"):
        accept(git_repo, done.id, mode="merge", shared=True)
    with pytest.raises(AnnotationError, match="accept mode"):
        accept(git_repo, done.id, mode="squash")


FAKE_GH = textwrap.dedent(
    """
    import json, os, sys
    from pathlib import Path
    Path(os.environ["FAKE_GH_LOG"]).write_text(json.dumps(
        {"argv": sys.argv[1:], "cwd": os.getcwd()}))
    print("https://github.com/acme/calc/pull/7")
    """
)


def test_a_pull_request_pushes_the_branch_and_keeps_the_worktree(
    git_repo: Path,
    fake_agent,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(git_repo, "remote", "add", "origin", str(remote))
    git(git_repo, "push", "-q", "-u", "origin", "main")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (tmp_path / "gh.py").write_text(FAKE_GH)
    launcher = bin_dir / "gh"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {tmp_path / "gh.py"} "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{Path(sys.executable).parent}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.json"))
    body = "## Summary\n- It subtracted.\n\n## Testing\n- [x] pytest"
    said = f"# fix(calc): add instead of subtracting\n\n{body}\n"
    monkeypatch.setenv("FAKE_AGENT_PULL_REQUEST", said)
    done, change = _change(git_repo, fake_agent)

    opened = accept(git_repo, done.id, mode="pull_request")

    branch = branch_name(done.id)
    assert opened.status == "done"
    assert opened.pull_request == "https://github.com/acme/calc/pull/7"
    call = json.loads((tmp_path / "gh.json").read_text())
    assert call["argv"] == [
        "pr",
        "create",
        "--body",
        body,
        "--title",
        "fix(calc): add instead of subtracting",
        "--head",
        branch,
        "--base",
        "main",
    ]
    assert call["cwd"] == done.worktree
    pushed = subprocess.run(
        ["git", "-C", str(remote), "rev-parse", f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert pushed == opened.diff["pushed"]
    assert Path(opened.worktree).is_dir() and opened.branch == branch
    assert "a - b" in (git_repo / "calc.py").read_text()  # nothing merged here
    assert AnnotationStore(git_repo).get(change.id).status == "applied"


def test_a_pull_request_says_what_the_person_confirmed(
    git_repo: Path, fake_agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(git_repo, "remote", "add", "origin", str(remote))
    monkeypatch.setenv("FAKE_AGENT_PULL_REQUEST", "fix: add\n\nIt subtracted.")
    done, _ = _change(git_repo, fake_agent)

    words = pull_request_words(git_repo, done.id)

    told = {"title": "fix: add", "body": "It subtracted.", "opened": ""}
    assert words == {**told, "on": "", "into": ""}
    assert git(git_repo, "ls-remote", "origin") == ""  # nothing is pushed yet
    said = []

    def opens(where, branch, base, title, body):
        said.append((title, body))
        return "https://github.com/acme/calc/pull/7"

    monkeypatch.setattr("codenib.annotations.runner._open_pull_request", opens)
    # A description they emptied stays empty.
    accept(git_repo, done.id, mode="pull_request", title=" fix:\n sum ", body="")
    assert said == [("fix: sum", "")]

    # Pushed again after a follow-up, it is the pull request it was.
    calc = Path(done.worktree) / "calc.py"
    calc.write_text(calc.read_text() + "# more\n")
    follow_up(git_repo, done.id, "more", agent=fake_agent)
    again = pull_request_words(git_repo, done.id)
    assert again["opened"] == "https://github.com/acme/calc/pull/7"


def test_without_gh_the_pull_request_is_a_compare_page(
    git_repo: Path, fake_agent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(git_repo, "remote", "add", "origin", str(remote))
    done, _ = _change(git_repo, fake_agent)
    monkeypatch.setattr("codenib.annotations.runner.shutil.which", lambda _: None)

    opened = accept(git_repo, done.id, mode="pull_request")

    assert opened.status == "done" and opened.pull_request == ""  # not GitHub
    assert compare_url("git@github.com:acme/calc.git", "codenib/task-x", "main") == (
        "https://github.com/acme/calc/compare/main...codenib/task-x?expand=1"
    )
    assert compare_url("https://gitlab.com/a/b.git", "x") == ""
    github = "git@github.com:acme/calc.git"
    full = compare_url(github, "x", "main", "fix", "## Summary\nyes")
    assert full.endswith("&title=fix&body=%23%23%20Summary%0Ayes")
    assert compare_url(github, "x", "main", "fix", "y" * 9000).endswith("&title=fix")
    titled = compare_url("git@github.com:acme/calc.git", "x", "main", "fix: a & b")
    assert titled.endswith("...x?expand=1&title=fix%3A%20a%20%26%20b")


def test_a_change_is_committed_in_the_agents_words(
    git_repo: Path, fake_agent, monkeypatch: pytest.MonkeyPatch
) -> None:
    said = "fix(calc): add the numbers\n\nIt subtracted them.\n"
    monkeypatch.setenv("FAKE_AGENT_COMMIT", said)

    done, _ = _change(git_repo, fake_agent, text="这个加法好像不对吧")

    folder = Path(done.worktree)
    log = git(folder, "log", "-1", "--format=%B").strip()
    assert log == f"{said.strip()}\n\nCodeNib task {done.id}"
    assert done.change_title == "fix(calc): add the numbers"
    assert not (folder / COMMIT_FILE).exists()
    assert "commit.md" in fake_agent.prompt_path.read_text()

    # A later turn has a message of its own, and names the whole change anew.
    calc = folder / "calc.py"

    def turn(text: str, message: str = "", pull: str = "") -> None:
        calc.write_text(calc.read_text() + "# more\n")
        monkeypatch.setenv("FAKE_AGENT_COMMIT", message)
        monkeypatch.setenv("FAKE_AGENT_PULL_REQUEST", pull)
        follow_up(git_repo, done.id, text, agent=fake_agent)

    turn("我不懂", "docs(calc): say more", "fix(calc): add, and say so\n\nWhy.")
    assert git(folder, "log", "-1", "--format=%s") == "docs(calc): say more\n"
    kept = TaskStore(git_repo).get(done.id)
    assert kept.change_title == "fix(calc): add, and say so"
    assert kept.change_body == "Why."
    assert not (folder / PULL_FILE).exists()

    # One that says nothing is named by its files, never by the request.
    turn("再改一下")
    assert git(folder, "log", "-1", "--format=%s") == "Change calc.py\n"
    last = TaskStore(git_repo).get(done.id)
    assert (last.change_title, last.change_body) == (kept.change_title, "Why.")


def test_a_pull_request_without_a_title_is_named_by_its_files(
    git_repo: Path, fake_agent
) -> None:
    done, _ = _change(git_repo, fake_agent, text="这个加法好像不对吧")
    tip = git(git_repo, "rev-parse", branch_name(done.id)).strip()

    assert _pull_title(git_repo, done, done.base, tip) == "Change calc.py"
    done.diff["commits"] = [{"commit": tip, "subject": "fix: mine"}]
    assert _pull_title(git_repo, done, done.base, tip) == "fix: mine"
    done.change_title = "fix: the agent's"
    assert _pull_title(git_repo, done, done.base, tip) == "fix: the agent's"
    done.title = done.auto_title = "Named by its request"
    assert _pull_title(git_repo, done, done.base, tip) == "fix: the agent's"
    done.title = "The person's"
    assert _pull_title(git_repo, done, done.base, tip) == "The person's"


def test_a_pull_request_needs_an_origin(git_repo: Path, fake_agent) -> None:
    done, _ = _change(git_repo, fake_agent)
    with pytest.raises(FinishConflict, match="no origin"):
        accept(git_repo, done.id, mode="pull_request")


def test_reject_removes_the_worktree_and_can_keep_the_branch(
    git_repo: Path, fake_agent
) -> None:
    done, _ = _change(git_repo, fake_agent)

    rejected = reject(git_repo, done.id, keep_branch=True)

    assert rejected.status == "rejected" and rejected.worktree == ""
    assert not Path(done.worktree).exists()
    assert rejected.branch == branch_name(done.id)
    assert branch_name(done.id) in git(git_repo, "branch")


def test_a_parked_worktree_can_be_dropped_and_the_change_still_applied(
    git_repo: Path, fake_agent
) -> None:
    done, _ = _change(git_repo, fake_agent)

    dropped = drop_worktree(git_repo, done.id)

    assert dropped.status == "needs_review" and dropped.worktree == ""
    assert not Path(done.worktree).exists()
    assert branch_name(done.id) in git(git_repo, "branch")
    with pytest.raises(AnnotationError, match="no worktree"):
        drop_worktree(git_repo, done.id)
    assert accept(git_repo, done.id).status == "done"
    assert "a + b" in (git_repo / "calc.py").read_text()


def test_drop_can_delete_the_branch_too(git_repo: Path, fake_agent) -> None:
    done, _ = _change(git_repo, fake_agent)

    dropped = drop_worktree(git_repo, done.id, delete_branch=True)

    assert dropped.branch == "" and branch_name(done.id) not in git(git_repo, "branch")
    with pytest.raises(FinishConflict, match="hosted"):
        drop_worktree(git_repo, done.id, shared=True)


def test_a_recorded_folder_that_is_not_the_tasks_is_never_removed(
    git_repo: Path, fake_agent, tmp_path: Path
) -> None:
    done, _ = _change(git_repo, fake_agent)
    elsewhere = tmp_path / "precious" / done.id.lower()
    elsewhere.mkdir(parents=True)
    (elsewhere / "keep.txt").write_text("mine")
    TaskStore(git_repo).update(done.id, worktree=str(elsewhere))

    drop_worktree(git_repo, done.id)

    assert (elsewhere / "keep.txt").read_text() == "mine"


def test_task_files_from_before_worktrees_still_load(git_repo: Path) -> None:
    folder = git_repo / ".codenib" / "tasks"
    folder.mkdir(parents=True)
    task_id = "01KAAAAAAAAAAAAAAAAAAAAAAA"
    (folder / f"{task_id}.json").write_text(
        json.dumps(
            {"id": task_id, "inputs": [], "kind": "change", "status": "needs_review"}
        )
    )

    task = TaskStore(git_repo).get(task_id)

    assert (task.worktree, task.branch, task.base, task.session) == ("", "", "", "")
    assert task.pull_request == "" and task_patch(git_repo, task_id) == ""


@pytest.fixture
def unborn_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A design written before its code: files on disk, no commit yet."""

    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (repo / "docs").mkdir()
    (repo / "docs" / "design.md").write_text("# Design\n\nadd adds.\n")
    return repo


def test_a_change_runs_in_a_repository_with_no_commits(
    unborn_repo: Path, fake_agent
) -> None:
    done, _ = _change(unborn_repo, fake_agent)

    folder = Path(done.worktree)
    # The worktree starts from the files as they are, design included.
    assert (folder / "docs" / "design.md").read_text().startswith("# Design")
    assert "a + b" in (folder / "calc.py").read_text()
    # The person's checkout is untouched: still no commit, nothing staged.
    assert git(unborn_repo, "rev-parse", "-q", "--verify", "HEAD", check=False) == ""
    assert git(unborn_repo, "diff", "--cached", "--name-only") == ""
    assert "a - b" in (unborn_repo / "calc.py").read_text()
    assert "calc.py" in done.diff["files"][0]["path"]

    merged = accept(unborn_repo, done.id, mode="merge")

    assert merged.status == "done" and merged.diff["merged_into"] == "main"
    log = git(unborn_repo, "log", "--format=%s", "main").splitlines()
    assert log == [
        "Change calc.py",
        f"Files as they were before CodeNib task {done.id}",
    ]
    assert "a + b" in (unborn_repo / "calc.py").read_text()
    assert (unborn_repo / "docs" / "design.md").read_text().startswith("# Design")
    assert (
        git(unborn_repo, "status", "--porcelain", "--", ".", ":(exclude).codenib") == ""
    )
    assert not folder.exists()


def test_merge_into_no_commits_refuses_files_changed_since(
    unborn_repo: Path, fake_agent
) -> None:
    done, _ = _change(unborn_repo, fake_agent)
    (unborn_repo / "docs" / "design.md").write_text("# Design\n\nedited\n")

    with pytest.raises(FinishConflict, match="changed since this change started"):
        accept(unborn_repo, done.id, mode="merge")

    assert git(unborn_repo, "rev-parse", "-q", "--verify", "HEAD", check=False) == ""
    assert (unborn_repo / "docs" / "design.md").read_text().endswith("edited\n")
    # Hunk by hunk still applies it to the files on disk.
    applied = accept(unborn_repo, done.id)
    assert applied.status == "done"
    assert "a + b" in (unborn_repo / "calc.py").read_text()


def test_a_snapshot_keeps_tracked_files_an_ignore_rule_matches(git_repo):
    from codenib.annotations.runner import _snapshot_tree

    (git_repo / "data.log").write_text("kept on purpose\n")
    (git_repo / ".gitignore").write_text("*.log\n")
    git = ["git", "-C", str(git_repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "add", "-f", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "logs"], check=True)
    (git_repo / "other.log").write_text("ignored\n")
    (git_repo / "calc.py").unlink()

    tree = _snapshot_tree(git_repo)

    listed = subprocess.run(
        [*git, "ls-tree", "-r", "--name-only", tree],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split()
    assert listed == [".gitignore", "README.md", "data.log"]


def test_a_pull_request_without_a_description_is_filled_from_the_commits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "gh.py").write_text(FAKE_GH)
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/sh\nexec {sys.executable} {tmp_path / "gh.py"} "$@"\n')
    gh.chmod(0o755)
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.json"))
    monkeypatch.setattr("codenib.annotations.runner.shutil.which", lambda _: str(gh))

    assert _open_pull_request(tmp_path, "x", "", "fix: it", None).endswith("/pull/7")

    argv = json.loads((tmp_path / "gh.json").read_text())["argv"]
    assert argv == ["pr", "create", "--fill", "--title", "fix: it", "--head", "x"]
