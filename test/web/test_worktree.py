# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A local Wiki follows its working tree."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from codenib.web.worktree import WorktreeFollower


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "maintenance.auto=false", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q")
    (path / "calc.py").write_text("x = 1\n")
    _git(path, "add", ".")
    _git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    return path


def _follower(repo: Path, tmp_path: Path, code: str = "0"):
    updates = []
    follower = WorktreeFollower(
        repo,
        [sys.executable, "-c", f"import sys; sys.exit({code})"],
        on_updated=updates.append,
        before_update=lambda: updates.append("snapshot"),
        log_path=tmp_path / "reindex.log",
    )
    return follower, updates


def test_a_change_is_indexed_once_it_holds_still(repo: Path, tmp_path: Path) -> None:
    follower, updates = _follower(repo, tmp_path)
    assert follower.step() is False and updates == []  # nothing changed

    (repo / "calc.py").write_text("x = 2\n")
    (repo / "new.py").write_text("y = 1\n")
    assert follower.step() is False  # first sight: wait one poll
    assert follower.step() is True

    assert updates == ["snapshot", {"calc.py", "new.py"}]
    assert follower.status()["state"] == "current"
    assert follower.status()["updated_at"]
    assert follower.step() is False  # up to date


def test_annotation_files_do_not_count(repo: Path, tmp_path: Path) -> None:
    follower, updates = _follower(repo, tmp_path)
    notes = repo / ".codenib" / "notes"
    notes.mkdir(parents=True)
    (notes / "x.md").write_text("note\n")
    assert follower.step() is False and follower.step() is False
    assert updates == []


def test_a_commit_names_the_files_it_changed(repo: Path, tmp_path: Path) -> None:
    follower, updates = _follower(repo, tmp_path)
    (repo / "calc.py").write_text("x = 3\n")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "edit")
    follower.step()
    assert follower.step() is True
    assert updates[-1] == {"calc.py"}


def test_a_failed_update_waits_for_the_next_change(repo: Path, tmp_path: Path) -> None:
    follower, updates = _follower(repo, tmp_path, code="3")
    (repo / "calc.py").write_text("x = 4\n")
    follower.step()
    assert follower.step() is False
    status = follower.status()
    assert status["state"] == "failed" and "exit 3" in status["error"]
    assert follower.step() is False  # the same tree is not retried
    assert updates == ["snapshot"]

    follower.argv = [sys.executable, "-c", "pass"]
    (repo / "calc.py").write_text("x = 5\n")
    follower.step()
    assert follower.step() is True
    assert follower.status()["state"] == "current"


def _poll(follower: WorktreeFollower, updates: list) -> set:
    follower.step()
    assert follower.step() is True
    return updates[-1]


def _record(repo: Path, *args: str) -> None:
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", *args)


@pytest.mark.parametrize(
    "remove",
    [
        lambda repo: (repo / "calc.py").unlink(),
        lambda repo: _git(repo, "rm", "-q", "calc.py"),
    ],
    ids=["rm", "git-rm"],
)
def test_a_deleted_file_is_named(repo: Path, tmp_path: Path, remove) -> None:
    follower, updates = _follower(repo, tmp_path)
    remove(repo)
    assert _poll(follower, updates) == {"calc.py"}

    _git(repo, "checkout", "-q", "HEAD", "--", "calc.py")
    assert _poll(follower, updates) == {"calc.py"}  # and when it comes back


@pytest.mark.parametrize("commit", [False, True], ids=["staged", "committed"])
def test_a_rename_names_both_paths(repo: Path, tmp_path: Path, commit: bool) -> None:
    follower, updates = _follower(repo, tmp_path)
    _git(repo, "mv", "calc.py", "moved.py")
    if commit:
        _record(repo, "-qm", "move")
    assert _poll(follower, updates) == {"calc.py", "moved.py"}


@pytest.mark.parametrize("commit", [False, True], ids=["staged", "committed"])
def test_a_case_only_rename_names_both_paths(
    repo: Path, tmp_path: Path, commit: bool
) -> None:
    (repo / "calc.py").write_text("x = 2\n")  # not committed when indexed
    follower, updates = _follower(repo, tmp_path)
    _git(repo, "mv", "-f", "calc.py", "Calc.py")
    if commit:
        _record(repo, "-qam", "case")
    assert _poll(follower, updates) == {"calc.py", "Calc.py"}


def test_a_committed_non_ascii_path_is_not_quoted(repo: Path, tmp_path: Path) -> None:
    (repo / "café.py").write_text("x = 1\n")
    _git(repo, "add", ".")
    _record(repo, "-qm", "add")
    follower, updates = _follower(repo, tmp_path)
    (repo / "café.py").write_text("x = 22\n")
    _record(repo, "-qam", "edit")
    assert _poll(follower, updates) == {"café.py"}


def test_committing_what_was_indexed_names_nothing(repo: Path, tmp_path: Path) -> None:
    follower, updates = _follower(repo, tmp_path)
    (repo / "calc.py").write_text("x = 2\n")
    (repo / "new.py").write_text("y = 1\n")
    assert _poll(follower, updates) == {"calc.py", "new.py"}
    _git(repo, "add", "-A")
    _record(repo, "-qm", "save")
    assert _poll(follower, updates) == set()

    (repo / "calc.py").unlink()
    assert _poll(follower, updates) == {"calc.py"}
    _record(repo, "-qam", "drop")
    assert _poll(follower, updates) == set()  # the deletion was indexed too


def test_a_mode_only_commit_names_nothing(repo: Path, tmp_path: Path) -> None:
    _git(repo, "config", "core.filemode", "false")
    follower, updates = _follower(repo, tmp_path)
    _git(repo, "update-index", "--chmod=+x", "calc.py")
    _record(repo, "-qm", "mode")
    assert _poll(follower, updates) == set()


def test_a_stale_index_is_brought_up_to_date_with_no_change(
    repo: Path, tmp_path: Path
) -> None:
    updates = []
    follower = WorktreeFollower(
        repo,
        [sys.executable, "-c", "import sys; sys.exit(0)"],
        on_updated=updates.append,
        log_path=tmp_path / "reindex.log",
        stale=True,
    )

    assert follower.step() is False  # first sight: wait one poll
    assert follower.step() is True
    assert updates == [set()]  # no file changed, so every page is kept
    assert follower.step() is False  # current now


def test_a_failed_optional_view_falls_back_and_keeps_following(
    repo: Path, tmp_path: Path
) -> None:
    updates = []
    follower = WorktreeFollower(
        repo,
        [sys.executable, "-c", "import sys; sys.exit(1)"],
        on_updated=updates.append,
        log_path=tmp_path / "reindex.log",
        stale=True,
        fallback_argv=[sys.executable, "-c", "import sys; sys.exit(0)"],
    )

    follower.step()
    assert follower.step() is True
    assert follower.status()["state"] == "current"
    assert follower.fallback_argv == []
    assert "exit(0)" in follower.argv[-1]


def test_a_change_during_the_run_does_not_give_up_the_optional_views(
    repo: Path, tmp_path: Path
) -> None:
    """The first run fails because a file is written under it, as an agent
    does; the next one is asked for everything again."""

    order = tmp_path / "order"
    once = (
        "import pathlib, sys; "
        f"pathlib.Path({str(order)!r}).open('a').write('all '); "
        f"new = pathlib.Path({str(repo / 'agent.py')!r}); "
        "late = new.exists(); new.write_text('x = 1'); sys.exit(0 if late else 1)"
    )
    follower = WorktreeFollower(
        repo,
        [sys.executable, "-c", once],
        on_updated=lambda changed: None,
        stale=True,
        fallback_argv=[
            sys.executable,
            "-c",
            f"open({str(order)!r}, 'a').write('search ')",
        ],
    )

    follower.step()
    assert follower.step() is True
    assert order.read_text() == "all search "
    follower.step()
    assert follower.step() is True
    assert order.read_text() == "all search all "


def test_what_is_wanted_soonest_is_built_and_shown_first(
    repo: Path, tmp_path: Path
) -> None:
    order = tmp_path / "order"

    def argv(word: str) -> list[str]:
        script = f"open({str(order)!r}, 'a').write({word!r})"
        return [sys.executable, "-c", script]

    seen = []
    follower = WorktreeFollower(
        repo,
        argv("all "),
        on_updated=lambda changed: seen.append(order.read_text()),
        stale=True,
        first_argv=argv("search "),
    )

    follower.step()
    assert follower.step() is True
    assert seen == ["search ", "search all "]
    (repo / "new.py").write_text("x = 1\n")
    follower.step()
    follower.step()
    # Only the first time: later updates bring everything along at once.
    assert seen[2:] == ["search all all "]


def test_stopping_ends_an_update_under_way(repo: Path, tmp_path: Path) -> None:
    ended = tmp_path / "ended"
    ready = tmp_path / "ready"
    script = (
        "import pathlib, time\n"
        f"try:\n    pathlib.Path({str(ready)!r}).touch()\n"
        "    time.sleep(60)\n"
        f"finally:\n    pathlib.Path({str(ended)!r}).touch()\n"
    )
    follower = WorktreeFollower(
        repo,
        [sys.executable, "-c", script],
        on_updated=lambda changed: None,
        interval=0.05,
        stale=True,
    ).start()
    deadline = time.monotonic() + 60
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.05)

    follower.stop()

    # It cleaned up after itself, as it does on Ctrl-C.
    assert ended.exists() and not follower._thread.is_alive()


def test_a_slow_update_waits_for_a_longer_pause(repo: Path, tmp_path: Path) -> None:
    follower, updates = _follower(repo, tmp_path)
    follower._took = 100.0
    (repo / "calc.py").write_text("x = 3\n")

    assert follower.step() is False
    assert follower.step() is False and updates == []  # still within the pause
    follower._pending_since -= 21
    assert follower.step() is True
