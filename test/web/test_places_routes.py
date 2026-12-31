# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The file routes read the worktree or branch that ``at`` names."""

import subprocess

import pytest
from fastapi.testclient import TestClient

import codenib.web.app as web_app
import codenib.web.repo_memory as repo_memory


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@t", *args],
        check=True,
        capture_output=True,
    )


BASE = "/api/repos/r"
BRANCH = "branch:parked"


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "a.py").write_text("def run():\n    return 'main'\n")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "first")
    _git(root, "checkout", "-q", "-b", "parked")
    (root / "a.py").write_text("# top\n\ndef run():\n    return 'parked'\n")
    (root / "guide.md").write_text("# Guide\n")
    (root / "dot.svg").write_text("<svg/>")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "Park it")
    _git(root, "checkout", "-q", "main")
    return root


@pytest.fixture
def tree(repo, tmp_path):
    folder = tmp_path / "tree"
    _git(repo, "worktree", "add", "-q", "-b", "feat", str(folder))
    (folder / "a.py").write_text("def run():\n    return 'feat'\n")
    (folder / "new.py").write_text("n = 1\n")
    return folder


@pytest.fixture
def client(monkeypatch, repo):
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(repo))
    monkeypatch.setattr(repo_memory, "_checkout", lambda repo_id: repo)
    monkeypatch.setattr(
        repo_memory.wiki_annotations, "_authorize", lambda request: None
    )
    return TestClient(web_app.app)


def _get(client, route, **params):
    return client.get(f"{BASE}/{route}", params=params)


def test_a_worktrees_files_are_read_and_saved_on_disk(client, repo, tree):
    at = str(tree)
    listed = _get(client, "files", at=at).json()["files"]
    assert [f["path"] for f in listed] == ["a.py", "new.py"]
    got = _get(client, "source", file="a.py", at=at).json()
    assert got["content"] == "def run():\n    return 'feat'\n"
    assert (got["start_line"], got["end_line"]) == (1, 2)
    raw = _get(client, "files/raw", path="a.py", at=at).json()["content"]
    saved = client.post(
        f"{BASE}/files/write",
        json={"path": "a.py", "expect": raw, "text": "x = 1\ny = 3\n", "at": at},
    )
    assert saved.status_code == 200, saved.text
    assert (tree / "a.py").read_text() == "x = 1\ny = 3\n"
    assert (repo / "a.py").read_text() == "def run():\n    return 'main'\n"
    marks = _get(client, "uncommitted", at=at).json()
    assert marks["branch"] == "feat"
    assert {f["path"] for f in marks["files"]} == {"a.py", "new.py"}
    assert _get(client, "uncommitted").json()["files"] == []


def test_a_branchs_files_are_read_from_git_and_not_written(client, repo):
    listed = _get(client, "files", at=BRANCH).json()["files"]
    assert [f["path"] for f in listed] == ["a.py", "dot.svg", "guide.md"]
    got = _get(client, "source", file="a.py", start=4, end=9, at=BRANCH).json()
    assert got["content"] == "    return 'parked'\n"
    assert (got["start_line"], got["end_line"]) == (4, 4)
    assert "Guide" in _get(client, "files/markdown", path="guide.md", at=BRANCH).text
    assert _get(client, "files/image", path="dot.svg", at=BRANCH).json()["data"]
    assert _get(client, "uncommitted", at=BRANCH).json()["files"] == []
    write = client.post(
        f"{BASE}/files/write",
        json={"path": "a.py", "expect": "", "text": "x", "at": BRANCH},
    )
    assert write.status_code == 400 and "make a worktree" in write.json()["detail"]
    assert (repo / "a.py").read_text() == "def run():\n    return 'main'\n"
    assert _get(client, "source", file="none.py", at=BRANCH).status_code == 404
    assert _get(client, "files/raw", path="../x", at=BRANCH).status_code == 400


def test_search_and_blame_read_the_branch(client):
    hits = _get(client, "search-text", q="parked", at=BRANCH).json()["hits"]
    assert [(h["file"], h["line"]) for h in hits] == [("a.py", 4)]
    assert _get(client, "search-text", q="parked").json()["hits"] == []
    blame = _get(client, "blame", path="a.py", at=BRANCH).json()
    assert blame["status"] == "ready"
    assert {c["subject"] for c in blame["commits"].values()} == {"first", "Park it"}


def test_a_definition_is_placed_where_the_branch_has_it(repo):
    from codenib.annotations.places import resolve

    found = [
        {"name": "run()", "file": "a.py", "line": 1},
        {"name": "gone()", "file": "none.py", "line": 3},
    ]
    assert web_app._symbols_at(resolve(repo, BRANCH), found) == [
        {"name": "run()", "file": "a.py", "line": 3}
    ]


def test_branches_are_listed(client, tree):
    found = {b["name"]: b for b in _get(client, "branches").json()["branches"]}
    assert set(found) == {"main", "parked", "feat"}
    assert found["parked"]["worktree"] == ""


@pytest.mark.parametrize("at", ["/etc", "branch:none", "branch:--all"])
def test_anywhere_else_is_not_found(client, at):
    assert _get(client, "files", at=at).status_code == 404
    assert _get(client, "source", file="passwd", at=at).status_code == 404
    assert _get(client, "files/raw", path="passwd", at=at).status_code == 404


def test_a_files_history_is_the_branchs_own(client, repo, tree, monkeypatch, tmp_path):
    import time

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-home"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-home"))
    monkeypatch.delenv("CODENIB_MEMORY", raising=False)

    def subjects(at):
        deadline = time.time() + 60
        while time.time() < deadline:
            answer = _get(client, "memory/file", path="a.py", at=at).json()
            if answer["status"] == "ready":
                return [c["subject"] for c in answer["commits"]]
            time.sleep(0.1)
        raise AssertionError(answer)

    assert subjects("") == ["first"]
    assert subjects(BRANCH) == ["Park it", "first"]
    _git(tree, "commit", "-qam", "Say feat")
    assert subjects(str(tree)) == ["Say feat", "first"]
    assert subjects("") == ["first"]
    gone = _get(client, "memory/file", path="a.py", at="branch:none")
    assert gone.status_code == 404
