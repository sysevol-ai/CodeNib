# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

import subprocess
from contextlib import contextmanager
from types import SimpleNamespace

from fastapi.testclient import TestClient

import codenib.web.app as web_app
from codenib.code_chunking.base import CodeChunk
from codenib.index.sparse_idx.bm25_index import BM25CodeIndexer
from codenib.web.code_search import MAX_LINE, PER_FILE, related_code, search_text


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


def test_what_codenib_keeps_in_the_project_is_no_hit(tmp_path):
    # The record of a thread names the machine it ran on, in every thread's.
    record = '{"machine": "gpu-01"}\n'
    root = _repo(tmp_path)
    (root / ".codenib" / "tasks").mkdir(parents=True)
    (root / ".codenib" / "tasks" / "01MB.json").write_text(record, encoding="utf-8")
    (root / "hosts.md").write_text("The nightly run is on gpu-01.\n", encoding="utf-8")
    plain = tmp_path / "plain"
    (plain / ".codenib").mkdir(parents=True)
    (plain / ".codenib" / "01MB.json").write_text(record, encoding="utf-8")
    (plain / "hosts.txt").write_text("gpu-01\n", encoding="utf-8")

    def files(where, **more):
        return [h["file"] for h in search_text(str(where), "gpu-01", **more)["hits"]]

    assert files(root) == ["hosts.md"]
    assert files(plain) == ["hosts.txt"]
    _git(root, "add", "-A")
    _git(
        root,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@example.invalid",
        "commit",
        "-qm",
        "two",
    )
    assert files(root, commit="HEAD") == ["hosts.md"]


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


def _chunk(file, name, line, about):
    return CodeChunk(
        content=f"def {name}():\n    # {about}\n    pass\n",
        start_line=line,
        end_line=line + 1,
        chunk_type="function",
        name=name,
        file=file,
        node_id=f"{file}:{name}",
    )


def _ranked():
    index = BM25CodeIndexer()
    index.build_index_from_chunks(
        [
            _chunk("pkg/runner.py", "stop_task", 4, "Stop a task that ran too long."),
            _chunk("pkg/runner.py", "start_task", 9, "Start it in a new worktree."),
            _chunk("test/test_runner.py", "test_stop", 2, "A task ran too long."),
            _chunk("pkg/prices.py", "discount", 0, "Half off the total."),
        ]
    )
    return index


def test_a_phrase_finds_the_function_it_is_about_before_its_tests():
    hits = related_code(_ranked(), "where is a task stopped that ran too long")

    assert hits[0] == {
        "name": "stop_task",
        "kind": "function",
        "file": "pkg/runner.py",
        "line": 5,
    }
    files = [h["file"] for h in hits]
    assert files.index("test/test_runner.py") == len(files) - 1


def test_one_word_or_no_index_ranks_nothing():
    assert related_code(_ranked(), "task") == []
    assert related_code(None, "where is a task stopped") == []


def test_the_route_gives_the_line_the_code_has_now(monkeypatch, tmp_path):
    root = _repo(tmp_path)
    (root / "pkg" / "runner.py").write_text(
        "# moved down since\n" * 20 + "def stop_task():\n    pass\n", encoding="utf-8"
    )

    class Registry:
        @contextmanager
        def pin(self, repo_id):
            yield SimpleNamespace(bm25=_ranked())

    monkeypatch.setattr(web_app.app.state, "registry", Registry(), raising=False)
    monkeypatch.setattr(web_app, "_require_local_session", lambda request: None)
    monkeypatch.setattr(web_app, "_checkout_dir", lambda repo_id: str(root))

    body = (
        TestClient(web_app.app)
        .get("/api/repos/r/related-code", params={"q": "stop a task ran too long"})
        .json()
    )

    # What the checkout no longer has is left out.
    assert ("stop_task", 21) in {(h["name"], h["line"]) for h in body["hits"]}
    assert {h["file"] for h in body["hits"]} == {"pkg/runner.py"}
