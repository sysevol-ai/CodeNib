# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The board's cards, and what a change may touch and has to pass."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from codenib.annotations import (
    AnnotationError,
    AnnotationStore,
    TaskStore,
    board,
    limits,
)


def test_cards_keep_their_order_and_are_no_tasks(git_repo: Path) -> None:
    first, second, third = (board.add(git_repo, text) for text in ("a", "b", "c"))
    assert [card.text for card in board.cards(git_repo)] == ["a", "b", "c"]

    board.change(git_repo, third.id, 0)
    board.change(git_repo, first.id, text=" better ", limits={"only": ["src"]})
    board.remove(git_repo, second.id)

    kept = board.cards(git_repo)
    assert [card.text for card in kept] == ["c", "better"]
    assert kept[1].limits == {"only": ["src"]}
    assert TaskStore(git_repo).list() == []


def test_a_started_card_is_a_thread_once(git_repo: Path) -> None:
    held = limits.clean(["calc.py"], "true")
    card = board.add(git_repo, "Fix add", model="opus", limits=held)

    task = board.start(git_repo, card.id)

    assert (task.kind, task.status, task.model) == ("change", "queued", "opus")
    assert TaskStore(git_repo).get(task.id).limits == held
    asked = AnnotationStore(git_repo).get(task.inputs[0])
    # Its agent finds out whether it is a question or a change.
    assert (asked.kind, asked.text) == ("request", "Fix add")
    assert board.cards(git_repo) == []
    with pytest.raises(AnnotationError, match="that card is gone"):
        board.start(git_repo, card.id)
    assert len(TaskStore(git_repo).list()) == 1


def test_a_card_that_cannot_start_stays(git_repo: Path, monkeypatch) -> None:
    def refused(*_: object, **__: object) -> None:
        raise AnnotationError("no")

    card = board.add(git_repo, "Fix add")
    monkeypatch.setattr(board, "dispatch", refused)

    with pytest.raises(AnnotationError):
        board.start(git_repo, card.id)

    assert board.cards(git_repo) == [card]
    assert AnnotationStore(git_repo).list() == []


def test_a_board_that_cannot_be_read_is_not_written_over(git_repo: Path) -> None:
    path = git_repo / board.BOARD_FILE
    path.parent.mkdir(exist_ok=True)
    path.write_text("{")
    with pytest.raises(AnnotationError, match="cannot be read"):
        board.add(git_repo, "a")
    assert path.read_text() == "{"


@pytest.mark.parametrize(
    "path, inside, beyond",
    [
        ("src", ["src", "src/a.py", "src/b/c.py"], ["srcs/a.py", "lib/src/a.py"]),
        ("src/", ["src/a.py"], ["src2/a.py"]),
        ("src/*.py", ["src/a.py"], ["src/b/a.py", "src/a.ts"]),
        ("src/**/*.py", ["src/a.py", "src/b/c/a.py"], ["src/a.ts"]),
        ("*.md", ["README.md", "docs/a.md"], ["README.mdx"]),
        ("README.md", ["README.md"], ["docs/README.md"]),
        ("app/[id]/page.tsx", ["app/[id]/page.tsx"], ["app/i/page.tsx"]),
    ],
)
def test_what_a_path_allows(path: str, inside: list, beyond: list) -> None:
    assert limits.outside([path], inside + beyond) == sorted(beyond)


@pytest.mark.parametrize("path", ["/etc/passwd", "../other", "a/../../b", "~/x"])
def test_a_limit_is_inside_the_project(path: str) -> None:
    with pytest.raises(AnnotationError, match="inside the project"):
        limits.clean([path])


def test_a_moved_file_counts_under_both_names(git_repo: Path) -> None:
    subprocess.run(["git", "-C", str(git_repo), "mv", "calc.py", "sums.py"], check=True)
    (git_repo / "提要.md").write_text("new")
    assert limits.changed(git_repo, "HEAD") == {"calc.py", "sums.py", "提要.md"}


def test_the_command_says_how_it_ended(git_repo: Path, tmp_path: Path) -> None:
    def ran(command: str) -> dict:
        return limits.run(command, git_repo, git_repo, tmp_path / "run")

    assert ran("echo 3 fine")["status"] == "passed"
    failed = ran("echo broken; exit 3")
    assert failed["status"] == "failed"
    assert failed["summary"] == "exit code 3: broken"
    assert failed["output"] == "broken\n"


def test_a_command_that_hangs_is_stopped(
    git_repo: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(limits, "TIMEOUT_SECONDS", 0.3)
    late = limits.run("sleep 30 & sleep 30", git_repo, git_repo, tmp_path / "run")
    assert late["status"] == "timeout" and late["seconds"] < 10
