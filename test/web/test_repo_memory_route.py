# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A local Wiki shows the agent sessions and commits behind a file or a worktree."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from codenib.memory.sessions import claude_project_dir
from codenib.web import annotations as routes
from codenib.web import app as web_app
from codenib.web import repo_memory

TOKEN = "test-session-token"

PRICING = '''\
"""Prices and discounts."""

PRICES = {"apple": 3, "pear": 4}


def price_of(sku):
    return PRICES.get(sku, 0)


def discount(total, code):
    if code == "HALF":
        return total / 2
    return total
'''


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
        + ["-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def write_session(folder: Path, sid: str, turns, start: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    lines = []
    for role, text in turns:
        content = [{"type": "text", "text": text}] if role == "assistant" else text
        lines.append(
            json.dumps(
                {
                    "type": role,
                    "sessionId": sid,
                    "timestamp": start,
                    "message": {"role": role, "content": content},
                }
            )
        )
    (folder / f"{sid}.jsonl").write_text("\n".join(lines) + "\n")


@pytest.fixture
def shop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.delenv("CODENIB_MEMORY", raising=False)
    repo = tmp_path / "shop"
    (repo / "shop").mkdir(parents=True)
    git(tmp_path, "init", "-q", "-b", "main", str(repo))
    (repo / "shop" / "pricing.py").write_text(PRICING.replace("/ 2", "* 0.9"))
    (repo / "README.md").write_text("shop\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "feat: prices")
    (repo / "shop" / "pricing.py").write_text(PRICING)
    git(
        repo,
        "commit",
        "-qam",
        "fix: HALF means half",
        "-m",
        "Support asked: HALF is fifty percent, not ten.",
    )
    tree = tmp_path / "shop-trial"
    git(repo, "worktree", "add", "-q", "-b", "trial", str(tree))

    write_session(
        claude_project_dir(repo),
        "decide",
        [
            (
                "user",
                "What should discount() in shop/pricing.py do with HALF?"
                "<system-reminder>harness noise</system-reminder>",
            ),
            ("assistant", "Support settled it: HALF takes fifty percent off."),
            ("user", "Thanks, ship it."),
            (
                "assistant",
                "Done.<task-notification>noise</task-notification>",
            ),
        ],
        "2026-10-02T09:00:00Z",
    )
    # The lead agent's subagent read the same file: not a session of the person's.
    subagent = claude_project_dir(repo) / "decide" / "subagents"
    subagent.mkdir(parents=True)
    (subagent / "agent-a1.jsonl").write_text(
        json.dumps(
            {
                "type": "user",
                "isSidechain": True,
                "agentId": "a1",
                "sessionId": "decide",
                "timestamp": "2026-10-02T09:05:00Z",
                "message": {
                    "role": "user",
                    "content": "Read shop/pricing.py: discount()",
                },
            }
        )
        + "\n"
    )
    write_session(
        claude_project_dir(repo),
        "chat",
        [
            ("user", "How do we word the changelog?"),
            ("assistant", "Keep a short line per release."),
        ],
        "2026-10-03T09:00:00Z",
    )
    write_session(
        claude_project_dir(tree),
        "trial",
        [
            ("user", "Try a pear promotion in shop/pricing.py: price_of() for pear."),
            ("assistant", "I changed price_of() so pear costs 2 during the trial."),
        ],
        "2026-10-05T09:00:00Z",
    )
    return {"repo": repo, "tree": tree}


@pytest.fixture
def client(shop: dict, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    repo_memory._loaded.clear()
    repo_memory._failed.clear()
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (shop["repo"], "shop"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [],
        ),
    )
    monkeypatch.setenv(routes.TOKEN_ENV, TOKEN)
    return TestClient(
        web_app.app,
        base_url="http://127.0.0.1:8000",
        headers={"X-CodeNib-Session": TOKEN},
    )


def _ready(client: TestClient, method: str, url: str, **kwargs) -> dict:
    """Ask until the background build has finished."""

    for _ in range(200):
        answer = client.request(method, url, **kwargs)
        assert answer.status_code == 200, answer.text
        body = answer.json()
        if body["status"] != "building":
            return body
        time.sleep(0.05)
    raise AssertionError("the history index was never built")


def test_a_file_lists_the_sessions_that_discussed_it_and_the_commits_that_changed_it(
    client: TestClient,
) -> None:
    first = client.get(
        "/api/repos/shop/memory/file", params={"path": "shop/pricing.py"}
    )
    assert first.status_code == 200
    assert first.json()["status"] in ("building", "ready")

    body = _ready(
        client, "GET", "/api/repos/shop/memory/file", params={"path": "shop/pricing.py"}
    )

    assert body["status"] == "ready"
    # The trial worktree's session and the decision, newest first; not the chat.
    assert [s["id"] for s in body["sessions"]] == ["trial", "decide"]
    decide = body["sessions"][1]
    assert decide["agent"] == "Claude Code"
    assert decide["title"] == "What should discount() in shop/pricing.py do with HALF?"
    assert decide["outcome"] == "Done."
    assert decide["turns"] == 4
    assert [e["text"] for e in decide["excerpts"]][:2] == [
        "What should discount() in shop/pricing.py do with HALF?",
        "Support settled it: HALF takes fifty percent off.",
    ]
    assert body["sessions"][0]["checkout"] is not None
    assert body["sessions"][0]["checkout"].endswith("shop-trial")

    subjects = [c["subject"] for c in body["commits"]]
    assert subjects == ["fix: HALF means half", "feat: prices"]
    fix = body["commits"][0]
    assert fix["body"] == "Support asked: HALF is fifty percent, not ten."
    assert "discount" in fix["wrote"]
    assert body["window"] is None


def test_a_file_nobody_discussed_has_no_sessions(client: TestClient) -> None:
    body = _ready(
        client, "GET", "/api/repos/shop/memory/file", params={"path": "./README.md"}
    )
    assert body["sessions"] == []
    assert [c["subject"] for c in body["commits"]] == ["feat: prices"]


def test_a_dotted_path_keeps_its_leading_dot(client: TestClient, shop: dict) -> None:
    repo = shop["repo"]
    (repo / ".github").mkdir()
    (repo / ".github" / "ci.yml").write_text("on: push\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "ci: add a workflow")
    body = _ready(
        client, "GET", "/api/repos/shop/memory/file", params={"path": ".github/ci.yml"}
    )
    assert [c["subject"] for c in body["commits"]] == ["ci: add a workflow"]


def test_a_file_changed_before_the_indexed_commits_still_has_them(
    shop: dict,
) -> None:
    from types import SimpleNamespace

    # The memory index keeps only the newest commits; a file's own are asked
    # of git by its path, however old.
    index = SimpleNamespace(root=shop["repo"], sessions=[], commits=[], sources={})
    body = repo_memory.file_history(index, "shop/pricing.py", {})
    assert [c["subject"] for c in body["commits"]] == [
        "fix: HALF means half",
        "feat: prices",
    ]
    assert body["more_commits"] == 0
    assert repo_memory.file_history(index, "nothing.py", {})["commits"] == []


def test_a_worktree_lists_the_sessions_run_in_it_with_the_changed_files_they_named(
    client: TestClient, shop: dict
) -> None:
    body = _ready(
        client,
        "POST",
        "/api/repos/shop/memory/checkout",
        json={"path": str(shop["tree"]), "files": ["shop/pricing.py", "NOTES.md"]},
    )

    assert body["known"] is True
    assert [s["id"] for s in body["sessions"]] == ["trial"]
    assert body["sessions"][0]["touched"] == ["shop/pricing.py"]
    assert body["sessions"][0]["outcome"].startswith("I changed price_of()")

    main = _ready(
        client,
        "POST",
        "/api/repos/shop/memory/checkout",
        json={"path": str(shop["repo"]), "files": []},
    )
    assert [s["id"] for s in main["sessions"]] == ["chat", "decide"]


def test_a_folder_that_is_no_checkout_of_the_repository_is_unknown(
    client: TestClient, tmp_path: Path
) -> None:
    body = _ready(
        client,
        "POST",
        "/api/repos/shop/memory/checkout",
        json={"path": str(tmp_path / "elsewhere"), "files": []},
    )
    assert body["known"] is False and body["sessions"] == []


def test_a_record_reads_one_session_whole_and_one_commit(client: TestClient) -> None:
    files = _ready(
        client, "GET", "/api/repos/shop/memory/file", params={"path": "shop/pricing.py"}
    )

    session = client.get("/api/repos/shop/memory/record", params={"key": "s:decide"})
    assert session.status_code == 200, session.text
    conversation = session.json()["conversation"]
    assert [t["role"] for t in conversation] == ["user", "assistant"] * 2
    assert "noise" not in json.dumps(conversation)

    commit = client.get(
        "/api/repos/shop/memory/record", params={"key": files["commits"][0]["key"]}
    )
    assert commit.status_code == 200
    assert commit.json()["kind"] == "commit"
    assert commit.json()["files"] == ["shop/pricing.py"]

    for key in ("c:", "c:zz", "s:", "anything"):
        missing = client.get("/api/repos/shop/memory/record", params={"key": key})
        assert missing.status_code == 404, key


def test_history_is_local_only(client: TestClient) -> None:
    anonymous = TestClient(web_app.app, base_url="http://127.0.0.1:8000")
    answer = anonymous.get(
        "/api/repos/shop/memory/file", params={"path": "shop/pricing.py"}
    )
    assert answer.status_code == 403

    remote = TestClient(
        web_app.app,
        base_url="http://wiki.example.com",
        headers={"X-CodeNib-Session": TOKEN},
    )
    answer = remote.get(
        "/api/repos/shop/memory/file", params={"path": "shop/pricing.py"}
    )
    assert answer.status_code == 403


def test_memory_turned_off_shows_nothing(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CODENIB_MEMORY", "0")
    body = client.get(
        "/api/repos/shop/memory/file", params={"path": "shop/pricing.py"}
    ).json()
    assert body["status"] == "off"
    assert "sessions" not in body


def test_a_session_that_kept_its_folder_is_placed_by_it(tmp_path: Path) -> None:
    from types import SimpleNamespace

    main, tree = tmp_path / "shop", tmp_path / "shop-trial"
    (main / "sub").mkdir(parents=True)
    tree.mkdir()
    where = {"/claude/a": str(main.resolve()), "/claude/b": str(tree.resolve())}
    rollout = "/home/me/.codex/sessions/2026/12/05/rollout-2026-12-05T02-20-57-x.jsonl"

    in_sub = SimpleNamespace(cwd=str(main / "sub"), source=rollout)
    assert repo_memory._where_ran(in_sub, where) == str(main.resolve())
    # A sibling folder that only shares the name's start is not inside it.
    beside = SimpleNamespace(cwd=str(tmp_path / "shop-trial"), source=rollout)
    assert repo_memory._where_ran(beside, where) == str(tree.resolve())
    elsewhere = SimpleNamespace(cwd=str(tmp_path / "other"), source=rollout)
    assert repo_memory._where_ran(elsewhere, where) is None
    assert repo_memory._agent(rollout) == "Codex"
    assert repo_memory._agent("/claude/a/1234.jsonl") == "Claude Code"
    assert repo_memory._agent("/notes/decision.md") == "Transcript"


def test_blame_says_which_commit_last_changed_each_line(
    client: TestClient, shop: dict
) -> None:
    pricing = shop["repo"] / "shop" / "pricing.py"
    # An edit not committed yet is its own run.
    pricing.write_text(pricing.read_text() + "\n\nTAX = 0\n")
    answer = client.get("/api/repos/shop/blame", params={"path": "./shop/pricing.py"})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["status"] == "ready"
    by_line = {}
    for run in body["runs"]:
        for n in range(run["start"], run["end"] + 1):
            by_line[n] = body["commits"][run["sha"]]
    lines = pricing.read_text().splitlines()
    assert sorted(by_line) == list(range(1, len(lines) + 1))
    half = lines.index("        return total / 2") + 1
    assert by_line[half]["subject"] == "fix: HALF means half"
    assert by_line[1]["subject"] == "feat: prices"
    assert by_line[1]["author"] == "t" and by_line[1]["date"].startswith("20")
    assert by_line[len(lines)]["uncommitted"] is True
    # Consecutive lines of one commit are one run.
    assert len(body["runs"]) < len(lines)


def test_blame_names_the_thread_that_wrote_a_line(
    client: TestClient, shop: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    from codenib.annotations.tasks import TaskStore

    repo, tree = shop["repo"], shop["tree"]
    pricing = "shop/pricing.py"
    monkeypatch.delenv("CODENIB_HOME", raising=False)
    monkeypatch.setenv("HOME", str(shop["repo"].parent))
    tasks = TaskStore(repo)

    def blame(path: Path, **params) -> tuple[dict, list]:
        body = client.get(
            "/api/repos/shop/blame", params={"path": pricing, **params}
        ).json()
        assert body["status"] == "ready", body
        last = body["runs"][-1]["sha"]
        return body["commits"][last], body["runs"]

    # In the thread's own worktree a line not committed yet is the thread's.
    base = git(tree, "rev-parse", "HEAD").strip()
    task = tasks.create([], "change", agent="claude-code")
    tasks.update(task.id, worktree=str(tree), base=base, branch="trial")
    file = tree / pricing
    file.write_text(file.read_text() + "\nTAX = 0\n")
    line, _ = blame(file, at=str(tree))
    assert line["uncommitted"] and line["agent"] == "Claude Code"
    assert line["task"] == task.id and line["title"]

    # Merged, the same line in the checkout still leads to its thread.
    git(tree, "commit", "-qam", "tax")
    git(repo, "merge", "-q", "--no-ff", "--no-edit", "trial")
    merged = git(repo, "rev-parse", "HEAD").strip()
    tasks.update(task.id, worktree="", diff={"merged": merged})
    line, runs = blame(repo / pricing)
    assert line["subject"] == "tax" and line["task"] == task.id
    # What was there before is nobody's thread.
    body = client.get("/api/repos/shop/blame", params={"path": pricing}).json()
    assert "task" not in body["commits"][runs[0]["sha"]]

    # A commit an agent signed is that agent's, with no thread to open.
    file = repo / pricing
    file.write_text(file.read_text() + "FEE = 1\n")
    git(
        repo,
        "commit",
        "-qam",
        "fee",
        "-m",
        "Co-Authored-By: Claude <noreply@anthropic.com>",
    )
    line, _ = blame(file)
    assert line["agent"] == "Claude Code" and "task" not in line


def test_blame_refuses_paths_outside_the_repository(client: TestClient) -> None:
    assert (
        client.get("/api/repos/shop/blame", params={"path": "../x"}).status_code == 400
    )
    assert (
        client.get("/api/repos/shop/blame", params={"path": "/etc/hosts"}).status_code
        == 400
    )
    assert (
        client.get("/api/repos/shop/blame", params={"path": "nope.py"}).status_code
        == 404
    )


def test_an_untracked_file_has_no_blame(client: TestClient, shop: dict) -> None:
    (shop["repo"] / "new.py").write_text("x = 1\n")
    body = client.get("/api/repos/shop/blame", params={"path": "new.py"}).json()
    assert body["status"] == "untracked" and body["runs"] == []


def test_a_task_session_is_titled_by_the_request_not_its_context():
    from codenib.web.repo_memory import _asked

    prompt = (
        "This change builds on an earlier change, already committed.\n\n"
        "## Annotation 01ABC (change)\nAbout the repository as a whole.\n\n"
        "The change they ask for:\nName the hook loop.\nAnd test it."
    )
    assert _asked(prompt) == "Name the hook loop."
    assert _asked("Their question:\nWhy two adapters?") == "Why two adapters?"
    assert _asked("On the code a.py:3\n\nTheir message:\nRename it.") == "Rename it."
    assert _asked("Fix the flaky test") == "Fix the flaky test"
