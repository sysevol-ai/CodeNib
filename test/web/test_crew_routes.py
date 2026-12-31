# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A crew over HTTP: planned, started on a go, watched, and one change."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.annotations import crew, runner
from codenib.annotations.runner import dispatch
from codenib.web import annotations as routes
from codenib.web import app as web_app

TOKEN = "test-session-token"
URL = "/api/repos/shop"
# How long a crew may take before it counts as stuck. It takes a few seconds
# alone, and half a minute on a machine that runs 64 tests at once.
STUCK_SECONDS = 60
# Plans two parts, or writes the file its part names.
CLAUDE = textwrap.dedent(
    """
    import json, re, sys, time
    from pathlib import Path
    argv = sys.argv[1:]
    if "--input-format" in argv:
        prompt = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
    else:
        prompt = sys.stdin.read()
    def emit(record):
        print(json.dumps(record), flush=True)
    emit({"type": "system", "subtype": "init"})
    done = {"type": "result", "subtype": "success", "result": "ok",
            "usage": {"input_tokens": 10, "output_tokens": 1}}
    if "--json-schema" in argv and '"parts"' in argv[argv.index("--json-schema") + 1]:
        part = lambda n: {"title": n, "task": "Write " + n + ".txt", "files": [n + ".txt"],
                          "symbols": [], "after": []}
        emit({**done, "structured_output": {"summary": "Two files.",
              "parts": [part("one"), part("two")]}})
        sys.exit()
    time.sleep(0.5)
    for name in re.findall(r"Write (\\w+).txt", prompt.split("## Annotation")[-1])[:1]:
        Path(name + ".txt").write_text(name)
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    emit({**done, "structured_output":
          {"results": [{"annotation": i, "answer": "Wrote it."} for i in ids]}})
    """
)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODENIB_TASK_WORKTREES", str(tmp_path / "worktrees"))
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    monkeypatch.setattr(crew, "TICK_SECONDS", 0.05)
    path = tmp_path / "shop"
    path.mkdir()
    (path / "README.md").write_text("# shop\n")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "."],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", "-C", str(path), *args], check=True)
    script = tmp_path / "claude.py"
    script.write_text(CLAUDE)
    launcher = tmp_path / "claude"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("CODENIB_CLAUDE_EXECUTABLE", str(launcher))
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (path, "t/shop"),
            page=lambda repo_id, page_id: {},
            pages=lambda repo_id: [],
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    return path


@pytest.fixture
def client(repo: Path) -> TestClient:
    return TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )


def _plan(client: TestClient) -> str:
    goal = client.post(
        f"{URL}/annotations", json={"kind": "request", "text": "Two files", "on": {}}
    ).json()
    made = client.post(f"{URL}/crews", json={"annotation": goal["id"]})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def _until(client: TestClient, lead: str, *stages: str) -> dict:
    """Wait as the window does: it reads the notes over and over, and each
    read also looks for tasks a restart cut off."""

    deadline = time.time() + STUCK_SECONDS
    while time.time() < deadline:
        client.get(f"{URL}/annotations")
        task = client.get(f"{URL}/tasks/{lead}").json()
        if task["stage"] in stages:
            return task
    raise AssertionError(f"still {task['stage']!r}: {task['progress']}")


def _ended(client: TestClient, lead: str) -> dict:
    """Wait for the task alone, with nothing else looking for waiting tasks."""

    deadline = time.time() + STUCK_SECONDS
    while True:
        task = client.get(f"{URL}/tasks/{lead}").json()
        if task["status"] not in ("queued", "running"):
            return task
        assert time.time() < deadline, f"still {task['status']}: {task['progress']}"
        time.sleep(0.05)


def test_a_crew_from_goal_to_change(client: TestClient) -> None:
    lead = _plan(client)
    ready = _until(client, lead, "ready", "")
    assert ready["stage"] == "ready", ready["error"]
    report = client.get(f"{URL}/crews/{lead}").json()
    assert [p["title"] for p in report["parts"]] == ["one", "two"]

    assert client.post(f"{URL}/crews/{lead}/start", json={}).status_code == 200
    done = _until(client, lead, "")

    assert (done["status"], done["error"]) == ("needs_review", "")
    assert [f["path"] for f in done["diff"]["files"]] == ["one.txt", "two.txt"]
    report = client.get(f"{URL}/crews/{lead}").json()
    assert {p["state"] for p in report["parts"]} == {"in"}
    assert report["measured"]["usage"]["input_tokens"] == 30
    again = client.post(f"{URL}/crews/{lead}/start", json={})
    assert again.status_code == 409


def test_one_agent_instead(client: TestClient) -> None:
    lead = _plan(client)
    _until(client, lead, "ready")
    task = client.post(f"{URL}/crews/{lead}/solo").json()
    assert (task["crew"], task["stage"]) == ("", "")
    assert _ended(client, lead)["status"] != "failed"


@pytest.mark.parametrize("then", ["solo", "start"])
def test_a_choice_made_as_the_planning_ends_is_not_lost(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, then: str
) -> None:
    """The plan shows before its thread has tidied up. What the person chooses
    in between still starts, with nothing else looking for waiting tasks."""

    remove = runner._remove_worktree

    def slowly(repo: Path, path: Path, shared: bool = False) -> None:
        if path.name == "reading" and path.exists():
            time.sleep(0.5)
        remove(repo, path, shared)

    monkeypatch.setattr(runner, "_remove_worktree", slowly)
    lead = _plan(client)
    _until(client, lead, "ready")
    assert client.post(f"{URL}/crews/{lead}/{then}", json={}).status_code == 200
    assert _ended(client, lead)["status"] != "failed"


def test_a_crew_needs_the_session_key_and_a_crew(client: TestClient) -> None:
    assert client.get(f"{URL}/crews/01ARZ3NDEKTSV4RRFFQ69G5FAV").status_code == 404
    client.headers.pop("X-CodeNib-Session")
    assert client.post(f"{URL}/crews", json={"annotation": "x"}).status_code in (
        401,
        403,
    )


def test_a_task_found_queued_and_launched_runs_once(
    repo: Path, client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    note = client.post(
        f"{URL}/annotations", json={"kind": "change", "text": "Write one.txt", "on": {}}
    ).json()
    task = dispatch(repo, [note["id"]], wait=True)
    started = []
    monkeypatch.setattr(routes, "_start", lambda space, i, *a, **k: started.append(i))
    space = routes.Space(repo=repo, repo_id="shop", name="t/shop")
    try:
        routes._recover(repo, None, space)
        assert routes._launch(space, task.id, None) is False
        assert started == [task.id]
    finally:
        routes._running.discard(task.id)
        routes._busy.clear()
