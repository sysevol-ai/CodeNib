# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A card over HTTP: written, moved, started, and held to its limits."""

from __future__ import annotations

import subprocess
import sys
import textwrap
import time
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.annotations import TaskStore
from codenib.annotations.model import new_id
from codenib.web import annotations as routes
from codenib.web import app as web_app

TOKEN = "test-session-token"
URL = "/api/repos/shop"
STUCK_SECONDS = 60
# Writes the files its request names ("Write one.txt"), and takes away those it
# is told to put back, unless the request says it is stubborn. "opus writes
# one.txt" is for that model only, and "opus breaks" ends its run with an error.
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
    model = argv[argv.index("--model") + 1] if "--model" in argv else "none"
    if model + " breaks" in prompt:
        emit({"type": "result", "subtype": "error_during_execution",
              "is_error": True, "result": "usage limit reached"})
        sys.exit(1)
    if "Put those files back" in prompt:
        if "stubborn" not in log.read_text():
            for name in re.findall(r"^- `(.+)`$", prompt, flags=re.M):
                Path(name).unlink()
    else:
        for name in re.findall(rf"(?:Write|{model} writes) (\\S+\\.txt)", prompt):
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
    return _ended(client, started.json()["id"])


def _ended(client: TestClient, task_id: str) -> dict:
    deadline = time.time() + STUCK_SECONDS
    while time.time() < deadline:
        task = client.get(f"{URL}/tasks/{task_id}").json()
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


def test_versions_are_made_and_one_is_picked(client: TestClient, repo: Path) -> None:
    text = "opus writes src/a.txt, haiku writes src/b.txt, sonnet breaks"
    models = [{"model": "haiku"}, {"model": "sonnet"}]
    card = _card(client, text, model="opus", takes=models, command="test -f src/a.txt")
    assert client.get(f"{URL}/annotations").json()["takes"] == 3
    _done(client, card)
    made = client.get(f"{URL}/annotations").json()["tasks"]
    one, two, three = sorted(
        (_ended(client, t["id"]) for t in made), key=lambda t: t["take"]["n"]
    )

    assert [t["model"] for t in (one, two, three)] == ["opus", "haiku", "sonnet"]
    # One that breaks, or does not pass, takes nothing from the others.
    assert [t["status"] for t in (one, two)] == ["needs_review"] * 2
    assert (three["status"], three["take"]["of"]) == ("failed", 3)
    assert [t["checks"]["status"] for t in (one, two)] == ["passed", "failed"]

    merged = client.post(f"{URL}/tasks/{one['id']}/accept", json={"mode": "merge"})
    assert merged.status_code == 200, merged.text
    assert (repo / "src" / "a.txt").exists() and not (repo / "src" / "b.txt").exists()
    assert _ended(client, two["id"])["take"]["picked"] is False
    back = client.post(f"{URL}/board/takes/{two['id']}/back")
    assert back.json()["status"] == "needs_review", back.text
    assert client.post(f"{URL}/board/takes/{two['id']}/back").status_code == 409


def test_versions_come_together_and_are_named_together(
    client: TestClient, repo: Path
) -> None:
    card = _card(client, "opus writes src/a.txt", model="opus", takes=[{}, {}])
    _done(client, card)
    made = client.get(f"{URL}/annotations").json()["tasks"]
    ids = {_ended(client, t["id"])["id"] for t in made}
    store = TaskStore(repo)
    # So many since that only the last of the three is among the latest.
    for _ in range(19):
        late = store.draft([], "change")
        late.status = "rejected"
        store.save(late)
    shown = client.get(f"{URL}/annotations").json()["tasks"]
    assert ids <= {t["id"] for t in shown} and len(shown) == 22

    one = min(ids)
    named = client.patch(f"{URL}/tasks/{one}", json={"title": "Write it"})
    assert named.status_code == 200, named.text
    shown = client.get(f"{URL}/annotations").json()["tasks"]
    assert {t["title"] for t in shown if t["id"] in ids} == {"Write it"}

    none = client.post(f"{URL}/board/takes/{one}/none")
    assert none.status_code == 200, none.text
    shown = client.get(f"{URL}/annotations").json()["tasks"]
    assert {t["status"] for t in shown if t["id"] in ids} == {"rejected"}


def test_versions_that_would_ask_are_refused(client: TestClient) -> None:
    for wrong in (
        {"mode": "acceptEdits", "takes": [{}]},
        {"takes": [{"mode": "plan"}]},
        {"takes": [{}, {}, {}]},
        {"takes": [{"agent": "nobody"}]},
    ):
        made = client.post(f"{URL}/board/cards", json={"text": "One", **wrong})
        assert made.status_code in (400, 422), made.text
    assert _cards(client) == []


def test_answers_are_compared_as_part_of_their_card(
    client: TestClient, repo: Path
) -> None:
    _done(client, _card(client, "What is in src?", takes=[{}]))
    made = client.get(f"{URL}/annotations").json()["tasks"]
    one, two = (_ended(client, t["id"]) for t in made)
    assert (one["status"], two["status"]) == ("done", "done")

    url = f"{URL}/board/takes/{one['id']}/compare"
    assert client.post(url, json={"mode": "plan"}).status_code == 422
    assert client.post(url, json={"agent": "nobody"}).status_code == 400
    begun = client.post(url, json={"mode": "auto"})
    assert begun.status_code == 200, begun.text
    done = _ended(client, begun.json()["id"])
    assert (done["status"], done["take"]) == ("done", {})
    assert set(done["compares"]["versions"]) == {one["id"], two["id"]}

    # Its versions come with it, however many threads began in between.
    tasks, last = TaskStore(repo), done["id"]
    for _ in range(25):
        tasks.save(replace(tasks.get(last), id=new_id(), compares={}))
    tasks.save(replace(tasks.get(last), id=new_id()))
    shown = client.get(f"{URL}/annotations").json()["tasks"]
    assert {one["id"], two["id"]} <= {t["id"] for t in shown}

    # It is no version: nothing is refused or put away for it.
    none = client.post(f"{URL}/board/takes/{one['id']}/none")
    assert none.status_code == 200, none.text
    shown = client.get(f"{URL}/annotations").json()["tasks"]
    assert next(t for t in shown if t["id"] == done["id"])["status"] == "done"


def test_a_card_has_its_versions_compared_by_itself(client: TestClient) -> None:
    refused = {"text": "What is in src?", "takes": [{}], "compare": {"mode": "plan"}}
    assert client.post(f"{URL}/board/cards", json=refused).status_code == 422
    card = _card(client, "What is in src?", takes=[{}], compare={"mode": "auto"})
    assert _cards(client)[0]["compare"]["mode"] == "auto"
    _done(client, card)

    deadline = time.time() + STUCK_SECONDS
    found: list = []
    while not found and time.time() < deadline:
        shown = client.get(f"{URL}/annotations").json()["tasks"]
        found = [t for t in shown if t["compares"]]
        time.sleep(0.05)
    done = _ended(client, found[0]["id"])
    assert (done["status"], len(done["compares"]["versions"])) == ("done", 2)
    shown = client.get(f"{URL}/annotations").json()["tasks"]
    assert len([t for t in shown if t["compares"]]) == 1
