# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""opencode and Antigravity as task agents, over the Agent Client Protocol.

The stand-in answers on stdin and stdout as both were seen to; each line of a
prompt names one thing for it to do.
"""

from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

import pytest

from codenib.annotations.acp import HARNESSES, WORKERS, AcpAgent, AcpStream, allowed
from codenib.annotations.agents import (
    AGENTS,
    MODEL_NAME,
    STOPPED,
    agent_for,
    stop_agent,
)

FAKE = r"""
import json, os, sys, time
from pathlib import Path

assert sys.argv[1:] == ["acp"]
log = open(os.environ["FAKE_ACP_LOG"], "a")
sessions = Path(os.environ["FAKE_ACP_LOG"]).with_suffix(".sessions")

def send(**message):
    print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)

def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    message = json.loads(line)
    log.write(line); log.flush()
    return message

def update(what, **rest):
    send(method="session/update", params={"sessionId": "s1", "update": {
        "sessionUpdate": what, **rest}})

def say(text):
    update("agent_message_chunk", content={"type": "text", "text": text})

def call(ident, kind, path=None, **given):
    places = [{"path": path}] if path else []
    update("tool_call", toolCallId=ident, kind=kind, status="pending",
           title=kind, locations=[], rawInput={})
    update("tool_call_update", toolCallId=ident, kind=kind,
           status="in_progress", locations=places, rawInput=given)

def ask(kind, path):
    send(id=900, method="session/request_permission", params={
        "sessionId": "s1",
        "toolCall": {"toolCallId": "c", "kind": kind, "title": f"File {path}",
                     "locations": [{"path": path}] if path else []},
        "options": [
            {"optionId": "always", "name": "Always", "kind": "allow_always"},
            {"optionId": "yes", "name": "Allow", "kind": "allow_once"},
            {"optionId": "no", "name": "Deny", "kind": "reject_once"}]})
    while True:
        got = read()
        if got.get("id") == 900:
            return got["result"]["outcome"].get("optionId")

cost = 0.5 if sessions.exists() else 0.0

def turn(ident, text):
    global cost
    for line in text.splitlines():
        word, _, rest = line.partition(" ")
        if word == "SAY":
            say(rest[:2]); say(rest[2:])
        elif word == "THINK":
            update("agent_thought_chunk", content={"type": "text", "text": rest})
        elif word == "READ":
            call("r" + rest, "read", rest)
        elif word == "RUN":
            call("x" + rest, "execute", command=rest)
        elif word == "WRITE":
            call("w" + rest, "edit", rest)
            if ask("edit", rest) == "yes":
                Path(rest).write_text("written\n")
            else:
                return send(id=ident, result={"stopReason": "cancelled"})
        elif word == "FAIL":
            return send(id=ident, error={"code": int(rest),
                                         "message": "Internal error: no credit"})
        elif word == "DIE":
            sys.exit("out of memory")
        elif word == "HANG":
            call("h", "execute", command="sleep 60")
            while read().get("method") != "session/cancel":
                pass
            Path(os.environ["FAKE_ACP_LOG"]).with_suffix(".cancelled").touch()
            return send(id=ident, result={"stopReason": "cancelled"})
    cost += 0.25
    update("usage_update", used=1, size=2, cost={"amount": cost, "currency": "USD"})
    send(id=ident, result={"stopReason": "end_turn", "usage": {
        "inputTokens": 10, "cachedReadTokens": 5, "outputTokens": 3,
        "thoughtTokens": 4, "totalTokens": 22}})

log.write(json.dumps({"env": {k: os.environ.get(k) for k in (
    "GH_TOKEN", "OPENCODE_CONFIG_CONTENT", "CODENIB_TASK_EDIT")},
    "cwd": os.getcwd()}) + "\n")
options = [{"id": "model", "currentValue": "small"},
           {"id": "mode", "currentValue": "default"}]
while True:
    message = read()
    method, ident = message.get("method"), message.get("id")
    params = message.get("params") or {}
    if method == "initialize":
        send(id=ident, result={"protocolVersion": 1, "agentInfo": {
            "name": "Fake", "version": os.environ.get("FAKE_ACP_VERSION", "2.5.1")}})
    elif method == "session/new":
        sessions.touch()
        send(id=ident, result={"sessionId": "s1", "configOptions": options})
    elif method == "session/resume":
        if params["sessionId"] == "s1":
            send(id=ident, result={"configOptions": options})
        else:
            send(id=ident, error={"code": -32602, "message": "no such session"})
    elif method == "session/set_config_option":
        if params["value"] == "unknown":
            send(id=ident, error={"code": -32602, "message": "no model unknown"})
        else:
            send(id=ident, result={"configOptions": options})
    elif method == "session/prompt":
        turn(ident, params["prompt"][0]["text"])
"""


class Fake:
    def __init__(self, root: Path):
        self.log, self.work, self.logs = root / "acp.log", root / "work", root / "logs"
        self.work.mkdir()

    def sent(self, method: str) -> list:
        lines = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [m["params"] for m in lines if m.get("method") == method]

    def started(self) -> dict:
        lines = [json.loads(line) for line in self.log.read_text().splitlines()]
        return [m for m in lines if "env" in m][-1]

    def run(self, prompt: str, name: str = "opencode", model: str = "", **given):
        self.events: list = []
        given = {"edit": True, "session": "", "system": "Be brief.", **given}
        return agent_for(name, model).run(  # type: ignore[call-arg]
            prompt,
            cwd=self.work,
            schema={"type": "object"},
            log_dir=self.logs,
            on_event=self.events.append,
            **given,
        )


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    script = tmp_path / "acp_agent.py"
    script.write_text(FAKE)
    folder = tmp_path / "bin"
    folder.mkdir()
    for harness in HARNESSES.values():
        launcher = folder / harness.executable
        launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
        launcher.chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_ACP_LOG", str(tmp_path / "acp.log"))
    monkeypatch.setenv("GH_TOKEN", "secret")
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    monkeypatch.delenv("CODENIB_TASK_SHELL", raising=False)
    return Fake(tmp_path)


def test_they_work_for_a_lead_and_are_not_picked_by_hand():
    assert set(WORKERS) - set(AGENTS) == {"opencode", "antigravity"}
    for name in HARNESSES:
        assert isinstance(agent_for(name), AcpAgent)
        with pytest.raises(ValueError):
            agent_for(name, plan=True)
    assert MODEL_NAME.match("alibaba/qwen3.8-flash")
    assert not MODEL_NAME.match("--model")


def test_a_change_is_followed_and_its_last_words_are_the_answer(fake: Fake):
    run = fake.run(
        "SAY I will look.\nREAD a.py\nRUN pytest -q\nWRITE new.py\nSAY Done."
    )
    assert run.error == ""
    assert run.text == "Done."
    assert run.session == "s1"
    assert run.usage == {"input_tokens": 15, "output_tokens": 7, "cost_usd": 0.25}
    assert (fake.work / "new.py").read_text() == "written\n"
    assert fake.events == [
        {"kind": "text", "text": "I will look."},
        {"kind": "read", "path": "a.py"},
        {"kind": "run", "command": "pytest -q"},
        {"kind": "edit", "path": "new.py"},
        {"kind": "text", "text": "Done."},
    ]
    started = fake.started()
    assert started["env"]["GH_TOKEN"] is None
    assert started["env"]["CODENIB_TASK_EDIT"] == "1"
    assert Path(started["cwd"]).resolve() == fake.work.resolve()
    said = fake.sent("session/prompt")[0]["prompt"][0]["text"]
    assert said.startswith("Be brief.")


def test_a_message_resumes_the_session_and_counts_only_its_own_cost(fake: Fake):
    first = fake.run("SAY One.")
    again = fake.run("SAY Two.", session=first.session)
    assert (again.text, again.session) == ("Two.", "s1")
    assert first.usage["cost_usd"] == 0.25
    # The session reports 0.75 by now: 0.25 of it is the first turn's.
    assert again.usage["cost_usd"] == 0.5
    assert [p["sessionId"] for p in fake.sent("session/resume")] == ["s1"]
    # The session holds the instructions already.
    assert fake.sent("session/prompt")[1]["prompt"][0]["text"] == "SAY Two."


def test_a_session_that_is_gone_is_an_error(fake: Fake):
    assert fake.run("SAY Hi.", session="lost").error == "opencode: no such session"


def test_an_edit_outside_the_worktree_is_refused(fake: Fake, tmp_path: Path):
    outside = tmp_path / "outside.txt"
    run = fake.run(f"WRITE {outside}")
    assert not outside.exists()
    assert "not allowed" in run.error and "outside.txt" in run.error


def test_a_turn_that_may_not_edit_writes_nothing(fake: Fake):
    run = fake.run("WRITE new.py", edit=False)
    assert not (fake.work / "new.py").exists()
    assert "not allowed" in run.error
    rules = json.loads(fake.started()["env"]["OPENCODE_CONFIG_CONTENT"])["permissions"]
    assert {(r["action"], r["resource"], r["effect"]) for r in rules} == {
        ("edit", "*", "deny"),
        ("shell", "*", "deny"),
    }


def test_what_may_be_done_unasked(tmp_path: Path):
    def may(kind: str, *paths: str, edit: bool = True) -> bool:
        places = [{"path": path} for path in paths]
        return allowed({"kind": kind, "locations": places}, tmp_path, edit)

    assert may("read", "/etc/hosts")
    assert may("edit", str(tmp_path / "a.py")) and may("edit", "a.py")
    assert not may("edit", "a.py", edit=False)
    assert not may("edit", "a.py", "../b.py")
    assert not may("edit")  # it does not say what
    assert not may("execute") and not may("fetch") and not may("other")
    (tmp_path / "link").symlink_to(tmp_path.parent)
    assert not may("edit", "link/b.py")


def test_the_model_and_the_mode_are_set_when_they_differ(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
):
    def chosen() -> list:
        asked = fake.sent("session/set_config_option")
        return [(p["configId"], p["value"]) for p in asked]

    fake.run("SAY Hi.", model="lab/large")
    assert chosen() == [("model", "lab/large")]
    fake.run("SAY Hi.", name="antigravity", model="small")
    assert chosen()[1:] == [("mode", "auto")]
    monkeypatch.setenv("CODENIB_TASK_SHELL", "0")
    fake.run("SAY Hi.", name="antigravity")
    assert chosen()[2:] == [("mode", "accept-edits")]
    assert fake.run("SAY Hi.", model="unknown").error == "opencode: no model unknown"


def test_stop_lets_the_agent_end_its_commands(fake: Fake):
    done: list = []
    worker = threading.Thread(target=lambda: done.append(fake.run("SAY Wait.\nHANG")))
    worker.start()
    until = time.time() + 20
    while not any(e["kind"] == "run" for e in getattr(fake, "events", [])):
        assert time.time() < until
        time.sleep(0.02)
    assert stop_agent(fake.work)
    worker.join(timeout=20)
    assert done[0].error == STOPPED
    assert done[0].session == "s1"  # a message can pick it up again
    assert fake.log.with_suffix(".cancelled").exists()
    assert not stop_agent(fake.work)


def test_a_turn_that_takes_too_long_is_ended(fake: Fake):
    agent = AcpAgent(HARNESSES["opencode"], timeout=1.5)
    run = agent.run(
        "HANG", cwd=fake.work, system="", schema=None, edit=True, log_dir=fake.logs
    )
    assert run.error == "opencode ran longer than 1 s"
    assert run.session == ""  # nothing asked to keep it


@pytest.mark.parametrize(
    ("prompt", "said"),
    [
        ("FAIL -32603", "opencode: no credit"),
        ("FAIL -32000", "opencode auth login"),
        ("DIE", "ended before it answered: out of memory"),
        ("THINK hm", "returned no answer"),
    ],
)
def test_a_failed_turn_says_why(fake: Fake, prompt: str, said: str):
    assert said in fake.run(prompt).error


def test_an_old_opencode_and_a_missing_one_say_what_to_do(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("FAKE_ACP_VERSION", "1.2.10")
    old = fake.run("SAY Hi.").error
    assert "1.2.10 is too old" in old and "opencode.ai/v2/install" in old
    monkeypatch.setenv("PATH", "/nowhere")
    assert "agy is not installed" in fake.run("SAY Hi.", name="antigravity").error


def test_words_around_a_thought_stay_apart():
    stream = AcpStream()
    for kind, text in (
        ("agent_message_chunk", "One."),
        ("agent_thought_chunk", "hm"),
        ("agent_thought_chunk", "hm"),
        ("agent_message_chunk", "Two."),
    ):
        stream({"sessionUpdate": kind, "content": {"type": "text", "text": text}})
    assert stream.flush() == [{"kind": "text", "text": "One.\n\nTwo."}]
    assert stream.flush() == []
