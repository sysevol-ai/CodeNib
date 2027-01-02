# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""Task worktrees over HTTP: events, follow-ups, finishing, dropping."""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.web import annotations as routes
from codenib.web import app as web_app

TOKEN = "test-session-token"
# Claude Code's stream-json, canned: reads calc.py, edits it, answers.
CLAUDE = textwrap.dedent(
    """
    import json, os, re, sys
    from pathlib import Path
    argv = sys.argv[1:]
    if "--input-format" in argv:  # a live turn: stdin stays open
        prompt = json.loads(sys.stdin.readline())["message"]["content"][0]["text"]
    else:
        prompt = sys.stdin.read()
    resume = "--resume" in argv
    flag = "--resume" if resume else "--session-id"
    session = argv[argv.index(flag) + 1] if flag in argv else "none"
    def emit(record):
        record["session_id"] = session
        print(json.dumps(record), flush=True)
    here = os.getcwd()
    import time
    time.sleep(float(os.environ.get("CODENIB_TASK_SLEEP", "0")))
    gate, limit = os.environ.get("CODENIB_TASK_GATE"), time.time() + 60
    while gate and not os.path.exists(gate) and time.time() < limit:
        time.sleep(0.02)
    emit({"type": "system", "subtype": "init"})
    emit({"type": "assistant", "message": {"content": [{"type": "tool_use",
          "name": "Read", "input": {"file_path": here + "/calc.py"}}]}})
    if "Edit" in argv[argv.index("--tools") + 1].split(","):
        path = Path("calc.py")
        if resume:
            path.write_text(path.read_text() + "# " + prompt.splitlines()[-1] + chr(10))
        else:
            path.write_text(path.read_text().replace("a - b", "a + b"))
        emit({"type": "assistant", "message": {"content": [{"type": "tool_use",
              "name": "Edit", "input": {"file_path": here + "/calc.py"}}]}})
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    answer = "Did it."
    if "while your plan waits" in prompt:
        words = prompt.rpartition("Their message:")[2].lower()
        go = "go ahead" in words and "CODENIB_GO_AHEAD" in prompt
        answer = "CODENIB_GO_AHEAD" if go else "1. The plan, revised."
        emit({"type": "assistant", "message": {"content": [
              {"type": "text", "text": answer}]}})
    emit({"type": "result", "subtype": "success", "result": answer,
          "structured_output": {"results": [{"annotation": i, "answer": "Done."}
                                            for i in ids]},
          "usage": {"input_tokens": 1, "output_tokens": 1}})
    """
)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "maintenance.auto=false", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODENIB_TASK_WORKTREES", str(tmp_path / "worktrees"))
    monkeypatch.delenv("CODENIB_TASK_AGENT_COMMAND", raising=False)
    path = tmp_path / "repo"
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    (path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (path / "README.md").write_text("# calc\n")
    _git(path, "add", ".")
    _git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    script = tmp_path / "claude.py"
    script.write_text(CLAUDE)
    launcher = tmp_path / "claude"
    launcher.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setenv("CODENIB_CLAUDE_EXECUTABLE", str(launcher))
    monkeypatch.setenv("CODENIB_CODEX_EXECUTABLE", "false")  # never the real one
    pages = [
        {
            "id": "math",
            "title": "Math",
            "citations": [{"file": "calc.py", "start_line": 1, "end_line": 2}],
        },
        {
            "id": "readme",
            "title": "Readme",
            "citations": [{"file": "README.md", "start_line": 1, "end_line": 1}],
        },
    ]
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (path, "t/calc"),
            page=lambda repo_id, page_id: {
                "id": page_id,
                "title": "Math",
                "markdown": "# Math\n",
                "citations": [],
            },
            pages=lambda repo_id: pages,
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


def _wait(client: TestClient, task_id: str) -> dict:
    deadline = time.time() + 60
    while time.time() < deadline:
        task = client.get(f"/api/repos/calc/tasks/{task_id}").json()
        if task["status"] not in ("queued", "running"):
            return task
        time.sleep(0.05)
    raise AssertionError("the task did not finish")


def _run(client: TestClient, kind: str = "change") -> dict:
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": kind, "text": "Make add add.", "on": {"page": "math"}},
    ).json()
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
    )
    assert task.status_code == 200, task.text
    return _wait(client, task.json()["id"])


def test_tasks_of_one_repository_run_side_by_side(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each change has a worktree of its own, so two run at once, as two agents
    # in two worktrees would. No agent ends before the gate opens.
    gate = tmp_path / "gate"
    monkeypatch.setenv("CODENIB_TASK_GATE", str(gate))
    sent = []
    for text in ("Why does add subtract?", "What else uses add?"):
        annotation = client.post(
            "/api/repos/calc/annotations",
            json={"kind": "question", "text": text, "on": {"page": "math"}},
        ).json()
        task = client.post(
            "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
        )
        assert task.status_code == 200, task.text
        sent.append(task.json()["id"])

    # A task counts as running once its thread starts, so look more than once.
    deadline, states = time.time() + 60, []
    while states != ["running", "running"] and time.time() < deadline:
        time.sleep(0.05)
        states = [
            client.get(f"/api/repos/calc/tasks/{task_id}").json()["status"]
            for task_id in sent
        ]
    gate.touch()

    assert states == ["running", "running"]
    assert [_wait(client, task_id)["status"] for task_id in sent] == ["done", "done"]


def test_a_thread_at_work_is_listed_once(
    client: TestClient, repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Its record is written all the time while its agent works, and so between
    # the two looks at the threads that one answer takes as well.
    gate = tmp_path / "gate"
    monkeypatch.setenv("CODENIB_TASK_GATE", str(gate))
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "question", "text": "Why?", "on": {"page": "math"}},
    ).json()
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
    ).json()["id"]
    follow = routes.follow

    def meanwhile(*args):
        routes.TaskStore(repo).update(task, progress="Reading calc.py")
        return follow(*args)

    monkeypatch.setattr(routes, "follow", meanwhile)
    answer = client.get("/api/repos/calc/annotations").json()
    gate.touch()

    assert [t["id"] for t in answer["tasks"]] == [task]
    assert _wait(client, task)["status"] == "done"


def test_a_task_sent_while_another_runs_waits_and_runs_next(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_SLEEP", "1")
    monkeypatch.setenv("CODENIB_TASK_PARALLEL", "1")
    sent = []
    for text in ("Why does add subtract?", "What else uses add?"):
        annotation = client.post(
            "/api/repos/calc/annotations",
            json={"kind": "question", "text": text, "on": {"page": "math"}},
        ).json()
        task = client.post(
            "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
        )
        assert task.status_code == 200, task.text
        sent.append(task.json()["id"])
    first, second = sent

    # The second waits for the first, then runs on its own.
    assert client.get(f"/api/repos/calc/tasks/{second}").json()["status"] == "queued"
    assert _wait(client, first)["status"] == "done"
    done = _wait(client, second)
    assert done["status"] == "done", done["error"]
    assert (
        done["started"]
        >= client.get(f"/api/repos/calc/tasks/{first}").json()["finished"]
    )
    annotations = client.get("/api/repos/calc/annotations").json()["annotations"]
    assert sum(a["kind"] == "answer" for a in annotations) == 2


def test_events_say_what_the_agent_did_and_which_pages_cite_it(
    client: TestClient,
) -> None:
    done = _run(client)
    assert done["status"] == "needs_review", done["error"]
    assert Path(done["worktree"]).is_dir() and done["session"]

    listed = client.get(f"/api/repos/calc/tasks/{done['id']}/events").json()

    assert listed["done"] is True and listed["status"] == "needs_review"
    events = listed["events"]
    assert [(e["kind"], e.get("path")) for e in events] == [
        ("read", "calc.py"),
        ("edit", "calc.py"),
        ("result", None),
    ]
    assert events[0]["pages"] == [{"id": "math", "title": "Math"}]
    assert "pages" not in events[2]
    later = client.get(
        f"/api/repos/calc/tasks/{done['id']}/events", params={"after": 2}
    ).json()
    assert [e["seq"] for e in later["events"]] == [3]
    missing = client.get("/api/repos/calc/tasks/01KAAAAAAAAAAAAAAAAAAAAAAA/events")
    assert missing.status_code == 404


def test_events_leave_out_reads_of_codenibs_own_notes(
    client: TestClient, repo: Path
) -> None:
    from codenib.annotations.events import EVENTS_FILE, EventLog
    from codenib.annotations.tasks import TaskStore

    done = _run(client)
    log = EventLog(TaskStore(repo).run_dir(done["id"]) / EVENTS_FILE)
    log.append("read", path=".codenib/notes/01KAAAAAAAAAAAAAAAAAAAAAAA.md")

    events = client.get(f"/api/repos/calc/tasks/{done['id']}/events").json()["events"]

    assert all(not (e.get("path") or "").startswith(".codenib/") for e in events)
    assert [e["kind"] for e in events] == ["read", "edit", "result"]


def test_the_cursor_moves_past_left_out_events(client: TestClient, repo: Path) -> None:
    from codenib.annotations.events import EVENTS_FILE, EventLog
    from codenib.annotations.tasks import TaskStore

    done = _run(client)
    log = EventLog(TaskStore(repo).run_dir(done["id"]) / EVENTS_FILE)
    hidden = log.append("read", path=".codenib/notes/01KAAAAAAAAAAAAAAAAAAAAAAA.md")

    listed = client.get(f"/api/repos/calc/tasks/{done['id']}/events").json()

    assert listed["next"] == hidden["seq"] and listed["more"] is False
    again = client.get(
        f"/api/repos/calc/tasks/{done['id']}/events",
        params={"after": listed["next"]},
    ).json()
    assert again == {
        "events": [],
        "next": hidden["seq"],
        "more": False,
        "saying": "",
        "done": True,
        "status": "needs_review",
    }


def test_a_reader_is_held_until_there_is_news(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.annotations.doing import set_doing
    from codenib.annotations.events import EVENTS_FILE, EventLog
    from codenib.annotations.tasks import TaskStore

    done = _run(client)
    # Nothing runs it here, which would be taken for a service that restarted.
    monkeypatch.setattr(routes, "_recover", lambda *_: None)
    tasks = TaskStore(repo)
    tasks.update(done["id"], status="running")
    log = EventLog(tasks.run_dir(done["id"]) / EVENTS_FILE)
    after = log.append("text", text="One.")["seq"]
    url = f"/api/repos/calc/tasks/{done['id']}/events"

    def ask(seen: str, wait: float = 10) -> tuple[dict, float]:
        began = time.monotonic()
        params = {"after": after, "wait": wait, "seen": seen}
        return client.get(url, params=params).json(), time.monotonic() - began

    def later(change) -> threading.Timer:
        timer = threading.Timer(0.3, change)
        timer.start()
        return timer

    first, took = ask("")
    assert took < 5 and first["events"] == []
    nothing, took = ask(first["stamp"], wait=0.3)
    assert took >= 0.3 and nothing["stamp"] == first["stamp"]

    # A step being written: the file's time moves before the step can be read.
    os.utime(log.path, ns=(1, 1))
    nothing, took = ask(first["stamp"], wait=0.3)
    assert took >= 0.3 and nothing["stamp"] == first["stamp"]

    now = {"kind": "doing", "what": "running", "command": "make test", "tokens": 9}
    later(lambda: set_doing(done["id"], now))
    told, took = ask(first["stamp"])
    assert 0.2 < took < 5
    assert told["doing"].pop("seconds") < 5
    assert told["doing"] == {"what": "running", "command": "make test", "tokens": 9}

    later(lambda: log.append("run", command="make test"))
    step, took = ask(told["stamp"])
    assert took < 5 and [e["command"] for e in step["events"]] == ["make test"]
    after = step["next"]

    # A service told to stop does not wait for its readers.
    leaving: list = []
    monkeypatch.setattr(
        client.app.state, "leaving", lambda: bool(leaving), raising=False
    )
    later(lambda: leaving.append(True))
    _, took = ask(step["stamp"])
    assert took < 5
    leaving.clear()

    # Once it is over there is nothing it does any more.
    later(lambda: tasks.update(done["id"], status="needs_review"))
    over, took = ask(step["stamp"])
    set_doing(done["id"], None)
    assert took < 5 and over["done"] is True and "doing" not in over


def test_a_long_log_comes_whole_in_pages(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.annotations.events import EVENTS_FILE, EventLog
    from codenib.annotations.tasks import TaskStore

    done = _run(client)
    log = EventLog(TaskStore(repo).run_dir(done["id"]) / EVENTS_FILE)
    for n in range(40):
        log.append("text", text=f"step {n} " + "x" * 500)
    monkeypatch.setattr(routes, "EVENTS_PAGE", 7)
    monkeypatch.setattr(routes, "EVENTS_BYTES", 2_000)

    seen, after, pages = [], 0, 0
    while True:
        page = client.get(
            f"/api/repos/calc/tasks/{done['id']}/events", params={"after": after}
        ).json()
        pages += 1
        assert len(json.dumps(page["events"])) < 2_000 + 1_000
        seen += [e["seq"] for e in page["events"]]
        after = page["next"]
        if not page["more"]:
            break
        assert page["done"] is False

    assert seen == list(range(1, 44)) and page["done"] is True
    assert pages > 43 // 7


def test_a_follow_up_message_continues_the_change(
    client: TestClient, repo: Path
) -> None:
    done = _run(client)

    sent = client.post(
        f"/api/repos/calc/tasks/{done['id']}/messages", json={"text": "Note it."}
    )

    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "running"
    again = _wait(client, done["id"])
    assert again["status"] == "needs_review", again["error"]
    patch = client.get(f"/api/repos/calc/tasks/{done['id']}/diff").json()["patch"]
    assert "+# Note it." in patch and "+    return a + b" in patch
    kinds = [
        (e["kind"], e.get("text"))
        for e in client.get(f"/api/repos/calc/tasks/{done['id']}/events").json()[
            "events"
        ]
    ]
    assert kinds[3:] == [
        ("you", "Note it."),
        ("read", None),
        ("edit", None),
        ("result", "Did it."),
    ]
    assert "a - b" in (repo / "calc.py").read_text()


def test_follow_ups_go_only_where_they_can(client: TestClient) -> None:
    question = _run(client, kind="question")
    refused = client.post(
        f"/api/repos/calc/tasks/{question['id']}/messages", json={"text": "And?"}
    )
    assert refused.status_code == 409
    assert "only a change" in refused.json()["detail"]
    missing = client.post(
        "/api/repos/calc/tasks/01KAAAAAAAAAAAAAAAAAAAAAAA/messages",
        json={"text": "And?"},
    )
    assert missing.status_code == 404
    empty = client.post(
        f"/api/repos/calc/tasks/{question['id']}/messages", json={"text": ""}
    )
    assert empty.status_code == 422


def test_accept_can_merge_the_branch(client: TestClient, repo: Path) -> None:
    done = _run(client)
    (repo / "calc.py").write_text("mine\n")

    dirty = client.post(
        f"/api/repos/calc/tasks/{done['id']}/accept", json={"mode": "merge"}
    )

    assert dirty.status_code == 409
    assert "uncommitted changes" in dirty.json()["detail"]
    _git(repo, "checkout", "--", "calc.py")
    merged = client.post(
        f"/api/repos/calc/tasks/{done['id']}/accept", json={"mode": "merge"}
    )
    assert merged.status_code == 200, merged.text
    body = merged.json()
    assert body["status"] == "done" and body["worktree"] == "" and body["branch"] == ""
    assert body["diff"]["merged_into"] == "main"
    assert "a + b" in (repo / "calc.py").read_text()
    assert not Path(done["worktree"]).exists()
    bad = client.post(
        f"/api/repos/calc/tasks/{done['id']}/accept", json={"mode": "rebase"}
    )
    assert bad.status_code == 422


def test_the_default_accept_still_applies_hunks(client: TestClient, repo: Path) -> None:
    done = _run(client)

    applied = client.post(f"/api/repos/calc/tasks/{done['id']}/accept")

    assert applied.status_code == 200, applied.text
    assert applied.json()["worktree"] == ""
    assert "a + b" in (repo / "calc.py").read_text()
    assert len(_git(repo, "rev-list", "HEAD").split()) == 1  # applied, not merged


def test_reject_can_keep_the_branch(client: TestClient, repo: Path) -> None:
    done = _run(client)

    rejected = client.post(
        f"/api/repos/calc/tasks/{done['id']}/reject", json={"keep_branch": True}
    )

    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert not Path(done["worktree"]).exists()
    assert done["branch"] in _git(repo, "branch")


def test_a_parked_worktree_can_be_dropped(client: TestClient, repo: Path) -> None:
    done = _run(client)

    dropped = client.delete(
        f"/api/repos/calc/tasks/{done['id']}/worktree",
        params={"delete_branch": "true"},
    )

    assert dropped.status_code == 200, dropped.text
    assert dropped.json()["worktree"] == "" and dropped.json()["branch"] == ""
    assert dropped.json()["status"] == "needs_review"
    assert not Path(done["worktree"]).exists()
    assert done["branch"] not in _git(repo, "branch")
    again = client.delete(f"/api/repos/calc/tasks/{done['id']}/worktree")
    assert again.status_code == 409
    gone = client.delete("/api/repos/calc/tasks/01KAAAAAAAAAAAAAAAAAAAAAAA/worktree")
    assert gone.status_code == 404


def test_a_change_near_an_open_one_joins_its_session(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_EDIT", "1")
    done = _run(client)
    assert done["status"] == "needs_review"

    near = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Also name it.", "on": {"page": "math"}},
    ).json()
    sent = client.post("/api/repos/calc/tasks", json={"annotations": [near["id"]]})

    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["routed"] is True and body["id"] == done["id"]
    again = _wait(client, done["id"])
    assert again["status"] == "needs_review", again["error"]
    assert near["id"] in again["inputs"]
    patch = client.get(f"/api/repos/calc/tasks/{done['id']}/diff").json()["patch"]
    assert "+# " in patch and "+    return a + b" in patch  # both requests' edits
    said = [
        e.get("text", "")
        for e in client.get(f"/api/repos/calc/tasks/{done['id']}/events").json()[
            "events"
        ]
        if e["kind"] == "you"
    ]
    assert said and said[-1].startswith("Also name it.")
    tasks = client.get("/api/repos/calc/annotations").json()["tasks"]
    assert len(tasks) == 1  # one worktree, one branch

    # Elsewhere, or when asked to keep it apart, it is a task of its own.
    far = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Fix the title.", "on": {"page": "readme"}},
    ).json()
    own = client.post("/api/repos/calc/tasks", json={"annotations": [far["id"]]})
    assert own.json()["id"] != done["id"] and "routed" not in own.json()
    _wait(client, own.json()["id"])
    apart = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Rename add.", "on": {"page": "math"}},
    ).json()
    kept = client.post(
        "/api/repos/calc/tasks",
        json={"annotations": [apart["id"]], "separate": True},
    )
    assert kept.json()["id"] not in (done["id"], own.json()["id"])


def test_a_change_records_its_session_before_the_agent_finishes(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_EDIT", "1")
    monkeypatch.setenv("CODENIB_TASK_SLEEP", "1")
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Make add add.", "on": {"page": "math"}},
    ).json()
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
    )
    deadline = time.time() + 60
    session = ""
    while time.time() < deadline and not session:
        session = client.get(f"/api/repos/calc/tasks/{task.json()['id']}").json()[
            "session"
        ]
        time.sleep(0.05)
    assert session, "the session id is known while the agent runs"
    done = _wait(client, task.json()["id"])
    assert done["session"] == session  # the agent ran under that id


def test_a_change_cut_off_by_a_restart_resumes_its_session_once(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_EDIT", "1")
    done = _run(client)
    assert done["status"] == "needs_review"
    store = routes.TaskStore(repo)
    # As if CodeNib stopped while the agent ran: running, but no thread runs it.
    store.update(done["id"], status="running")

    client.get("/api/repos/calc/annotations")  # the next look recovers it
    again = _wait(client, done["id"])

    assert again["status"] == "needs_review", again["error"]
    said = [
        e.get("text", "")
        for e in client.get(f"/api/repos/calc/tasks/{done['id']}/events").json()[
            "events"
        ]
        if e["kind"] == "you"
    ]
    assert said[-1] == routes.RESUME_MESSAGE
    assert (Path(again["worktree"]) / "calc.py").read_text().count("# ") == 1

    # Cut off again: it was resumed once already, so now it is interrupted.
    store.update(done["id"], status="running")
    client.get("/api/repos/calc/annotations")
    final = client.get(f"/api/repos/calc/tasks/{done['id']}").json()
    assert final["status"] == "failed" and "interrupted" in final["error"]


def test_a_message_refused_while_the_agent_works_starts_no_second_one(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = _run(client)
    url = f"/api/repos/calc/tasks/{done['id']}"
    monkeypatch.setenv("CODENIB_TASK_SLEEP", "2")
    first = client.post(f"{url}/messages", json={"text": "Name it."})
    assert first.status_code == 200, first.text

    # From a second window, which does not know yet that it works again.
    second = client.post(f"{url}/messages", json={"text": "Test it."})
    assert second.status_code == 409 and "still working" in second.text
    client.get("/api/repos/calc/annotations")  # looks for what a restart cut off

    again = _wait(client, done["id"])
    assert again["status"] == "needs_review", again["error"]
    events = client.get(f"{url}/events").json()["events"]
    said = [e.get("text") for e in events if e["kind"] == "you"]
    assert said[-1] == "Name it." and routes.RESUME_MESSAGE not in said
    assert (Path(again["worktree"]) / "calc.py").read_text().count("# ") == 1


def test_a_running_change_can_be_stopped(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_TASK_SLEEP", "120")
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Make add add.", "on": {"page": "math"}},
    ).json()
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
    ).json()
    stopped, deadline = False, time.time() + 60
    while not stopped and time.time() < deadline:
        reply = client.post(f"/api/repos/calc/tasks/{task['id']}/stop")
        assert reply.status_code == 200, reply.text
        stopped = reply.json()["stopped"]
        time.sleep(0.05)

    done = _wait(client, task["id"])

    assert stopped
    # It had changed nothing yet, so nothing is left to review.
    assert done["status"] == "failed" and done["error"] == "stopped by you"
    missing = client.post("/api/repos/calc/tasks/01KAAAAAAAAAAAAAAAAAAAAAAA/stop")
    assert missing.status_code == 404


def test_words_for_a_working_agent_are_taken_or_told_to_wait(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The agent works until it is stopped, however late the words come.
    monkeypatch.setenv("CODENIB_TASK_SLEEP", "120")
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Make add add.", "on": {"page": "math"}},
    ).json()
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [annotation["id"]]}
    ).json()
    url = f"/api/repos/calc/tasks/{task['id']}/steer"
    words = {"id": "11111111-1111-4111-8111-111111111111", "text": "And test it"}
    status, deadline = "soon", time.time() + 60
    while status == "soon" and time.time() < deadline:
        status = client.post(url, json=words).json()["status"]
        time.sleep(0.02)
    assert status == "sent"

    client.post(f"/api/repos/calc/tasks/{task['id']}/stop")

    assert _wait(client, task["id"])["heard"] == []
    assert client.delete(f"{url}/{words['id']}").json() == {"taken": True}
    assert client.post(url, json=words).json() == {"status": "later"}
    assert client.post(url, json={**words, "id": "../x"}).status_code == 422


def test_two_launches_at_once_cannot_both_find_the_repository_idle(monkeypatch):
    import threading
    from types import SimpleNamespace

    from codenib.web import annotations as routes

    monkeypatch.setenv("CODENIB_TASK_PARALLEL", "1")
    monkeypatch.setattr(routes, "_busy", {})
    monkeypatch.setattr(routes, "_waiting", {})
    monkeypatch.setattr(routes, "_running", set())
    held, started = threading.Event(), []

    def start(space, task_id, agent, message=None, reserved=False):
        started.append((task_id, reserved))
        held.wait(60)  # the first launch is still between its check and its run

    monkeypatch.setattr(routes, "_start", start)
    space = SimpleNamespace(repo="/repo", state=None, hosted=False)
    first = threading.Thread(target=routes._launch, args=(space, "A", None))
    first.start()
    while not started:
        pass
    try:
        assert routes._launch(space, "B", None) is False
        assert [t for t, _ in routes._waiting[routes._line(space)]] == ["B"]
    finally:
        held.set()
        first.join(60)
    assert started == [("A", True)]


def test_a_task_keeps_the_model_it_was_asked_with(client: TestClient) -> None:
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "question", "text": "What does add do?", "on": {"page": "math"}},
    ).json()
    bad = client.post(
        "/api/repos/calc/tasks",
        json={"annotations": [annotation["id"]], "model": "--yolo"},
    )
    assert bad.status_code == 422
    task = client.post(
        "/api/repos/calc/tasks",
        json={"annotations": [annotation["id"]], "model": "opus"},
    )
    assert task.status_code == 200, task.text
    assert task.json()["model"] == "opus"
    assert _wait(client, task.json()["id"])["model"] == "opus"


def test_a_file_reads_as_the_change_left_it(client: TestClient, repo: Path) -> None:
    done = _run(client)
    url = f"/api/repos/calc/tasks/{done['id']}/file"

    read = client.get(url, params={"path": "calc.py"})

    assert read.status_code == 200, read.text
    body = read.json()
    assert "a + b" in body["text"] and not body["binary"] and not body["truncated"]
    assert "a - b" in (repo / "calc.py").read_text()  # the source is untouched
    outside = client.get(url, params={"path": "../../../etc/hosts"})
    assert outside.status_code == 400
    assert client.get(url, params={"path": "nope.py"}).status_code == 404
    (Path(done["worktree"]) / "blob.bin").write_bytes(b"\x00\x01\x02")
    assert client.get(url, params={"path": "blob.bin"}).json()["binary"] is True
    client.post(f"/api/repos/calc/tasks/{done['id']}/reject", json={})
    gone = client.get(url, params={"path": "calc.py"})
    assert gone.status_code == 404


def test_a_command_runs_in_the_change_s_worktree(
    client: TestClient, repo: Path, monkeypatch, tmp_path: Path
) -> None:
    import codenib.web.annotations as routes

    monkeypatch.setenv("SHELL", "/bin/sh")
    done = _run(client)
    # A login profile that changes folder does not move the command.
    home = tmp_path / "login-home"
    home.mkdir()
    (home / ".profile").write_text("cd /\n")
    monkeypatch.setenv("HOME", str(home))
    url = f"/api/repos/calc/tasks/{done['id']}/run"

    ran = client.post(url, json={"command": "pwd; grep -c 'a + b' calc.py"})

    assert ran.status_code == 200, ran.text
    body = ran.json()
    assert body["exit"] == 0 and not body["timed_out"], body
    lines = body["output"].split()[-2:]
    assert Path(lines[0]).resolve() == Path(done["worktree"]).resolve()
    assert lines[1] == "1"
    failed = client.post(url, json={"command": "echo oops >&2; exit 3"}).json()
    assert failed["exit"] == 3 and failed["output"].strip() == "oops"
    assert client.post(url, json={"command": ""}).status_code == 422
    monkeypatch.setattr(routes, "RUN_SECONDS", 0.5)
    slow = client.post(url, json={"command": "sleep 5"}).json()
    assert slow["timed_out"] and slow["seconds"] < 4
    client.post(f"/api/repos/calc/tasks/{done['id']}/reject", json={})
    assert client.post(url, json={"command": "pwd"}).status_code == 404


def test_a_task_keeps_the_effort_it_was_asked_with(client: TestClient) -> None:
    annotation = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "question", "text": "What does add do?", "on": {"page": "math"}},
    ).json()
    url = "/api/repos/calc/tasks"
    ids = [annotation["id"]]
    bad = client.post(url, json={"annotations": ids, "effort": "huge"})
    assert bad.status_code == 422
    codex = client.post(
        url, json={"annotations": ids, "agent": "codex", "effort": "huge"}
    )
    assert codex.status_code == 422
    task = client.post(url, json={"annotations": ids, "effort": "high"})
    assert task.status_code == 200, task.text
    assert _wait(client, task.json()["id"])["effort"] == "high"


@pytest.mark.parametrize("agent, takes", [("codex", True), ("claude-code", False)])
def test_each_agent_takes_its_own_efforts(
    client: TestClient, agent: str, takes: bool
) -> None:
    """What the window offers for Codex can start a task and change one."""

    def ask() -> str:
        return client.post(
            "/api/repos/calc/annotations",
            json={"kind": "question", "text": "Why?", "on": {"page": "math"}},
        ).json()["id"]

    url = "/api/repos/calc/tasks"
    for effort in ("ultra", "persistent"):
        started = client.post(
            url, json={"annotations": [ask()], "agent": agent, "effort": effort}
        )
        assert started.status_code == (200 if takes else 422), started.text
        if takes:
            assert _wait(client, started.json()["id"])["effort"] == effort
    plain = client.post(url, json={"annotations": [ask()], "agent": agent}).json()["id"]
    _wait(client, plain)
    changed = client.post(f"{url}/{plain}/settings", json={"effort": "ultra"})
    assert changed.status_code == (200 if takes else 422), changed.text


def test_a_change_can_ask_for_a_plan_first(client: TestClient) -> None:
    def ask(kind: str) -> str:
        return client.post(
            "/api/repos/calc/annotations",
            json={"kind": kind, "text": "Fix add", "on": {"page": "math"}},
        ).json()["id"]

    url = "/api/repos/calc/tasks"
    bad = client.post(url, json={"annotations": [ask("change")], "mode": "yolo"})
    assert bad.status_code == 422
    planned = client.post(url, json={"annotations": [ask("change")], "mode": "plan"})
    assert planned.status_code == 200, planned.text
    assert planned.json()["mode"] == "plan"
    question = client.post(url, json={"annotations": [ask("question")], "mode": "plan"})
    assert question.json()["mode"] == ""
    _wait(client, planned.json()["id"])
    _wait(client, question.json()["id"])


def _planned(client: TestClient) -> str:
    note = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Fix add", "on": {"page": "math"}},
    ).json()
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [note["id"]], "mode": "plan"}
    ).json()
    done = _wait(client, task["id"])
    assert (done["status"], done["approved"], done["diff"]) == ("done", False, {})
    return task["id"]


def _message(client: TestClient, task_id: str, text: str, **body) -> dict:
    sent = client.post(
        f"/api/repos/calc/tasks/{task_id}/messages", json={"text": text, **body}
    )
    assert sent.status_code == 200, sent.text
    return _wait(client, task_id)


def test_a_plan_is_revised_until_its_agent_is_told_to_start(
    client: TestClient,
) -> None:
    task_id = _planned(client)

    for _ in range(2):  # no number of messages is a go-ahead by itself
        task = _message(client, task_id, "Do step 2 another way")
        assert (task["status"], task["approved"], task["diff"]) == ("done", False, {})
        assert Path(task["worktree"]).is_dir()

    task = _message(client, task_id, "Go ahead")
    assert (task["status"], task["approved"]) == ("needs_review", True)
    assert [f["path"] for f in task["diff"]["files"]] == ["calc.py"]
    events = client.get(f"/api/repos/calc/tasks/{task_id}/events").json()["events"]
    said = [event.get("text", "") for event in events]
    assert "1. The plan, revised." in said
    # The word that says so is for CodeNib, not for the person.
    assert not any("CODENIB_GO_AHEAD" in text for text in said)


def test_the_button_starts_a_plan_without_asking_its_agent(client: TestClient) -> None:
    # Words the fake agent would not take as a go-ahead.
    task = _message(client, _planned(client), "Carry it out", go=True)

    assert (task["status"], task["approved"]) == ("needs_review", True)


def test_a_restart_does_not_tell_a_planning_agent_to_start() -> None:
    from codenib.annotations.prompt import GO_AHEAD, planning_prompt, says_go

    assert GO_AHEAD in planning_prompt("Carry on")
    assert GO_AHEAD not in planning_prompt(routes.RESUME_MESSAGE, may_go=False)
    assert says_go(GO_AHEAD) and says_go(f"You said yes.\n\n`{GO_AHEAD}`")
    assert not says_go(f"I would reply {GO_AHEAD} once you agree.")
    assert not says_go("")


def test_a_plan_carried_out_before_go_aheads_were_kept_is_not_one_again() -> None:
    from codenib.annotations.tasks import Task

    old = Task(id="0" * 26, inputs=["x"], kind="change", mode="plan").to_json()
    del old["approved"]

    assert Task.from_json(old).planning
    assert not Task.from_json({**old, "diff": {"files": [{"path": "a"}]}}).planning


def test_a_pasted_picture_is_kept_and_read_back(client: TestClient) -> None:
    data = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\0" * 9).decode()
    kept = client.post("/api/repos/calc/pictures", json={"data": data})
    assert kept.status_code == 200, kept.text
    name = Path(kept.json()["path"]).name
    read = client.get(f"/api/repos/calc/pictures/{name}")
    assert read.json() == {"type": "image/png", "data": data}
    # Not a picture, and none that a task's agent looked at.
    bad = client.post("/api/repos/calc/pictures", json={"data": "aGVsbG8="})
    assert bad.status_code == 400
    task = "0" * 26
    gone = client.get(f"/api/repos/calc/pictures/{name}", params={"task": task})
    assert gone.status_code == 404


def test_a_file_of_a_message_may_be_as_large_as_it_says(client: TestClient) -> None:
    """A request held 8 MB, so one of 7 MB was refused where 20 were named."""

    from codenib.annotations import pictures

    whole = b"\x07" * pictures.MAX_FILE
    data = base64.b64encode(whole).decode()
    path = "/api/repos/calc/attachments"
    kept = client.post(path, json={"name": "log.bin", "data": data})
    assert kept.status_code == 200, kept.text
    at = Path(kept.json()["path"])
    assert at.name == "log.bin" and at.read_bytes() == whole
    # It goes along to another machine as it is, and nothing else does.
    key = at.parent.name
    assert client.get(f"{path}/{key}").json()["data"] == data
    for gone in ("0" * 16, "%2e%2e", "0"):
        assert client.get(f"{path}/{gone}").status_code == 404
    # Only the person's own app may send that much.
    other = {routes.HEADER: "someone else"}
    big = client.post(path, json={"name": "x", "data": data}, headers=other)
    assert big.status_code == 413


def test_a_change_is_told_once_by_what_the_program_does(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.web import behaviours

    asked = []

    def ask(agent: str, text: str) -> dict:
        asked.append(text)
        one = {"now": "add adds.", "before": "It took away.", "kind": "fixed"}
        return {"behaviours": [{**one, "asked": True, "parts": [1], "try": ""}]}

    monkeypatch.setattr(behaviours, "_ask", ask)
    task = _run(client)
    path = f"/api/repos/calc/tasks/{task['id']}/behaviours"

    before = client.get(path).json()
    assert before["state"] == "none"
    assert before["field"]["files"][0]["path"] == "calc.py"
    deadline = time.time() + 60
    while True:
        told = client.post(path).json()
        if told["state"] != "reading" or time.time() > deadline:
            break
        time.sleep(0.02)
    assert told["state"] == "ready"
    assert [b["now"] for b in told["behaviours"]] == ["add adds."]
    # The person's words go with the change, and the answer is kept.
    assert len(asked) == 1 and "Make add add." in asked[0]
    assert client.get(path).json()["state"] == "ready"
    assert client.get("/api/repos/calc/tasks/none/behaviours").status_code == 404
