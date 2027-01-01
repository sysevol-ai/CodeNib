# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A card over HTTP: written, moved, started, and held to its limits."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.web import annotations as routes
from codenib.web import app as web_app

TOKEN = "test-session-token"
URL = "/api/repos/shop"
STUCK_SECONDS = 60
# Writes the files its request names ("Write one.txt"), and takes away those it
# is told to put back, unless the request says it is stubborn.
CLAUDE = textwrap.dedent(
    """
    import json, re, sys
    from pathlib import Path
    argv = sys.argv[1:]
    if "--input-format" in argv:
        prompt = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
    else:
        prompt = sys.stdin.read()
    log = Path(__file__).with_name("prompts.txt")
    with log.open("a") as stream:
        stream.write(prompt + "\\n=====\\n")
    def emit(record):
        print(json.dumps(record), flush=True)
    emit({"type": "system", "subtype": "init", "session_id": "s"})
    if "Put those files back" in prompt:
        if "stubborn" not in log.read_text():
            for name in re.findall(r"^- `(.+)`$", prompt, flags=re.M):
                Path(name).unlink()
    else:
        for name in re.findall(r"Write (\\S+\\.txt)", prompt):
            Path(name).parent.mkdir(exist_ok=True)
            Path(name).write_text(name)
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    emit({"type": "result", "subtype": "success", "result": "ok",
          "usage": {"input_tokens": 10, "output_tokens": 1},
          "structured_output":
          {"results": [{"annotation": i, "answer": "Wrote it."} for i in ids]}})
    """
)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODENIB_TASK_WORKTREES", str(tmp_path / "worktrees"))
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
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


def _card(client: TestClient, text: str, **more: object) -> str:
    made = client.post(f"{URL}/board/cards", json={"text": text, **more})
    assert made.status_code == 200, made.text
    return made.json()["id"]


def _cards(client: TestClient) -> list:
    return client.get(f"{URL}/annotations").json()["cards"]


def _done(client: TestClient, card: str) -> dict:
    """Start the card and wait for its change."""

    started = client.post(f"{URL}/board/cards/{card}/start")
    assert started.status_code == 200, started.text
    deadline = time.time() + STUCK_SECONDS
    while time.time() < deadline:
        task = client.get(f"{URL}/tasks/{started.json()['id']}").json()
        if task["status"] not in ("queued", "running"):
            return task
        time.sleep(0.05)
    raise AssertionError(f"still {task['status']}: {task['progress']}")


def test_cards_are_written_moved_and_deleted(client: TestClient) -> None:
    one, two = _card(client, "One"), _card(client, "Two", only=["src"])
    assert [c["text"] for c in _cards(client)] == ["One", "Two"]

    moved = client.post(f"{URL}/board/cards/{two}/move", json={"index": 0})
    assert moved.status_code == 200, moved.text
    kept = client.put(f"{URL}/board/cards/{one}", json={"text": "1", "command": "ls"})
    assert kept.json()["limits"] == {"command": "ls"}
    assert [c["text"] for c in _cards(client)] == ["Two", "1"]

    assert client.delete(f"{URL}/board/cards/{two}").status_code == 200
    assert client.post(f"{URL}/board/cards/{two}/start").status_code == 409
    assert client.get(f"{URL}/annotations").json()["tasks"] == []


def test_a_bad_card_is_refused(client: TestClient) -> None:
    for wrong in ({"only": ["../x"]}, {"agent": "nobody"}, {"effort": "wild"}):
        made = client.post(f"{URL}/board/cards", json={"text": "One", **wrong})
        assert made.status_code in (400, 422), made.text
    assert _cards(client) == []


def test_a_change_within_its_limits(client: TestClient, tmp_path: Path) -> None:
    card = _card(
        client, "Write src/one.txt", only=["src"], command="test -f src/one.txt"
    )
    task = _done(client, card)

    assert task["status"] == "needs_review", task["error"]
    assert task["limits"]["outside"] == []
    assert task["checks"]["status"] == "passed"
    assert task["checks"]["command"] == "test -f src/one.txt"
    prompts = (tmp_path / "prompts.txt").read_text()
    assert "Change only `src`" in prompts and "test -f src/one.txt" in prompts
    assert prompts.count("=====") == 1, "it is not sent back"


def test_a_change_beyond_its_limits_goes_back_once(client: TestClient) -> None:
    task = _done(
        client, _card(client, "Write src/one.txt and Write two.txt", only=["src"])
    )
    assert task["limits"]["outside"] == []
    assert [f["path"] for f in task["diff"]["files"]] == ["src/one.txt"]


def test_what_is_still_beyond_them_is_said(client: TestClient, tmp_path: Path) -> None:
    card = _card(client, "stubborn: Write src/one.txt, Write two.txt", only=["src"])
    task = _done(client, card)

    assert task["status"] == "needs_review", "the person decides"
    assert task["limits"] == {"only": ["src"], "outside": ["two.txt"]}
    assert (tmp_path / "prompts.txt").read_text().count("=====") == 2
