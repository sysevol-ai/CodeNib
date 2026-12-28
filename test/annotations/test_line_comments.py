# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Comments on the lines of a change, and the answer that goes back to each."""

from __future__ import annotations

from pathlib import Path

import pytest

from codenib.annotations import AnnotationError, AnnotationStore, TaskStore, comments
from codenib.annotations import runner as runner_module
from codenib.annotations.agents import STOPPED, AgentRun
from codenib.annotations.anchoring import follow
from codenib.annotations.events import EVENTS_FILE, EventLog, saying
from codenib.annotations.live_input import start_talk
from codenib.annotations.runner import (
    dispatch,
    follow_up,
    run_task,
    start_follow_up,
    steer_task,
)
from codenib.guard.notes import load_notes

ADDED = {
    "path": "calc.py",
    "side": "new",
    "start_line": 2,
    "quote": "    return a + b",
}
REMOVED = {"path": "calc.py", "side": "old", "quote": "    return a - b"}


class Scripted:
    """An agent that says what it is told to, keeping its session."""

    name, label, trusted = "claude-code", "Claude Code", True

    def __init__(self) -> None:
        self.prompts: list = []
        self.turns: list = []

    def run(self, prompt, *, cwd, session="", on_event=None, **_):
        self.prompts.append(prompt)
        turn = self.turns.pop(0) if self.turns else "Made add add."
        run = turn(cwd, on_event) if callable(turn) else turn
        if isinstance(run, str):
            run = AgentRun(None, text=run)
        if run.text and on_event:
            on_event({"kind": "text", "text": run.text})
        run.session = "s-1"
        return run


@pytest.fixture
def agent(monkeypatch: pytest.MonkeyPatch) -> Scripted:
    monkeypatch.setattr(runner_module, "run_checks", lambda *a, **k: {})
    monkeypatch.setattr(runner_module, "_takes_sessions", lambda _: True)
    return Scripted()


@pytest.fixture
def change(git_repo: Path, agent: Scripted):
    """A change that waits for review: ``add`` adds instead of subtracting."""

    def edit(cwd, _):
        path = Path(cwd) / "calc.py"
        path.write_text(path.read_text().replace("a - b", "a + b"))
        return "Made add add."

    note = AnnotationStore(git_repo).create(kind="request", text="Make it add.", on={})
    task = dispatch(git_repo, [note.id])
    agent.turns.append(edit)
    done = run_task(git_repo, task.id, agent=agent, page_lookup=lambda _: None)
    assert done.status == "needs_review", done.error
    agent.prompts.clear()
    return done


def _ask(repo: Path, task, *on_and_text):
    return [comments.write(repo, task.id, text, on) for on, text in on_and_text]


def _send(repo: Path, task, agent, said, asked, text="> quoted\nWhy?"):
    ids = [c.id for c in asked]
    start_follow_up(repo, task.id, text, asked=ids)
    agent.turns.append(said)
    return follow_up(repo, task.id, text, agent=agent)


def _replies(repo: Path):
    return {a.reply_to: a for a in AnnotationStore(repo).list() if a.author == "agent"}


def _statuses(repo: Path, asked):
    return [AnnotationStore(repo).get(c.id).status for c in asked]


def _said(repo: Path, task, kind: str = "result"):
    log = EventLog(TaskStore(repo).run_dir(task.id) / EVENTS_FILE)
    return [e.get("text") for e in log.read() if e["kind"] == kind]


def test_an_added_and_a_removed_line_each_get_their_own_answer(git_repo, agent, change):
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Keep it."))
    said = (
        f"Two answers.\n\n{comments.mark(added)}\nBecause it adds.\n\n"
        f"**{comments.mark(removed)}** It was wrong."
    )
    done = _send(git_repo, change, agent, said, [added, removed])

    assert done.status == "needs_review", done.error
    replies = _replies(git_repo)
    assert replies[added.id].text == "Because it adds."
    assert replies[removed.id].text == "It was wrong."
    assert _statuses(git_repo, [added, removed]) == ["answered", "answered"]
    assert replies[removed.id].on == REMOVED
    # The agent was told which mark is whose, the removed line by its words.
    (prompt,) = agent.prompts
    assert f"{comments.mark(added)} on calc.py:2" in prompt
    assert f"{comments.mark(removed)} on calc.py, the line you removed" in prompt
    assert "`return a - b`" in prompt
    # The conversation names the places; no mark is left in it.
    assert _said(git_repo, change)[-1] == (
        "Two answers.\n\n`calc.py:2`\nBecause it adds.\n\n"
        "**`calc.py` (removed line)** It was wrong."
    )


def test_they_are_kept_with_the_repositorys_notes(git_repo, change):
    (added,) = _ask(git_repo, change, (ADDED, "Why?"))

    path = git_repo / ".codenib" / "notes" / f"{added.id}.md"
    text = path.read_text()
    assert "kind: comment" in text and f"task: {change.id}" in text
    assert text.endswith("---\nWhy?\n")
    # A comment is not a fact about the code: the guard passes it over.
    assert load_notes(git_repo) == ([], [])


def test_the_line_is_not_looked_for_in_the_persons_checkout(git_repo, agent, change):
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Why?"))
    _send(git_repo, change, agent, f"{comments.mark(removed)} Wrong.", [added, removed])

    store = AnnotationStore(git_repo)
    shown = {a.id: a for a in follow(store, store.list(), {})}
    assert shown[added.id].on == {**ADDED, "end_line": 2}
    assert not shown[added.id].anchor_state
    assert shown[_replies(git_repo)[removed.id].id].on == REMOVED


def test_a_comment_without_a_marked_answer_gets_none_by_guess(git_repo, agent, change):
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Why?"))
    said = f"calc.py:2 is right.\n\n{comments.mark(removed)}\nWrong."
    _send(git_repo, change, agent, said, [added, removed])

    assert list(_replies(git_repo)).count(added.id) == 0
    assert _statuses(git_repo, [added, removed]) == ["answered", "answered"]


def test_one_passed_over_can_be_answered_in_a_later_turn(git_repo, agent, change):
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Why?"))
    _send(git_repo, change, agent, f"{comments.mark(removed)} A", [added, removed])
    late = f"{comments.mark(added)} B\n\n{comments.mark(removed)} A, as before"
    _send(git_repo, change, agent, late, [], text="You left one out.")

    replies = [a for a in AnnotationStore(git_repo).list() if a.author == "agent"]
    texts = {r.reply_to: r.text for r in replies}
    assert (texts[added.id], texts[removed.id]) == ("B", "A")
    assert [r.reply_to for r in replies].count(removed.id) == 1


@pytest.mark.parametrize(
    "text, whole", [("Why?", True), ("Why?\n\nAlso rename it.", False)]
)
def test_the_whole_reply_answers_a_message_of_one_comment(
    git_repo, agent, change, text, whole
):
    (added,) = _ask(git_repo, change, (ADDED, "Why?"))
    message = f"> calc.py:2  return a + b\n{text}"
    _send(git_repo, change, agent, "Because it adds.", [added], text=message)

    replies = _replies(git_repo)
    assert (added.id in replies) is whole
    assert not whole or replies[added.id].text == "Because it adds."
    assert _statuses(git_repo, [added]) == ["answered"]


def test_the_round_that_fixes_the_tests_does_not_take_the_answers(
    git_repo, agent, change, monkeypatch
):
    ran = []

    def checks(*_, **__):
        ran.append(1)
        status = "failed" if len(ran) == 1 else "passed"
        return {"command": "pytest", "status": status, "summary": status}

    monkeypatch.setattr(runner_module, "run_checks", checks)
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Why?"))

    def edit(cwd, _):
        with (Path(cwd) / "calc.py").open("a") as code:
            code.write("# noted\n")
        return f"{comments.mark(added)}\nIt adds.\n\n{comments.mark(removed)}\nWrong."

    start_follow_up(git_repo, change.id, "Hm", asked=[added.id, removed.id])
    agent.turns += [edit, "Fixed the tests."]
    follow_up(git_repo, change.id, "Hm", agent=agent)

    assert len(agent.prompts) == 2 and len(ran) == 2
    replies = _replies(git_repo)
    assert (replies[added.id].text, replies[removed.id].text) == ("It adds.", "Wrong.")


@pytest.mark.parametrize("error", [STOPPED, "the agent ran too long"])
def test_one_it_did_not_get_to_can_be_sent_again(git_repo, agent, change, error):
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Why?"))
    half = AgentRun(None, text=f"{comments.mark(added)} It adds.", error=error)
    _send(git_repo, change, agent, half, [added, removed])

    assert _replies(git_repo)[added.id].text == "It adds."
    assert _statuses(git_repo, [added, removed]) == ["answered", "failed"]
    said = f"{comments.mark(removed)} Wrong."
    _send(git_repo, change, agent, said, [added, removed])
    assert _replies(git_repo)[removed.id].text == "Wrong."
    assert comments.mark(added) not in agent.prompts[-1]


def test_a_turn_that_breaks_off_gives_the_comments_back(git_repo, agent, change):
    def broken(cwd, on_event):
        raise RuntimeError("no agent")

    (added,) = _ask(git_repo, change, (ADDED, "Why?"))
    done = _send(git_repo, change, agent, broken, [added])

    assert done.status == "failed"
    assert _statuses(git_repo, [added]) == ["failed"]


def test_only_this_changes_comments_go_with_a_message(git_repo, change):
    store = AnnotationStore(git_repo)
    other = store.create(kind="note", text="Not a comment", on={})
    with pytest.raises(AnnotationError, match="not a comment on this change"):
        start_follow_up(git_repo, change.id, "Hm", asked=[other.id])
    assert TaskStore(git_repo).get(change.id).status == "needs_review"
    assert not _said(git_repo, change, "you")

    # One deleted in another window meanwhile does not keep the words back.
    (added,) = _ask(git_repo, change, (ADDED, "Why?"))
    store.delete(added.id)
    assert start_follow_up(git_repo, change.id, "Hm", asked=[added.id])


@pytest.mark.parametrize(
    "on, why",
    [
        ({"path": "calc.py", "start_line": 2}, "on.side"),
        ({"side": "new", "start_line": 2}, "needs the file"),
        ({"path": "calc.py", "side": "new"}, "needs the line"),
        ({**ADDED, "path": "../calc.py"}, "inside the repository"),
    ],
)
def test_a_comment_says_where_it_is(git_repo, change, on, why):
    with pytest.raises(AnnotationError, match=why):
        comments.write(git_repo, change.id, "Why?", on)


class Stdin:
    """What a working agent reads its messages from."""

    def write(self, _):
        pass

    def flush(self):
        pass

    def close(self):
        pass


def test_one_sent_while_the_agent_works_counts_once_it_is_heard(
    git_repo, agent, change
):
    added, removed = _ask(git_repo, change, (ADDED, "Why?"), (REMOVED, "Why?"))
    ident = "7b1a4f7e-6f0b-4f6e-9a55-3f6b1c0d2e11"
    unheard = "7b1a4f7e-6f0b-4f6e-9a55-3f6b1c0d2e12"
    seen = {}

    def work(cwd, on_event):
        talk = start_talk(cwd)
        talk.open(Stdin(), "Go on")
        for each, comment in ((ident, added), (unheard, removed)):
            told = steer_task(git_repo, change.id, each, "Why?", asked=[comment.id])
            assert told == "sent"
        seen["sent"] = _statuses(git_repo, [added, removed])
        seen["prompt"] = talk._unheard[ident].prompt
        for event in talk.follow({"type": "user", "isReplay": True, "uuid": ident}):
            on_event(event)
        seen["heard"] = _statuses(git_repo, [added, removed])
        on_event({"kind": "saying", "text": f"{comments.mark(added)} It ad\n\n[c:7"})
        seen["saying"] = saying(change.id)
        talk.close()
        return f"Went on.\n\n{comments.mark(added)}\nIt adds."

    done = _send(git_repo, change, agent, work, [], text="Go on")

    assert done.heard == [ident], done.error
    assert seen["sent"] == ["draft", "draft"]
    assert f"{comments.mark(added)} on calc.py:2" in seen["prompt"]
    assert seen["heard"] == ["dispatched", "draft"]
    assert seen["saying"] == "`calc.py:2` It ad\n\n"
    assert _replies(git_repo)[added.id].text == "It adds."
    # Never heard, it is still the person's to send.
    assert _statuses(git_repo, [added, removed]) == ["answered", "draft"]


def test_the_first_run_of_a_change_answers_them_too(git_repo, agent):
    """A comment can be made on the lines of a change that is still being
    written, and its answer comes with the request's own."""

    store = AnnotationStore(git_repo)
    note = store.create(kind="change", text="Make it add.", on={})
    task = dispatch(git_repo, [note.id])
    (added,) = _ask(git_repo, task, (ADDED, "Why?"))

    def edit(cwd, on_event):
        path = Path(cwd) / "calc.py"
        path.write_text(path.read_text().replace("a - b", "a + b"))
        on_event({"kind": "you", "text": "Why?", "call": "m", "comments": [added.id]})
        answer = f"Made it add.\n\n{comments.mark(added)}\nIt adds."
        return AgentRun({"results": [{"annotation": note.id, "answer": answer}]})

    agent.turns.append(edit)
    done = run_task(git_repo, task.id, agent=agent, page_lookup=lambda _: None)

    assert done.status == "needs_review", done.error
    replies = _replies(git_repo)
    assert replies[added.id].text == "It adds."
    assert replies[note.id].text == "Made it add.\n\n`calc.py:2`\nIt adds."


def _marked(*places):
    made = []
    for path, line in places:
        on = {"path": path, "side": "new" if line else "old", "quote": "x"}
        if line:
            on["start_line"] = line
        made.append(
            comments.Annotation(
                id=comments_id(len(made)), kind="comment", text="Why?", on=on
            )
        )
    return made


def comments_id(n: int) -> str:
    return "01JDX3Q8V6M2N4P5R7S9T1W3" + "ABCDEFG"[n] + "5"


@pytest.mark.parametrize(
    "said, want",
    [
        ("{a}\nOne.\n\n{b}\nTwo.", ["One.", "Two."]),
        ("{a} One.\n{b}: Two.", ["One.", "Two."]),
        ("Of the whole.\n\n1. **{a}** One.\n2. **{b}** Two.", ["One.", "Two."]),
        ("**{a} a.py:12**\nOne **so**.\n\n---\n\n{b}\nTwo.", ["One **so**.", "Two."]),
        ("### `{a}` `a.py:12`\nOne.\n\n### {b} a.py\nTwo.", ["One.", "Two."]),
        ("**{a} Why?** One.\n\n**{b} Two.**", ["**Why?** One.", "Two."]),
        ("{a} {b}\nBoth.", ["Both.", "Both."]),
        ("{a} and {b}: Both.", ["Both.", "Both."]),
        ("{a}\nOne, unlike {b} above.", ["One, unlike {b} above.", None]),
        ("{a}\n```py\nx = 1\n```\n{b}\nTwo.", ["```py\nx = 1\n```", "Two."]),
        ("{a} a.py:120 says so.\n{b} Two.", ["a.py:120 says so.", "Two."]),
        ("{a} One.\n\n{b} Two.\n\n{a} More.", ["One.\n\nMore.", "Two."]),
        ("{a}\n\n{b}\nTwo.", [None, "Two."]),
        ("{a} One.\n\n[c:000000] Whose?", ["One.", None]),
        ("One. Two.", [None, None]),
    ],
)
def test_answers_are_told_apart_however_they_are_written(said, want):
    a, b = _marked(("a.py", 12), ("a.py", 0))
    marks = {"a": comments.mark(a), "b": comments.mark(b)}
    found = comments.answers([said.format(**marks)], [a, b])
    assert [found.get(a.id), found.get(b.id)] == [
        w and (w.format(**marks) if "{b}" in w else w) for w in want
    ]
    shown = comments.readable(said.format(**marks), comments.names([a, b]))
    assert comments.mark(a) not in shown and comments.mark(b) not in shown


def test_a_mark_in_small_letters_and_one_said_twice():
    a, _ = _marked(("a.py", 12), ("a.py", 0))
    said = [f"{comments.mark(a).lower()} One.", f"{comments.mark(a)} One."]
    assert comments.answers(said, [a]) == {a.id: "One."}
