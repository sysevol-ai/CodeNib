# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""What an agent does in a person's own checkout, it must also do in a task.

Each case is a repository, a script the agent runs, and a check. The script
runs once in the checkout itself and once as a task that is then applied; the
check has to hold after both.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from codenib.annotations import workspace
from codenib.annotations.agents import (
    ClaudeCode,
    CommandAgent,
    trusted_folder,
    work_for,
)
from codenib.annotations.model import AnnotationError, AnnotationStore
from codenib.annotations.runner import review  # noqa
from codenib.annotations.runner import (
    FinishConflict,
    accept,
    dispatch,
    follow_up,
    run_task,
)
from codenib.annotations.tasks import TaskStore
from codenib.work.changes import compute

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")

#: name: (committed files, what is done after the commit, the agent, the check)
CASES = {
    "crlf": (
        r"printf 'a\r\nb\r\n' > w.txt",
        "",
        r"printf 'a\r\nB\r\n' > w.txt",
        r"printf 'a\r\nB\r\n' | cmp - w.txt",
    ),
    "latin-1": (
        r"printf 'caf\351\nb\n' > l.txt",
        "",
        r"printf 'caf\351\nB\n' > l.txt",
        r"printf 'caf\351\nB\n' | cmp - l.txt",
    ),
    "executable": ("echo hi > r.sh", "", "chmod +x r.sh", "test -x r.sh"),
    "rename": ("seq 50 > a", "", "mv a b; echo z >> b", "test ! -e a && grep -q z b"),
    "a name with a space": (
        "echo x > 'a 文.md'",
        "",
        "echo y >> 'a 文.md'",
        "grep y a*",
    ),
    "noprefix": (
        "echo x > a; git config diff.noprefix true",
        "",
        "echo y >> a",
        "grep -q y a",
    ),
    "color": ("echo x > a; git config color.ui always", "", "echo y >> a", "grep y a"),
    "external diff": (
        "echo x > a; git config diff.external true",
        "",
        "echo y >> a",
        "grep -q y a",
    ),
    "makes an ignored file": (
        "echo .env > .gitignore",
        "",
        "echo A=1 > .env",
        "grep -q A=1 .env",
    ),
    "edits an ignored file": (
        "echo .env > .gitignore",
        "echo KEY=7 > .env",
        "echo B=1 >> .env",
        "grep -q KEY .env && grep -q B .env",
    ),
    "deletes an ignored file": (
        "echo .env > .gitignore",
        "echo KEY=7 > .env",
        "rm .env",
        "test ! -e .env",
    ),
    "reads installed packages": (
        "echo node_modules > .gitignore",
        "mkdir -p node_modules/x; echo five > node_modules/x/index.js",
        "cp node_modules/x/index.js got",
        "grep -q five got",
    ),
    "edits an uncommitted file": (
        "echo x > a",
        "echo mine >> a",
        "grep -q mine a && echo ours >> a",
        "grep -q mine a && grep -q ours a",
    ),
    "edits an untracked file": (
        "echo x > a",
        "echo mine > new",
        "grep -q mine new && echo ours >> new",
        "grep -q ours new",
    ),
    "sees what is staged": (
        "echo x > a; echo x > b",
        "echo s >> a; git add a; echo u >> b",
        "git status --porcelain | grep -v codenib > /dev/null;"
        " git diff --cached --name-only > got; git diff --name-only >> got",
        r"printf 'a\nb\n' | cmp - got",
    ),
    "commits what they edited": (
        "echo x > a",
        "echo mine >> a; echo n > new",
        "git add a new; git commit -qm 'feat: mine'",
        "git log -1 --format=%s | grep -q 'feat: mine'"
        " && git diff --quiet HEAD && git cat-file -e HEAD:new",
    ),
    "commits one file of two": (
        "echo x > a; echo x > b",
        "echo mine >> a; echo mine >> b",
        "git add a; git commit -qm 'feat: a'",
        "git show HEAD:a | grep mine && ! git show HEAD:b | grep mine && grep mine b",
    ),
    "switches branch": (
        "echo x > a",
        "",
        "git checkout -qb feature; echo y >> a",
        "grep -q y a",
    ),
    "makes a repository inside": (
        "echo x > a",
        "",
        "git init -q n; echo h > n/h; git -C n add h; git -C n commit -qm i",
        "test -e n/h",
    ),
    "reads and edits a submodule": (
        "git -c protocol.file.allow=always submodule add -q ../sub lib",
        "",
        "grep -q sub lib/s && echo more >> lib/s",
        "grep -q more lib/s",
    ),
}


def _sh(folder: Path, script: str) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        ["sh", "-c", script],
        cwd=folder,
        capture_output=True,
        text=True,
        errors="replace",
        check=False,
    )


def _repo(folder: Path, setup: str, after: str) -> Path:
    folder.mkdir()
    done = _sh(folder, f"git init -q -b main; {setup}; git add -A; git commit -qm i")
    assert done.returncode == 0, done.stderr
    assert _sh(folder, after or "true").returncode == 0
    return folder


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "t")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "t@example.com")
    _repo(tmp_path / "sub", "echo sub > s", "")
    return tmp_path


def _task(repo: Path, scratch: Path, script: str, parent: str = ""):
    """A request whose agent runs ``script``, up to its review."""

    kind = "change" if parent else "request"
    note = AnnotationStore(repo).create(kind=kind, text="Do it.", on={})
    result = {"results": [{"annotation": note.id, "answer": "ok"}]}
    record = {"type": "result", "subtype": "success", "structured_output": result}
    agent = scratch / "agent.py"
    agent.write_text(
        "import subprocess, sys\nsys.stdin.read()\n"
        f"subprocess.run(['sh', '-c', {script!r}], stdout=subprocess.DEVNULL)\n"
        f"print({json.dumps(record)!r})\n"
    )
    task = dispatch(repo, [note.id], parent=parent)
    return run_task(
        repo,
        task.id,
        agent=CommandAgent([sys.executable, str(agent)]),
        page_lookup=lambda _: None,
    )


@pytest.mark.parametrize("name", CASES)
def test_a_task_does_what_the_agent_does_in_the_checkout(home: Path, name: str) -> None:
    setup, after, script, check = CASES[name]
    raw = _repo(home / "raw", setup, after)
    _sh(raw, script)
    assert _sh(raw, check).returncode == 0, "the case itself is wrong"

    repo = _repo(home / "repo", setup, after)
    done = _task(repo, home, script)
    assert done.status == "needs_review", done.error
    json.dumps(review(repo, done.id), ensure_ascii=False).encode()  # what the app gets
    accept(repo, done.id)

    checked = _sh(repo, check)
    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_the_change_is_only_what_the_agent_did(home: Path) -> None:
    repo = _repo(home / "repo", "echo x > a; echo x > b", "echo mine >> b")
    done = _task(repo, home, "echo y >> a")
    assert [f["path"] for f in done.diff["files"]] == ["a"]
    accept(repo, done.id, mode="merge")
    assert "mine" not in _sh(repo, "git show HEAD:b").stdout
    assert _sh(repo, "git diff --name-only").stdout == "b\n"


@pytest.mark.parametrize("after", ["", "echo mine >> a"])
@pytest.mark.parametrize("broke", ["git init -q lib/n", "echo no > $(cat lock)"])
def test_edits_git_cannot_read_stay_in_the_worktree(
    home: Path, after: str, broke: str
) -> None:
    add = "git -c protocol.file.allow=always submodule add -q ../sub lib"
    repo = _repo(home / "repo", f"echo x > a; {add}", after)
    index = 'echo "$(git -C lib rev-parse --absolute-git-dir)/index" > ../lock'
    broke = broke.replace("lock", "../lock")
    done = _task(repo, home, f"echo more >> lib/s; {index}; {broke}")

    assert done.status == "failed" and "submodule lib" in done.error
    assert (Path(done.worktree) / "lib/s").read_text() == "sub\nmore\n"


def test_a_fork_is_not_merged_into_a_thread_git_cannot_read(home: Path) -> None:
    add = "git -c protocol.file.allow=always submodule add -q ../sub lib"
    repo = _repo(home / "repo", f"echo x > a; {add}", "")
    first = _task(repo, home, "echo more >> lib/s")
    fork = _task(repo, home, "echo y >> a", parent=first.id)
    into = Path(first.worktree)
    assert _sh(into, "git init -q lib/n").returncode == 0

    with pytest.raises(AnnotationError, match="submodule lib could not be read"):
        accept(repo, fork.id, mode="parent")
    assert (into / "a").read_text() == "x\n"
    assert TaskStore(repo).get(fork.id).status == "needs_review"


@pytest.mark.parametrize("locked", [False, True])
def test_edits_in_a_submodule_come_together(home: Path, locked: bool) -> None:
    """Also where another git has the submodule's index as the agent ends."""

    add = "git -c protocol.file.allow=always submodule add -q ../sub lib"
    _sh(home / "sub", "seq 5 > s; git commit -qam lines")
    repo = _repo(home / "repo", f"echo x > a; {add}", "")
    end = 'touch "$(git -C lib rev-parse --absolute-git-dir)/index.lock"'
    end = end if locked else "true"
    first = _task(repo, home, f"sed -i.old s/1/one/ lib/s; rm lib/s.old; {end}")
    assert first.status == "needs_review", first.error
    fork = _task(
        repo, home, f"sed -i.old s/5/five/ lib/s; rm lib/s.old; {end}", parent=first.id
    )
    assert fork.status == "needs_review", fork.error

    accept(repo, fork.id, mode="parent")
    accept(repo, first.id, mode="merge")
    assert (repo / "lib/s").read_text() == "one\n2\n3\n4\nfive\n"


def test_a_look_at_a_checkout_leaves_git_to_the_agents(home: Path) -> None:
    """Git notes what a look found in the index, and locks it meanwhile. An
    agent's own git, or the end of its turn, would fail in that moment."""

    add = "git -c protocol.file.allow=always submodule add -q ../sub lib"
    repo = _repo(home / "repo", f"echo x > a; {add}", "")
    base = _sh(repo, "git rev-parse HEAD").stdout.strip()
    # The same as before, but git has to look.
    os.utime(repo / "a", (1, 1))
    os.utime(repo / "lib/s", (1, 1))
    where = "for at in . lib; do git -C $at rev-parse --absolute-git-dir; done"
    indexes = [Path(at) / "index" for at in _sh(repo, where).stdout.split()]
    before = [index.read_bytes() for index in indexes]

    compute(repo, base)

    assert [index.read_bytes() for index in indexes] == before


def test_a_secret_is_reviewed_but_never_put_in_git(home: Path) -> None:
    repo = _repo(home / "repo", "echo .env > .gitignore; echo x > a", "")
    done = _task(repo, home, "echo TOKEN=s3cret > .env; echo y >> a")
    assert "s3cret" in review(repo, done.id)["patch"]
    accept(repo, done.id, mode="merge")
    assert (repo / ".env").read_text() == "TOKEN=s3cret\n"
    held = _sh(repo, "git cat-file --batch-all-objects --batch | grep -a s3cret")
    assert held.stdout == ""


def test_their_newer_ignored_file_stands(home: Path) -> None:
    repo = _repo(home / "repo", "echo .env > .gitignore; echo x > a", "echo A=1 > .env")
    # They edit it while the agent works.
    done = _task(repo, home, f"echo B=1 >> .env; echo A=2 > '{repo}/.env'; echo y >> a")
    accept(repo, done.id)
    assert (repo / ".env").read_text() == "A=2\n"


def test_a_fork_takes_its_ignored_files_into_the_thread_it_left(home: Path) -> None:
    repo = _repo(
        home / "repo",
        "echo .env > .gitignore; echo x > a",
        r"printf 'A=1\nB=1\nC=1\nD=1\n' > .env",
    )
    first = _task(repo, home, "sed -i.old s/A=1/A=2/ .env; rm .env.old; echo y >> a")
    script = "sed -i.old s/D=1/D=2/ .env; rm .env.old; echo z > b"
    fork = _task(repo, home, script, parent=first.id)

    accept(repo, fork.id, mode="parent")

    whole = TaskStore(repo).get(first.id)
    both = "A=2\nB=1\nC=1\nD=2\n"
    assert (Path(whole.worktree) / ".env").read_text() == both
    # The review shows what git does not hold, too.
    assert [f["path"] for f in whole.diff["files"]] == ["a", "b", ".env"]
    assert "+D=2" in review(repo, first.id)["patch"]
    accept(repo, first.id, mode="merge")
    assert (repo / ".env").read_text() == both


def test_a_fork_whose_ignored_file_does_not_fit_stays_as_it_is(home: Path) -> None:
    repo = _repo(home / "repo", "echo .env > .gitignore; echo x > a", "echo A=1 > .env")
    first = _task(repo, home, "echo A=2 > .env; echo y >> a")
    fork = _task(repo, home, "echo A=3 > .env; echo z > b", parent=first.id)

    with pytest.raises(FinishConflict, match=r"\.env"):
        accept(repo, fork.id, mode="parent")

    mine, theirs = Path(fork.worktree), Path(first.worktree)
    assert (mine / ".env").read_text() == "A=3\n"
    assert (theirs / ".env").read_text() == "A=2\n" and not (theirs / "b").exists()
    assert TaskStore(repo).get(fork.id).status == "needs_review"


def test_other_checkouts_in_an_ignored_folder_stay_where_they_are(
    home: Path,
) -> None:
    repo = _repo(
        home / "repo",
        "echo '/kept/' > .gitignore",
        "mkdir -p kept/trees && echo one > kept/notes.txt && echo two > kept/trees/a"
        " && git worktree add -q --detach kept/trees/other && git init -q kept/clone",
    )
    worktree = home / "worktree"
    _sh(repo, f"git worktree add -q --detach {worktree}")

    assert workspace.carry(repo, worktree, home / "run") == []

    assert (worktree / "kept/notes.txt").read_text() == "one\n"
    assert (worktree / "kept/trees/a").read_text() == "two\n"
    assert not (worktree / "kept/trees/other").exists()
    assert not (worktree / "kept/clone").exists()


def test_ignored_files_reach_a_repository_with_no_commits(home: Path) -> None:
    repo = home / "repo"
    repo.mkdir()
    _sh(repo, "git init -q -b main; echo .env > .gitignore; echo x > a")
    done = _task(repo, home, "echo A=1 > .env; echo y >> a")
    accept(repo, done.id, mode="merge")
    assert "y" in _sh(repo, "git show HEAD:a").stdout
    assert (repo / ".env").read_text() == "A=1\n"


def test_taking_the_agents_commits_leaves_what_is_staged(home: Path) -> None:
    setup = "echo x > a; echo x > b; echo x > c"
    repo = _repo(home / "repo", setup, "echo s >> a; git add a")
    done = _task(repo, home, "echo z >> c; git add c; git commit -qm c -- c")
    assert done.diff["commits"], done.error
    # Staged since, and edited again.
    _sh(repo, "echo one >> b; git add b; echo two >> b")

    accept(repo, done.id)

    assert _sh(repo, "git log -1 --format=%s").stdout == "c\n"
    status = _sh(repo, "git status --porcelain -uno").stdout.splitlines()
    assert status == ["M  a", "MM b"]
    assert _sh(repo, "git show :b").stdout == "x\none\n"


def test_commits_that_go_past_what_is_staged_take_its_place(home: Path) -> None:
    setup = "echo x > a; echo x > b"
    repo = _repo(home / "repo", setup, "echo s >> a; echo s >> b; git add a b")
    done = _task(repo, home, "echo more >> a; git commit -qm a -- a")
    assert done.diff["commits"], done.error

    accept(repo, done.id)

    assert _sh(repo, "git show HEAD:a").stdout == "x\ns\nmore\n"
    assert _sh(repo, "git status --porcelain -uno").stdout == "M  b\n"


def test_a_carried_environment_runs_the_changed_code(home: Path) -> None:
    repo = _repo(
        home / "repo",
        "echo .venv > .gitignore; mkdir pkg; echo 'V = 1' > pkg/__init__.py",
        f"{sys.executable} -m venv --without-pip .venv;"
        " for d in .venv/lib/python*/site-packages; do pwd > $d/e.pth; done",
    )
    done = _task(
        repo,
        home,
        "echo 'V = 2' > pkg/__init__.py; here=$PWD; cd /;"
        " $here/.venv/bin/python -c 'import pkg; print(pkg.V)' > $here/got",
    )
    accept(repo, done.id)
    assert (repo / "got").read_text() == "2\n"
    pth = next((repo / ".venv").glob("lib/python*/site-packages/e.pth"))
    assert pth.read_text() == f"{repo}\n"


def _sources(agent: ClaudeCode) -> str:
    argv = agent._argv(system="s", schema=None, edit=True)
    return argv[argv.index("--setting-sources") + 1]


def test_repository_settings_count_only_where_the_person_trusts_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    repo = tmp_path / "code" / "repo"
    repo.mkdir(parents=True)
    (repo / "CLAUDE.md").write_text("Say aubergine.\n")
    agent = ClaudeCode("claude")
    assert "--restricted" in agent._argv(system="s", schema=None, edit=True)

    work_for(agent, repo)
    assert not trusted_folder(repo)
    assert _sources(agent) == "user"
    assert any(
        "aubergine" in arg for arg in agent._argv(system="", schema=None, edit=True)
    )

    known = {"projects": {str(repo.parent): {"hasTrustDialogAccepted": True}}}
    (tmp_path / "config" / ".claude.json").write_text(json.dumps(known))
    work_for(agent, repo)
    assert _sources(agent) == "user,project,local"
    # Claude Code reads the file itself now.
    assert not any(
        "aubergine" in arg for arg in agent._argv(system="", schema=None, edit=True)
    )


def test_what_the_person_added_can_be_read_in_every_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asking, planning or with edits accepted, Claude Code denies what lies
    outside its worktree: a file in a message was named and could not be read."""

    from codenib.paths import repo_state_dir

    real = tmp_path / "real home"
    real.mkdir()
    (tmp_path / "home").symlink_to(real)
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    repo, worktree = tmp_path / "repo", tmp_path / "elsewhere"
    agent = ClaudeCode("claude")
    for folder in (repo, worktree):
        folder.mkdir()
        # A thread made from another worktree has the repository's files too.
        work_for(agent, folder, repo)
        for edit in (True, False):
            argv = agent._argv(system="s", schema=None, edit=edit)
            rules = [argv[i + 1] for i, a in enumerate(argv) if a == "--allowedTools"]
            kept = repo_state_dir(repo)
            for at in (kept, kept.resolve()):  # Claude Code asks for both
                assert f"Read(/{at}/files/**)" in rules
                assert f"Read(/{at}/pictures/**)" in rules
            assert "--add-dir" not in argv  # which would let it write there
    assert not any("/files/" in a for a in _hosted(repo))


def _hosted(repo: Path) -> list:
    return ClaudeCode("claude")._argv(system="s", schema=None, edit=False)


def test_edits_a_task_was_given_are_not_its_work(home: Path) -> None:
    """Two tasks from one checkout with edits: agents are told of each other's
    changes, and the edits both were given are neither's."""

    from codenib.work.board import load_board

    repo = _repo(home / "repo", "seq 30 > a.txt; echo x > b.txt", "echo mine >> a.txt")
    first = _task(repo, home, "echo y >> b.txt")
    second = _task(repo, home, "git add a.txt; git commit -qm mine; echo z > c.txt")
    board = load_board(Path(second.worktree))
    changed = {c.path.name: sorted(c.changes.files) for c in board.checkouts}
    assert changed[Path(first.worktree).name] == ["b.txt"]
    assert changed[Path(second.worktree).name] == ["c.txt"]


def test_editing_on_from_the_edits_it_was_given_warns_of_nothing(home: Path) -> None:
    """The checkout holds the very edits the task began with: no other work.
    Once they are changed there, it is."""

    from codenib.work.board import load_board

    code = "def f():\n    return 1\n"
    repo = _repo(home / "repo", "printf '" + code + "' > a.py", "sed -i s/1/2/ a.py")
    task = _task(repo, home, "sed -i s/2/3/ a.py")
    tree = Path(task.worktree)
    assert load_board(tree).check_edit("a.py", [(1, 2)]) == []
    (repo / "a.py").write_text("def f():\n    return 9\n")
    assert [h.kind for h in load_board(tree).check_edit("a.py", [(1, 2)])] == [
        "in_progress"
    ]


def _then(repo: Path, scratch: Path, task, script: str):
    """Another message to the task, whose agent runs ``script``."""

    record = {"type": "result", "subtype": "success", "result": "ok"}
    agent = scratch / "next.py"
    agent.write_text(
        "import subprocess, sys\nsys.stdin.read()\n"
        f"subprocess.run(['sh', '-c', {script!r}], stdout=subprocess.DEVNULL)\n"
        f"print({json.dumps(record)!r})\n"
    )
    done = follow_up(
        repo, task.id, "And?", agent=CommandAgent([sys.executable, str(agent)])
    )
    assert not done.error, done.error
    return done


def test_commit_that_commits_the_turn_before(home: Path) -> None:
    """As in a terminal, a turn's work is not committed until asked for."""

    repo = _repo(home / "repo", "echo a > a; echo r > r", "echo mine >> r")
    seen = home / "seen"
    task = _task(repo, home, "echo b >> a; echo n > n")
    task = _then(repo, home, task, f"git status --porcelain > {seen}")
    assert seen.read_text().splitlines() == [" M a", " M r", "?? n"]
    task = _then(repo, home, task, "git add a n; git commit -qm one")
    assert [c["subject"] for c in task.diff["commits"]] == ["one"]
    task = _then(repo, home, task, "echo c >> a; git commit -qm two a")
    assert [c["subject"] for c in task.diff["commits"]] == ["one", "two"]
    accept(repo, task.id, mode="merge")
    log = _sh(repo, "git log --format=%s; git status --porcelain -uno").stdout
    assert log.splitlines() == ["two", "one", "i", " M r"]
    assert (repo / "a").read_text() == "a\nb\nc\n"


def test_what_is_staged_stays_staged_between_turns(home: Path) -> None:
    repo = _repo(home / "repo", "echo a > a; echo b > b", "")
    seen = home / "seen"
    task = _task(repo, home, "echo x >> a; echo x >> b; git add a")
    _then(repo, home, task, f"git status --porcelain > {seen}")
    assert seen.read_text().splitlines() == ["M  a", " M b"]


def test_a_forked_change_keeps_its_commits(home: Path) -> None:
    """Once another task builds on a change, its history is not rewritten."""

    repo = _repo(home / "repo", "echo a > a", "")
    task = _task(repo, home, "echo b >> a")
    note = AnnotationStore(repo).create(kind="request", text="More.", on={})
    dispatch(repo, [note.id], parent=task.id, wait=True)
    before = _sh(repo, f"git rev-parse {task.branch}").stdout.strip()
    _then(repo, home, task, "echo c >> a")
    kept = f"git merge-base --is-ancestor {before} {task.branch}"
    assert _sh(repo, kept).returncode == 0


def _upstream(home: Path) -> tuple:
    """A clone, and where someone else has pushed two files since."""

    origin = _repo(home / "origin", "echo a > a; echo t > test_t.py", "true")
    repo = home / "repo"
    _sh(home, f"git clone -q {origin} {repo}")
    _sh(repo, "git config user.email a@b.c; git config user.name a")
    _sh(origin, "echo theirs >> a; echo n > n; git add -A; git commit -qm theirs")
    return origin, repo


def _own_and_pulled(repo: Path, task) -> tuple:
    found = review(repo, task.id)
    own = sorted({h["path"] for h in found["hunks"] if not h.get("pulled")})
    rest = sorted({h["path"] for h in found["hunks"] if h.get("pulled")})
    return own, rest, found.get("pulled", {})


def test_what_was_pulled_is_not_the_agents_work(home: Path) -> None:
    """Asked to pull, a change is other people's: it is told apart, runs no
    tests, and still brings the commits along when merged."""

    _origin, repo = _upstream(home)
    task = _task(repo, home, "git fetch -q origin; git merge -q --ff-only origin/main")
    own, rest, pulled = _own_and_pulled(repo, task)
    assert (own, rest) == ([], ["a", "n"])
    assert len(pulled["commits"]) == 1 and pulled["files"] == 2
    assert task.checks["status"] == "none"
    accept(repo, task.id, mode="merge")
    assert (repo / "n").read_text() == "n\n"


def test_a_plain_pull_works_and_a_plain_push_stays_out(home: Path) -> None:
    origin, repo = _upstream(home)
    task = _task(repo, home, "git pull -q; echo mine > m; git add m; git commit -qm m")
    assert (Path(task.worktree) / "n").is_file()
    pushed = _sh(Path(task.worktree), "git push")
    assert pushed.returncode != 0 and "does not match" in pushed.stderr
    assert "mine" not in _sh(origin, "git log --format=%s main").stdout


def test_own_edits_after_a_pull_stay_the_agents(home: Path) -> None:
    _origin, repo = _upstream(home)
    _sh(repo, "echo local > l; git add l; git commit -qm local")
    script = (
        "git -c user.name=a -c user.email=a@b.c pull -q --no-rebase --no-edit "
        "origin main; echo mine > m; git add m; "
        "git -c user.name=a -c user.email=a@b.c commit -qm mine; echo more >> a"
    )
    task = _task(repo, home, script)
    own, rest, pulled = _own_and_pulled(repo, task)
    assert (own, rest) == (["a", "m"], ["n"])
    assert len(pulled["commits"]) == 1


@pytest.mark.parametrize("pull", ["pull --rebase", "-c pull.rebase=true pull"])
def test_a_rebasing_pull_and_a_push_leave_the_agents_work_its_own(
    home: Path, pull: str
) -> None:
    """Its commit is made again on top of theirs, and is on a branch of the
    remote's once pushed; it is still the agent's."""

    _origin, repo = _upstream(home)
    script = (
        f"echo mine > m; git add m; git commit -qm mine; git {pull} -q; "
        "git push -q origin HEAD:refs/heads/feature"
    )
    task = _task(repo, home, script)
    assert _sh(repo, "git rev-parse -q --verify origin/feature").returncode == 0
    own, rest, pulled = _own_and_pulled(repo, task)
    assert (own, rest) == (["m"], ["a", "n"])
    assert len(pulled["commits"]) == 1


def test_a_change_without_a_pull_has_nothing_pulled(home: Path) -> None:
    repo = _repo(home / "repo", "echo a > a", "true")
    task = _task(repo, home, "echo b > b; git add b; git commit -qm mine")
    assert _own_and_pulled(repo, task) == (["b"], [], {})
