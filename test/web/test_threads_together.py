# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Threads that write to each other, fork into other agents, and merge back.

The agents are stand-ins that run the shell line in what they are asked.
"""

from __future__ import annotations

import json
import shlex
import subprocess
import sys
import textwrap
import threading
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.annotations import (
    TaskStore,
    letters,
    parking,
    runner,
    sharing,
    workspace,
)
from codenib.annotations.agents import STOPPED
from codenib.annotations.events import EVENTS_FILE, EventLog
from codenib.web import annotations as routes
from codenib.web import app as web_app

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX shell")

AGENT = textwrap.dedent(
    """
    import json, os, re, subprocess, sys, uuid
    argv = sys.argv[1:]
    if argv[0] == "app-server":
        sys.exit("unrecognized subcommand")  # as an older Codex does
    codex = argv[0] == "exec"
    def emit(**record):
        print(json.dumps(record), flush=True)
    def read(line):
        return json.loads(line)["message"]["content"][0]["text"]
    live = "--input-format" in argv
    prompt = read(sys.stdin.readline()) if live else sys.stdin.read()
    with open(os.environ["AGENT_LOG"], "a") as log:
        log.write(json.dumps({"cwd": os.getcwd(), "codex": codex, "prompt": prompt}))
        log.write(chr(10))
    asked = prompt.split("## Annotation")[-1]
    if "You take over a thread" in asked:  # not what was said there
        asked = asked.split("\\n\\n---\\n\\n", 1)[1]
    if asked.startswith("Message from another thread"):  # not that one's title
        asked = asked.split("):", 1)[1]
    if "The person now says:" in asked:
        asked = asked.split("The person now says:", 1)[1]
    lines = re.findall(r"RUN: (.*)", asked)
    if lines:
        subprocess.run(["bash", "-c", lines[0]], check=False)
    if codex:
        kept = [a for a in argv if a.startswith("th-")]
        emit(type="thread.started", thread_id=(kept or ["th-" + uuid.uuid4().hex])[0])
        emit(type="item.completed", item={"id": "m", "type": "agent_message",
             "text": "Codex is done."})
        emit(type="turn.completed", usage={"input_tokens": 1, "output_tokens": 1})
        ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
        out = argv[argv.index("--output-last-message") + 1]
        said = "Codex is done."
        if "--output-schema" in argv:
            said = json.dumps({"results": [{"annotation": i, "answer": said,
                               "files": None} for i in ids]})
        open(out, "w").write(said)
        sys.exit()
    flag = "--resume" if "--resume" in argv else "--session-id"
    session = argv[argv.index(flag) + 1]
    emit(type="system", subtype="init", session_id=session, uuid=str(uuid.uuid4()))
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    made = {"results": [{"annotation": i, "answer": "Claude is done."} for i in ids]}
    end = {"type": "result", "subtype": "success", "is_error": False,
           "result": "Claude is done.", "session_id": session,
           "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0.01}
    if "--json-schema" in argv:
        end["structured_output"] = made
    emit(uuid=str(uuid.uuid4()), **end)
    """
)


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> "Shop":
    script = tmp_path / "agent.py"
    script.write_text(AGENT)
    launcher = tmp_path / "agent"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    for name, value in {
        "CODENIB_HOME": tmp_path / "state",
        "CODENIB_TASK_WORKTREES": tmp_path / "worktrees",
        "CODENIB_CLAUDE_EXECUTABLE": launcher,
        "CODENIB_CODEX_EXECUTABLE": launcher,
        "AGENT_LOG": tmp_path / "log",
        "CODENIB_TASK_TESTS": "off",
        routes.TOKEN_ENV: "secret",
    }.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    repo = tmp_path / "shop"
    repo.mkdir()
    _bash(repo, "git init -q; printf 'one\\ntwo\\nthree\\n' > list.txt; git add .;")
    _bash(repo, "git -c user.name=t -c user.email=t@t commit -qm init")
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (tmp_path / repo_id, "t/shop"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [],
        ),
    )
    return Shop(repo, tmp_path / "log")


def _bash(where: Path, line: str) -> str:
    done = subprocess.run(
        ["bash", "-c", line], cwd=where, capture_output=True, text=True, check=True
    )
    return done.stdout


class Shop:
    def __init__(self, repo: Path, log: Path):
        self.repo, self.log, self.name = repo, log, repo.name
        self.http = TestClient(
            web_app.app,
            base_url="http://127.0.0.1:8000",
            headers={"X-CodeNib-Session": "secret"},
        )

    def post(self, path: str, body: dict) -> dict:
        got = self.http.post(f"/api/repos/{self.name}{path}", json=body)
        assert got.status_code < 300, got.text
        return got.json()

    def start(self, text: str, **how) -> str:
        kind = "change" if how.get("parent") else "request"
        note = self.post("/annotations", {"kind": kind, "text": text})
        how = {"agent": "claude-code", "separate": True, **how}
        return self.post("/tasks", {"annotations": [note["id"]], **how})["id"]

    def task(self, task_id: str):
        return TaskStore(self.repo).get(task_id)

    def rest(self, *ids: str) -> None:
        """Until these rest, and no message sets one going again."""

        end, still = time.time() + 60, 0
        while still < 8:
            assert time.time() < end, [self.task(i) for i in ids]
            busy = any(self.task(i).status in ("queued", "running") for i in ids)
            with routes._running_lock:
                busy = busy or any(i in routes._running for i in ids)
            # What follows a turn, such as a merge, is done by its own thread.
            at_work = {thread.name for thread in threading.enumerate()}
            busy = busy or any(f"codenib-task-{i}" in at_work for i in ids)
            still = 0 if busy else still + 1
            time.sleep(0.05)

    def turns(self, task_id: str) -> list:
        where = str(runner.task_worktree(self.repo, task_id))
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [c for c in calls if c["cwd"] == where]

    def events(self, task_id: str, *kinds: str) -> list:
        found = EventLog(TaskStore(self.repo).run_dir(task_id) / EVENTS_FILE).read()
        return [e for e in found if e["kind"] in kinds]


def _write(to: str, text: str) -> str:
    return f"mkdir -p .codenib/send; echo {shlex.quote(text)} > .codenib/send/{to}.md"


@pytest.mark.parametrize("agent", ["claude-code", "codex"])
def test_a_message_carries_on_a_resting_thread(shop: Shop, agent: str) -> None:
    other = shop.start("Add four. RUN: echo four >> list.txt", agent=agent)
    shop.rest(other)
    me = shop.start(f"Ask. RUN: {_write(letters.short(other), 'What did you add?')}")
    shop.rest(me, other)

    (sent,) = shop.events(me, "sent")
    assert sent["thread"] == other and "output" not in sent
    (heard,) = shop.events(other, "letter")
    assert heard["text"] == "What did you add?" and heard["thread"] == me
    assert len(shop.turns(other)) == 2
    told = shop.turns(other)[1]["prompt"]
    assert "What did you add?" in told and letters.short(me) in told
    assert "not from the person" in told
    # The message is not part of its change, nor a thing it did.
    assert [f["path"] for f in shop.task(other).diff["files"]] == ["list.txt"]
    assert letters.waiting(shop.repo, other) == []


def test_a_fork_is_told_which_thread_it_is(shop: Shop) -> None:
    """With its parent's conversation, it took itself for its parent."""

    parent = shop.start("Add four. RUN: echo four >> list.txt")
    shop.rest(parent)
    fork = shop.start("Add five. RUN: echo five >> list.txt", parent=parent)
    shop.rest(fork)
    told = shop.turns(fork)[0]["prompt"]
    assert f"You are the thread `{letters.short(fork)}`" in told
    note = runner._fork_note(shop.repo, parent, None, shop.repo)
    assert f"no longer the thread `{letters.short(parent)}`" in note


def test_an_answer_reopens_a_thread_that_changed_nothing(shop: Shop) -> None:
    other = shop.start("Add four. RUN: echo four >> list.txt")
    shop.rest(other)
    answer = "RUN: mkdir -p .codenib/send; echo four > .codenib/send/ME.md"
    me = shop.start("Only wait. RUN: true")
    shop.rest(me)
    assert shop.task(me).status == "done" and not shop.task(me).worktree
    line = answer.replace("ME", letters.short(me)).replace("RUN: ", "")
    shop.post(f"/tasks/{other}/messages", {"text": f"Tell it. RUN: {line}"})
    shop.rest(me, other)

    assert [e["text"] for e in shop.events(me, "letter")] == ["four"]
    assert len(shop.turns(me)) == 2


def _for_ever(shop: Shop) -> tuple:
    """Two threads that write to each other as long as they may."""

    a = shop.start("Add a. RUN: echo a >> list.txt")
    b = shop.start("Add b. RUN: echo b >> list.txt")
    shop.rest(a, b)
    # Each message makes the reader send the same line back, for ever.
    line = (
        "mkdir -p .codenib/send; d=$(basename $PWD); "
        f"case $d in {a.lower()}) t={letters.short(b)};; *) t={letters.short(a)};; esac; "
        "printf 'RUN: %s' \"$(cat ../../../loop)\" > .codenib/send/$t.md"
    )
    (runner.task_worktree(shop.repo, a).parents[2] / "loop").write_text(line)
    shop.post(f"/tasks/{a}/messages", {"text": f"Go. RUN: {line}"})
    shop.rest(a, b)
    return a, b, line


def _told(shop: Shop, *ids: str) -> list:
    return [e for i in ids for e in shop.events(i, "letter") if not e.get("output")]


def test_two_threads_do_not_write_to_each_other_for_ever(shop: Shop) -> None:
    a, b, _line = _for_ever(shop)

    heard = shop.events(a, "letter") + shop.events(b, "letter")
    assert len(_told(shop, a, b)) == letters.MAX_HOPS
    # Whichever log could say it says that the last one waits for the person.
    held = [e["output"] for e in heard if e.get("output")]
    held += [
        e["output"] for t in (a, b) for e in shop.events(t, "sent") if e.get("output")
    ]
    assert len(held) == 1 and "waits for you" in held[0]


@pytest.mark.parametrize("reader_first", [True, False])
def test_a_held_message_is_told_of_once(
    shop: Shop, monkeypatch: pytest.MonkeyPatch, reader_first: bool
) -> None:
    """It can be sent just as its reader's turn ends: both find it held."""

    a = shop.start("Add a. RUN: echo a >> list.txt")
    b = shop.start("Add b. RUN: echo b >> list.txt")
    shop.rest(a, b)
    letters._write(TaskStore(shop.repo), a, {"hops": letters.MAX_HOPS, "waiting": []})
    if reader_first:
        deliver = letters.deliver

        def as_its_turn_ends(repo: Path, task: str, letter: letters.Letter) -> str:
            said = deliver(repo, task, letter)
            letters.turn_over(repo, task)
            return said

        monkeypatch.setattr(letters, "deliver", as_its_turn_ends)
    sent = letters.post(shop.repo, a, letters.short(b), "Hi")
    letters.turn_over(shop.repo, b)

    told = [e["output"] for e in [sent, *shop.events(b, "letter")] if e.get("output")]
    assert len(told) == 1 and told[0].startswith(letters.HELD)
    assert ("output" in sent) is not reader_first


def test_a_message_held_from_another_machine_is_told_of_here(shop: Shop) -> None:
    task = shop.start("Add a. RUN: echo a >> list.txt")
    shop.rest(task)
    letter = {
        "id": str(uuid.uuid4()),
        "to": task,
        "sender": "box--abcdef",
        "title": "“Theirs” on box",
        "text": "Hi",
        "hops": letters.MAX_HOPS + 1,
    }
    for _ in range(2):  # brought twice, as after a lost connection
        assert shop.post("/letters", letter)["held"].startswith(letters.HELD)

    (told,) = shop.events(task, "letter")
    assert told["text"] == "Hi" and told["output"].startswith(letters.HELD)


@pytest.mark.parametrize("to_the_one_that_waits", [True, False])
def test_the_persons_word_lets_two_threads_go_on(
    shop: Shop, to_the_one_that_waits: bool
) -> None:
    a, b, line = _for_ever(shop)
    held, other = (b, a) if letters.waiting(shop.repo, b) else (a, b)
    before = len(_told(shop, a, b))
    to = held if to_the_one_that_waits else other
    shop.post(f"/tasks/{to}/messages", {"text": f"Go on. RUN: {line}"})
    shop.rest(a, b)

    assert len(_told(shop, a, b)) - before >= letters.MAX_HOPS


def test_the_limit_holds_for_threads_that_both_work(
    shop: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.annotations import live_input

    task = shop.start("Add a. RUN: sleep 2")
    said = []

    class Talk:
        def say(self, ident: str, *_words, **_event) -> bool:
            return bool(said.append(ident)) or True

    monkeypatch.setattr(live_input, "talk_in", lambda _where: Talk())
    while not shop.task(task).worktree:
        time.sleep(0.05)
    for ident, hops in {"last": letters.MAX_HOPS, "over": letters.MAX_HOPS + 1}.items():
        letter = letters.Letter(ident, "", "zzzzzz", "another", "Hi", hops=hops)
        letters.deliver(shop.repo, task, letter)
    assert set(said) == {"last"}
    assert len(letters.waiting(shop.repo, task)) == 2
    # Their word to it while it works counts, too.
    letters.person_spoke(shop.repo, task)
    letters.hand_over(shop.repo, task)
    assert set(said) == {"last", "over"}
    shop.rest(task)


def test_a_stopped_thread_is_not_woken(shop: Shop) -> None:
    other = shop.start("Add four. RUN: echo four >> list.txt")
    shop.rest(other)
    TaskStore(shop.repo).update(other, error=STOPPED)
    me = shop.start(f"Ask. RUN: {_write(letters.short(other), 'Hello?')}")
    shop.rest(me, other)

    assert "you stopped" in shop.events(me, "sent")[0]["output"]
    assert len(shop.turns(other)) == 1
    # The person carries it on, and it hears the message with their words.
    shop.post(f"/tasks/{other}/messages", {"text": "Go on. RUN: true"})
    shop.rest(other)
    said = shop.turns(other)[1]["prompt"]
    assert "Go on." in said and "Hello?" in said


def test_a_message_to_nobody_is_said_to_be_one(shop: Shop) -> None:
    me = shop.start(f"Ask. RUN: {_write('zzzzzz', 'Anyone?')}")
    shop.rest(me)
    assert "no thread zzzzzz" in shop.events(me, "sent")[0]["output"]


def test_another_kind_of_agent_takes_over_with_the_conversation(shop: Shop) -> None:
    first = shop.start("Prices are in cents. RUN: echo four >> list.txt")
    shop.rest(first)
    shop.post(f"/tasks/{first}/messages", {"text": "Use euros. RUN: true"})
    shop.rest(first)
    forks = [
        shop.start(f"Go on. RUN: echo {name} > {name}.txt", parent=first, agent=agent)
        for name, agent in (("x", "codex"), ("y", "codex"), ("z", "claude-code"))
    ]
    shop.rest(*forks)

    told = shop.turns(forks[0])[0]["prompt"]
    assert shop.turns(forks[0])[0]["codex"]
    assert told.index("Prices are in cents.") < told.index("Use euros.")
    assert "Claude is done." in told and told.index("Use euros.") < told.index("Go on.")
    # They know each other, and all merge back, one after the other.
    assert letters.short(first) in told and "you were forked from" in told
    for fork in forks:
        shop.post(f"/tasks/{fork}/accept", {"mode": "parent"})
    into = Path(shop.task(first).worktree)
    assert {"x.txt", "y.txt", "z.txt"} <= {p.name for p in into.iterdir()}
    assert [shop.task(f).status for f in forks] == ["done"] * 3
    # The parent's agent hears of it with its next message, at no turn's cost.
    assert len(shop.turns(first)) == 2
    shop.post(f"/tasks/{first}/messages", {"text": "Look. RUN: true"})
    shop.rest(first)
    assert shop.turns(first)[2]["prompt"].count("merged into your worktree") == 3


def _hand(shop: Shop, thread: str, agent: str, text: str) -> str:
    """Another agent goes on with the thread; what it was told."""

    shop.post(f"/tasks/{thread}/settings", {"agent": agent})
    shop.post(f"/tasks/{thread}/messages", {"text": text})
    shop.rest(thread)
    return shop.turns(thread)[-1]["prompt"]


def test_agents_take_turns_in_one_thread_and_hear_only_what_they_missed(
    shop: Shop,
) -> None:
    one = shop.start("Prices are in cents. RUN: echo four >> list.txt")
    shop.rest(one)
    claude = shop.task(one).session

    told = _hand(shop, one, "codex", "Use euros. RUN: echo five >> list.txt")
    assert shop.turns(one)[-1]["codex"]
    assert "You are Codex, and take this thread over" in told
    assert told.index("Prices are in cents.") < told.index("The person now says:")
    # What it is asked now is said once, not also as something said before.
    assert told.count("Use euros.") == 1
    task = shop.task(one)
    codex = task.session
    assert codex.startswith("th-") and task.others["claude-code"]["session"] == claude
    # The same files: nothing was forked or merged.
    assert (Path(task.worktree) / "list.txt").read_text().endswith("four\nfive\n")

    shop.post(f"/tasks/{one}/messages", {"text": "Round them. RUN: true"})
    shop.rest(one)
    assert "take this thread over" not in shop.turns(one)[-1]["prompt"]

    told = _hand(shop, one, "claude-code", "Now the docs. RUN: true")
    assert shop.task(one).session == claude  # it goes on in its own session
    assert "Use euros." in told and "Round them." in told
    assert "Prices are in cents." not in told  # that one it heard itself
    told = _hand(shop, one, "codex", "Check it. RUN: true")
    assert shop.task(one).session == codex
    assert "Now the docs." in told and "Round them." not in told
    marks = EventLog(TaskStore(shop.repo).run_dir(one) / EVENTS_FILE).read()
    names = [e["text"] for e in marks if e["kind"] == "agent"]
    assert names == ["Codex", "Claude Code", "Codex"]


def test_choosing_another_agent_and_back_changes_nothing(shop: Shop) -> None:
    one = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(one)
    chosen = {"mode": "manual", "model": "haiku", "effort": "low"}
    shop.post(f"/tasks/{one}/settings", chosen)
    before = shop.task(one)
    shop.post(f"/tasks/{one}/settings", {"agent": "codex"})
    assert not shop.task(one).mode and not shop.task(one).model
    shop.post(f"/tasks/{one}/settings", {"agent": "claude-code"})
    after = shop.task(one)
    assert after.session == before.session and after.agent == "claude-code"
    assert {name: getattr(after, name) for name in chosen} == chosen
    shop.post(f"/tasks/{one}/messages", {"text": "Go on. RUN: true"})
    shop.rest(one)
    assert "went on with this thread" not in shop.turns(one)[-1]["prompt"]


def _conflict(shop: Shop, settle: str, parked: bool = False) -> tuple:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    fork = shop.start("Mine. RUN: sed -i.b s/two/fork/ list.txt; rm *.b", parent=first)
    shop.rest(fork)
    line = "sed -i.b s/two/parent/ list.txt; rm *.b"
    shop.post(f"/tasks/{first}/messages", {"text": f"Yours. RUN: {line}"})
    shop.rest(first)
    # Asked to settle the conflict, the stand-in runs this line.
    script = Path(shop.log).with_name("agent.py")
    source = script.read_text().replace(
        "if lines:",
        f"if 'forked from, “' in prompt:\n    lines = [{settle!r}]\nif lines:",
    )
    script.write_text(source)
    if parked:
        assert parking.park(shop.repo, fork) and parking.park(shop.repo, first)
    shop.post(f"/tasks/{fork}/accept", {"mode": "parent"})
    shop.rest(fork, first)
    return first, fork


@pytest.mark.parametrize("parked", [False, True])
def test_a_forks_agent_settles_a_conflict_and_it_is_merged(
    shop: Shop, parked: bool
) -> None:
    settle = "printf 'one\\nboth\\nthree\\nfour\\n' > list.txt"
    first, fork = _conflict(shop, settle, parked)

    assert shop.task(fork).status == "done" and shop.task(fork).joining == ""
    into = Path(shop.task(first).worktree)
    assert (into / "list.txt").read_text() == "one\nboth\nthree\nfour\n"
    assert _bash(into, "git status --porcelain") == ""
    assert not runner.task_worktree(shop.repo, fork).exists()


def test_a_thread_that_was_put_away_is_shown_whole(shop: Shop) -> None:
    (shop.repo / "README.md").write_text("# Shop\n\nSee [old](old.txt).\n")
    (shop.repo / "old.txt").write_text("x\n")
    _bash(shop.repo, "git add .; git -c user.name=t -c user.email=t@t commit -qm m")
    first = shop.start("Do. RUN: rm old.txt")
    shop.rest(first)

    def shown() -> list:
        of = f"/api/repos/{shop.name}/tasks/{first}"
        asked = (f"{of}/docs", f"{of}/reach", f"{of}/file?path=list.txt")
        return [shop.http.get(path).json() for path in asked]

    before = shown()
    assert before[0]["docs"]
    assert parking.park(shop.repo, first)
    assert shown() == before
    # And who looks at it keeps it.
    TaskStore(shop.repo).update(first, finished="2026-01-01T00:00:00Z", opened="")
    shown()
    assert parking.park_idle(shop.repo) == []


def _both_went_on(parent: Shop, first: str, side: Shop, fork: str) -> None:
    """Each adds a line at an end of its own, the parent in two more turns."""

    side.post(f"/tasks/{fork}/messages", {"text": "Mine. RUN: echo five >> list.txt"})
    side.rest(fork)
    for line in ("echo x > x.txt", "sed -i.b s/one/ONE/ list.txt; rm *.b"):
        parent.post(f"/tasks/{first}/messages", {"text": f"Mine. RUN: {line}"})
        parent.rest(first)


def test_what_a_fork_has_from_its_parent_is_no_conflict(shop: Shop) -> None:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    fork = shop.start("Take it on. RUN: true", parent=first)
    shop.rest(fork)
    _both_went_on(shop, first, shop, fork)

    shop.post(f"/tasks/{fork}/accept", {"mode": "parent"})
    shop.rest(fork, first)
    assert shop.task(fork).status == "done", shop.events(fork, "error")
    into = Path(shop.task(first).worktree)
    assert (into / "list.txt").read_text() == "ONE\ntwo\nthree\nfour\nfive\n"
    # The parent's next turn has both, as one change.
    shop.post(f"/tasks/{first}/messages", {"text": "More. RUN: echo y > y.txt"})
    shop.rest(first)
    files = {f["path"] for f in shop.task(first).diff["files"]}
    assert files == {"list.txt", "x.txt", "y.txt"}


def test_a_conflict_that_is_left_merges_nothing(shop: Shop) -> None:
    first, fork = _conflict(shop, "true")

    assert shop.task(fork).status == "needs_review"
    into = Path(shop.task(first).worktree)
    assert (into / "list.txt").read_text() == "one\nparent\nthree\nfour\n"
    assert "Conflicts are left in list.txt" in shop.events(fork, "error")[-1]["text"]


def test_a_fork_waits_for_its_parents_turn_to_merge(shop: Shop) -> None:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    fork = shop.start("Mine. RUN: echo fork > fork.txt", parent=first)
    shop.rest(fork)
    shop.post(f"/tasks/{first}/messages", {"text": "Work. RUN: sleep 1.5"})
    got = shop.post(f"/tasks/{fork}/accept", {"mode": "parent"})
    assert got["joining"] == "waiting" and got["status"] == "needs_review"
    shop.rest(first, fork)

    assert shop.task(fork).status == "done"
    assert (Path(shop.task(first).worktree) / "fork.txt").is_file()


# --- Two machines ---------------------------------------------------------------


@pytest.fixture
def box(shop: Shop) -> Shop:
    """Another machine's clone, with a service of its own."""

    _bash(shop.repo.parent, "git clone -q shop box")
    return Shop(shop.repo.parent / "box", shop.log)


def _meet(mac: Shop, box: Shop) -> int:
    """What the app does every few seconds while both are connected."""

    sides, moved = {"This Mac": mac, "devbox": box}, 0
    for name, side in sides.items():
        others = [
            {"machine": n, "id": t.id, "title": "a title", "agent": t.agent}
            for n, other in sides.items()
            if n != name
            for t in TaskStore(other.repo).list()
        ]
        got = side.http.put(
            f"/api/repos/{side.name}/elsewhere", json={"here": name, "threads": others}
        ).json()
        for letter in got["letters"]:
            (to,) = [o for n, o in sides.items() if n != name]
            assert to.post("/letters", letter)["held"] == ""
            to.post("/letters", letter)  # brought twice, told once
            side.http.delete(f"/api/repos/{side.name}/letters/{letter['id']}")
            moved += 1
    return moved


def test_threads_on_two_machines_write_to_each_other(shop: Shop, box: Shop) -> None:
    there = box.start("Add four. RUN: echo four >> list.txt", agent="codex")
    box.rest(there)
    _meet(shop, box)
    address = f"devbox--{letters.short(there)}"
    back = "RUN: mkdir -p .codenib/send; echo It is 4. > .codenib/send/this-mac--ME.md"
    me = shop.start(f"Ask. RUN: {_write(address, 'What did you add? RUN: true')}")
    shop.rest(me)
    assert address in shop.turns(me)[0]["prompt"]
    assert shop.events(me, "sent")[0]["thread"] == address
    assert _meet(shop, box) == 1
    box.rest(there)

    (heard,) = box.events(there, "letter")
    assert heard["thread"] == f"this-mac--{letters.short(me)}"
    assert len(box.turns(there)) == 2 and _meet(shop, box) == 0
    line = back.replace("ME", letters.short(me)).replace("RUN: ", "")
    box.post(f"/tasks/{there}/messages", {"text": f"Tell it. RUN: {line}"})
    box.rest(there)
    assert _meet(shop, box) == 1
    shop.rest(me)
    assert [e["text"] for e in shop.events(me, "letter")] == ["It is 4."]


def _carry(frm: Shop, to: Shop, task_id: str, **how) -> dict:
    have = to.http.get(f"/api/repos/{to.name}/commits").json()["have"]
    parcel = frm.post(f"/tasks/{task_id}/parcel", {"have": have})
    return to.post("/arrivals", {"parcel": parcel, **how})


def test_a_thread_goes_on_elsewhere_and_comes_home(shop: Shop, box: Shop) -> None:
    # It starts from edits that were never committed, so devbox lacks its base.
    (shop.repo / "list.txt").write_text("one\ntwo\nthree\nmine\n")
    first = shop.start("Prices are in cents. RUN: echo four >> list.txt")
    shop.rest(first)
    _meet(shop, box)
    got = _carry(shop, box, first, agent="codex")
    away = got["id"]
    assert got["status"] == "needs_review" and got["away"]["machine"] == "this-mac"
    assert [f["path"] for f in got["diff"]["files"]] == ["list.txt"]
    box.post(f"/tasks/{away}/messages", {"text": "Go on. RUN: echo five >> list.txt"})
    box.rest(away)
    (turn,) = box.turns(away)
    assert turn["codex"] and "Prices are in cents." in turn["prompt"]
    assert "another machine (this-mac)" in " ".join(turn["prompt"].split())
    # Its next turn goes on in its own session, and is not told again.
    box.post(f"/tasks/{away}/messages", {"text": "And. RUN: echo six > six.txt"})
    box.rest(away)
    assert "Prices are in cents." not in box.turns(away)[1]["prompt"]

    home = _carry(box, shop, away, parent=first)
    assert home["status"] == "done"
    into = Path(shop.task(first).worktree)
    assert (into / "list.txt").read_text() == "one\ntwo\nthree\nmine\nfour\nfive\n"
    assert (into / "six.txt").is_file()
    box.post(f"/tasks/{away}/went", {"to": "This Mac"})
    assert box.task(away).status == "done" and not box.task(away).worktree
    assert "codenib/task" not in _bash(box.repo, "git branch")
    # Nothing it brought is left behind but history.
    assert "leaving" not in _bash(shop.repo, "git for-each-ref")


def test_what_a_thread_took_along_is_no_conflict_at_home(shop: Shop, box: Shop) -> None:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    away = _carry(shop, box, first)["id"]
    _both_went_on(shop, first, box, away)

    home = _carry(box, shop, away, parent=first)
    assert home["status"] == "done", home
    into = Path(shop.task(first).worktree)
    assert (into / "list.txt").read_text() == "ONE\ntwo\nthree\nfour\nfive\n"


def test_a_conflict_is_settled_where_the_thread_comes_home(
    shop: Shop, box: Shop
) -> None:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    away = _carry(shop, box, first)["id"]
    for side, task, word in ((box, away, "fork"), (shop, first, "parent")):
        line = f"sed -i.b s/two/{word}/ list.txt; rm *.b"
        side.post(f"/tasks/{task}/messages", {"text": f"Mine. RUN: {line}"})
        side.rest(task)
    script = Path(shop.log).with_name("agent.py")
    source = script.read_text()
    both = "printf 'one\\nboth\\nthree\\nfour\\n' > list.txt"
    script.write_text(
        source.replace(
            "if lines:",
            f"if 'forked from, “' in prompt:\n    lines = [{both!r}]\nif lines:",
        )
    )
    home = _carry(box, shop, away, parent=first)["id"]
    shop.rest(home, first)
    assert shop.task(home).status == "done", shop.events(home, "error")
    into = Path(shop.task(first).worktree)
    assert (into / "list.txt").read_text() == "one\nboth\nthree\nfour\n"


def test_a_look_at_the_list_does_not_start_a_thread_that_is_arriving(
    shop: Shop, box: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    carry, seen = workspace.carry, []

    def looked_at(*args):
        # The window asks for the list every few seconds, also just now.
        seen.append(box.http.get("/api/repos/box/annotations").json()["tasks"])
        time.sleep(0.5)  # an agent that this starts would remake the worktree
        return carry(*args)

    monkeypatch.setattr(workspace, "carry", looked_at)
    there = _carry(shop, box, first)
    box.rest(there["id"])

    assert seen == [[]] and there["status"] == "needs_review"
    assert box.turns(there["id"]) == []  # nobody asked an agent for anything
    assert box.task(there["id"]).diff["files"]


def test_much_work_goes_along_too(shop: Shop, box: Shop) -> None:
    """More than another request may hold."""

    line = "head -c 9000000 /dev/urandom > big.bin"
    first = shop.start(f"Start. RUN: {line}")
    shop.rest(first)
    there = _carry(shop, box, first)

    took = Path(box.task(there["id"]).worktree) / "big.bin"
    made = Path(shop.task(first).worktree) / "big.bin"
    assert took.read_bytes() == made.read_bytes()
    from codenib.web import annotations

    asks = {"method": "POST", "path": "/api/repos/box/arrivals", "headers": []}
    assert annotations.request_limit(asks) is None


def test_a_parcel_without_its_commits_makes_nothing(shop: Shop, box: Shop) -> None:
    first = shop.start("Start. RUN: echo four >> list.txt")
    shop.rest(first)
    parcel = shop.post(f"/tasks/{first}/parcel", {"have": []})
    parcel["tip"] = "0" * 40
    got = box.http.post("/api/repos/box/arrivals", json={"parcel": parcel})
    assert got.status_code >= 400 and TaskStore(box.repo).list() == []


# --- Disk space -----------------------------------------------------------------


@pytest.fixture
def clones(monkeypatch: pytest.MonkeyPatch) -> list:
    """Clones, made as copies where the file system has none."""

    import shutil

    made: list = []

    def clone(source: str, target: str) -> bool:
        assert not Path(target).exists()
        shutil.copy(source, target)
        made.append(target)
        return True

    monkeypatch.setattr(sharing, "clone_file", clone)
    return made


def test_a_worktree_of_clones_is_what_git_would_have_made(
    shop: Shop, clones: list
) -> None:
    _bash(
        shop.repo,
        "mkdir -p a/b; echo x > a/b/run.sh; chmod +x a/b/run.sh; ln -s list.txt link;"
        "echo same > same; echo old > edited; echo gone > gone; git add .;"
        "git -c user.name=t -c user.email=t@t commit -qm more;"
        "echo mine > edited; rm gone; echo new > untracked",
    )
    tree = shop.repo.parent / "tree"
    _bash(shop.repo, f"git worktree add -q --detach --no-checkout {tree}")
    cloned = sharing.lay_out([shop.repo], tree)

    assert cloned == 3  # list.txt, same and run.sh; not what differs there
    assert _bash(tree, "git status --porcelain") == ""
    assert (tree / "edited").read_text() == "old\n" and (tree / "gone").is_file()
    assert (tree / "link").is_symlink()
    assert (tree / "a/b/run.sh").stat().st_mode & 0o100
    assert not (tree / "untracked").exists()


def test_a_resting_thread_gives_up_its_copies_only(shop: Shop, clones: list) -> None:
    mine, other = shop.repo.parent / "mine", shop.repo.parent / "other"
    big = "x" * sharing.MIN_SHARED_BYTES
    for root in (mine, other):
        _bash(shop.repo, f"git worktree add -q --detach {root}")
        for name, text in {"same": big, "small": "x"}.items():
            (root / "lib").mkdir(exist_ok=True)
            (root / "lib" / name).write_text(text)
    (mine / "lib/differs").write_text(big + "1")
    (other / "lib/differs").write_text(big + "2")
    (mine / "lib/same").chmod(0o700)
    before = (mine / "lib/same").stat()

    assert sharing.share(mine, [other], ["lib"]) == len(big)
    after = (mine / "lib/same").stat()
    assert after.st_ino != before.st_ino
    assert (after.st_mode, after.st_mtime_ns) == (before.st_mode, before.st_mtime_ns)
    assert (mine / "lib/differs").read_text().endswith("1")
    assert sorted(p.name for p in (mine / "lib").iterdir()) == [
        "differs",
        "same",
        "small",
    ]
    # Looked at once: nothing is read again.
    clones.clear()
    assert sharing.share(mine, [other], ["lib"]) == 0 and not clones


def test_a_worktree_of_clones_runs_the_projects_hook(shop: Shop, clones: list) -> None:
    """Git runs it for a new worktree, for a project to set it up."""

    ran = shop.repo.parent / "ran"
    hook = shop.repo / ".git/hooks/post-checkout"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f'#!/bin/sh\necho "$PWD $1 $3 $(ls | wc -l)" >> {ran}\n')
    hook.chmod(0o755)
    task = shop.start("Add a. RUN: echo a >> list.txt")
    shop.rest(task)
    assert clones
    where = runner.task_worktree(shop.repo, task).resolve()
    assert ran.read_text().split() == [str(where), "0" * 40, "1", "1"]


def test_nothing_is_shared_with_a_thread_that_works(shop: Shop, clones: list) -> None:
    mine = shop.repo.parent / "mine"
    _bash(shop.repo, f"git worktree add -q --detach {mine}")
    for root in (mine, shop.repo):
        (root / "lib").mkdir()
        (root / "lib/same").write_text("x" * sharing.MIN_SHARED_BYTES)
    assert sharing.share(mine, [shop.repo], ["lib"], stop=lambda: True) == 0
    assert not clones
