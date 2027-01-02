# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The board's cards, and what a change may touch and has to pass."""

from __future__ import annotations

import shlex
import subprocess
import threading
from pathlib import Path

import pytest

from codenib.annotations import (
    AnnotationError,
    AnnotationStore,
    Task,
    TaskStore,
    board,
    letters,
    limits,
    runner,
    takes,
    titles,
    versions,
    workspace,
)
from codenib.annotations.agents import STOPPED, CommandAgent
from codenib.annotations.hunks import all_hunks, parse_patch
from codenib.annotations.runner import (
    accept,
    dispatch,
    follow_up,
    reject,
    run_task,
    start_follow_up,
    task_patch,
)
from codenib.wiki import trajectories
from codenib.work.board import load_board
from codenib.work.git import apart_from


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    )
    return done.stdout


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

    (task,) = board.start(git_repo, card.id)

    assert (task.kind, task.status, task.model) == ("change", "queued", "opus")
    assert (task.take, task.base) == ({}, "")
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


def _run(repo: Path, task: Task, agent: object) -> Task:
    return run_task(repo, task.id, page_lookup=lambda _: {}, agent=agent)


def _three(repo: Path) -> list:
    card = board.add(repo, "Fix add", takes=[{"agent": "codex"}, {"model": "opus"}])
    return board.start(repo, card.id)


def test_versions_start_from_the_same_files(git_repo: Path, fake_agent) -> None:
    (git_repo / "mine.txt").write_text("not committed")
    one, two, three = _three(git_repo)
    assert [t.take["n"] for t in (one, two, three)] == [1, 2, 3]
    assert [t.agent for t in (one, two, three)] == ["claude-code", "codex", one.agent]
    assert board.cards(git_repo) == []

    assert _run(git_repo, one, fake_agent).status == "needs_review"
    # The person goes on while the others still wait for their turn.
    (git_repo / "mine.txt").write_text("changed since")
    (git_repo / "later.txt").write_text("new")
    done = _run(git_repo, three, fake_agent)

    assert done.base == one.base == two.base
    assert (Path(done.worktree) / "mine.txt").read_text() == "not committed"
    assert not (Path(done.worktree) / "later.txt").exists()
    assert [f["path"] for f in done.diff["files"]] == ["calc.py"]


def test_versions_do_not_hear_of_each_other(git_repo: Path, fake_agent) -> None:
    one, two, _ = _three(git_repo)
    own = AnnotationStore(git_repo).create(kind="request", text="Another")
    other = dispatch(git_repo, [own.id], wait=True)
    for task in (one, two, other):
        _run(git_repo, task, fake_agent)

    one = TaskStore(git_repo).get(one.id)
    assert [each.id for each in letters.threads(git_repo, one)] == [other.id]
    with pytest.raises(AnnotationError):
        letters.post(git_repo, one.id, two.id, "What did you do?")


def test_a_version_is_not_told_the_work_of_another(git_repo: Path, fake_agent) -> None:
    one, two, three = _three(git_repo)
    alone = board.start(git_repo, board.add(git_repo, "Fix add").id)[0]
    done = [_run(git_repo, task, fake_agent) for task in (one, two, alone)]
    # What its hooks read, in its worktree, while others are at work.
    seen = [{c.path.name for c in load_board(t.worktree).others()} for t in done]
    assert seen[0] == seen[1] == {alone.id.lower()}
    assert seen[2] == {one.id.lower(), two.id.lower()}
    kept = {path.name for path in apart_from(done[0].worktree)}
    assert kept == {two.id.lower(), three.id.lower()}


def test_versions_have_the_same_things_staged(
    git_repo: Path, fake_agent, tmp_path: Path
) -> None:
    (git_repo / "ready.txt").write_text("staged")
    _git(git_repo, "add", "ready.txt")
    one, two, _ = _three(git_repo)
    _git(git_repo, "reset", "-q")
    seen = tmp_path / "staged"
    # What the agent finds, before CodeNib commits what it did.
    look = f'git diff --cached --name-only >> {shlex.quote(str(seen))}; exec "$@"'
    agent = CommandAgent(["sh", "-c", look, "sh", *fake_agent.command], name="fake")
    for task in (one, two):
        assert _run(git_repo, task, agent).status == "needs_review"
    assert seen.read_text().split() == ["ready.txt", "ready.txt"]


def test_versions_share_one_name(git_repo: Path) -> None:
    one, two, three = _three(git_repo)
    asked = []

    def name(agent: str, prompt: str) -> dict:
        asked.append(prompt)
        return {"title": "Add adds"}

    # Alike as they are, none needs a name to tell it from the others.
    assert titles.name(git_repo, one.id, ask=name) == ""
    board.start(git_repo, board.add(git_repo, "Fix add").id)
    assert titles.name(git_repo, two.id, ask=name) == ""
    assert titles.name(git_repo, one.id, ask=name) == "Add adds"
    assert len(asked) == 1
    assert {TaskStore(git_repo).get(t.id).title for t in (one, two, three)} == {
        "Add adds"
    }


def test_picking_a_version_puts_the_others_away(git_repo: Path, fake_agent) -> None:
    one, two, three = _three(git_repo)
    tasks = TaskStore(git_repo)
    _run(git_repo, one, fake_agent)
    with pytest.raises(AnnotationError, match="2 versions .* still being made"):
        accept(git_repo, one.id, mode="merge")
    _run(git_repo, two, fake_agent)
    tasks.update(three.id, status="failed", error="over its limit")
    folder = Path(tasks.get(two.id).worktree)
    (folder / "by-hand.txt").write_text("the person's")

    assert accept(git_repo, one.id, mode="merge").take["picked"] is True
    assert "a + b" in (git_repo / "calc.py").read_text()
    left = tasks.get(two.id)
    assert (left.status, left.take["picked"]) == ("rejected", False)
    assert not folder.exists()
    kept = _git(git_repo, "show", "--stat", "--format=", left.branch)
    assert "by-hand.txt" in kept
    assert left.worktree == ""
    assert tasks.get(three.id).take["was"] == "failed"
    assert AnnotationStore(git_repo).get(two.inputs[0]).status == "rejected"

    back = takes.bring_back(git_repo, two.id)
    assert (back.status, back.parked) == ("needs_review", "")
    assert set(back.take) == {"card", "n", "of", "staged"}
    assert (Path(back.worktree) / "by-hand.txt").read_text() == "the person's"
    # An edit of theirs, as it was: the change to review does not have it.
    assert "?? by-hand.txt" in _git(Path(back.worktree), "status", "--short")
    assert apart_from(back.worktree)
    with pytest.raises(AnnotationError, match="not put away"):
        takes.bring_back(git_repo, two.id)


def test_a_version_is_picked_as_a_pull_request(
    git_repo: Path, fake_agent, tmp_path: Path, monkeypatch
) -> None:
    origin = tmp_path / "origin.git"
    _git(git_repo, "init", "-q", "--bare", str(origin))
    _git(git_repo, "remote", "add", "origin", str(origin))
    sent = []

    def opened(where, branch, base, title, body) -> str:
        sent.append((branch, title, body))
        return "https://github.com/example/calc/pull/7"

    monkeypatch.setattr(runner, "_open_pull_request", opened)
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    before = _git(git_repo, "rev-parse", "HEAD")

    words = {"title": "Add, do not subtract", "body": "It took one away."}
    done = accept(git_repo, two.id, mode="pull_request", **words)
    assert (done.status, done.take["picked"]) == ("done", True)
    assert done.pull_request.endswith("/pull/7")
    assert sent == [(done.branch, words["title"], words["body"])]
    assert done.branch in _git(origin, "branch", "--list", "codenib/*")
    # Nothing is merged here, and the others can be brought back.
    assert _git(git_repo, "rev-parse", "HEAD") == before
    for other in (one, three):
        left = TaskStore(git_repo).get(other.id)
        assert (left.status, left.take["picked"]) == ("rejected", False)


def test_a_version_with_a_file_of_its_own_keeps_its_folder(
    git_repo: Path, fake_agent
) -> None:
    (git_repo / ".gitignore").write_text("*.secret\n")
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    folder = Path(TaskStore(git_repo).get(two.id).worktree)
    (folder / "mine.secret").write_text("nowhere else")
    accept(git_repo, one.id, mode="merge")
    assert (folder / "mine.secret").exists()
    assert not Path(three.worktree or folder.with_name(three.id.lower())).exists()
    # There is a worktree, but it goes on only once it is back.
    with pytest.raises(AnnotationError, match="bring it back first"):
        start_follow_up(git_repo, two.id, "Go on")
    with pytest.raises(AnnotationError, match="bring it back first"):
        versions.keep(git_repo, two.id, "1")
    assert takes.bring_back(git_repo, two.id).worktree == str(folder)
    assert (folder / "mine.secret").read_text() == "nowhere else"


def test_a_version_asked_more_says_something_else(
    git_repo: Path, fake_agent, monkeypatch
) -> None:
    one, two, _ = _three(git_repo)
    first = _run(git_repo, one, fake_agent)
    assert first.said == "" and first.results
    start_follow_up(git_repo, one.id, "Once more")
    more = follow_up(git_repo, one.id, "Once more", agent=fake_agent)
    assert more.said == "done" and more.results == first.results

    # With what it did about the tests, and with places for its marks; what a
    # command prints is not for a file that can be committed.
    mark = AnnotationStore(git_repo).create(
        kind="comment",
        text="Why?",
        on={"path": "calc.py", "start_line": 2},
        task=one.id,
    )
    monkeypatch.setattr(
        runner,
        "_check_and_fix",
        lambda *a, **k: {
            "usage": {},
            "error": "",
            "session": "",
            "message": "",
            "notes": [f"Mended [c:{mark.id[-6:]}]"],
        },
    )
    start_follow_up(git_repo, one.id, "And again")
    more = follow_up(git_repo, one.id, "And again", agent=fake_agent)
    assert more.said.endswith("test run:** Mended `calc.py:2`")
    start_follow_up(git_repo, one.id, "/context")
    shown = follow_up(git_repo, one.id, "/context", agent=fake_agent)
    assert shown.said == more.said

    # A thread of its own shows its conversation, and keeps no copy of it.
    asked = AnnotationStore(git_repo).create(kind="request", text="Fix add")
    made = dispatch(git_repo, [asked.id], wait=True)
    alone = _run(git_repo, made, fake_agent)
    start_follow_up(git_repo, alone.id, "Once more")
    assert follow_up(git_repo, alone.id, "Once more", agent=fake_agent).said == ""


def test_the_persons_own_branch_is_left_alone(git_repo: Path, fake_agent) -> None:
    (git_repo / ".gitignore").write_text("*.secret\n")
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    folder = Path(TaskStore(git_repo).get(two.id).worktree)
    (folder / "mine.secret").write_text("keeps the folder")
    (folder / "by-hand.txt").write_text("the person's")
    accept(git_repo, one.id, mode="merge")
    _git(folder, "switch", "-q", "-c", "mine")
    tip = _git(folder, "rev-parse", "HEAD")
    with pytest.raises(AnnotationError, match="is on another branch"):
        takes.bring_back(git_repo, two.id)
    assert _git(folder, "rev-parse", "HEAD") == tip
    _git(folder, "switch", "-q", TaskStore(git_repo).get(two.id).branch)
    takes.bring_back(git_repo, two.id)
    assert "?? by-hand.txt" in _git(folder, "status", "--short")


def test_bringing_back_can_be_tried_again(
    git_repo: Path, fake_agent, monkeypatch
) -> None:
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    folder = Path(TaskStore(git_repo).get(two.id).worktree)
    (folder / "by-hand.txt").write_text("the person's")
    accept(git_repo, one.id, mode="merge")

    def full(*_args, **_kwargs) -> None:
        raise OSError("no space left")

    # Its worktree is there by then, and holds the branch.
    with monkeypatch.context() as broken:
        broken.setattr(workspace, "carry", full)
        with pytest.raises(AnnotationError, match="no space"):
            takes.bring_back(git_repo, two.id)
    assert str(folder) not in _git(git_repo, "worktree", "list")
    away = TaskStore(git_repo).get(two.id)
    assert (away.status, away.worktree, away.parked) == ("rejected", "", "")
    back = takes.bring_back(git_repo, two.id)
    assert back.status == "needs_review"
    assert "?? by-hand.txt" in _git(folder, "status", "--short")


def test_no_turn_starts_while_one_is_picked(
    git_repo: Path, fake_agent, monkeypatch
) -> None:
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    said = []

    def ask() -> None:
        with pytest.raises(AnnotationError, match="in use now") as refused:
            start_follow_up(git_repo, two.id, "Go on")
        said.append(refused)

    monkeypatch.setattr(takes, "WAIT_SECONDS", 0.1)
    with takes.picking(git_repo, one):
        other = threading.Thread(target=ask)
        other.start()
        other.join(10)
    assert len(said) == 1
    assert TaskStore(git_repo).get(two.id).status == "needs_review"

    # One that waited looks again, and another card is not held up.
    alone = _three(git_repo)[0]
    _run(git_repo, alone, fake_agent)
    monkeypatch.setattr(takes, "WAIT_SECONDS", 10)
    late = []

    def wait() -> None:
        with pytest.raises(AnnotationError, match="bring it back first") as refused:
            start_follow_up(git_repo, two.id, "Go on")
        late.append(refused)

    with takes.picking(git_repo, one):
        other = threading.Thread(target=wait)
        other.start()
        aside = threading.Thread(target=start_follow_up, args=(git_repo, alone.id, "?"))
        aside.start()
        aside.join(10)
        assert TaskStore(git_repo).get(alone.id).status == "running"
        accept(git_repo, one.id, mode="merge")
    other.join(10)
    assert len(late) == 1
    with pytest.raises(AnnotationError, match="version 1 was picked"):
        takes.pick_none(git_repo, one.id)


def test_a_version_taken_in_part_is_the_pick(git_repo: Path, fake_agent) -> None:
    one, two, three = _three(git_repo)
    tasks = TaskStore(git_repo)
    _run(git_repo, one, fake_agent)
    with pytest.raises(AnnotationError, match="still being made"):
        takes.pick_none(git_repo, two.id)
    for task in (two, three):
        _run(git_repo, task, fake_agent)
    hunks = [h.id for h in all_hunks(parse_patch(task_patch(git_repo, one.id)))]
    # As after the first of two hunks was applied.
    diff = {**tasks.get(one.id).diff, "accepted": ["0"]}
    tasks.update(one.id, diff=diff)
    with pytest.raises(AnnotationError, match="version 1 is already applied"):
        takes.pick_none(git_repo, two.id)
    with pytest.raises(AnnotationError, match="version 1 is already applied"):
        accept(git_repo, two.id, mode="merge")
    assert reject(git_repo, one.id, hunks).take["picked"] is True
    assert tasks.get(two.id).take["picked"] is False


def test_one_discarded_is_not_brought_back(git_repo: Path, fake_agent) -> None:
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    assert "was" not in reject(git_repo, two.id).take
    assert TaskStore(git_repo).get(three.id).status == "needs_review"
    with pytest.raises(AnnotationError, match="not put away"):
        takes.bring_back(git_repo, two.id)


def test_two_versions_are_not_taken_at_once(
    git_repo: Path, fake_agent, monkeypatch
) -> None:
    one, two, three = _three(git_repo)
    for task in (one, two, three):
        _run(git_repo, task, fake_agent)
    pick, second = takes.pick, []

    def slowly(repo: Path, task: Task, state=None) -> Task:
        def also() -> None:
            with pytest.raises(AnnotationError, match="not waiting for review"):
                accept(git_repo, two.id, mode="apply")
            second.append(True)

        other = threading.Thread(target=also)
        if task.id == one.id:
            other.start()
            other.join(0.5)
            assert not second
        try:
            return pick(repo, task, state)
        finally:
            threads.append(other)

    threads: list = []
    monkeypatch.setattr(takes, "pick", slowly)
    accept(git_repo, one.id, mode="merge")
    threads[0].join(10)
    assert second == [True]


def test_none_of_the_versions_is_taken(git_repo: Path, fake_agent) -> None:
    one, two, three = _three(git_repo)
    tasks = TaskStore(git_repo)
    _run(git_repo, one, fake_agent)
    with pytest.raises(AnnotationError, match="still being made"):
        takes.pick_none(git_repo, one.id)
    _run(git_repo, two, fake_agent)
    tasks.update(three.id, status="failed", error="over its limit")
    takes.pick_none(git_repo, one.id)

    for each in (one, two, three):
        away = tasks.get(each.id)
        assert (away.status, away.take["picked"]) == ("rejected", False)
        # No document is read against what nobody took.
        thread = trajectories.load(git_repo, f"codenib:{each.id}")
        assert thread.outcome == "not picked"
    assert "a + b" not in (git_repo / "calc.py").read_text()
    alone = board.start(git_repo, board.add(git_repo, "Fix add").id)[0]
    with pytest.raises(AnnotationError, match="not one of several"):
        takes.pick_none(git_repo, alone.id)


def test_a_card_done_once_is_picked_from_nothing(git_repo: Path, fake_agent) -> None:
    alone = board.start(git_repo, board.add(git_repo, "Fix add").id)[0]
    others = _three(git_repo)
    _run(git_repo, alone, fake_agent)
    assert accept(git_repo, alone.id, mode="merge").take == {}
    assert {TaskStore(git_repo).get(t.id).status for t in others} == {"queued"}


def _answers(repo: Path, count: int = 2) -> list:
    """A card that was a question, answered by each of its versions."""

    card = board.add(repo, "What does add do?", takes=[{}] * (count - 1))
    made = board.start(repo, card.id)
    store, tasks = AnnotationStore(repo), TaskStore(repo)
    for n, task in enumerate(made, 1):
        said = store.create(
            kind="answer",
            author="agent",
            text=f"Answer {n}.",
            task=task.id,
            reply_to=task.inputs[0],
        )
        tasks.update(task.id, status="done", results=[said.id])
    return [tasks.get(task.id) for task in made]


def test_answers_are_compared_by_a_thread_of_its_own(
    git_repo: Path, fake_agent
) -> None:
    one, two = _answers(git_repo)
    (git_repo / "calc.py").write_text("# changed since they answered\n")

    made = takes.compare(git_repo, two.id, agent="codex", mode="auto")

    assert (made.take, made.agent, made.mode) == ({}, "codex", "auto")
    assert made.compares == {"card": one.take["card"], "versions": [one.id, two.id]}
    assert made.base == one.base
    assert takes.others(git_repo, one) == [two]
    with pytest.raises(AnnotationError, match="being compared already"):
        takes.compare(git_repo, one.id)

    _run(git_repo, made, fake_agent)
    told = fake_agent.prompt_path.read_text()
    assert "What does add do?" in told
    assert "<version-1>\nAnswer 1.\n</version-1>" in told
    assert "<version-2>\nAnswer 2.\n</version-2>" in told
    # It is not told who made which.
    assert "claude" not in told.lower() and "codex" not in told.lower()


def test_only_two_versions_can_be_compared(git_repo: Path) -> None:
    alone = _answers(git_repo, 1)[0]
    with pytest.raises(AnnotationError, match="not one of several"):
        takes.compare(git_repo, alone.id)

    one, two, three = _answers(git_repo, 3)
    tasks = TaskStore(git_repo)
    tasks.update(three.id, status="running")
    with pytest.raises(AnnotationError, match="still being made"):
        takes.compare(git_repo, one.id)
    tasks.update(three.id, status="failed")
    wrong = {"diff": {"files": []}, "status": "needs_review"}
    for why in (
        {"checks": {"status": "failed"}},
        {"checks": {}, "limits": {"outside": ["b.py"]}},
        {"limits": {}, "error": "stopped"},
    ):
        tasks.update(two.id, **wrong, **why)
        with pytest.raises(AnnotationError, match="no two versions"):
            takes.compare(git_repo, one.id)
    assert (
        len([a for a in AnnotationStore(git_repo).list() if a.kind == "request"]) == 4
    )


def _pair(repo: Path, agent: object, **how: object) -> list:
    """A card two agents changed a file for, one of them Codex."""

    card = board.add(repo, "Fix add", takes=[{"agent": "codex"}], **how)
    return [_run(repo, task, agent) for task in board.start(repo, card.id)]


def test_changes_are_compared_by_what_they_changed(git_repo: Path, fake_agent) -> None:
    one, two = _pair(git_repo, fake_agent)
    TaskStore(git_repo).update(
        two.id, checks={"status": "passed", "command": "pytest", "summary": "3 passed"}
    )
    made = takes.compare(git_repo, one.id, mode="auto")
    asked = AnnotationStore(git_repo).get(made.inputs[0])
    assert asked.text == "Compare the 2 versions"

    _run(git_repo, made, fake_agent)
    told = fake_agent.prompt_path.read_text()
    assert "Fix add" in told and "pytest: 3 passed" in told
    assert "nothing was run on it" in told and told.count("+++ b/calc.py") == 2
    assert f"git diff {one.base} <commit>" in told
    for task in (one, two):
        commit = _git(git_repo, "rev-parse", f"refs/heads/{task.branch}").strip()
        assert f"Commit: {commit}\n" in told
        # It can read them from where it works.
        assert _git(Path(one.worktree), "show", f"{commit}:calc.py")
    assert "codex" not in told.lower()


def test_a_long_change_is_left_to_be_read_with_git(git_repo: Path, fake_agent) -> None:
    one, two = _pair(git_repo, fake_agent)
    _written(Path(two.worktree) / "calc.py", b"x\n" * takes._MOST_PATCH)
    _git(Path(two.worktree), *WHO, "commit", "-qam", "More")
    told = takes.to_compare(git_repo, takes.compare(git_repo, one.id))
    assert told.count("Too long to give here") == 1
    assert told.count("+++ b/calc.py") == 1


def test_what_compares_them_reads_what_each_said_last(
    git_repo: Path, fake_agent
) -> None:
    (git_repo / ".gitignore").write_text("*.secret\n")
    one, two = _pair(git_repo, fake_agent)
    store, tasks = AnnotationStore(git_repo), TaskStore(git_repo)
    # A page that cites what it changed has a note of that: not its words.
    note = store.create(kind="summary", text="A page cites it", on={"page": "p"})
    tasks.update(one.id, results=[*one.results, note.id], said="And now this")
    # It left an ignored file, which the person's review shows, and a byte that
    # is no UTF-8.
    outside = tasks.run_dir(two.id) / runner.OUTSIDE_PATCH
    made = subprocess.run(
        ["git", "diff", "--no-index", "/dev/null", "my.secret"],
        cwd=_written(git_repo / "my.secret", b"KEY=hunter2\n").parent,
        capture_output=True,
    )
    outside.write_bytes(made.stdout)
    folder = Path(two.worktree)
    _written(folder / "calc.py", b"# caf\xe9\n")
    # A note it committed is no part of what the person reviews either.
    (folder / ".codenib").mkdir(exist_ok=True)
    _written(folder / ".codenib" / "plan.md", b"my private plan\n")
    _git(folder, "add", "-f", ".codenib/plan.md")
    _git(folder, *WHO, "commit", "-qam", "More")

    compared = takes.compare(git_repo, one.id)
    told = takes.to_compare(git_repo, compared)
    assert "private plan" not in told
    told.encode("utf-8")
    assert "A page cites it" not in told and store.get(one.results[0]).text in told
    assert told.count("it said last:\n\nAnd now this") == 1
    assert "not given here: my.secret" in told and "hunter2" not in told

    # Nor does its agent hear from the board of threads who made which.
    _run(git_repo, compared, fake_agent)
    folder = Path(tasks.get(compared.id).worktree or "")
    assert {p.name for p in apart_from(folder)} == {
        one.id.lower(),
        two.id.lower(),
    }
    # It is none of them, which go by one name.
    assert takes.others(git_repo, compared) == []


def test_what_compares_them_says_which_it_read(git_repo: Path) -> None:
    one, two, three = _answers(git_repo, 3)
    made = takes.compare(git_repo, one.id)
    assert len(made.compares["versions"]) == 3
    tasks = TaskStore(git_repo)
    tasks.update(three.id, status="running")  # asked more since
    takes.to_compare(git_repo, made)
    assert tasks.get(made.id).compares["versions"] == [one.id, two.id]


#: A machine that runs the tests may not say who commits.
WHO = ("-c", "user.name=t", "-c", "user.email=t@t")


def _written(path: Path, data: bytes) -> Path:
    path.write_bytes(data)
    return path


def test_a_card_has_its_versions_compared_once(git_repo: Path, fake_agent) -> None:
    how = {"agent": "codex", "model": "m", "effort": "high", "mode": ""}
    card = board.add(git_repo, "Fix add", takes=[{}], compare=how)
    first, second = board.start(git_repo, card.id)
    tasks = TaskStore(git_repo)

    one = _run(git_repo, first, fake_agent)
    assert takes.compare_once(git_repo, one.id) is None  # the other still works
    two = _run(git_repo, second, fake_agent)
    # One that did not pass may do better at another try.
    tasks.update(two.id, checks={"status": "failed"})
    assert takes.compare_once(git_repo, two.id) is None
    tasks.update(two.id, checks={"status": "passed"})
    # Nor does stopping one have another agent start.
    tasks.update(two.id, error=STOPPED)
    assert takes.compare_once(git_repo, one.id) is None
    tasks.update(two.id, error="")

    made = takes.compare_once(git_repo, two.id)
    assert made is not None and made.compares["versions"] == [one.id, two.id]
    assert {k: getattr(made, k) for k in how} == how
    _run(git_repo, made, fake_agent)
    # Neither its own end nor another turn of a version does it again.
    assert takes.compare_once(git_repo, made.id) is None
    assert takes.compare_once(git_repo, one.id) is None
    assert tasks.get(one.id).take["n"] == 1


def test_nobody_compares_what_was_picked_or_not_asked_for(
    git_repo: Path, fake_agent, monkeypatch
) -> None:
    one, two = _pair(git_repo, fake_agent)
    assert takes.compare_once(git_repo, two.id) is None

    made = takes.compare(git_repo, one.id)
    stopped = []
    monkeypatch.setattr(
        "codenib.annotations.runner.stop_task",
        lambda repo, task_id, state=None: stopped.append(task_id),
    )
    takes.pick_none(git_repo, one.id)
    assert stopped == [made.id]
