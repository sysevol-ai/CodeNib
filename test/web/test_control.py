# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""``codenib app``: a running project's threads, driven by another program."""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from codenib.annotations import letters
from codenib.cli import main
from codenib.control import client, services
from codenib.control.services import ControlError, Service
from codenib.web import app as web_app
from codenib.web import control

from .test_threads_together import Shop, _bash, shop  # noqa: F401


@pytest.fixture
def served(shop: Shop, monkeypatch: pytest.MonkeyPatch):  # noqa: F811
    monkeypatch.setenv(services.KEY_ENV, "limited")
    monkeypatch.setattr(control, "_check_agent", lambda agent, effort: None)
    control._starts.clear()
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            web_app.app, port=port, lifespan="off", log_level="error", loop="asyncio"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    services.announce(
        Service(
            path=str(shop.repo),
            name="t/shop",
            repo_id=shop.name,
            api=f"http://127.0.0.1:{port}",
            key="limited",
            pid=os.getpid(),
        )
    )
    yield shop
    server.should_exit = True
    thread.join(10)


def _named(line: str) -> str:
    return next(word for word in line.split() if "#" in word)


def test_a_thread_is_started_read_told_and_handed_over(
    served: Shop, capsys, monkeypatch
) -> None:
    words = ["app", "start", "-p", "shop", "Add. RUN: echo four >> list.txt"]
    monkeypatch.setattr("sys.argv", ["codenib", *words])
    assert not main()
    one = _named(capsys.readouterr().out)
    assert one.startswith("t/shop#")
    said = client.wait([one], timeout=60)
    assert "waiting for the person to review its change" in said
    assert "Claude is done." in said

    text = client.read(one)
    assert "--- person:\nAdd. RUN:" in text and "list.txt +1 -0" in text
    seen = int(text.rsplit("Read to ", 1)[1].split(";")[0])
    client.send(one, "More. RUN: echo five > list.txt")
    client.wait([one], timeout=60)
    later = client.read(one, since=seen)
    assert "More." in later and "person:\nAdd. RUN" not in later
    assert "list.txt +1 -3" in later

    client.hand_over(one, "codex", "Check. RUN: true")
    assert "Codex is done." in client.wait([one], timeout=60)
    assert "[Codex]" in client.threads()

    fork = _named(client.start("On. RUN: true", agent="codex", parent=one))
    client.wait([fork], timeout=60)
    assert f"from #{one.split('#')[1]}" in client.threads("t/shop")
    # The window says that these words were not typed in it.
    assert served.task(_whole_id(served, one)).by == control.BY


def _whole_id(shop: Shop, name: str) -> str:  # noqa: F811
    end = name.split("#")[1]
    got = shop.http.get(f"/api/repos/{shop.name}/annotations").json()["tasks"]
    return next(t["id"] for t in got if letters.short(t["id"]) == end)


def test_its_key_opens_nothing_the_person_decides(served: Shop) -> None:
    one = _whole_id(served, _named(client.start("Add. RUN: echo four >> list.txt")))
    served.rest(one)
    key = {services.HEADER: "limited", "X-CodeNib-Session": "limited"}
    base = f"/api/repos/{served.name}/tasks/{one}"
    for path, body in (
        ("/accept", {"mode": "merge"}),
        ("/messages", {"text": "hi"}),
        ("/answer", {"id": "x", "allow": True}),
    ):
        assert served.http.post(base + path, json=body, headers=key).status_code == 403
    there = f"/api/control/{served.name}"
    assert served.http.get(there, headers=key).status_code == 200
    assert served.http.get(there).status_code == 403
    web = {**key, "Origin": "https://example.com"}
    assert served.http.get(there, headers=web).status_code == 403


def test_a_plan_waits_for_the_person(served: Shop) -> None:
    one = _named(client.start("Plan it. RUN: true", plan=True))
    client.wait([one], timeout=60)
    assert "waiting for the person to agree to its plan" in client.threads()
    with pytest.raises(ControlError, match="waits for the person"):
        client.send(one, "Go ahead.")


def test_an_agent_in_a_loop_is_held(served: Shop, monkeypatch) -> None:
    monkeypatch.setattr(control, "MAX_STARTS", 1)
    client.start("One. RUN: true")
    with pytest.raises(ControlError, match="within an hour"):
        client.start("Two. RUN: true")


def test_only_live_projects_are_listed_and_only_for_their_user(
    served: Shop, tmp_path: Path
) -> None:
    ended = subprocess.Popen(["true"])
    ended.wait()
    gone = services.announce(
        Service(str(tmp_path / "x"), "x/x", "x", "http://127.0.0.1:1", "k", ended.pid)
    )
    assert [s.name for s in services.running()] == ["t/shop"]
    assert not gone.exists()
    file = services.folder() / f"{os.getpid()}.json"
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    with pytest.raises(ControlError, match="is not open"):
        services.find("other")


def test_opening_a_project_asks_the_app(served: Shop, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ControlError, match="not running"):
        services.open_project(str(other), timeout=1)
    services._write(services.folder() / services.APP_FILE, {"pid": os.getpid()})

    def app() -> None:
        asked = services.folder() / "open"
        while not (found := list(asked.glob("*.json"))):
            time.sleep(0.05)
        path = json.loads(found[0].read_text())["open"]
        found[0].unlink()
        answer = {"error": f"{path} is not a project"}
        services._write(found[0].with_suffix(".said.json"), answer)

    threading.Thread(target=app, daemon=True).start()
    with pytest.raises(ControlError, match="is not a project"):
        services.open_project(str(other), timeout=10)
    assert services.open_project(str(served.repo)).name == "t/shop"


def test_codenib_itself_is_told_what_it_is_from_its_first_turn(
    served: Shop, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.annotations import runner
    from codenib.annotations.agents import ClaudeCode
    from codenib.control import home

    monkeypatch.setattr(home, "folder", lambda: served.repo)
    agent = ClaudeCode()
    agent.trusted = agent.runs_app = True
    assert runner.own_system(agent) == home.SYSTEM_PROMPT
    # It has threads do the work: no shell, and nothing to edit with.
    tools = agent._tools(edit=True).split(",")
    assert not {"Bash", "Edit", "Write"} & set(tools)


def test_the_tools_say_what_the_command_line_says(served: Shop) -> None:
    pytest.importorskip("mcp")
    import asyncio

    from codenib.control.mcp_server import build_server

    names = {t.name for t in asyncio.run(build_server().list_tools())}
    assert {"start_thread", "hand_over_thread", "wait_for_threads"} <= names
    assert not any("merge" in n or "accept" in n or "allow" in n for n in names)

    # A refusal says why: the agent can put it right, or tell the person.
    from mcp.server.mcpserver.exceptions import ToolError

    async def call(name: str, **given):
        return await build_server().call_tool(name, given)

    with pytest.raises(ToolError, match="nothing"):
        asyncio.run(call("read_thread", thread="nothing#000000"))


def test_a_plan_is_not_carried_out_in_a_thread_started_from_it(served: Shop) -> None:
    one = _named(client.start("Plan it. RUN: true", plan=True))
    client.wait([one], timeout=60)
    with pytest.raises(ControlError, match="waits for the person"):
        client.start("Go ahead. RUN: echo four >> list.txt", parent=one)
    # Another agent may still say what it thinks of the plan.
    other = _named(client.start("Judge it. RUN: true", parent=one, plan=True))
    assert f"from #{one.split('#')[1]}" in client.wait([other], timeout=60)


def test_a_thread_that_asks_the_person_goes_on_asking(served: Shop) -> None:
    one = _named(client.start("Add. RUN: echo four >> list.txt"))
    client.wait([one], timeout=60)
    whole = _whole_id(served, one)
    served.post(f"/tasks/{whole}/settings", {"mode": "manual"})
    # Codex asks nobody, so only the person may put it in here.
    with pytest.raises(ControlError, match="asks the person"):
        client.hand_over(one, "codex", "Go on. RUN: true")
    assert served.task(whole).agent == "claude-code"
    assert served.task(whole).mode == "manual"
    fork = _named(client.start("On. RUN: true", parent=one))
    client.wait([fork], timeout=60)
    assert served.task(_whole_id(served, fork)).mode == "manual"


def test_a_thread_is_named_with_any_words(served: Shop) -> None:
    with pytest.raises(ControlError, match="no thread"):
        client.send("t/shop#no such", "hi")
    with pytest.raises(ControlError, match="no thread"):
        client.stop("t/shop#no such")
