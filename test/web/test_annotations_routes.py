# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The local-only annotation routes: the token gate and the whole loop."""

from __future__ import annotations

import json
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
AGENT = textwrap.dedent(
    """
    import json, os, re, sys
    from pathlib import Path
    prompt = sys.stdin.read()
    ids = re.findall(r"^## Annotation ([0-9A-Z]{26})", prompt, flags=re.M)
    if os.environ.get("CODENIB_TASK_EDIT") == "1":
        Path("calc.py").write_text("def add(a, b):\\n    return a + b\\n")
    print(json.dumps({"type": "result", "subtype": "success",
        "structured_output": {"results": [{"annotation": i, "answer": "It subtracts."}
                                          for i in ids]},
        "usage": {"input_tokens": 1, "output_tokens": 1}, "total_cost_usd": 0.001}))
    """
)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("CODENIB_TASK_WORKTREES", str(tmp_path / "worktrees"))
    path = tmp_path / "repo"
    path.mkdir()
    git = ["git", "-C", str(path), "-c", "maintenance.auto=false"]
    subprocess.run([*git, "init", "-q"], check=True)
    (path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run(
        [*git, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init"],
        check=True,
    )
    script = tmp_path / "agent.py"
    script.write_text(AGENT)
    monkeypatch.setenv("CODENIB_TASK_AGENT_COMMAND", f"{sys.executable} {script}")
    page = {
        "id": "math",
        "title": "Math",
        "markdown": "# Math\n\n## Add\n\nAdds two numbers [E1](#evidence-E1).\n",
        "citations": [{"file": "calc.py", "start_line": 1, "end_line": 2}],
    }
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (path, "t/calc"),
            page=lambda repo_id, page_id: page if page_id == "math" else None,
            pages=lambda repo_id: [
                {
                    "id": "math",
                    "title": "Math",
                    "citations": [{"file": "calc.py", "start_line": 1, "end_line": 2}],
                },
                {
                    "id": "far",
                    "title": "Far",
                    "citations": [
                        {"file": "calc.py", "start_line": 40, "end_line": 60}
                    ],
                },
                {
                    "id": "imports",
                    "title": "Imports",
                    "citations": [
                        {
                            "file": "calc.py",
                            "start_line": 1,
                            "end_line": 9,
                            "type": "header",
                        }
                    ],
                },
            ],
        ),
    )
    return path


@pytest.fixture
def client(repo: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    return TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )


def _wait(client: TestClient, task_id: str) -> dict:
    deadline = time.time() + 30
    while time.time() < deadline:
        task = client.get(f"/api/repos/calc/tasks/{task_id}").json()
        if task["status"] not in ("queued", "running"):
            return task
        time.sleep(0.05)
    raise AssertionError("the task did not finish")


def test_routes_do_not_exist_without_a_session(repo: Path, monkeypatch) -> None:
    monkeypatch.delenv(routes.TOKEN_ENV, raising=False)
    client = TestClient(web_app.app, base_url="http://127.0.0.1:8000")
    assert client.get("/api/repos/calc/annotations").status_code == 404
    assert routes.enabled() is False


def test_a_wrong_token_or_a_foreign_host_is_refused(repo: Path, monkeypatch) -> None:
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    wrong = TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": "x"},
    )
    assert wrong.get("/api/repos/calc/annotations").status_code == 403
    rebound = TestClient(
        web_app.app,
        base_url="http://attacker.example:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )
    assert rebound.get("/api/repos/calc/annotations").status_code == 403
    assert not (repo / ".codenib").exists()


def test_git_started_under_the_service_is_all_a_folder_without_it_needs(
    client: TestClient, repo: Path, tmp_path: Path
) -> None:
    (repo / ".git").rename(tmp_path / "git-of-the-repo")
    refused = client.get("/api/repos/calc/annotations")
    assert refused.status_code == 409
    assert "git init" in refused.json()["detail"]

    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    request = client.post(
        "/api/repos/calc/annotations", json={"kind": "request", "text": "Fix add"}
    )
    assert request.status_code == 200, request.text
    task = client.post(
        "/api/repos/calc/tasks", json={"annotations": [request.json()["id"]]}
    )
    assert task.status_code == 200, task.text
    done = _wait(client, task.json()["id"])
    assert done["status"] == "needs_review", done["error"]
    assert [f["path"] for f in done["diff"]["files"]] == ["calc.py"]


def test_question_round_trip(client: TestClient, repo: Path) -> None:
    created = client.post(
        "/api/repos/calc/annotations",
        json={
            "kind": "question",
            "text": "Does it add?",
            "on": {"page": "math", "quote": "two numbers"},
        },
    )
    assert created.status_code == 200, created.text
    question = created.json()
    assert question["status"] == "draft"

    task = client.post("/api/repos/calc/tasks", json={"annotations": [question["id"]]})
    assert task.status_code == 200, task.text
    done = _wait(client, task.json()["id"])
    assert done["status"] == "done", done["error"]

    state = client.get("/api/repos/calc/annotations", params={"page": "math"}).json()
    by_id = {a["id"]: a for a in state["annotations"]}
    assert by_id[question["id"]]["status"] == "answered"
    answer = by_id[done["results"][0]]
    assert answer["author"] == "agent" and answer["reply_to"] == question["id"]
    assert [t["id"] for t in state["tasks"]] == [done["id"]]
    assert state["agents"][0]["id"] == "claude-code"

    # An agent's answer can be resolved, never rewritten.
    edit = client.patch(
        f"/api/repos/calc/annotations/{answer['id']}", json={"text": "x"}
    )
    assert edit.status_code == 400
    closed = client.patch(
        f"/api/repos/calc/annotations/{answer['id']}", json={"status": "resolved"}
    )
    assert closed.json()["status"] == "resolved"
    assert (
        client.delete(f"/api/repos/calc/annotations/{question['id']}").status_code
        == 400
    )


def test_change_round_trip(
    client: TestClient, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    change = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Make add add.", "on": {"page": "math"}},
    ).json()
    done = _wait(
        client,
        client.post(
            "/api/repos/calc/tasks", json={"annotations": [change["id"]]}
        ).json()["id"],
    )
    assert done["status"] == "needs_review", done["error"]
    assert [p["id"] for p in done["diff"]["pages"]] == [
        "math"
    ]  # "far" cites other lines; "imports" cites only the header
    patch = client.get(f"/api/repos/calc/tasks/{done['id']}/diff").json()["patch"]
    assert "+    return a + b" in patch
    # Nothing else in this repository uses add().
    reached = client.get(f"/api/repos/calc/tasks/{done['id']}/reach")
    assert reached.status_code == 200 and reached.json() == {"places": []}
    assert client.get("/api/repos/calc/tasks/none/reach").status_code == 404
    built = client.get(f"/api/repos/calc/tasks/{done['id']}/kernels")
    assert built.json() == {"kernels": [], "edited": [], "whole": True}
    assert client.get("/api/repos/calc/tasks/none/kernels").status_code == 404
    moved = client.get(f"/api/repos/calc/tasks/{done['id']}/data-path")
    assert moved.json() == {
        "functions": [],
        "before": {},
        "gone": [],
        "edited_since": [],
        "whole": True,
    }
    assert client.get("/api/repos/calc/tasks/none/data-path").status_code == 404
    measured = f"/api/repos/calc/tasks/{done['id']}/measure"
    monkeypatch.setenv("CODENIB_SWEEP_COMMAND", "true")
    assert client.get(measured).json() == {"kernels": []}
    nothing = client.post(measured, json={"title": "Add"})
    assert nothing.status_code == 404 and "no kernel" in nothing.json()["detail"]
    behind = client.get(f"/api/repos/calc/tasks/{done['id']}/docs")
    assert behind.status_code == 200 and behind.json() == {"docs": []}
    assert client.get("/api/repos/calc/tasks/none/docs").status_code == 404

    words = f"/api/repos/calc/tasks/{done['id']}/pull-request"
    told = {"title": "Change calc.py", "body": "", "opened": ""}
    assert client.get(words).json() == told
    missing = words.replace(done["id"], "0" * 26)
    assert client.get(missing).status_code == 404
    took = {}

    def taking(*args, **kwargs):
        took.update(kwargs)
        raise routes.AnnotationError("not now")

    with monkeypatch.context() as patched:
        patched.setattr(routes, "accept", taking)
        said = {"mode": "pull_request", "title": "fix: add", "body": ""}
        refused = client.post(f"/api/repos/calc/tasks/{done['id']}/accept", json=said)
    assert refused.status_code == 409 and took == said

    accepted = client.post(f"/api/repos/calc/tasks/{done['id']}/accept")
    assert accepted.status_code == 200, accepted.text
    assert client.get(words).status_code == 409  # decided: nothing to open
    assert "a + b" in (repo / "calc.py").read_text()
    again = client.post(f"/api/repos/calc/tasks/{done['id']}/accept")
    assert again.status_code == 409


ANSWERS_BY_MARK = textwrap.dedent(
    """
    import json, re, sys
    asked = re.findall(r"^(\\[c:\\w+\\]) on (.+)$", sys.stdin.read(), flags=re.M)
    said = "\\n\\n".join(f"{mark}\\nAbout {place}" for mark, place in asked)
    print(json.dumps({"type": "result", "subtype": "success", "session_id": "s-1",
        "result": said}))
    """
)


def _changed(client: TestClient) -> str:
    """A finished change's address."""

    request = {"kind": "change", "text": "Make add add.", "on": {"page": "math"}}
    made = client.post("/api/repos/calc/annotations", json=request).json()
    body = {"annotations": [made["id"]]}
    task = client.post("/api/repos/calc/tasks", json=body).json()["id"]
    assert _wait(client, task)["status"] == "needs_review"
    return task


def _comment(client: TestClient, task: str, text: str, **on):
    return client.post(
        "/api/repos/calc/annotations",
        json={"kind": "comment", "text": text, "task": task, "on": on},
    )


def test_comments_on_a_change_are_answered_one_by_one(
    client: TestClient, repo: Path, tmp_path: Path
) -> None:
    task = _changed(client)
    new = {"path": "calc.py", "side": "new", "start_line": 2}
    added = _comment(client, task, "Why?", quote="    return a + b", **new).json()
    removed = _comment(
        client, task, "Keep it.", path="calc.py", side="old", quote="    return a - b"
    ).json()
    ids = [added["id"], removed["id"]]
    assert {added["status"], removed["status"]} == {"draft"}
    for id_ in ids:
        assert (repo / ".codenib" / "notes" / f"{id_}.md").is_file()

    (tmp_path / "agent.py").write_text(ANSWERS_BY_MARK)
    url = f"/api/repos/calc/tasks/{task}/messages"
    # What is no comment on this change starts nothing.
    asked = client.get(f"/api/repos/calc/tasks/{task}").json()["inputs"]
    wrong = client.post(url, json={"text": "Look.", "comments": asked})
    assert wrong.status_code in (400, 409), wrong.text
    sent = client.post(url, json={"text": "Why? Keep it.", "comments": ids})
    assert sent.status_code == 200, sent.text
    assert _wait(client, task)["status"] == "needs_review"
    notes = client.get("/api/repos/calc/annotations").json()["annotations"]
    said = {n["reply_to"]: n["text"] for n in notes if n["kind"] == "answer"}
    assert "calc.py:2" in said[ids[0]] and "removed" not in said[ids[0]]
    assert "removed" in said[ids[1]]
    assert {n["status"] for n in notes if n["id"] in ids} == {"answered"}


def test_a_comment_needs_a_change_and_stays_one(client: TestClient) -> None:
    line = {"path": "calc.py", "side": "old", "quote": "    return a - b"}
    assert _comment(client, "none", "Why?", **line).status_code == 400
    task = _changed(client)
    assert _comment(client, task, "Why?", quote="x").status_code == 400
    made = _comment(client, task, "Why?", **line).json()
    url = f"/api/repos/calc/annotations/{made['id']}"
    assert client.patch(url, json={"kind": "change"}).status_code == 400
    assert client.patch(url, json={"text": "Why so?"}).json()["text"] == "Why so?"
    assert client.delete(url).json() == {"deleted": made["id"]}


def test_a_restart_gives_unanswered_comments_back(
    client: TestClient, repo: Path, monkeypatch
) -> None:
    from codenib.annotations import AnnotationStore, TaskStore

    task = _changed(client)
    line = {"path": "calc.py", "side": "old", "quote": "    return a - b"}
    made = _comment(client, task, "Why?", **line).json()
    # The agent had it when the service stopped, and cannot be resumed.
    AnnotationStore(repo).update(made["id"], status="dispatched")
    TaskStore(repo).update(task, status="running")
    monkeypatch.setattr(routes, "_resumable", lambda *_: False)
    notes = client.get("/api/repos/calc/annotations").json()["annotations"]
    assert [n["status"] for n in notes if n["id"] == made["id"]] == ["failed"]


def test_a_tasks_settings_and_what_it_asks(client: TestClient, repo: Path) -> None:
    change = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "change", "text": "Make add add.", "on": {"page": "math"}},
    ).json()
    started = client.post("/api/repos/calc/tasks", json={"annotations": [change["id"]]})
    task = f"/api/repos/calc/tasks/{_wait(client, started.json()['id'])['id']}"
    chosen = {"model": "haiku", "effort": "high", "mode": "manual"}
    changed = client.post(f"{task}/settings", json=chosen)
    assert changed.status_code == 200, changed.text
    now = client.get(task).json()
    assert {key: now[key] for key in chosen} == chosen
    # What is left out stays.
    client.post(f"{task}/settings", json={"mode": "auto"})
    assert client.get(task).json()["model"] == "haiku"
    assert (
        client.post(f"{task}/settings", json={"effort": "endless"}).status_code == 422
    )
    assert client.post(f"{task}/settings", json={"mode": "yolo"}).status_code == 422
    none = "/api/repos/calc/tasks/none"
    assert client.post(f"{none}/settings", json={"model": ""}).status_code == 404
    # A turn that has ended waits for nothing.
    late = client.post(f"{task}/answer", json={"id": "ask", "allow": True})
    assert late.status_code == 409


def test_drafts_can_be_edited_and_deleted(client: TestClient, repo: Path) -> None:
    draft = client.post(
        "/api/repos/calc/annotations",
        json={"kind": "question", "text": "Why?", "on": {"page": "math"}},
    ).json()
    edited = client.patch(
        f"/api/repos/calc/annotations/{draft['id']}",
        json={"text": "Why so?", "kind": "change"},
    )
    assert edited.json()["text"] == "Why so?" and edited.json()["kind"] == "change"
    assert client.delete(f"/api/repos/calc/annotations/{draft['id']}").json() == {
        "deleted": draft["id"]
    }
    bad = client.post(
        "/api/repos/calc/annotations", json={"kind": "answer", "text": "x"}
    )
    assert bad.status_code == 422


def test_a_task_can_be_renamed_and_go_back_to_its_own_words(
    client: TestClient, repo: Path
) -> None:
    from codenib.annotations.letters import called

    task = routes.TaskStore(repo).create([], "question")
    routes.TaskStore(repo).update(task.id, status="done")
    url = f"/api/repos/calc/tasks/{task.id}"

    renamed = client.patch(url, json={"title": "  Why add\n subtracts "})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Why add subtracts"
    (listed,) = client.get("/api/repos/calc/annotations").json()["tasks"]
    assert listed["title"] == "Why add subtracts"
    assert listed["status"] == "done"
    # Other agents and `codenib app` call it by that name too.
    assert "Why add subtracts" in called(repo, routes.TaskStore(repo).get(task.id))
    # What the task does next keeps its name.
    routes.TaskStore(repo).update(task.id, status="running")
    assert client.get(url).json()["title"] == "Why add subtracts"

    assert client.patch(url, json={"title": " "}).json()["title"] == ""
    assert client.patch(url, json={"title": "x" * 201}).status_code == 422
    missing = f"/api/repos/calc/tasks/{'0' * 26}"
    assert client.patch(missing, json={"title": "x"}).status_code == 404
    bare = client.patch(url, json={"title": "x"}, headers={"X-CodeNib-Session": ""})
    assert bare.status_code == 403


def test_an_interrupted_task_is_marked_failed(client: TestClient, repo: Path) -> None:
    from codenib.annotations import AnnotationStore
    from codenib.annotations.runner import dispatch

    question = AnnotationStore(repo).create(
        kind="question", text="Why?", on={"page": "math"}
    )
    task = dispatch(repo, [question.id])
    # Running when the server stopped: a question has no session to resume.
    # (A task still waiting starts again; a change resumes its session.)
    from codenib.annotations.tasks import TaskStore

    TaskStore(repo).update(task.id, status="running")
    state = client.get("/api/repos/calc/annotations").json()
    (stale,) = [t for t in state["tasks"] if t["id"] == task.id]
    assert stale["status"] == "failed" and "interrupted" in stale["error"]
    assert json.loads(json.dumps(state))["annotations"][0]["status"] == "failed"


def test_an_answer_is_added_to_its_page_and_edits_save(
    client: TestClient, repo: Path
) -> None:
    question = client.post(
        "/api/repos/calc/annotations",
        json={
            "kind": "question",
            "text": "Does it add?",
            "on": {"page": "math", "section": "Add", "quote": "two numbers"},
        },
    ).json()
    done = _wait(
        client,
        client.post(
            "/api/repos/calc/tasks", json={"annotations": [question["id"]]}
        ).json()["id"],
    )
    answer_id = done["results"][0]

    folded = client.post(
        "/api/repos/calc/pages/math/fold", json={"annotation": answer_id}
    )

    assert folded.status_code == 200, folded.text
    assert "**Does it add?**\n\nIt subtracts." in folded.json()["markdown"]
    state = client.get("/api/repos/calc/annotations", params={"page": "math"}).json()
    assert {a["id"]: a for a in state["annotations"]}[answer_id]["status"] == "applied"
    assert (repo / ".codenib" / "wiki" / "math.md").exists()

    source = client.get("/api/repos/calc/pages/math/markdown").json()
    assert source["edited"] is True
    stale = client.put(
        "/api/repos/calc/pages/math/markdown",
        json={"markdown": "# Math", "base": "old"},
    )
    assert stale.status_code == 409
    saved = client.put(
        "/api/repos/calc/pages/math/markdown",
        json={"markdown": "# Math\n\nMine.", "base": source["base"]},
    )
    assert saved.json()["markdown"] == "# Math\n\nMine."
    assert client.delete("/api/repos/calc/pages/math/markdown").json() == {
        "reverted": True
    }
    question_fold = client.post(
        "/api/repos/calc/pages/math/fold", json={"annotation": question["id"]}
    )
    assert question_fold.status_code == 409


def test_an_annotation_on_code_is_anchored_to_the_working_tree(
    client: TestClient, repo: Path
) -> None:
    (repo / "calc.py").write_text("# added above\ndef add(a, b):\n    return a - b\n")
    created = client.post(
        "/api/repos/calc/annotations",
        json={
            "kind": "question",
            "text": "Why?",
            "on": {
                "page": "math",
                "path": "calc.py",
                "start_line": 2,
                "end_line": 2,
                "quote": "return a - b",
            },
        },
    ).json()
    assert created["on"]["start_line"] == 3  # where the code is now
    assert created["anchor_state"] == "current"
    assert len(created["on"]["commit"]) == 40

    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    listed = client.get("/api/repos/calc/annotations").json()["annotations"]
    (mine,) = [a for a in listed if a["id"] == created["id"]]
    assert (mine["anchor_state"], mine["on"]["start_line"]) == ("moved", 2)


def test_a_generated_page_is_promoted_to_a_repository_doc(
    client: TestClient, repo: Path
) -> None:
    draft = client.post("/api/repos/calc/pages/math/promote", json={"send": False})
    assert draft.status_code == 200, draft.text
    draft = draft.json()
    assert draft["path"] == "docs/math.md" and draft["task"] is None
    annotation = draft["annotation"]
    assert annotation["kind"] == "change" and annotation["status"] == "draft"
    assert annotation["on"] == {"page": "math", "scope": "page"}
    assert "`docs/math.md`" in annotation["text"]

    (repo / "docs").mkdir()
    (repo / "docs" / "math.md").write_text("# Taken\n")
    sent = client.post("/api/repos/calc/pages/math/promote").json()
    assert sent["path"] == "docs/math-2.md"
    assert sent["task"]["kind"] == "change"
    assert sent["annotation"]["status"] == "dispatched"
    assert _wait(client, sent["task"]["id"])["status"] not in ("queued", "running")

    assert client.post("/api/repos/calc/pages/doc--readme/promote").status_code == 400
    assert client.post("/api/repos/calc/pages/nope/promote").status_code == 404
    bad = client.post("/api/repos/calc/pages/math/promote", json={"path": "../x.md"})
    assert bad.status_code == 400


def test_an_annotation_in_another_worktree_or_branch_stays_there(
    client: TestClient, repo: Path, tmp_path: Path
) -> None:
    git = ["git", "-C", str(repo), "-c", "maintenance.auto=false"]
    tree = tmp_path / "tree"
    subprocess.run([*git, "worktree", "add", "-q", "-b", "feat", str(tree)], check=True)
    subprocess.run([*git, "branch", "parked"], check=True)
    (tree / "calc.py").write_text("# feat\ndef add(a, b):\n    return a - b\n")

    def note(at: str):
        on = {"path": "calc.py", "start_line": 1, "end_line": 1}
        return client.post(
            "/api/repos/calc/annotations",
            json={
                "kind": "note",
                "text": "here",
                "on": {**on, "quote": "def add(a, b):", "at": at},
            },
        )

    there = note(str(tree)).json()
    assert Path(there["on"]["at"]).resolve() == tree.resolve()
    assert there["on"]["start_line"] == 2 and there["anchor_state"] == "current"
    branch = note("branch:parked").json()
    assert branch["on"]["at"] == "branch:parked"
    assert branch["on"]["start_line"] == 1 and branch["anchor_state"] == "current"
    # The Wiki's own checkout is no other place.
    assert "at" not in note(str(repo)).json()["on"]
    for bad in (str(tmp_path), "branch:none"):
        assert note(bad).status_code == 400


def test_a_person_sees_and_chooses_where_tasks_run(
    client: TestClient, tmp_path, monkeypatch
) -> None:
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    path = "/api/repos/calc/environment"
    env = client.get(path).json()
    assert env["chosen"] == "" and env["pythons"]
    pick = env["pythons"][-1]["id"]
    assert client.post(path, json={"python": pick}).json()["chosen"] == pick
    assert client.get(path).json()["python"] == pick
    assert client.post(path, json={"python": "/no/such/python"}).status_code in (
        400,
        404,
        422,
    )
    assert client.post(path, json={"python": ""}).json()["chosen"] == ""


def test_an_agents_steps_do_not_wait_for_the_documents(monkeypatch):
    import threading
    from types import SimpleNamespace

    from codenib.web import annotations as local

    let_go = threading.Event()
    page = {"id": "p", "title": "P", "citations": [{"file": "a.py"}]}

    def slow(_repo_id):
        let_go.wait(10)
        return [page]

    monkeypatch.setattr(local, "_access", SimpleNamespace(pages=slow))
    monkeypatch.setattr(local, "FILE_PAGES_WAIT", 0.01)
    assert local._file_pages_soon("slow-repo") == {}

    finding = local._pages_finding["slow-repo"]
    let_go.set()
    finding.join(10)
    assert local._file_pages_soon("slow-repo") == {"a.py": [{"id": "p", "title": "P"}]}
