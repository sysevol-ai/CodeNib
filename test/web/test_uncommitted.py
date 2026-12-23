import subprocess

import pytest
from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.web.uncommitted import (
    UncommittedError,
    branch_changes,
    changes,
    default_branch,
    status,
)


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "build_book.py").write_text("def build():\n    return 1\n")
    (tmp_path / "gone.txt").write_text("bye\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "first")
    return tmp_path


def test_status_lists_edits_new_and_deleted_files_but_not_codenib(repo):
    (repo / "scripts" / "build_book.py").write_text(
        "def build():\n    return 2\n# note\n"
    )
    (repo / "gone.txt").unlink()
    (repo / "docs").mkdir()
    (repo / "docs" / "new.md").write_text("# New\n")
    (repo / ".codenib").mkdir()
    (repo / ".codenib" / "x.json").write_text("{}")
    got = status(str(repo))
    assert got["branch"] == "main"
    assert got["files"] == [
        {"path": "docs/new.md", "kind": "new"},
        {"path": "gone.txt", "kind": "deleted"},
        {"path": "scripts/build_book.py", "kind": "modified"},
    ]


def test_changes_give_hunks_for_edits_and_new_files(repo):
    (repo / "scripts" / "build_book.py").write_text(
        "def build():\n    return 2\n# note\n"
    )
    (repo / "docs").mkdir()
    (repo / "docs" / "new.md").write_text("# New\n")
    got = changes(str(repo))
    paths = [h["path"] for h in got["hunks"]]
    assert paths == ["scripts/build_book.py", "docs/new.md"]
    edit = got["hunks"][0]
    assert edit["header"].startswith("@@") and "+    return 2" in edit["lines"]
    assert (edit["added"], edit["deleted"]) == (2, 1)
    assert got["hunks"][1]["lines"] == ["+# New"]
    assert (got["added"], got["deleted"]) == (3, 1) and got["truncated"] is False


def test_a_clean_checkout_has_nothing_and_a_folder_without_git_says_so(
    repo, tmp_path_factory
):
    assert changes(str(repo))["hunks"] == [] and status(str(repo))["files"] == []
    with pytest.raises(UncommittedError):
        status(str(tmp_path_factory.mktemp("plain")))


def test_route_reads_the_served_checkout(monkeypatch, repo):
    (repo / "scripts" / "build_book.py").write_text("def build():\n    return 3\n")
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(repo))
    client = TestClient(web_app.app)
    files = client.get("/api/repos/r/uncommitted").json()["files"]
    assert files == [{"path": "scripts/build_book.py", "kind": "modified"}]
    full = client.get("/api/repos/r/uncommitted", params={"hunks": 1}).json()
    assert full["hunks"][0]["path"] == "scripts/build_book.py"


def test_branch_changes_cover_its_commits_and_uncommitted_edits(repo):
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "scripts" / "build_book.py").write_text("def build():\n    return 3\n")
    _git(repo, "commit", "-q", "-am", "Return three")
    (repo / "gone.txt").write_text("still here\n")
    (repo / "notes.md").write_text("# Notes\n")
    got = branch_changes(str(repo))
    assert got["branch"] == "feature"
    assert got["against"] == "main"
    assert got["ahead"] == 1
    assert [c["subject"] for c in got["commits"]] == ["Return three"]
    assert got["files"] == [
        {"path": "gone.txt", "kind": "modified"},
        {"path": "notes.md", "kind": "new"},
        {"path": "scripts/build_book.py", "kind": "modified"},
    ]
    assert {h["path"] for h in got["hunks"]} == {
        "gone.txt",
        "notes.md",
        "scripts/build_book.py",
    }
    # Uncommitted alone sees only the edit and the new file.
    assert [f["path"] for f in changes(str(repo))["files"]] == ["gone.txt", "notes.md"]


def test_branch_changes_on_the_default_branch_is_what_is_uncommitted(repo):
    (repo / "gone.txt").write_text("edited\n")
    got = branch_changes(str(repo))
    assert got["against"] == "main"
    assert got["ahead"] == 0 and got["commits"] == []
    assert [f["path"] for f in got["files"]] == ["gone.txt"]


def test_no_default_branch_is_said_plainly(tmp_path):
    _git(tmp_path, "init", "-q", "-b", "trunk")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "T")
    (tmp_path / "a.txt").write_text("a\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "a")
    assert default_branch(str(tmp_path)) is None
    with pytest.raises(UncommittedError, match="No default branch"):
        branch_changes(str(tmp_path))


def test_docs_reached_by_the_person_s_own_edits(monkeypatch, repo):
    from pathlib import Path

    import codenib.web.annotations as routes

    guide = {
        "id": "doc--guide",
        "title": "Guide",
        "citations": [
            {
                "file": "scripts/build_book.py",
                "start_line": 2,
                "end_line": 2,
                "type": "doc_link",
                "section": "building",
            }
        ],
    }
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(repo))
    monkeypatch.setattr(
        routes,
        "_access",
        routes.RepoAccess(
            repo=lambda repo_id: (Path(repo), "t/r"),
            page=lambda repo_id, page_id: None,
            pages=lambda repo_id: [{"id": "overview", "citations": []}],
            doc_links=lambda repo_id: [guide],
        ),
    )
    client = TestClient(web_app.app)
    url = "/api/repos/r/uncommitted/docs"
    assert client.get(url).json() == {"docs": []}

    (repo / "scripts" / "build_book.py").write_text("def build():\n    return 3\n")

    docs = client.get(url).json()["docs"]
    assert [(d["id"], d["sections"]) for d in docs] == [("doc--guide", ["building"])]


def _wrong_docs(monkeypatch, repo, **params):
    from pathlib import Path

    import codenib.web.annotations as routes

    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(repo))
    access = routes.RepoAccess(
        repo=lambda repo_id: (Path(repo), "t/r"),
        page=lambda repo_id, page_id: None,
        pages=lambda repo_id: [],
        doc_links=lambda repo_id: [],
    )
    monkeypatch.setattr(routes, "_access", access)
    client = TestClient(web_app.app)
    return client.get("/api/repos/r/uncommitted/docs", params=params).json()["docs"]


def _commit_a_program(repo):
    (repo / "scripts" / "build_book.py").write_text(
        "import argparse\n\n\ndef build(pages=1):\n    return pages\n\n\n"
        'argparse.ArgumentParser().add_argument("--draft")\n'
    )
    (repo / "README.md").write_text(
        "`build(pages=2)`\n\n```sh\npython scripts/build_book.py --draft\n```\n"
        "\n[old notes](gone.txt)\n"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "program")


@pytest.mark.parametrize("against", ["head", "branch"])
def test_docs_the_person_s_edits_made_wrong_say_where_and_why(
    monkeypatch, repo, against
):
    _commit_a_program(repo)
    if against == "branch":
        _git(repo, "checkout", "-q", "-b", "feature")
    assert _wrong_docs(monkeypatch, repo, against=against) == []

    (repo / "scripts" / "build_book.py").write_text(
        "def build(sheets=1):\n    return sheets\n"
    )
    (repo / "gone.txt").unlink()
    if against == "branch":
        _git(repo, "commit", "-q", "-am", "rename")
    before = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True
    ).stdout

    (doc,) = _wrong_docs(monkeypatch, repo, against=against)

    assert (doc["id"], doc["path"], doc["doc"]) == ("doc--readme", "README.md", True)
    assert sorted((b["line"], b["reason"]) for b in doc["broken"]) == [
        (1, "passes pages= to build(), which no longer takes it"),
        (4, "shows --draft, which is no longer an option"),
        (7, "points at gone.txt, which is gone"),
    ]
    after = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain"], capture_output=True
    ).stdout
    assert after == before


def test_a_link_that_was_broken_before_the_edits_is_not_theirs(monkeypatch, repo):
    (repo / "README.md").write_text("[never](never.txt) and [kept](gone.txt)\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "docs")
    (repo / "gone.txt").rename(repo / "moved.txt")

    (doc,) = _wrong_docs(monkeypatch, repo)

    assert [b["text"] for b in doc["broken"]] == ["gone.txt"]
