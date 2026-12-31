# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Codex hears messages while it works (``codex app-server``)."""

from __future__ import annotations

import io
import json
from typing import Any, Dict, List

import pytest

from codenib.annotations.codex_live import CodexTalk


class _Stdin(io.StringIO):
    """What was written, kept once it is closed."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: List[Dict[str, Any]] = []

    def write(self, text: str) -> int:
        self.lines += [json.loads(line) for line in text.splitlines()]
        return len(text)


@pytest.fixture
def run():
    talk = CodexTalk({"cwd": "/w", "sandbox": "workspace-write"}, {"effort": "low"})
    stdin = _Stdin()
    talk.open(stdin, "Do it.")
    talk.follow({"id": "init", "result": {}})
    talk.follow({"id": "thread", "result": {"thread": {"id": "th"}}})
    return talk, stdin


def _tell(talk: CodexTalk, method: str, **params: Any) -> List[Dict[str, Any]]:
    return talk.follow({"method": method, "params": {"threadId": "th", **params}})


def _started(talk: CodexTalk, turn: str = "t1") -> None:
    _tell(talk, "turn/started", turn={"id": turn})


def _reply(talk: CodexTalk, text: str) -> None:
    item = {"type": "agentMessage", "id": "m", "text": text}
    _tell(talk, "item/completed", item=item)


def _heard(talk: CodexTalk, ident: str) -> List[Dict[str, Any]]:
    item = {"type": "userMessage", "id": "u", "clientId": ident, "content": []}
    return _tell(talk, "item/started", item=item)


DONE = {"id": "t1", "status": "completed", "error": None}


def test_a_turn_starts_in_a_thread_of_its_own(run) -> None:
    talk, stdin = run

    asked = [line.get("method") for line in stdin.lines]
    assert asked == ["initialize", "initialized", "thread/start", "turn/start"]
    assert stdin.lines[2]["params"]["sandbox"] == "workspace-write"
    assert stdin.lines[3]["params"]["threadId"] == talk.session == "th"
    assert stdin.lines[3]["params"]["effort"] == "low"


def test_a_thread_is_resumed_without_its_history() -> None:
    talk, stdin = CodexTalk({"cwd": "/w"}, {}, "th"), _Stdin()
    talk.open(stdin, "More.")
    talk.follow({"id": "init", "result": {}})

    assert stdin.lines[-1]["method"] == "thread/resume"
    assert stdin.lines[-1]["params"]["threadId"] == "th"
    assert stdin.lines[-1]["params"]["excludeTurns"] is True


def test_a_message_is_heard_when_codex_has_it(run) -> None:
    talk, stdin = run
    assert talk.say("early", "Before it began")
    assert stdin.lines[-1]["method"] == "turn/start"  # nothing to add it to yet
    _started(talk)
    assert talk.say("a", "Also this", "Also this, and where")

    early, late = stdin.lines[-2:]
    assert [each["method"] for each in (early, late)] == ["turn/steer"] * 2
    assert late["params"]["expectedTurnId"] == "t1"
    assert late["params"]["input"][0]["text"] == "Also this, and where"
    assert _heard(talk, "a") == [{"kind": "you", "text": "Also this", "call": "a"}]
    assert _heard(talk, "a") == []
    assert not talk.take_back("a")


def test_a_message_that_comes_as_it_ends_gets_a_turn(run) -> None:
    """Its refusal may be read before the end of the turn, or after."""

    talk, stdin = run
    _started(talk)
    _reply(talk, "First answer")
    talk.say("a", "One more")
    events = _tell(talk, "turn/completed", turn=DONE)
    talk.follow({"id": "say:a", "error": {"message": "no active turn"}})

    assert events == [{"kind": "result", "text": "First answer"}]
    begun = [x for x in stdin.lines if x.get("method") == "turn/start"]
    assert len(begun) == 2 and begun[1]["params"]["clientUserMessageId"] == "a"
    assert not stdin.closed
    _started(talk, "t2")
    _heard(talk, "a")
    _reply(talk, "Second answer")
    _tell(talk, "turn/completed", turn={**DONE, "id": "t2"})
    assert stdin.closed and talk.answers == ["First answer", "Second answer"]
    assert not talk.say("b", "Too late")


def test_what_codex_was_given_cannot_be_taken_back(run) -> None:
    talk, stdin = run
    talk.say("a", "Not yet given")
    assert talk.take_back("a")
    _started(talk)
    assert all(line.get("method") != "turn/steer" for line in stdin.lines)
    talk.say("b", "Given")
    assert not talk.take_back("b")


def test_words_show_as_they_come_and_a_form_does_not(run) -> None:
    talk, _ = run
    _started(talk)
    shown = [_tell(talk, "item/agentMessage/delta", delta=d) for d in ("It ", "is")]
    assert shown[-1] == [{"kind": "saying", "text": "It is"}]
    _reply(talk, "It is")
    assert _tell(talk, "item/agentMessage/delta", delta='{"results"') == []


def test_an_edit_shows_its_lines(run) -> None:
    talk, _ = run
    changes = [
        {"path": "a.py", "kind": {"type": "update"}, "diff": "@@ -1 +1 @@\n-a\n+b\n"},
        {"path": "b.py", "kind": {"type": "add"}, "diff": "x\ny\n"},
    ]
    item = {"type": "fileChange", "id": "f", "status": "completed", "changes": changes}

    assert _tell(talk, "item/started", item=item) == []
    assert _tell(talk, "item/completed", item=item) == [
        {"kind": "edit", "path": "a.py", "diff": "@@ -1 +1 @@\n-a\n+b"},
        {"kind": "edit", "path": "b.py", "diff": "@@ -0,0 +1,2 @@\n+x\n+y"},
    ]


def test_tokens_are_those_of_this_run(run) -> None:
    talk, _ = run
    for total in (1100, 1300):
        last = {"inputTokens": 100, "outputTokens": 10}
        whole = {"inputTokens": total, "outputTokens": total // 10}
        usage = {"total": whole, "last": last}
        _tell(talk, "thread/tokenUsage/updated", tokenUsage=usage)

    assert talk.usage == {"input_tokens": 300, "output_tokens": 30}

    # Its subagents' are its own too.
    whole = {"inputTokens": 50, "outputTokens": 5}
    params = {"threadId": "sub", "tokenUsage": {"total": whole, "last": whole}}
    talk.follow({"method": "thread/tokenUsage/updated", "params": params})
    assert talk.usage == {"input_tokens": 350, "output_tokens": 35}


def _hands_out(talk: CodexTalk, *threads: str) -> None:
    for thread in threads:
        item = {
            "type": "subAgentActivity",
            "kind": "started",
            "id": f"call-{thread}",
            "agentThreadId": thread,
            "agentPath": f"/root/{thread}",
        }
        _tell(talk, "item/completed", item=item)


def _ends(talk: CodexTalk, thread: str) -> List[Dict[str, Any]]:
    params = {"threadId": thread, "turn": {"id": "x", "status": "completed"}}
    return talk.follow({"method": "turn/completed", "params": params})


def test_a_run_goes_on_until_the_agents_it_started_are_done(run) -> None:
    """Codex keeps them only as long as it runs: closing it would kill them."""

    talk, stdin = run
    _started(talk)
    _hands_out(talk, "one", "two")
    _reply(talk, "Both are at it.")
    _tell(talk, "turn/completed", turn=DONE)
    assert not stdin.closed

    (over,) = _ends(talk, "one")
    assert (over["kind"], over["call"]) == ("out", "call-one")
    turns = [x for x in stdin.lines if x["method"] == "turn/start"]
    assert len(turns) == 1

    _ends(talk, "two")
    turns = [x for x in stdin.lines if x["method"] == "turn/start"]
    assert len(turns) == 2 and "are done" in turns[1]["params"]["input"][0]["text"]
    _started(talk, "t2")
    _reply(talk, "Both parts are in.")
    _tell(talk, "turn/completed", turn={**DONE, "id": "t2"})
    assert stdin.closed
    assert talk.answers == ["Both are at it.", "Both parts are in."]


def test_a_run_that_waited_for_its_agents_ends_with_its_answer(run) -> None:
    talk, stdin = run
    _started(talk)
    _hands_out(talk, "one")
    _ends(talk, "one")
    _reply(talk, "It is in.")
    _tell(talk, "turn/completed", turn=DONE)

    assert stdin.closed and talk.answers == ["It is in."]


def test_a_message_is_heard_while_only_its_agents_work(run) -> None:
    talk, stdin = run
    _started(talk)
    _hands_out(talk, "one")
    _reply(talk, "It is at it.")
    _tell(talk, "turn/completed", turn=DONE)

    talk.say("a", "Mind the tests")
    assert stdin.lines[-1]["method"] == "turn/start"
    assert stdin.lines[-1]["params"]["clientUserMessageId"] == "a"
    _ends(talk, "one")  # not a turn of its own while that one starts
    assert stdin.lines[-1]["params"]["clientUserMessageId"] == "a"
    _started(talk, "t2")
    assert _heard(talk, "a")[0]["text"] == "Mind the tests"
    _tell(talk, "turn/completed", turn={**DONE, "id": "t2"})
    assert stdin.closed


def test_other_threads_and_requests_do_not_disturb_it(run) -> None:
    talk, stdin = run
    _started(talk)
    other = {"threadId": "sub", "turn": {**DONE, "id": "x"}}
    talk.follow({"method": "turn/completed", "params": other})
    assert not stdin.closed
    talk.follow({"id": 7, "method": "item/tool/requestUserInput", "params": {}})
    assert stdin.lines[-1]["id"] == 7 and "error" in stdin.lines[-1]


def test_a_failed_turn_says_why(run) -> None:
    talk, stdin = run
    _started(talk)
    failed = {"id": "t1", "status": "failed", "error": {"message": "No credit"}}
    _tell(talk, "turn/completed", turn=failed)
    assert talk.error == "No credit" and stdin.closed
