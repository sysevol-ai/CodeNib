# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change's agent streams events, keeps its session, and takes follow-ups."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from codenib.annotations import (
    AnnotationError,
    AnnotationStore,
    TaskStore,
    parking,
    previews,
    runner,
)
from codenib.annotations.agents import ClaudeCode, Codex
from codenib.annotations.events import (
    EVENTS_FILE,
    EventLog,
    command_event,
    relative_path,
)
from codenib.annotations.runner import (
    _Emitter,
    dispatch,
    follow_up,
    review,
    run_task,
    start_follow_up,
    task_patch,
)

PAGE = {"id": "math", "title": "Math", "markdown": "# Math\n", "citations": []}

# Claude Code's ``-p --output-format stream-json --verbose``, canned.
FAKE_CLAUDE = textwrap.dedent(
    """
    import json, os, re, sys, uuid
    from pathlib import Path
    argv = sys.argv[1:]
    if "--input-format" in argv:  # a live turn: stdin stays open
        prompt = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
    else:
        prompt = sys.stdin.read()
    log = Path(os.environ["FAKE_CLAUDE_LOG"])
    calls = json.loads(log.read_text()) if log.exists() else []
    calls.append({"argv": argv, "cwd": os.getcwd(), "prompt": prompt})
    log.write_text(json.dumps(calls))
    cwd = os.getcwd()
    forked = "--fork-session" in argv
    resume = "--resume" in argv and not forked
    if resume:
        session = argv[argv.index("--resume") + 1]
    elif "--session-id" in argv:
        session = argv[argv.index("--session-id") + 1]
    else:
        session = "not-saved"
    # As Claude Code does, a session that goes on counts its cost from the start.
    of = {argv[argv.index(f) + 1] for f in ("--resume", "--session-id") if f in argv}
    turns = sum(any(i in c["argv"] for i in of) for c in calls) or 1
    def emit(record):
        record["session_id"] = session
        record["uuid"] = str(uuid.uuid4())
        print(json.dumps(record), flush=True)
    def say(*blocks):
        emit({"type": "assistant", "message": {"content": list(blocks)}})
    emit({"type": "system", "subtype": "init", "cwd": cwd})
    say({"type": "text", "text": "Looking at add."},
        {"type": "tool_use", "id": "1", "name": "Read",
         "input": {"file_path": os.path.join(cwd, "calc.py")}},
        {"type": "tool_use", "id": "2", "name": "Grep",
         "input": {"pattern": "def add"}})
    asked = re.search(r"How does add work", prompt)
    if os.environ.get("CODENIB_TASK_EDIT") == "1" and not asked:
        path = Path("calc.py")
        if resume:
            path.write_text(path.read_text() + "# checked" + chr(10))
        elif forked or "builds on an earlier change" in prompt:
            path.write_text(path.read_text() + "# forked" + chr(10))
        else:
            path.write_text(path.read_text().replace("a - b", "a + b"))
        say({"type": "tool_use", "id": "3", "name": "Edit",
             "input": {"file_path": os.path.join(cwd, "calc.py")}})
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    structured = {"results": [{"annotation": i, "answer": "Made add add."}
                              for i in ids]}
    result = {"type": "result", "subtype": "success", "is_error": False,
              "result": "Added a check." if resume else "Made add add.",
              "usage": {"input_tokens": 10, "output_tokens": 2},
              "total_cost_usd": 0.01 * turns, "num_turns": 2, "duration_ms": 5}
    if "--json-schema" in argv:
        say({"type": "tool_use", "id": "4", "name": "StructuredOutput",
             "input": structured})
        result["structured_output"] = structured
    emit(result)
    """
)

# Codex's ``exec --json`` events, canned.
FAKE_CODEX = textwrap.dedent(
    """
    import json, os, re, sys
    from pathlib import Path
    argv = sys.argv[1:]
    if argv[0] == "app-server":
        sys.exit("unrecognized subcommand")  # as an older Codex does
    prompt = sys.stdin.read()
    log = Path(os.environ["FAKE_CODEX_LOG"])
    calls = json.loads(log.read_text()) if log.exists() else []
    calls.append({"argv": argv, "cwd": os.getcwd(), "prompt": prompt})
    log.write_text(json.dumps(calls))
    def emit(record):
        print(json.dumps(record), flush=True)
    resume = argv[:2] == ["exec", "resume"]
    emit({"type": "thread.started", "thread_id": "th-1"})
    emit({"type": "item.started", "item": {"id": "c1", "type": "command_execution",
          "command": "bash -lc 'sed -n 1,40p calc.py'", "status": "in_progress"}})
    emit({"type": "item.completed", "item": {"id": "c1",
          "type": "command_execution", "command": "bash -lc 'sed -n 1,40p calc.py'",
          "exit_code": 0}})
    emit({"type": "item.completed", "item": {"id": "c2",
          "type": "command_execution", "command": "bash -lc 'pytest -q | tail'"}})
    if os.environ.get("CODENIB_TASK_EDIT") == "1":
        path = Path("calc.py")
        path.write_text(path.read_text().replace("a - b", "a + b"))
        emit({"type": "item.completed", "item": {"id": "f1", "type": "file_change",
              "changes": [{"path": os.path.join(os.getcwd(), "calc.py"),
                           "kind": "update"}]}})
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    results = [{"annotation": i, "answer": "Made add add.", "files": None}
               for i in ids]
    final = json.dumps({"results": results}) if "--output-schema" in argv else "Done."
    emit({"type": "item.completed", "item": {"id": "m1", "type": "agent_message",
          "text": "I changed add."}})
    emit({"type": "item.completed", "item": {"id": "m2", "type": "agent_message",
          "text": final}})
    emit({"type": "turn.completed", "usage": {"input_tokens": 7, "output_tokens": 3}})
    out = Path(argv[argv.index("--output-last-message") + 1])
    out.write_text(final)
    """
)


def _launcher(tmp_path: Path, name: str, source: str) -> Path:
    script = tmp_path / f"{name}.py"
    script.write_text(source)
    launcher = tmp_path / "bin" / name
    launcher.parent.mkdir(exist_ok=True)
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    return launcher


@pytest.fixture
def claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    log = tmp_path / "claude.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    agent = ClaudeCode(str(_launcher(tmp_path, "claude", FAKE_CLAUDE)))
    agent.calls = lambda: json.loads(log.read_text())  # type: ignore[attr-defined]
    return agent


@pytest.fixture
def codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    log = tmp_path / "codex.json"
    monkeypatch.setenv("FAKE_CODEX_LOG", str(log))
    monkeypatch.setenv(
        "CODENIB_CODEX_EXECUTABLE", str(_launcher(tmp_path, "codex", FAKE_CODEX))
    )
    agent = Codex()
    agent.calls = lambda: json.loads(log.read_text())  # type: ignore[attr-defined]
    return agent


def _change(repo: Path, agent, kind: str = "change"):
    store = AnnotationStore(repo)
    annotation = store.create(kind=kind, text="Make add add.", on={"page": "math"})
    task = dispatch(repo, [annotation.id])
    done = run_task(repo, task.id, agent=agent, page_lookup=lambda _: PAGE)
    return done, annotation


def _events(repo: Path, task_id: str):
    return EventLog(TaskStore(repo).run_dir(task_id) / EVENTS_FILE).read()


def test_claude_streams_events_and_keeps_its_session(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude)

    assert done.status == "needs_review", done.error
    (call,) = claude.calls()
    argv = call["argv"]
    assert argv[:4] == ["-p", "--output-format", "stream-json", "--verbose"]
    assert "--json-schema" in argv and "--restricted" not in argv
    assert "--no-session-persistence" not in argv
    assert done.session == argv[argv.index("--session-id") + 1]
    assert call["cwd"] == done.worktree
    events = _events(git_repo, done.id)
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert [(e["kind"], e.get("path"), e.get("text")) for e in events] == [
        ("text", None, "Looking at add."),
        ("read", "calc.py", None),
        ("read", None, "grep def add"),
        ("edit", "calc.py", None),
        ("result", None, "Made add add."),
    ]
    assert all(e["at"].endswith("Z") for e in events)


def test_a_try_that_never_began_is_not_resumed(
    git_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Claude Code names the session of such a try, but saves none."""

    once, log = tmp_path / "failed-once", tmp_path / "calls.json"
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    begins = 'emit({"type": "system", "subtype": "init", "cwd": cwd})\n'
    source = FAKE_CLAUDE.replace(
        begins,
        begins + f"if not Path({str(once)!r}).exists():\n"
        f"    Path({str(once)!r}).touch()\n"
        '    emit({"type": "result", "subtype": "error_during_execution",\n'
        '          "is_error": True, "num_turns": 0, "errors": ["No settings"]})\n'
        "    sys.exit(1)\n",
    )
    assert source != FAKE_CLAUDE
    done, _ = _change(git_repo, ClaudeCode(str(_launcher(tmp_path, "flaky", source))))
    first, second = (call["argv"] for call in json.loads(log.read_text())[:2])

    assert done.status == "needs_review", done.error
    assert "--resume" not in second
    assert done.session in second and done.session not in first


def test_a_question_streams_too_but_saves_no_session(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude, kind="question")

    assert done.status == "done" and done.session == "" and done.worktree == ""
    argv = claude.calls()[0]["argv"]
    assert "--no-session-persistence" in argv and "--session-id" not in argv
    assert [e["kind"] for e in _events(git_repo, done.id)] == [
        "text",
        "read",
        "read",
        "result",
    ]


def test_a_follow_up_resumes_the_session_in_the_worktree(
    git_repo: Path, claude
) -> None:
    done, change = _change(git_repo, claude)
    seen = []

    running = start_follow_up(git_repo, done.id, "Also note that it was checked.")
    assert running.status == "running"
    again = follow_up(
        git_repo,
        done.id,
        "Also note that it was checked.",
        agent=claude,
        pages_citing=lambda ranges: seen.append(ranges) or [],
    )

    assert again.status == "needs_review", again.error
    call = claude.calls()[-1]
    argv = call["argv"]
    assert argv[argv.index("--resume") + 1] == done.session
    assert "--json-schema" not in argv and "--session-id" not in argv
    assert call["cwd"] == done.worktree
    assert "Also note that it was checked." in call["prompt"]
    patch = task_patch(git_repo, done.id)
    assert "+    return a + b" in patch and "+# checked" in patch
    assert again.diff["files"] == [{"path": "calc.py", "added": 2, "deleted": 1}]
    assert seen and "calc.py" in seen[0]
    assert again.usage["cost_usd"] == 0.02
    kinds = [e["kind"] for e in _events(git_repo, done.id)]
    assert kinds[5:] == ["you", "text", "read", "read", "edit", "result"]
    assert _events(git_repo, done.id)[-1]["text"] == "Added a check."
    assert AnnotationStore(git_repo).get(change.id).status == "needs_review"


def test_a_change_can_be_read_while_its_agent_works(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude)
    worktree = Path(done.worktree)
    TaskStore(git_repo).update(done.id, status="running")
    (worktree / "calc.py").write_text("def add(a, b):\n    return b + a\n")
    (worktree / "new.py").write_text("x = 1\n")

    def status() -> str:
        return subprocess.run(
            ["git", "-C", str(worktree), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    before = status()
    lines = [line for h in review(git_repo, done.id)["hunks"] for line in h["lines"]]

    assert "+    return b + a" in lines and "+x = 1" in lines
    # What the agent staged, or did not, is as it was.
    assert status() == before and "?? new.py" in before


def test_the_last_turn_is_shown_apart_from_the_whole_change(
    git_repo: Path, claude
) -> None:
    done, _ = _change(git_repo, claude)
    assert review(git_repo, done.id, turn=True)["hunks"] == []

    start_follow_up(git_repo, done.id, "Also note that it was checked.")
    again = follow_up(git_repo, done.id, "Also note that it was checked.", agent=claude)

    assert again.diff.get("turn") is True
    turn = task_patch(git_repo, done.id, turn=True)
    # Only the follow-up's line, not the first turn's fix.
    assert "+# checked" in turn and "+    return a + b" not in turn
    whole = review(git_repo, done.id)["hunks"]
    last = review(git_repo, done.id, turn=True)["hunks"]
    assert last and len(last) <= len(whole)


def test_a_fork_starts_on_the_parents_branch(git_repo: Path, claude) -> None:
    import subprocess

    done, _ = _change(git_repo, claude)
    head = subprocess.run(
        ["git", "-C", str(git_repo), "rev-parse", f"refs/heads/{done.branch}"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    store = AnnotationStore(git_repo)
    ask = store.create(kind="change", text="Now name the check.", on={})

    fork = dispatch(git_repo, [ask.id], parent=done.id)
    assert fork.parent == done.id and fork.kind == "change"
    ran = run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)

    assert ran.base == head
    prompt = claude.calls()[-1]["prompt"]
    assert "builds on an earlier change" in prompt and "Make add add." in prompt
    # The parent's fix is already in the fork's worktree.
    assert "return a + b" in (Path(ran.worktree) / "calc.py").read_text()


def test_a_fork_goes_on_from_the_conversation(
    git_repo: Path, claude, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done, _ = _change(git_repo, claude)
    kept = tmp_path / "config" / "projects" / "a-worktree"
    kept.mkdir(parents=True)
    (kept / f"{done.session}.jsonl").write_text("{}\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    ask = AnnotationStore(git_repo).create(kind="change", text="Mark it.", on={})
    fork = dispatch(git_repo, [ask.id], parent=done.id)

    ran = run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)

    call = claude.calls()[-1]
    argv = call["argv"]
    assert argv[argv.index("--resume") + 1] == done.session
    assert "--fork-session" in argv
    # A conversation of its own, in its own worktree, kept out of the other.
    assert ran.session != done.session and "--session-id" in argv
    assert call["cwd"] == ran.worktree != done.worktree
    assert argv[argv.index("--disallowedTools") + 1] == f"Edit(/{done.worktree}/**)"
    assert ran.usage["cost_usd"] == 0.01  # not the original's again
    assert "do not touch them" in call["prompt"] and done.worktree in call["prompt"]


def test_a_fork_can_start_after_an_earlier_turn(
    git_repo: Path, claude, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done, _ = _change(git_repo, claude)
    kept = tmp_path / "config" / "projects" / "a-worktree"
    kept.mkdir(parents=True)
    (kept / f"{done.session}.jsonl").write_text("{}\n")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    start_follow_up(git_repo, done.id, "Check it.")
    again = follow_up(git_repo, done.id, "Check it.", agent=claude)
    first, second = again.turns
    assert first["seq"] < second["seq"] and first["commit"] != second["commit"]
    ask = AnnotationStore(git_repo).create(kind="change", text="Mark it.", on={})

    with pytest.raises(AnnotationError, match="no such turn"):
        dispatch(git_repo, [ask.id], parent=done.id, parent_turn="elsewhere")
    fork = dispatch(
        git_repo, [ask.id], parent=done.id, parent_turn=first["message"], wait=True
    )
    ran = run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)

    assert ran.status == "needs_review" and ran.base == first["commit"]
    argv = claude.calls()[-1]["argv"]
    assert argv[argv.index("--resume-session-at") + 1] == first["message"]
    # What the later turn did is not in it.
    code = (Path(ran.worktree) / "calc.py").read_text()
    assert "return a + b" in code and "# checked" not in code


def test_only_a_turns_own_cost_is_counted(tmp_path: Path) -> None:
    from codenib.annotations.agents import carry_cost, session_cost

    def ended(session: str, cost: float) -> str:
        record = {"type": "result", "session_id": session, "total_cost_usd": cost}
        return json.dumps(record) + "\n"

    (tmp_path / "output-1.jsonl").write_text(ended("a", 0.02) + ended("b", 0.5))
    (tmp_path / "output-2.jsonl").write_text(ended("a", 0.05))
    assert session_cost(tmp_path, "a") == 0.05
    assert session_cost(tmp_path, "new") == 0.0
    carry_cost(tmp_path, "new", 0.05)
    assert session_cost(tmp_path, "new") == 0.05


def test_a_fork_merges_back_into_its_parent(git_repo: Path, claude) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    ask = AnnotationStore(git_repo).create(kind="change", text="Mark it.", on={})
    fork = dispatch(git_repo, [ask.id], parent=done.id)
    ran = run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)
    assert ran.status == "needs_review", ran.error
    assert "+# forked" in task_patch(git_repo, fork.id)
    assert "+    return a + b" not in task_patch(git_repo, fork.id)

    closed = accept(git_repo, fork.id, mode="parent")

    assert closed.status == "done" and closed.worktree == ""
    assert closed.diff["merged_into"] == done.branch
    parent = TaskStore(git_repo).get(done.id)
    assert parent.status == "needs_review"
    whole = task_patch(git_repo, done.id)
    assert "+    return a + b" in whole and "+# forked" in whole
    assert "# forked" in (Path(parent.worktree) / "calc.py").read_text()


def test_a_change_not_forked_has_no_parent_to_merge_into(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    with pytest.raises(AnnotationError, match="not forked"):
        accept(git_repo, done.id, mode="parent")


def test_only_a_change_with_a_branch_can_be_forked(git_repo: Path, claude) -> None:
    asked, _ = _change(git_repo, claude, kind="question")
    store = AnnotationStore(git_repo)
    ask = store.create(kind="change", text="Go on.", on={})
    with pytest.raises(AnnotationError, match="only a change"):
        dispatch(git_repo, [ask.id], parent=asked.id)


def test_follow_ups_are_refused_when_they_cannot_continue(
    git_repo: Path, claude
) -> None:
    question, _ = _change(git_repo, claude, kind="question")
    with pytest.raises(AnnotationError, match="only a change"):
        start_follow_up(git_repo, question.id, "and?")
    done, _ = _change(git_repo, claude)
    with pytest.raises(AnnotationError, match="hosted|machine"):
        start_follow_up(git_repo, done.id, "and?", shared=True)
    start_follow_up(git_repo, done.id, "and?")
    with pytest.raises(AnnotationError, match="still working"):
        start_follow_up(git_repo, done.id, "and?")
    TaskStore(git_repo).update(done.id, status="needs_review", session="")
    with pytest.raises(AnnotationError, match="no saved agent session"):
        start_follow_up(git_repo, done.id, "and?")


def _request(repo: Path, agent, text: str):
    asked = AnnotationStore(repo).create(
        kind="request", text=text, on={"path": "calc.py"}
    )
    task = dispatch(repo, [asked.id])
    done = run_task(repo, task.id, agent=agent, page_lookup=lambda _id: dict(PAGE))
    return asked, done


def test_a_request_that_changes_code_waits_for_review(git_repo: Path, claude) -> None:
    asked, task = _request(git_repo, claude, "Fix the sign in add")
    assert (task.kind, task.status) == ("change", "needs_review")
    store = AnnotationStore(git_repo)
    assert store.get(asked.id).status == "needs_review"
    assert store.get(task.results[0]).kind == "summary"
    assert Path(task.worktree).is_dir()


def test_a_request_that_asks_is_answered_and_leaves_no_worktree(
    git_repo: Path, claude
) -> None:
    (git_repo / "calc.py").write_text("def add(a, b):\n    return b - a\n")
    asked, task = _request(git_repo, claude, "How does add work?")
    store = AnnotationStore(git_repo)
    assert task.status == "done"
    assert store.get(asked.id).status == "answered"
    assert store.get(task.results[0]).kind == "answer"
    assert (task.worktree, task.branch) == ("", "")
    assert _worktrees(git_repo) == 1
    prompt = _calls()[-1]["prompt"]
    assert "Their message:\nHow does add work?" in prompt
    # The worktree starts from their files as they are, so nothing is told.
    assert "+    return b - a" not in prompt

    # A question on it goes on in the same session and leaves nothing either.
    start_follow_up(git_repo, task.id, "How does add work with strings?")
    task = follow_up(git_repo, task.id, "How does add work with strings?", agent=claude)
    assert (task.status, task.worktree) == ("done", "")
    first, second = _calls()
    assert first["cwd"] == second["cwd"]
    assert "--resume" in second["argv"]

    # And one that asks for a change makes it there.
    start_follow_up(git_repo, task.id, "Now fix it")
    task = follow_up(git_repo, task.id, "Now fix it", agent=claude)
    assert task.status == "needs_review"
    assert store.get(asked.id).status == "needs_review"
    assert Path(task.worktree).is_dir()


def _half_gone(monkeypatch: pytest.MonkeyPatch, then) -> None:
    """Call ``then`` while a task's worktree is being removed: its first file
    is gone and the rest is still there, as for a while in a large project."""

    remove = runner._remove_worktree

    def slowly(repo: Path, worktree: Path, shared: bool = False) -> None:
        if (worktree / "calc.py").exists():
            (worktree / "calc.py").unlink()
            then()
        remove(repo, worktree, shared)

    monkeypatch.setattr(runner, "_remove_worktree", slowly)


@pytest.mark.parametrize("turn", ["first", "follow-up"])
def test_a_worktree_on_its_way_out_is_no_change(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch, turn: str
) -> None:
    """A diff asked for while the worktree of an answered request is removed
    does not show the files that are gone as deleted by the agent."""

    tasks, read = TaskStore(git_repo), []

    def look() -> None:
        (task,) = tasks.list()
        read.append((task.status, review(git_repo, task.id)["hunks"]))

    if turn == "first":
        _half_gone(monkeypatch, look)
    _, task = _request(git_repo, claude, "How does add work?")
    if turn == "follow-up":
        start_follow_up(git_repo, task.id, "How does add work with strings?")
        _half_gone(monkeypatch, look)
        task = follow_up(git_repo, task.id, "How does add work?", agent=claude)

    assert (task.status, task.worktree) == ("done", "")
    assert read == [("running", [])]


def test_a_diff_that_outlasts_its_worktree_is_no_change(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The same for a diff that began before the removal did."""

    asked, going, read = threading.Event(), threading.Event(), threading.Event()
    found, live, only_asked = [], runner._live_patch, runner._only_asked

    def slow_live(repo: Path, task):
        asked.set()
        assert going.wait(60)
        patch = live(repo, task)
        read.set()
        return patch

    def look() -> None:
        (task,) = TaskStore(git_repo).list()
        found.append(review(git_repo, task.id)["hunks"])

    reader = threading.Thread(target=look, daemon=True)

    def ending(store, task) -> bool:  # the last thing before the removal
        reader.start()
        assert asked.wait(60)
        return only_asked(store, task)

    def gone() -> None:
        going.set()
        assert read.wait(60)

    monkeypatch.setattr(runner, "_live_patch", slow_live)
    monkeypatch.setattr(runner, "_only_asked", ending)
    _half_gone(monkeypatch, gone)
    _, task = _request(git_repo, claude, "How does add work?")
    reader.join(60)

    assert (task.status, task.worktree) == ("done", "")
    assert found == [[]]


def test_a_request_stopped_before_any_change_goes_on_in_its_session(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stop, then say something else: the same agent hears it, in the same
    place, instead of a new task that has to read everything again."""

    import codenib.annotations.runner as runner
    from codenib.annotations.agents import STOPPED

    class Stopped(_FixFails):
        def run(self, prompt, **kwargs):
            run = self.agent.run(prompt, **kwargs)
            run.structured, run.error = None, STOPPED
            return run

    monkeypatch.setattr(runner, "_takes_sessions", lambda _: True)
    asked, task = _request(git_repo, Stopped(claude, STOPPED), "How does add work?")
    assert (task.status, task.error) == ("failed", STOPPED)
    assert (task.worktree, _worktrees(git_repo)) == ("", 1)
    assert task.session

    start_follow_up(git_repo, task.id, "Now fix it")
    task = follow_up(git_repo, task.id, "Now fix it", agent=claude)
    assert (task.status, task.error) == ("needs_review", "")
    assert AnnotationStore(git_repo).get(asked.id).status == "needs_review"
    first, second = _calls()
    assert first["cwd"] == second["cwd"]
    assert "--resume" in second["argv"]


def test_a_request_that_failed_by_itself_takes_no_message(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codenib.annotations.runner as runner

    class Fails(_FixFails):
        def run(self, prompt, **kwargs):
            run = self.agent.run(prompt, **kwargs)
            run.structured, run.error = None, self.error
            return run

    monkeypatch.setattr(runner, "_takes_sessions", lambda _: True)
    _, task = _request(git_repo, Fails(claude, "it broke"), "How does add work?")
    assert task.status == "failed"
    with pytest.raises(AnnotationError, match="worktree is gone"):
        start_follow_up(git_repo, task.id, "Try again")


def test_a_change_that_was_merged_goes_on_in_a_new_worktree(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import OUTSIDE_PATCH, TAKEN_FILE, accept

    done, asked = _change(git_repo, claude)
    where = done.worktree
    taken = accept(git_repo, done.id, mode="merge")
    assert (taken.status, taken.worktree) == ("done", "")
    assert not Path(where).exists()
    # The person's own work since then.
    (git_repo / "notes.txt").write_text("mine\n")

    tasks = TaskStore(git_repo)
    # What the change that is done left behind is not the next one's. Its
    # ignored files that did not fit their checkout are kept, apart.
    left = {**taken.diff, "outside_left": "error: .env: does not apply"}
    tasks.update(done.id, trials={"versions": [{"id": "1"}], "now": "1"}, diff=left)
    tasks.update(done.id, change_title="Add add", change_body="It adds.")
    (tasks.run_dir(done.id) / "tune").mkdir()
    (tasks.run_dir(done.id) / OUTSIDE_PATCH).write_text("old")
    start_follow_up(git_repo, done.id, "Check it")
    task = tasks.get(done.id)
    assert task.trials == {} and not (tasks.run_dir(done.id) / "tune").exists()
    assert (task.change_title, task.change_body) == ("", "")
    assert not (tasks.run_dir(done.id) / OUTSIDE_PATCH).exists()
    assert (tasks.run_dir(done.id) / "outside-left-1.patch").read_text() == "old"
    # Its worktree is where its session expects it, with their files as now.
    assert (task.worktree, task.branch) == (where, done.branch)
    assert "a + b" in (Path(where) / "calc.py").read_text()
    assert (Path(where) / "notes.txt").read_text() == "mine\n"
    # The change that is done is no longer the one to review, and its turns
    # ended in commits that are gone: there is none to fork from.
    assert task.diff == {} and task.base != done.base
    assert done.turns and task.turns == []
    merged = taken.diff["merged"]
    (landed,) = task.landed
    assert (landed["commit"], landed["into"]) == (merged, "main")
    assert (landed["base"], landed["agent"]) == (done.base, "claude-code")
    assert (landed["at"], landed["left"]) == (taken.finished, "outside-left-1.patch")

    task = follow_up(git_repo, done.id, "Check it", agent=claude)
    assert task.status == "needs_review", task.error
    first, second = claude.calls()
    assert second["cwd"] == first["cwd"]
    assert second["argv"][second["argv"].index("--resume") + 1] == done.session
    assert "new worktree at the same path" in second["prompt"]
    assert "merged into `main`" in second["prompt"]
    assert not (tasks.run_dir(task.id) / TAKEN_FILE).exists()  # told once
    # Its new change is what this turn made: not what was taken, nor theirs.
    patch = task_patch(git_repo, task.id)
    assert "+# checked" in patch
    assert "+    return a + b" not in patch and "notes.txt" not in patch
    assert AnnotationStore(git_repo).get(asked.id).status == "needs_review"

    # It is taken as the first was, and the thread can go on once more.
    again = accept(git_repo, task.id, mode="merge")
    assert again.status == "done"
    assert "# checked" in (git_repo / "calc.py").read_text()
    start_follow_up(git_repo, task.id, "Once more")
    commits = [m["commit"] for m in tasks.get(task.id).landed]
    assert commits == [merged, again.diff["merged"]]


def test_a_merged_fork_that_only_answered_since_stays_on_the_merge(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    ask = AnnotationStore(git_repo).create(kind="request", text="Mark it.", on={})
    fork = dispatch(git_repo, [ask.id], parent=done.id)
    ran = run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)
    assert ran.status == "needs_review", ran.error
    accept(git_repo, fork.id, mode="merge")
    head = subprocess.run(
        ["git", "-C", str(git_repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()

    # A turn that changes nothing leaves no worktree, and no merge on record
    # but the one in ``landed``.
    for _ in range(2):
        start_follow_up(git_repo, fork.id, "How does add work?")
        assert TaskStore(git_repo).get(fork.id).base == head
        task = follow_up(git_repo, fork.id, "How does add work?", agent=claude)
        assert (task.status, task.worktree, task.diff) == ("done", "", {})


def test_a_message_that_cannot_go_leaves_a_merged_change_as_it_is(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    merged = accept(git_repo, done.id, mode="merge")
    other, _ = _change(git_repo, claude)
    theirs = AnnotationStore(git_repo).create(
        kind="comment", text="Why?", on={"path": "calc.py"}, task=other.id
    )

    with pytest.raises(AnnotationError, match="not a comment on this change"):
        start_follow_up(git_repo, done.id, "Check it", asked=[theirs.id])
    assert TaskStore(git_repo).get(done.id) == merged


def test_a_merged_change_with_a_pull_request_takes_no_message(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    accept(git_repo, done.id, mode="merge")
    # Its branch on the remote still serves the pull request.
    TaskStore(git_repo).update(done.id, pull_request="https://example.invalid/pull/1")

    with pytest.raises(AnnotationError, match="worktree is gone"):
        start_follow_up(git_repo, done.id, "Check it")


def test_a_merged_change_stays_the_agents_that_made_it(
    git_repo: Path, claude, codex
) -> None:
    from codenib.annotations.runner import accept, hand_over

    done, _ = _change(git_repo, claude)
    merged = accept(git_repo, done.id, mode="merge")
    assert merged.diff["merged_by"] == "claude-code"

    # Another agent takes the thread over before it goes on.
    hand_over(git_repo, done.id, "codex")
    start_follow_up(git_repo, done.id, "Check it")
    task = TaskStore(git_repo).get(done.id)
    assert task.agent == "codex"
    assert [m["agent"] for m in task.landed] == ["claude-code"]

    # It is told of the new worktree after what it is told of the work before.
    codex.calls = lambda: json.loads(Path(os.environ["FAKE_CODEX_LOG"]).read_text())
    follow_up(git_repo, done.id, "Check it", agent=codex)
    prompt = codex.calls()[-1]["prompt"]
    assert prompt.index("take this thread over") < prompt.index("new worktree at")


def test_a_thread_is_told_when_the_checkout_left_its_merge(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(git_repo), *args], check=True)

    done, _ = _change(git_repo, claude)
    accept(git_repo, done.id, mode="merge")
    git("checkout", "-q", "-b", "elsewhere", done.base)

    start_follow_up(git_repo, done.id, "Check it")
    follow_up(git_repo, done.id, "Check it", agent=claude)

    # It starts from their files as they are, and is not told otherwise.
    prompt = claude.calls()[-1]["prompt"]
    assert "does not have that change" in prompt
    assert "it has that change" not in prompt


def test_a_change_applied_hunk_by_hunk_takes_no_message(git_repo: Path, claude) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    applied = accept(git_repo, done.id)
    assert (applied.status, applied.worktree) == ("done", "")

    # Its branch still holds the change, with what the person may have left
    # out: it is not replaced by a new one.
    with pytest.raises(AnnotationError, match="worktree is gone"):
        start_follow_up(git_repo, done.id, "Check it")
    assert runner._branch_exists(git_repo, done.branch)


def test_a_command_does_not_use_up_what_a_taken_change_is_told(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    accept(git_repo, done.id, mode="merge")

    # A slash command is the whole prompt, so the note waits for the next turn.
    start_follow_up(git_repo, done.id, "/compact")
    follow_up(git_repo, done.id, "/compact", agent=claude)
    assert claude.calls()[-1]["prompt"] == "/compact"
    start_follow_up(git_repo, done.id, "Check it")
    follow_up(git_repo, done.id, "Check it", agent=claude)
    assert "new worktree at the same path" in claude.calls()[-1]["prompt"]


def test_a_fork_that_was_merged_goes_on_from_the_persons_branch(
    git_repo: Path, claude
) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    ask = AnnotationStore(git_repo).create(kind="change", text="Mark it.", on={})
    fork = dispatch(git_repo, [ask.id], parent=done.id)
    ran = run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)
    assert ran.status == "needs_review", ran.error
    accept(git_repo, fork.id, mode="merge")

    start_follow_up(git_repo, fork.id, "Check it")

    # Not from its parent's branch, which does not have the merge.
    head = subprocess.run(
        ["git", "-C", str(git_repo), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert TaskStore(git_repo).get(fork.id).base == head


def test_a_fork_merged_into_its_parent_takes_no_message(git_repo: Path, claude) -> None:
    from codenib.annotations.runner import accept

    done, _ = _change(git_repo, claude)
    ask = AnnotationStore(git_repo).create(kind="change", text="Mark it.", on={})
    fork = dispatch(git_repo, [ask.id], parent=done.id)
    run_task(git_repo, fork.id, agent=claude, page_lookup=lambda _: PAGE)
    accept(git_repo, fork.id, mode="parent")

    # Its work goes on in the thread it was forked from.
    with pytest.raises(AnnotationError, match="worktree is gone"):
        start_follow_up(git_repo, fork.id, "Check it")


def _calls():
    return json.loads(Path(os.environ["FAKE_CLAUDE_LOG"]).read_text())


def _worktrees(repo: Path) -> int:
    listed = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return len(listed.splitlines())


def test_codex_streams_events_and_resumes_its_thread(git_repo: Path, codex) -> None:
    done, _ = _change(git_repo, codex)

    assert done.status == "needs_review", done.error
    first = codex.calls()[0]["argv"]
    assert first[:2] == ["exec", "--json"] and "--ephemeral" not in first
    assert first[first.index("--sandbox") + 1] == "workspace-write"
    assert done.session == "th-1"
    assert [
        (e["kind"], e.get("path"), e.get("command"), e.get("text"))
        for e in _events(git_repo, done.id)
    ] == [
        ("read", "calc.py", "sed -n 1,40p calc.py", None),
        ("run", None, "pytest -q | tail", None),
        ("out", None, None, None),
        ("edit", "calc.py", None, None),
        ("text", None, None, "I changed add."),
        ("result", None, None, "Made add add."),
    ]

    start_follow_up(git_repo, done.id, "Keep it.")
    follow_up(git_repo, done.id, "Keep it.", agent=codex)

    resumed = codex.calls()[-1]
    argv = resumed["argv"]
    assert argv[:3] == ["exec", "resume", "--json"]
    assert 'sandbox_mode="workspace-write"' in argv
    assert argv[-2:] == ["th-1", "-"]
    assert "--output-schema" not in argv
    assert resumed["cwd"] == done.worktree
    assert resumed["prompt"].startswith("The person you are working for")
    # The last words are the result; they are not repeated as text.
    assert [(e["kind"], e.get("text")) for e in _events(git_repo, done.id)][-3:] == [
        ("edit", None),
        ("text", "I changed add."),
        ("result", "Done."),
    ]


def test_codex_questions_stay_ephemeral(git_repo: Path, codex) -> None:
    done, _ = _change(git_repo, codex, kind="question")

    argv = codex.calls()[0]["argv"]
    assert "--ephemeral" in argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert done.session == ""


def test_event_helpers(tmp_path: Path) -> None:
    root = tmp_path / "wt"
    assert relative_path(f"{root}/src/a.py", [root]) == "src/a.py"
    assert relative_path(f"/private{root}/a.py", [root]) == "a.py"
    assert relative_path("./b.py", [root]) == "b.py"
    assert relative_path("/etc/hosts", [root]) == "/etc/hosts"
    assert command_event("bash -lc 'cat src/a.py'") == {
        "kind": "read",
        "path": "src/a.py",
        "command": "cat src/a.py",
    }
    assert command_event("bash -lc 'head -n 20 a.py'")["path"] == "a.py"
    assert command_event("bash -lc 'cat a.py | wc -l'")["kind"] == "run"
    assert command_event(["rg", "-n", "x"]) == {"kind": "run", "command": "rg -n x"}
    log = EventLog(tmp_path / "events.jsonl")
    first = log.append("you", text="hi")
    second = log.append("edit", path="a.py")
    assert (first["seq"], second["seq"]) == (1, 2)
    assert EventLog(tmp_path / "events.jsonl").append("text", text="x")["seq"] == 3
    assert [e["seq"] for e in log.read(after=1)] == [2, 3]
    with pytest.raises(ValueError):
        log.append("nope")


def test_a_warning_of_codex_is_no_error() -> None:
    from codenib.annotations.events import CodexStream

    item = {"id": "1", "type": "error", "message": "No metadata for this model"}
    said = {"type": "item.completed", "item": item}
    warned = {"type": "item.completed", "item": {**item, "severity": "warning"}}

    assert CodexStream()(said)[0]["kind"] == "error"
    assert CodexStream()(warned) == []


def test_a_session_claude_code_no_longer_has_is_reported() -> None:
    from codenib.annotations.agents import parse_claude_stream

    run = parse_claude_stream(
        '{"type":"system","subtype":"init","session_id":"s"}\n'
        '{"type":"result","subtype":"error_during_execution","is_error":true,'
        '"session_id":"s","errors":["No conversation found with session ID: s"]}\n'
    )

    assert run.error == "No conversation found with session ID: s"
    assert run.structured is None and run.session == "s"


def test_task_steps_are_searched_by_every_word(tmp_path: Path) -> None:
    from codenib.annotations.events import search_logs

    old, new = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    EventLog(old).append("text", text="I renamed the session pool in adapters.py.")
    EventLog(new).append("run", command="pytest tests/test_hooks.py")
    EventLog(new).append("text", text="The Session pool now closes on exit.")

    hits = search_logs({"A": old, "B": new}, "session POOL")
    # Newest task first, each at its first matching step.
    assert [(h["task"], h["seq"]) for h in hits] == [("B", 2), ("A", 1)]
    assert "Session pool" in hits[0]["snippet"]
    assert search_logs({"A": old, "B": new}, "pool hooks") == []
    assert search_logs({"A": old}, "  ") == []


# --- Long changes: the plan, fixing failed tests --------------------------


def _argv_value(argv, flag: str) -> str:
    return argv[argv.index(flag) + 1]


def test_a_change_may_plan_and_hand_work_to_subagents() -> None:
    from codenib.annotations.agents import READ_TOOLS

    agent = ClaudeCode("claude")
    tools = set(
        _argv_value(agent._argv(system="s", schema=None, edit=True), "--tools").split(
            ","
        )
    )
    assert tools >= {"Bash", "Agent", "Edit", "TaskCreate", "TaskUpdate", "TodoWrite"}
    question = agent._argv(system="s", schema=None, edit=False)
    assert _argv_value(question, "--tools") == READ_TOOLS


def test_agent_for_reads_the_timeout_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from codenib.annotations.agents import (
        CHANGE_TIMEOUT_SECONDS,
        DEFAULT_TIMEOUT_SECONDS,
        agent_for,
    )

    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    monkeypatch.delenv("CODENIB_TASK_TIMEOUT_SECONDS", raising=False)
    agent = agent_for("claude-code")
    assert agent.timeout == DEFAULT_TIMEOUT_SECONDS
    assert agent.change_timeout == CHANGE_TIMEOUT_SECONDS > agent.timeout
    assert agent_for("codex").change_timeout == CHANGE_TIMEOUT_SECONDS

    monkeypatch.setenv("CODENIB_TASK_TIMEOUT_SECONDS", "7200")
    assert agent_for("claude-code").change_timeout == 7200.0
    monkeypatch.setenv("CODENIB_TASK_TIMEOUT_SECONDS", "5")
    assert agent_for("claude-code").change_timeout == 60.0


def _failing_then(monkeypatch: pytest.MonkeyPatch, *after: str):
    import codenib.annotations.runner as runner

    results = [
        {
            "command": "pytest",
            "status": "failed",
            "summary": "1 failed, 3 passed",
            "output": "E   AssertionError: assert add(1, 2) == 3",
        },
        *(
            {"command": "pytest", "status": status, "summary": status, "output": ""}
            for status in after
        ),
    ]
    calls = []

    def fake(worktree, repo, run_dir, **_):
        calls.append(Path(worktree))
        return results[min(len(calls), len(results)) - 1]

    monkeypatch.setattr(runner, "run_checks", fake)
    return calls


def test_failing_tests_go_back_to_the_agents_session_once(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = _failing_then(monkeypatch, "passed")
    done, change = _change(git_repo, claude)

    assert done.status == "needs_review", done.error
    first, fix = claude.calls()
    assert _argv_value(fix["argv"], "--resume") == done.session
    assert "--json-schema" not in fix["argv"]
    assert fix["cwd"] == done.worktree
    assert "CodeNib ran `pytest`" in fix["prompt"]
    assert "assert add(1, 2) == 3" in fix["prompt"]
    assert "Never weaken or delete a test" in fix["prompt"]
    assert len(ran) == 2 and done.checks["status"] == "passed"
    assert done.usage["cost_usd"] == 0.02
    assert "+# checked" in task_patch(git_repo, done.id)
    events = _events(git_repo, done.id)
    said = [e.get("text") for e in events if e["kind"] == "text"]
    assert any("1 failed, 3 passed" in (t or "") for t in said)
    assert events[-1] == {**events[-1], "kind": "result", "text": "Added a check."}
    (summary,) = [
        a for a in AnnotationStore(git_repo).list() if a.reply_to == change.id
    ]
    assert summary.text.startswith("Made add add.")
    assert "After CodeNib's test run:** Added a check." in summary.text


def test_tests_still_failing_after_the_fix_round_are_left_for_review(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran = _failing_then(monkeypatch, "failed", "failed")
    done, _ = _change(git_repo, claude)

    assert len(claude.calls()) == 2 and len(ran) == 2
    assert done.status == "needs_review" and done.checks["status"] == "failed"


def test_fix_rounds_can_be_turned_off_and_skip_passing_tests(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_FIX_ROUNDS", "0")
    _failing_then(monkeypatch)
    done, _ = _change(git_repo, claude)
    assert len(claude.calls()) == 1 and done.checks["status"] == "failed"

    monkeypatch.delenv("CODENIB_TASK_FIX_ROUNDS")
    import codenib.annotations.runner as runner

    monkeypatch.setattr(
        runner, "run_checks", lambda *a, **k: {"command": "pytest", "status": "passed"}
    )
    before = len(claude.calls())
    _change(git_repo, claude)
    assert len(claude.calls()) == before + 1


def test_a_follow_up_whose_tests_fail_gets_one_fix_round(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codenib.annotations.runner as runner

    monkeypatch.setattr(runner, "run_checks", lambda *a, **k: {})
    done, _ = _change(git_repo, claude)
    _failing_then(monkeypatch, "passed")
    start_follow_up(git_repo, done.id, "Note it.")
    again = follow_up(git_repo, done.id, "Note it.", agent=claude)

    assert again.status == "needs_review", again.error
    assert len(claude.calls()) == 3
    assert "CodeNib ran `pytest`" in claude.calls()[-1]["prompt"]
    assert again.checks["status"] == "passed"
    assert again.usage["cost_usd"] == 0.03


def test_the_plan_and_subagents_show_in_the_log() -> None:
    from codenib.annotations.events import ClaudeStream

    stream = ClaudeStream()

    def say(*blocks, parent=None):
        record = {
            "type": "assistant",
            "session_id": "s",
            "message": {"content": list(blocks)},
        }
        if parent:
            record["parent_tool_use_id"] = parent
        return stream(record)

    def tool(name, **data):
        return {"type": "tool_use", "id": name, "name": name, "input": data}

    assert say(
        tool("TaskCreate", subject="Record movements", description="..."),
        tool("TaskCreate", subject="Add export"),
    ) == [{"kind": "text", "text": "To do:\n- [ ] Record movements\n- [ ] Add export"}]
    assert say(tool("TaskUpdate", taskId="1", status="in_progress")) == [
        {"kind": "text", "text": "To do:\n- [ ] **Record movements**\n- [ ] Add export"}
    ]
    assert say(tool("TaskUpdate", taskId="1", status="completed"))[0]["text"] == (
        "To do:\n- [x] Record movements\n- [ ] Add export"
    )
    assert say(tool("TaskUpdate", taskId="9", status="completed")) == []
    assert say(
        tool(
            "TodoWrite",
            todos=[
                {"content": "Write tests", "status": "completed"},
                {"content": "Run them", "status": "pending"},
            ],
        )
    ) == [{"kind": "text", "text": "To do:\n- [x] Write tests\n- [ ] Run them"}]
    assert say(tool("Agent", description="Find the CLI tests", prompt="...")) == [
        {"kind": "run", "command": "subagent: Find the CLI tests", "text": "..."}
    ]
    # What the subagent does inside is told only with what commands print.
    assert say(tool("Read", file_path="/x/a.py"), parent="Agent") == []
    assert stream.session == "s"


def test_back_to_back_plan_updates_show_as_the_latest_list(git_repo: Path) -> None:
    from codenib.annotations.runner import _Emitter

    tasks = TaskStore(git_repo)
    task = tasks.create(["x"], "change")
    log = EventLog(tasks.run_dir(task.id) / EVENTS_FILE)
    emit = _Emitter(tasks, task.id, log, [git_repo], "Claude Code")
    emit({"kind": "text", "text": "To do:\n- [ ] a"})
    emit({"kind": "text", "text": "To do:\n- [ ] a\n- [ ] b"})
    emit({"kind": "edit", "path": str(git_repo / "calc.py")})
    emit({"kind": "text", "text": "To do:\n- [x] a\n- [ ] b"})
    emit({"kind": "text", "text": "Now b."})
    emit({"kind": "result", "text": "Done."})
    emit.flush()

    assert [(e["kind"], e.get("text") or e.get("path")) for e in log.read()] == [
        ("text", "To do:\n- [ ] a\n- [ ] b"),
        ("edit", "calc.py"),
        ("text", "To do:\n- [x] a\n- [ ] b"),
        ("text", "Now b."),
        ("result", "Done."),
    ]


def test_a_slash_command_follow_up_gets_no_fix_round(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codenib.annotations.runner as runner

    monkeypatch.setattr(runner, "run_checks", lambda *a, **k: {})
    done, _ = _change(git_repo, claude)
    _failing_then(monkeypatch, "passed")
    monkeypatch.setattr(runner, "_runs_commands", lambda agent: True)
    start_follow_up(git_repo, done.id, "/context")
    again = follow_up(git_repo, done.id, "/context", agent=claude)

    assert len(claude.calls()) == 2
    assert claude.calls()[-1]["prompt"] == "/context"
    assert again.checks["status"] == "failed"


def test_a_question_about_a_change_with_failing_tests_edits_nothing(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codenib.annotations.runner as runner

    monkeypatch.setattr(runner, "run_checks", lambda *a, **k: {})
    done, _ = _change(git_repo, claude)
    before = task_patch(git_repo, done.id)
    _failing_then(monkeypatch, "passed")
    start_follow_up(git_repo, done.id, "How does add work now?")
    again = follow_up(git_repo, done.id, "How does add work now?", agent=claude)

    assert len(claude.calls()) == 2
    assert task_patch(git_repo, done.id) == before
    assert again.checks["status"] == "failed"


class _FixFails:
    """The agent, but the round that fixes failing tests ends with ``error``."""

    def __init__(self, agent, error: str) -> None:
        self.agent, self.error = agent, error
        self.name, self.label = agent.name, agent.label
        self.session_flags = True

    def run(self, prompt, **kwargs):
        run = self.agent.run(prompt, **kwargs)
        if "CodeNib ran `pytest`" in prompt:
            run.error = self.error
        return run


@pytest.mark.parametrize(
    ("error", "test_runs"), [("stopped by you", 1), ("the agent ran too long", 2)]
)
def test_a_fix_round_that_fails_is_reported(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch, error: str, test_runs: int
) -> None:
    import codenib.annotations.runner as runner

    agent = _FixFails(claude, error)
    monkeypatch.setattr(runner, "_takes_sessions", lambda _: True)
    ran = _failing_then(monkeypatch, "failed", "failed", "failed")
    done, _ = _change(git_repo, agent)
    assert (done.status, done.error, len(ran)) == ("needs_review", error, test_runs)

    del ran[:]
    start_follow_up(git_repo, done.id, "Note it.")
    again = follow_up(git_repo, done.id, "Note it.", agent=agent)
    assert (again.status, again.error) == ("needs_review", error)
    assert len(ran) == test_runs


def test_a_plans_failing_tests_go_to_the_agent_that_may_edit(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    import codenib.annotations.runner as runner
    from codenib.annotations.agents import AgentRun
    from codenib.annotations.prompt import GO_AHEAD

    class Planner(_FixFails):
        def run(self, prompt, **kwargs):
            assert "while your plan waits" in prompt, "a planning agent only reads"
            return AgentRun(None, text=GO_AHEAD, session=kwargs["session"])

    monkeypatch.setattr(runner, "run_checks", lambda *a, **k: {})
    monkeypatch.setattr(runner, "_takes_sessions", lambda _: True)
    done, _ = _change(git_repo, claude)
    TaskStore(git_repo).update(done.id, mode="plan", approved=False)
    _failing_then(monkeypatch, "passed")
    start_follow_up(git_repo, done.id, "Go ahead.")
    again = follow_up(
        git_repo,
        done.id,
        "Go ahead.",
        agent=Planner(claude, ""),
        worker=lambda _: claude,
    )

    assert again.status == "needs_review" and not again.error
    assert again.approved and again.checks["status"] == "passed"
    assert "CodeNib ran `pytest`" in claude.calls()[-1]["prompt"]


def test_a_resumed_session_keeps_its_to_do_list(tmp_path: Path) -> None:
    from codenib.annotations.agents import _recall_plan
    from codenib.annotations.events import ClaudeStream

    def update(session: str, name: str, **data) -> dict:
        block = {"type": "tool_use", "id": "1", "name": name, "input": data}
        message = {"content": [block]}
        return {"type": "assistant", "session_id": session, "message": message}

    (tmp_path / "output-1.jsonl").write_text(
        "\n".join(
            json.dumps(record)
            for record in (
                update("s", "TaskCreate", subject="Record movements"),
                update("other", "TaskCreate", subject="Not this session's"),
                update("s", "TaskCreate", subject="Add export"),
            )
        )
    )
    stream = ClaudeStream()
    # Run 2 printed nothing that was kept; this is run 3.
    _recall_plan(stream, tmp_path, "s", 3)

    (event,) = stream(update("s", "TaskUpdate", taskId="2", status="completed"))
    assert event["text"] == "To do:\n- [ ] Record movements\n- [x] Add export"
    (event,) = stream(update("s", "TaskCreate", subject="Document it"))
    assert event["text"].endswith("- [x] Add export\n- [ ] Document it")


def test_words_show_while_they_are_written(git_repo: Path) -> None:
    from codenib.annotations.events import ClaudeStream, saying
    from codenib.annotations.runner import _Emitter

    note = AnnotationStore(git_repo).create(kind="change", text="x", on={})
    task = dispatch(git_repo, [note.id])
    log = EventLog(TaskStore(git_repo).run_dir(task.id) / EVENTS_FILE)
    emit = _Emitter(TaskStore(git_repo), task.id, log, [git_repo], "Claude Code")
    stream = ClaudeStream()

    def hear(record) -> None:
        for event in stream(record):
            emit(event)

    def delta(text: str, **more) -> None:
        part = {"type": "text_delta", "text": text}
        event = {"type": "content_block_delta", "delta": part}
        hear({"type": "stream_event", "event": event, **more})

    hear({"type": "stream_event", "event": {"type": "content_block_start"}})
    delta("Look")
    delta("ing.")
    delta("A subagent's.", parent_tool_use_id="t1")
    assert saying(task.id) == "Looking."
    assert log.read() == []
    # Whole now, but held back; it must not vanish from the screen meanwhile.
    said = {"content": [{"type": "text", "text": "Looking."}]}
    hear({"type": "assistant", "message": said})
    assert saying(task.id) == "Looking."
    emit({"kind": "result", "text": "Looking."})
    assert saying(task.id) == ""
    assert [e["kind"] for e in log.read()] == ["result"]


def test_an_edit_an_agent_only_names_shows_what_it_did(git_repo: Path) -> None:
    """Codex says which file it edited, not how: each edit is read off it."""

    tasks = TaskStore(git_repo)
    log = EventLog(git_repo.parent / "events.jsonl")
    task = tasks.create([], "change")
    emit = _Emitter(tasks, task.id, log, (git_repo,), "Codex")
    emit.tree = "HEAD"
    path = git_repo / "calc.py"
    path.write_text(path.read_text() + "# one\n")
    emit({"kind": "edit", "path": str(path)})
    path.write_text(path.read_text() + "# two\n")
    emit({"kind": "edit", "path": str(path)})
    path.unlink()
    emit({"kind": "edit", "path": str(path)})
    first, second, last = [e["diff"].splitlines() for e in log.read()]
    assert [line for line in first if line[0] in "+-"] == ["+# one"]
    assert [line for line in second if line[0] in "+-"] == ["+# two"]
    assert first[0].startswith("@@ ") and last[-1] == "-# two"


def test_a_command_leaves_out_going_to_where_it_is(tmp_path):
    from codenib.annotations.events import relativize

    work, other = tmp_path / "work", tmp_path / "other"

    def said(command):
        return relativize({"command": command}, (work, other))["command"]

    assert said(f"cd {work}; pytest -q") == "pytest -q"
    assert said('cd "%s" && ls %s/src' % (work, work)) == "ls src"
    assert said(f"cd {other}; git log") == f"cd {other}; git log"
    assert said(f"cd {work}") == f"cd {work}"


# --- Idle threads ------------------------------------------------------------


def git(repo: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@t"]
    done = subprocess.run(
        ["git", "-C", str(repo), *who, *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _ignoring(repo: Path) -> None:
    (repo / ".gitignore").write_text(".codenib/\n.env\nnode_modules/\nbuild/\n*.bin\n")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore")
    (repo / ".env").write_text("KEY=1\n")
    (repo / "node_modules").mkdir()
    (repo / "node_modules" / "left.js").write_text("1\n")


def test_an_idle_thread_gives_its_folder_back_and_goes_on(
    git_repo: Path, claude
) -> None:
    _ignoring(git_repo)
    done, _ = _change(git_repo, claude)
    worktree = Path(done.worktree)
    (worktree / "build").mkdir()
    (worktree / "build" / "out.o").write_text("made")
    tip = git(worktree, "rev-parse", "HEAD")
    patch = task_patch(git_repo, done.id)

    assert parking.park_idle(git_repo) == []  # it was just at work
    TaskStore(git_repo).update(done.id, finished="2026-01-01T00:00:00Z")
    assert parking.park_idle(git_repo) == [done.id]
    parked = TaskStore(git_repo).get(done.id)
    assert parked.parked and parked.status == "needs_review"
    assert not worktree.exists() and not list(worktree.parent.glob(".parked-*"))
    assert task_patch(git_repo, done.id) == patch

    start_follow_up(git_repo, done.id, "Also note that it was checked.")
    again = follow_up(git_repo, done.id, "Also note.", agent=claude)

    assert again.status == "needs_review", again.error
    assert again.worktree == str(worktree) and not again.parked
    call = claude.calls()[-1]
    assert call["cwd"] == str(worktree) and "`build`" in call["prompt"]
    assert "node_modules" not in call["prompt"].split("\n\n")[0]
    assert (worktree / ".env").read_text() == "KEY=1\n"
    assert (worktree / "node_modules" / "left.js").is_file()
    after = task_patch(git_repo, done.id)
    assert "+    return a + b" in after and "+# checked" in after
    # Still one commit on the base, as if the folder had never gone.
    assert git(worktree, "rev-parse", "HEAD~1") == done.base != tip
    assert parking.park_idle(git_repo) == []


@pytest.mark.parametrize(
    "name, text",
    [
        ("calc.py", "edited by hand"),
        ("new.txt", "not added"),
        ("data.bin", "ignored, and nowhere else"),
        (".env", "KEY=another"),
    ],
)
def test_a_folder_with_something_of_its_own_stays(
    git_repo: Path, claude, name: str, text: str
) -> None:
    _ignoring(git_repo)
    done, _ = _change(git_repo, claude)
    (Path(done.worktree) / name).write_text(text)

    assert not parking.park(git_repo, done.id)
    assert (Path(done.worktree) / name).read_text() == text


def test_an_edit_git_was_told_to_overlook_stays(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude)
    worktree = Path(done.worktree)
    git(worktree, "update-index", "--skip-worktree", "README.md")
    (worktree / "README.md").write_text("mine only\n")

    assert not parking.park(git_repo, done.id)


def test_a_worktree_the_person_locked_stays(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude)
    git(git_repo, "worktree", "lock", done.worktree)

    assert not parking.park(git_repo, done.id)


def test_a_page_is_served_as_long_as_its_worktree_is_there(
    git_repo: Path, claude
) -> None:
    done, _ = _change(git_repo, claude)
    worktree = Path(done.worktree)
    previews.start(git_repo, worktree, "sleep 60")
    try:
        assert not parking.park(git_repo, done.id)  # it is being looked at
        assert previews.serves(worktree)
        runner.reject(git_repo, done.id)
        assert not worktree.exists() and not previews.serves(worktree)
    finally:
        previews.stop_all()


def test_a_large_file_that_was_brought_along_is_not_read(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    _ignoring(git_repo)
    (git_repo / "data.bin").write_bytes(b"0" * 100_000)
    done, _ = _change(git_repo, claude)

    def read(*args, **kwargs):
        raise AssertionError("read a file that nobody wrote to")

    monkeypatch.setattr(parking.filecmp, "cmp", read)
    monkeypatch.setattr(parking.workspace, "_hash", read)
    assert not parking._own_files(
        Path(done.worktree), git_repo, TaskStore(git_repo).run_dir(done.id)
    )


@pytest.mark.parametrize("when", ["before", "while"])
def test_a_project_that_was_renamed_wakes_its_threads(
    git_repo: Path, claude, when: str
) -> None:
    """The folder of new worktrees is named after the origin, which a project
    often gets later."""

    done, _ = _change(git_repo, claude)
    origin = ("remote", "add", "origin", "https://github.com/me/calc.git")
    if when == "before":
        git(git_repo, *origin)
    assert parking.park(git_repo, done.id)
    if when == "while":
        git(git_repo, *origin)

    woken = parking.wake(git_repo, done.id)
    assert woken.worktree == done.worktree and not woken.parked
    assert (Path(done.worktree) / "calc.py").is_file()


def test_a_folder_that_was_half_made_is_made_whole(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Else its next turn would commit that every missing file was deleted."""

    done, _ = _change(git_repo, claude)
    calc = Path(done.worktree) / "calc.py"
    text = calc.read_text()
    assert parking.park(git_repo, done.id)

    def full(checkout, worktree, run_dir):
        calc.unlink()
        raise OSError("No space left on device")

    with monkeypatch.context() as patched:
        patched.setattr(parking.workspace, "carry", full)
        with pytest.raises(AnnotationError, match="No space left"):
            parking.wake(git_repo, done.id)

    assert TaskStore(git_repo).get(done.id).parked
    assert not parking.wake(git_repo, done.id).parked
    assert calc.read_text() == text


def test_a_request_joins_a_change_that_is_put_away(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude)
    assert parking.park(git_repo, done.id)
    more = AnnotationStore(git_repo).create(
        kind="change", text="This too.", on={"page": "math"}
    )

    joined = runner.route_change(git_repo, more.id)
    assert joined is not None and joined.id == done.id


def test_a_thread_somebody_uses_is_not_put_away(
    git_repo: Path, claude, monkeypatch: pytest.MonkeyPatch
) -> None:
    done, _ = _change(git_repo, claude)
    TaskStore(git_repo).update(done.id, finished="2026-01-01T00:00:00Z")
    seen = []

    def checks(worktree, *args, **kwargs):
        seen.append((parking.park_idle(git_repo), Path(worktree).is_dir()))
        return {"status": "passed"}

    monkeypatch.setattr(runner, "run_checks", checks)
    runner.check_again(git_repo, done.id)
    assert seen == [([], True)]


def test_a_running_thread_is_not_put_away(git_repo: Path, claude) -> None:
    done, _ = _change(git_repo, claude)
    TaskStore(git_repo).update(done.id, status="running")
    assert not parking.park(git_repo, done.id)


def test_a_parked_change_on_open_edits_keeps_its_start(git_repo: Path, claude) -> None:
    (git_repo / "notes.txt").write_text("not committed\n")
    done, _ = _change(git_repo, claude)
    assert parking.park(git_repo, done.id)

    woken = parking.wake(git_repo, done.id)

    assert woken.base == done.base and (Path(done.worktree) / "notes.txt").is_file()
    assert git(Path(done.worktree), "status", "--porcelain") == ""
    assert parking.wake(git_repo, done.id) == woken
