# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Tasks can run on the person's own Antigravity (``agy acp``)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import pytest

from codenib.annotations import agents, antigravity, confine, live_input
from codenib.annotations.agents import agent_for, detect_agents, reader_for, stop_agent
from codenib.annotations.antigravity import Antigravity, read_models, tidy_links

#: An agent that speaks the protocol as ``agy`` 1.5 does. ``FAKE_AGY`` says
#: what its turn is like.
FAKE = r"""
import json, os, sys, threading, time
argv, does = sys.argv[1:], os.environ.get("FAKE_AGY", "answer")
if argv[:2] == ["login", "--status"]:
    if does == "signed-out":
        print("Error: not signed in", file=sys.stderr); sys.exit(1)
    print("Signed in as me@example.com (Google OAuth)."); sys.exit(0)
if argv == ["models"]:
    print("Fetching available models...")
    print("gemini-a-low\tGemini A (Low)\ngemini-a-high\tGemini A (High)")
    sys.exit(0)
assert argv == ["acp"], argv
log = open(os.environ["FAKE_AGY_LOG"], "a")
lock = threading.Lock()
def send(**message):
    with lock:
        print(json.dumps({"jsonrpc": "2.0", **message}), flush=True)
def update(sort, **more):
    send(method="session/update",
         params={"sessionId": "s1", "update": {"sessionUpdate": sort, **more}})
def say(text):
    update("agent_message_chunk", content={"type": "text", "text": text})
def end(ident, reason="end_turn"):
    send(id=ident, result={"stopReason": reason,
         "usage": {"inputTokens": 10, "outputTokens": 2, "totalTokens": 13}})
options = {"model": "gemini-a", "thought_level": "high", "mode": "default"}
def told():
    return [{"id": k, "currentValue": v} for k, v in options.items()]
running, asked = [], {}
def ask(ident, call):
    asked["1"] = ident
    update("tool_call", status="pending", **call)
    send(id="1", method="session/request_permission", params={"sessionId": "s1",
         "toolCall": call, "options": [
             {"optionId": "allow", "kind": "allow_once"},
             {"optionId": "deny", "kind": "reject_once"}]})
def turn(ident, text):
    if running:
        end(running.pop(0)); running.append(ident)
        say("Did both."); end(ident); running.clear(); return
    running.append(ident)
    if does == "steer":
        say("Working on it."); return
    if does == "ask":
        ask(ident, {"toolCallId": "c1", "kind": "execute", "title": "touch x",
                    "rawInput": {"CommandLine": "touch x"}}); return
    if does == "edit":
        path = os.path.join(os.getcwd(), "a.py")
        call = {"toolCallId": "c1", "kind": "edit", "title": "Edit a.py",
                "locations": [{"path": path}]}
        update("tool_call", status="in_progress", **call)
        with open(path, "w") as out: out.write("new\n")
        update("tool_call_update", toolCallId="c1", status="completed", content=[
            {"type": "diff", "path": path, "oldText": "old\n", "newText": "new\n"}])
        update("usage_update", used=1200, size=100000)
        say(f"Changed [a.py](file://{path}#L1)."); end(ident); return
    if does == "json":
        say('Looked.\n```json\n{"answer": "yes"}\n```'); end(ident); return
    if does == "silent":
        end(ident, "max_tokens"); return
    say("The answer."); end(ident)
for line in sys.stdin:
    message = json.loads(line)
    log.write(json.dumps({**message, "edit": os.environ.get("CODENIB_TASK_EDIT")})
              + "\n"); log.flush()
    ident, method = message.get("id"), message.get("method")
    params = message.get("params") or {}
    if method == "initialize":
        send(id=ident, result={"agentInfo": {"version": "1.5.31"}})
    elif method in ("session/new", "session/resume"):
        if does == "signed-out":
            send(id=ident, error={"code": -32000, "message": "Auth required"})
            continue
        new = {"sessionId": "s1"} if method == "session/new" else {}
        send(id=ident, result={**new, "configOptions": told()})
    elif method == "session/set_config_option":
        options[params["configId"]] = params["value"]
        send(id=ident, result={"configOptions": told()})
    elif method == "session/prompt":
        turn(ident, params["prompt"][0]["text"])
    elif method == "session/cancel":
        for each in running: end(each, "cancelled")
        running.clear()
    elif method is None and ident in asked:
        first = asked.pop(ident); running.clear()
        done = message["result"]["outcome"].get("optionId") == "allow"
        update("tool_call_update", toolCallId="c1",
               status="completed" if done else "failed",
               rawOutput={"output": "Command exited with code 0.\n\n"
                          "Command output:\nok\r\n", "exit_code": 0})
        if done: say("Touched it.")
        end(first)
"""


class Fake:
    def __init__(self, log: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.log, self._patch = log, monkeypatch

    def does(self, what: str) -> None:
        self._patch.setenv("FAKE_AGY", what)

    def got(self, method: Optional[str] = None) -> List[Dict[str, Any]]:
        lines = self.log.read_text().splitlines() if self.log.exists() else []
        found = [json.loads(line) for line in lines]
        return [x for x in found if method is None or x.get("method") == method]

    def mode(self) -> str:
        chosen = {"mode": "default"}
        for each in self.got("session/set_config_option"):
            chosen[each["params"]["configId"]] = each["params"]["value"]
        return chosen["mode"]


@pytest.fixture
def agy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    script = tmp_path / "agy.py"
    script.write_text(FAKE)
    launcher = tmp_path / "bin" / "agy"
    launcher.parent.mkdir()
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("CODENIB_ANTIGRAVITY_EXECUTABLE", str(launcher))
    monkeypatch.setenv("FAKE_AGY_LOG", str(tmp_path / "got.jsonl"))
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    monkeypatch.setattr(confine, "available", lambda: False)
    agents._sign_in_cache.clear()
    return Fake(tmp_path / "got.jsonl", monkeypatch)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    path = tmp_path / "tree"
    path.mkdir()
    return path


def _run(agent: Antigravity, tree: Path, prompt: str = "Do it.", **more: Any):
    given: Dict[str, Any] = {"system": "", "schema": None, "edit": True, "session": ""}
    log_dir = tree.parent / "log"
    log_dir.mkdir(exist_ok=True)
    return agent.run(prompt, cwd=tree, log_dir=log_dir, **{**given, **more})


def _until(true: Any) -> None:
    end = time.monotonic() + 60
    while not true():
        assert time.monotonic() < end, "it did not happen"
        time.sleep(0.02)


# --- What it offers --------------------------------------------------------------


def test_it_is_an_agent_like_the_others(agy: Fake) -> None:
    made = agent_for("antigravity", "gemini-a", "xhigh", mode="manual")

    assert isinstance(made, Antigravity)
    assert (made.model, made.effort, made.mode) == ("gemini-a", "xhigh", "manual")
    with pytest.raises(ValueError):
        agent_for("antigravity", mode="bypassPermissions")
    with pytest.raises(ValueError):
        agent_for("antigravity", effort="ultra")


@pytest.mark.parametrize("state, signed", [("answer", True), ("signed-out", False)])
def test_its_sign_in_is_read(agy: Fake, state: str, signed: bool) -> None:
    agy.does(state)
    found = next(a for a in detect_agents() if a["id"] == "antigravity")

    assert found["available"] is True and found["signed_in"] is signed


def test_a_model_is_listed_once_with_its_efforts(agy: Fake, tree: Path) -> None:
    default, model = antigravity.models(tree, ["low", "high"])

    assert default["id"] == "" and default["efforts"] == ["low", "high"]
    assert (model["id"], model["label"]) == ("gemini-a", "Gemini A")
    assert model["efforts"] == ["low", "high"]
    # One without an effort in its name is a model all the same.
    assert read_models("plain-one\tPlain One\n", ["low"])[0]["id"] == "plain-one"


def test_explanations_are_written_by_an_agent_that_can(monkeypatch) -> None:
    from codenib.llm import claude_code, codex_cli

    monkeypatch.setattr(claude_code, "available", lambda: False)
    monkeypatch.setattr(codex_cli, "available", lambda: True)
    assert reader_for("antigravity") == "codex"
    assert reader_for("claude-code") == "claude-code"
    monkeypatch.setattr(claude_code, "available", lambda: True)
    assert reader_for("antigravity") == "claude-code"


# --- A run -----------------------------------------------------------------------


def test_a_change_is_told_as_it_happens(agy: Fake, tree: Path) -> None:
    agy.does("edit")
    events: List[Dict[str, Any]] = []
    run = _run(
        Antigravity(model="gemini-b", effort="low"),
        tree,
        system="Be brief.",
        on_event=events.append,
    )

    assert run.error == "" and run.session == "s1"
    assert run.text == "Changed `a.py:1`."
    assert run.usage == {"input_tokens": 10, "output_tokens": 3}
    edit = next(e for e in events if e["kind"] == "edit")
    assert edit["path"].endswith("a.py") and "+new" in edit["diff"]
    set_to = [
        (x["params"]["configId"], x["params"]["value"])
        for x in agy.got("session/set_config_option")
    ]
    assert set_to == [("model", "gemini-b"), ("thought_level", "low"), ("mode", "auto")]
    prompt = agy.got("session/prompt")[0]
    assert "Be brief." in prompt["params"]["prompt"][0]["text"]
    assert prompt["edit"] == "1"


def test_a_follow_up_goes_on_in_its_session(agy: Fake, tree: Path) -> None:
    run = _run(Antigravity(), tree, system="Be brief.", session="s1")

    assert run.text == "The answer." and run.session == "s1"
    assert agy.got("session/new") == []
    assert agy.got("session/resume")[0]["params"]["sessionId"] == "s1"
    # It has heard how to work already.
    text = agy.got("session/prompt")[0]["params"]["prompt"][0]["text"]
    assert "Be brief." not in text


def test_a_question_keeps_no_session_and_may_not_write(agy: Fake, tree: Path) -> None:
    agy.does("ask")
    run = _run(Antigravity(), tree, edit=False, session=None)

    assert run.session == ""
    assert agy.mode() == "default"
    assert "not allowed" in run.text and "touch x" in run.text
    assert agy.got()[-1]["result"]["outcome"]["optionId"] == "deny"


def test_a_plan_is_made_without_writing(agy: Fake, tree: Path) -> None:
    _run(Antigravity(plan=True), tree)

    prompt = agy.got("session/prompt")[0]
    assert prompt["edit"] == "0" and agy.mode() == "default"
    assert agents.PLAN_FIRST in prompt["params"]["prompt"][0]["text"]


def test_a_result_is_read_from_the_end_of_its_reply(agy: Fake, tree: Path) -> None:
    agy.does("json")
    events: List[Dict[str, Any]] = []
    run = _run(Antigravity(), tree, schema={"type": "object"}, on_event=events.append)

    assert run.structured == {"answer": "yes"}
    said = [e["text"] for e in events if e["kind"] == "text"]
    assert said == ["Looked."]


@pytest.mark.parametrize("allow, said", [(True, "Touched it."), (False, "not allowed")])
def test_the_person_is_asked_in_manual(
    agy: Fake, tree: Path, allow: bool, said: str
) -> None:
    agy.does("ask")

    def answer(event: Dict[str, Any]) -> None:
        if event["kind"] == "ask":
            assert event["command"] == "touch x"
            talk = live_input._TALKS[str(tree.resolve())]
            threading.Thread(
                target=talk.answer, args=(event["call"], allow, False)
            ).start()

    run = _run(Antigravity(mode="manual"), tree, on_event=answer)

    assert run.error == "" and said in run.text


def test_a_message_joins_the_turn_it_is_working_on(agy: Fake, tree: Path) -> None:
    agy.does("steer")
    events: List[Dict[str, Any]] = []

    def say(event: Dict[str, Any]) -> None:
        events.append(event)
        if event["kind"] == "saying" and len(agy.got("session/prompt")) == 1:
            live_input._TALKS[str(tree.resolve())].say("m1", "And this.")

    run = _run(Antigravity(), tree, on_event=say)

    assert run.text == "Did both." and run.earlier_text == ["Working on it."]
    assert {"kind": "you", "text": "And this.", "call": "m1"} in events
    assert run.usage == {"input_tokens": 20, "output_tokens": 6}


def test_a_stop_gives_up_the_turn_first(agy: Fake, tree: Path) -> None:
    """The commands it runs would outlive it otherwise."""

    agy.does("steer")
    found: List[Any] = []
    thread = threading.Thread(target=lambda: found.append(_run(Antigravity(), tree)))
    thread.start()
    _until(lambda: agy.got("session/prompt"))
    assert stop_agent(tree)
    thread.join(timeout=15)

    assert found and found[0].error == agents.STOPPED
    assert found[0].session == "s1", "a later message goes on with it"
    assert agy.got()[-1]["method"] == "session/cancel"


def test_why_it_failed_is_said(
    agy: Fake, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy.does("signed-out")
    assert "agy login" in _run(Antigravity(), tree).error
    agy.does("silent")
    assert "max tokens" in _run(Antigravity(), tree).error
    monkeypatch.setenv("CODENIB_ANTIGRAVITY_EXECUTABLE", "/nowhere/agy")
    assert "not installed" in _run(Antigravity(), tree).error


def test_links_to_the_worktree_become_places(tmp_path: Path) -> None:
    (tmp_path / "a b.py").write_text("")
    root = tmp_path.resolve()

    def tidied(text: str) -> str:
        return tidy_links(text, tmp_path)

    assert tidied(f"[a b.py](file://{root}/a%20b.py#L1-L4)") == "`a b.py:1-4`"
    assert tidied(f"[`f()`](file://{root}/c.py#L3)") == "`f()` (`c.py:3`)"
    assert tidied("[x](file:///etc/hosts)") == "[x](file:///etc/hosts)"


# --- What it may do --------------------------------------------------------------


def _call(kind: str, path: Path) -> Dict[str, Any]:
    return {"kind": kind, "locations": [{"path": str(path)}]}


def test_without_a_sandbox_only_its_worktree_is_written(agy: Fake, tree: Path) -> None:
    agent, shell = Antigravity(), {"rawInput": {"CommandLine": "ls"}}
    may = agent._may

    assert may(_call("edit", tree / "a.py"), tree, True, False) is True
    assert may(_call("edit", tree.parent / "a.py"), tree, True, False) is False
    assert may(_call("edit", tree / "a.py"), tree, False, False) is False
    assert may(_call("read", tree / "a.py"), tree, False, False) is True
    assert may({"kind": "execute", **shell}, tree, False, False) is False


def test_a_project_can_forbid_commands(
    agy: Fake, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(antigravity, "task_shell", lambda: False)
    for sandboxed in (True, False):
        monkeypatch.setattr(confine, "available", lambda on=sandboxed: on)
        call = {"kind": "execute", "rawInput": {"CommandLine": "ls"}}
        assert Antigravity()._may(call, tree, True, False) is False
        assert Antigravity()._own_mode(True, False) == "accept-edits"


needs_sandbox = pytest.mark.skipif(
    sys.platform != "darwin", reason="macOS has the sandbox"
)


def _write(path: Path, cwd: Path, **may: Any) -> bool:
    argv = confine.confined(["/usr/bin/touch", str(path)], cwd, **may)
    return subprocess.run(argv, cwd=cwd, capture_output=True).returncode == 0


@needs_sandbox
def test_the_sandbox_holds_writes_to_the_worktree() -> None:
    # Not in the temporary folder, which may always be written.
    import tempfile

    here = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory(dir=here, prefix=".confine-") as folder:
        root = Path(folder)
        tree, data = root / "tree", root / "data"
        tree.mkdir()
        data.mkdir()
        may = {"data": [data], "kept": [data / "settings.json"]}

        assert _write(tree / "a", tree, edit=True, **may)
        assert not _write(root / "b", tree, edit=True, **may)
        assert not _write(tree / "c", tree, edit=False, **may)
        assert _write(data / "d", tree, edit=False, **may)
        assert not _write(data / "settings.json", tree, edit=True, **may)
        # What it starts is held too.
        shell = ["/bin/sh", "-c", f"touch '{root}/e' || touch '{tree}/f'"]
        subprocess.run(
            confine.confined(shell, tree, edit=True), cwd=tree, capture_output=True
        )
        assert not (root / "e").exists() and (tree / "f").exists()


@needs_sandbox
def test_in_the_sandbox_it_is_not_refused(
    agy: Fake, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refusal ends its turn; the sandbox decides instead."""

    monkeypatch.setattr(confine, "available", lambda: True)
    agy.does("ask")
    run = _run(Antigravity(), tree, edit=False, session=None)

    assert run.text == "Touched it." and agy.mode() == "accept-edits"


@needs_sandbox
def test_a_question_in_the_sandbox_changes_no_file(
    agy: Fake, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(confine, "available", lambda: True)
    agy.does("edit")
    (tree / "a.py").write_text("old\n")
    _run(Antigravity(), tree, edit=False, session=None)

    assert (tree / "a.py").read_text() == "old\n"


def test_the_app_itself_gets_its_tools_and_no_sandbox(
    agy: Fake, tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(confine, "available", lambda: True)
    agent = Antigravity()
    agent.runs_app = True
    own = {"kind": "execute", "rawInput": {"ServerName": "codenib", "ToolName": "x"}}

    assert agent._argv(tree, True)[-1] == "acp" and len(agent._argv(tree, True)) == 2
    assert agent._may(own, tree, True, False) is True
    assert agent._servers()[0]["name"] == "codenib"


@pytest.mark.parametrize("before", ["", "Looked at {it}.\n\n", '{"draft": 1}\n'])
def test_a_result_is_read_whole_and_not_an_object_inside_it(before):
    from codenib.annotations.agents import _structured

    result = {"results": [{"annotation": "A", "answer": "yes", "on": {"line": 3}}]}
    said = f"{before}```json\n{json.dumps(result, indent=1)}\n```"
    assert _structured(said) == result
