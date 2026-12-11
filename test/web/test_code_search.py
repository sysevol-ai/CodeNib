# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import subprocess

from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.web.code_search import MAX_LINE, PER_FILE, search_text


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _repo(tmp_path):
    root = tmp_path / "repo"
    (root / "pkg").mkdir(parents=True)
    _git(root, "init", "-q")
    (root / "pkg" / "sessions.py").write_text(
        "class Session:\n    def merge(self):\n        return MERGE_ALL\n",
        encoding="utf-8",
    )
    (root / ".gitignore").write_text("build/\n", encoding="utf-8")
    (root / "build").mkdir()
    (root / "build" / "out.py").write_text("session = 1\n", encoding="utf-8")
    (root / "logo.png").write_bytes(b"\x89PNG\x00\x00session\x00")
    _git(root, "add", "pkg/sessions.py", ".gitignore")
    _git(
        root,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-qm",
        "one",
    )
    # Saved but not committed: still found.
    (root / "notes.md").write_text("A note about the Session.\n", encoding="utf-8")
    return root


def test_lines_holding_the_words_are_found_in_any_case(tmp_path):
    root = _repo(tmp_path)

    found = search_text(str(root), "session")

    places = {(h["file"], h["line"]) for h in found["hits"]}
    assert places == {("pkg/sessions.py", 1), ("notes.md", 1)}
    hit = next(h for h in found["hits"] if h["file"] == "pkg/sessions.py")
    assert hit["text"] == "class Session:"
    assert hit["column"] == 6
    assert found["truncated"] is False


def test_ignored_and_binary_files_are_left_out(tmp_path):
    root = _repo(tmp_path)

    files = {h["file"] for h in search_text(str(root), "session")["hits"]}

    assert "build/out.py" not in files
    assert "logo.png" not in files


def test_words_are_taken_as_written_not_as_a_pattern(tmp_path):
    root = _repo(tmp_path)
    (root / "pkg" / "regex.py").write_text("a.b = 1\naxb = 2\n", encoding="utf-8")

    hits = search_text(str(root), "a.b")["hits"]

    assert [(h["file"], h["line"]) for h in hits] == [("pkg/regex.py", 1)]


def test_one_file_does_not_fill_the_list(tmp_path):
    root = _repo(tmp_path)
    (root / "many.txt").write_text("needle\n" * 30, encoding="utf-8")
    (root / "one.txt").write_text("needle\n", encoding="utf-8")

    found = search_text(str(root), "needle")

    counts = {}
    for hit in found["hits"]:
        counts[hit["file"]] = counts.get(hit["file"], 0) + 1
    assert counts == {"many.txt": PER_FILE, "one.txt": 1}
    assert found["truncated"] is True


def test_the_list_stops_at_its_limit(tmp_path):
    root = _repo(tmp_path)
    for n in range(8):
        (root / f"f{n}.txt").write_text("needle\n", encoding="utf-8")

    found = search_text(str(root), "needle", limit=3)

    assert len(found["hits"]) == 3
    assert found["truncated"] is True


def test_a_long_line_is_shown_around_the_words(tmp_path):
    root = _repo(tmp_path)
    (root / "long.txt").write_text(
        "x" * 1000 + "needle" + "y" * 1000 + "\n", encoding="utf-8"
    )

    hit = search_text(str(root), "needle")["hits"][0]

    assert len(hit["text"]) == MAX_LINE
    assert hit["text"][hit["column"] : hit["column"] + 6] == "needle"


def test_a_short_query_asks_nothing(tmp_path):
    root = _repo(tmp_path)

    assert search_text(str(root), " s ") == {"hits": [], "truncated": False}


def test_a_folder_outside_git_is_searched_too(tmp_path):
    (tmp_path / "plain.txt").write_text("hello needle\n", encoding="utf-8")

    hits = search_text(str(tmp_path), "needle")["hits"]

    assert [(h["file"], h["line"]) for h in hits] == [("plain.txt", 1)]


def test_the_route_searches_the_checkout(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(root))

    body = TestClient(web_app.app).get("/api/repos/r/search-text?q=merge_all").json()

    assert [(h["file"], h["line"]) for h in body["hits"]] == [("pkg/sessions.py", 3)]
