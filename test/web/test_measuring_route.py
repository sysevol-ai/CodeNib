# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A thread shows what a measuring service holds of a search."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("mcp")

from codenib.annotations.tasks import TaskStore  # noqa: E402
from codenib.tune import loop, service  # noqa: E402
from codenib.web import annotations as routes  # noqa: E402
from codenib.web import app as web_app  # noqa: E402

TOKEN = "test-session-token"
SERVER = """\
import json, sys
from mcp.server import MCPServer

server = MCPServer("measuring-stub")


@server.resource("measure://searches", mime_type="application/json")
def searches() -> str:
    held = json.load(open(sys.argv[1]))
    listed = [{"id": key, "title": one.get("title", key), "state": one.get("state", "ended")}
              for key, one in held.items()]
    return json.dumps({"schema": 1, "searches": listed})


@server.resource("measure://searches/{search}", mime_type="application/json")
def one(search: str) -> str:
    return json.dumps(json.load(open(sys.argv[1]))[search])


server.run("stdio")
"""


def record(*versions: dict, state: str = "running") -> dict:
    return {
        "schema": 1,
        "title": "Row softmax",
        "state": state,
        "kernel": {"function": "softmax_rows", "path": "kernels/softmax.cu"},
        "chips": [
            {"id": "cuda", "name": "H100 PCIe", "machine": "gpu-box", "before": 1.84}
        ],
        "versions": list(versions),
    }


def version(name: str, **found: object) -> dict:
    return {
        "id": name,
        "title": f"Version {name}",
        "why": "",
        "path": "kernels/softmax.cu",
        "diff": "",
        "on": {"cuda": found},
    }


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    path = tmp_path / "repo"
    path.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (path, "t/kernels"),
            page=lambda repo_id, page_id: {},
            pages=lambda repo_id: [],
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    return path


@pytest.fixture
def held(tmp_path: Path, repo: Path) -> Path:
    """What the person's one measuring service holds, as a file to rewrite."""

    script, held = tmp_path / "server.py", tmp_path / "held.json"
    script.write_text(SERVER)
    held.write_text(json.dumps({"s-1": record(version("p1", state="measuring"))}))
    home = tmp_path / "state"
    home.mkdir(exist_ok=True)
    command = [sys.executable, str(script), str(held)]
    (home / service.FILE).write_text(
        json.dumps({"services": {"gpu-box": {"command": command}}})
    )
    return held


@pytest.fixture
def client(repo: Path) -> TestClient:
    return TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )


def said_by_its_agent(tasks: TaskStore, task: str, repo: Path, **asked: str) -> tuple:
    """What CodeNib answers the agent of a thread that asks to show a search."""

    return loop.Listener(tasks, task, repo)._found({"do": "show", **asked})


def test_a_session_makes_its_thread_show_the_search_it_works_in(client, repo, held):
    """The agent of a thread says which search it works in; CodeNib reads it
    at the service, and the window reads it again as the search goes on."""

    assert "show SERVICE SEARCH" in loop.hint(repo) and "gpu-box" in loop.hint(repo)
    tasks = TaskStore(repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id
    url = f"/api/repos/kernels/tasks/{task}/search"
    assert client.post(url).status_code == 409  # it shows none yet

    ok, said = said_by_its_agent(tasks, task, repo, service="gpu-box", search="s-1")
    assert ok and "The person follows Row softmax in this thread" in said, said
    trials = client.get(f"/api/repos/kernels/tasks/{task}").json()["trials"]
    assert (
        trials["source"]["service"] == "gpu-box" and trials["source"]["search"] == "s-1"
    )
    assert trials["versions"][0]["on"]["cuda"] == {"state": "measuring"}

    # The service goes on; read again, the thread shows what it holds now.
    timed = version(
        "p1", state="timed", verdict="faster", saved=0.31, evidence="job-7f3a"
    )
    held.write_text(json.dumps({"s-1": record(timed, state="ended")}))
    again = client.post(url)
    assert again.status_code == 200, again.text
    again = again.json()["trials"]
    assert again["state"] == "ended"
    assert again["versions"][0]["on"]["cuda"]["evidence"] == "job-7f3a"
    assert client.get(f"/api/repos/kernels/tasks/{task}").json()["trials"] == again

    # As a turn of the thread's agent ends, the record is left as the service
    # has it, and nothing is measured on this machine into it.
    loop.Tune(tasks, task).settle(repo)
    assert tasks.get(task).trials == again
    with pytest.raises(loop.TuneError, match="a search that gpu-box measures"):
        loop.Tune(tasks, task).start(repo, {})


def test_it_names_a_service_of_the_persons_and_a_search_that_is_held(
    client, repo, held
):
    tasks = TaskStore(repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id
    ok, said = said_by_its_agent(tasks, task, repo, service="elsewhere", search="s-1")
    assert not ok and "elsewhere" in said
    ok, said = said_by_its_agent(tasks, task, repo, service="gpu-box", search="none")
    assert not ok and "gpu-box does not have" in said
    assert "gpu-box holds: s-1 (Row softmax)" in said  # what it could have meant
    assert tasks.get(task).trials == {}


def test_a_read_that_fails_leaves_what_was_shown(client, repo, held):
    tasks = TaskStore(repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id
    assert said_by_its_agent(tasks, task, repo, service="gpu-box", search="s-1")[0]
    shown = tasks.get(task).trials
    broken = record(version("p1", state="timed"))  # timed, and no word of what it saves
    held.write_text(json.dumps({"s-1": broken}))
    failed = client.post(f"/api/repos/kernels/tasks/{task}/search")
    assert failed.status_code == 502
    assert "gpu-box" in failed.json()["detail"]
    assert "does not say what it saves" in failed.json()["detail"]
    assert tasks.get(task).trials == shown


def test_a_read_again_does_not_undo_the_search_its_agent_named_since(
    client, repo, held, monkeypatch
):
    """The window's read of a search is under way when the thread's agent names
    another one. What comes back is of a search the thread no longer follows:
    kept, it would be the one read again from then on."""

    both = {
        "s-1": record(version("p1", state="measuring")),
        "s-2": record(version("q1", state="measuring")),
    }
    held.write_text(json.dumps(both))
    tasks = TaskStore(repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id
    assert said_by_its_agent(tasks, task, repo, service="gpu-box", search="s-1")[0]

    read, named = service.read, []

    async def answers_late(name: str, search: str) -> dict:
        found = await read(name, search)
        if search == "s-1" and not named:
            # The service has answered the window. Before that answer is kept,
            # the agent's own `tune show` runs from its start to its end.
            named.append(None)
            named[0] = await asyncio.to_thread(
                said_by_its_agent, tasks, task, repo, service="gpu-box", search="s-2"
            )
        return found

    monkeypatch.setattr(service, "read", answers_late)
    url = f"/api/repos/kernels/tasks/{task}/search"
    answered = client.post(url)
    assert named and named[0] and named[0][0], named
    assert answered.status_code == 200, answered.text
    assert answered.json()["trials"]["source"]["search"] == "s-2"
    shown = tasks.get(task).trials
    assert shown["source"]["search"] == "s-2" and shown["versions"][0]["id"] == "q1"

    # The next read is of the search the agent named, and is kept.
    both["s-2"] = record(version("q1", state="wrong"), state="ended")
    held.write_text(json.dumps(both))
    assert client.post(url).status_code == 200
    shown = tasks.get(task).trials
    assert shown["source"]["search"] == "s-2" and shown["state"] == "ended"

    # Nor does a read make a thread show a search when it shows none by then.
    tasks.update(task, trials={})
    following = {"service": "gpu-box", "search": "s-2"}
    assert service.show(tasks, task, dict(shown), following) == {}
    assert tasks.get(task).trials == {}


def test_what_was_measured_here_is_not_replaced(client, repo, held):
    tasks = TaskStore(repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id
    here = {
        "chips": [{"id": "cpu", "name": "Intel Xeon", "before": 1.9}],
        "versions": [],
    }
    tasks.update(task, trials=here)
    ok, said = said_by_its_agent(tasks, task, repo, service="gpu-box", search="s-1")
    assert not ok and "measured on this machine" in said
    assert client.post(f"/api/repos/kernels/tasks/{task}/search").status_code == 409
    assert tasks.get(task).trials == here
    # Nor by a search that was read while the thread began to measure here.
    found = {
        "chips": [],
        "versions": [],
        "source": {"service": "gpu-box", "search": "s-1"},
    }
    assert service.show(tasks, task, found) == here


def test_nothing_here_measures_into_a_search_or_moves_its_files(client, repo, held):
    """The versions of a search are at the service: none is put into the
    worktree, kept or measured from here, whatever the agent or a caller asks."""

    kernel = repo / "kernels" / "softmax.cu"
    kernel.parent.mkdir()
    kernel.write_text("the kernel as the worktree has it\n")
    timed = version("p1", state="timed", verdict="faster", saved=0.31)
    timed["files"] = [{"path": "kernels/softmax.cu", "diff": ""}]
    held.write_text(json.dumps({"s-1": record(timed)}))
    tasks = TaskStore(repo)
    task = tasks.create(["01mavezrphh9abyn9ttjn7rd1b"], "change").id
    assert said_by_its_agent(tasks, task, repo, service="gpu-box", search="s-1")[0]
    shown = tasks.get(task).trials
    assert shown["versions"][0]["files"][0]["path"] == "kernels/softmax.cu"

    listener = loop.Listener(tasks, task, repo)
    for asked in (
        {"do": "use", "version": "0"},  # would take the record's files away
        {"do": "use", "version": "p1"},
        {"do": "try", "title": "One more"},
        {"do": "probe", "title": "Without its arithmetic"},
        {"do": "start", "launch": {}},
    ):
        ok, said = listener._found(asked)
        assert not ok and "a search that gpu-box measures" in said, (asked, said)
    ok, said = listener._found({"do": "list"})
    assert ok and "as gpu-box holds it, with 1 versions" in said, said

    kept = client.post(f"/api/repos/kernels/tasks/{task}/versions/p1/keep")
    assert kept.status_code == 409, kept.text
    assert "gpu-box holds these versions" in kept.json()["detail"]

    assert kernel.read_text() == "the kernel as the worktree has it\n"
    assert tasks.get(task).trials == shown


def test_no_service_named_no_word_of_one(repo):
    assert loop.hint(repo) == ""
