import subprocess

import pytest
from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.web.uncommitted import UncommittedError, changes, status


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
    (repo / "scripts" / "build_book.py").write_text("def build():\n    return 2\n# note\n")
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
    (repo / "scripts" / "build_book.py").write_text("def build():\n    return 2\n# note\n")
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


def test_a_clean_checkout_has_nothing_and_a_folder_without_git_says_so(repo, tmp_path_factory):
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
