# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Rows of the history view and the ranking made from them."""

import os
import subprocess

import pytest

from codenib.index import history
from codenib.index.history import HistoryIndex, history_words


class _Repository:
    def __init__(self, root):
        self.root, self.clock = root, 1_700_000_000
        self.git("init", "-q", "-b", "main")

    def git(self, *arguments):
        self.clock += 60
        environment = {
            **os.environ,
            "GIT_AUTHOR_DATE": f"{self.clock} +0000",
            "GIT_COMMITTER_DATE": f"{self.clock} +0000",
            "GIT_CONFIG_GLOBAL": os.devnull,
        }
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *arguments],
            cwd=self.root,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def commit(self, message, *files):
        for name in files:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{message}\n{self.clock}\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path):
    return _Repository(tmp_path)


def test_words_split_identifiers_at_case_changes():
    assert history_words("fix getUserName in HTTPServer, a 2nd try") == (
        "fix get user name in http server nd try".split()
    )


def test_files_follow_the_commit_whose_message_matches(repository):
    repository.commit("Switch the editor on explorer selection", "sidebar.go")
    repository.commit("Print the version", "main.go")
    index = HistoryIndex.read(repository.root)

    ranked = index.rank_files("explorer selection is ignored", {"sidebar.go", "x.go"})

    assert ranked == ["sidebar.go"]
    assert index.rank_files("unrelated", {"sidebar.go"}) == []
    assert index.rank_files("explorer", set()) == []


def test_a_focused_commit_outweighs_a_broad_one(repository):
    repository.commit("explorer selection", "only.go")
    repository.commit("explorer selection", *(f"many{i}.go" for i in range(8)))
    repository.commit("explorer selection", *(f"huge{i}.go" for i in range(31)))
    index = HistoryIndex.read(repository.root)
    files = {name for row in index.rows for name in row.files}

    ranked = index.rank_files("explorer", files)

    assert ranked[0] == "only.go"
    assert len(ranked) == 9  # the commit with 31 files says nothing


def test_an_update_reads_only_new_commits_and_equals_a_fresh_read(
    repository, monkeypatch
):
    repository.commit("one", "a.go")
    repository.commit("two", "b.go")
    before = HistoryIndex.read(repository.root)
    repository.git("checkout", "-q", "-b", "side", "HEAD~1")
    side = repository.commit("three", "c.go")
    repository.git("checkout", "-q", "main")
    last = repository.commit("four \x02 d", "ü d.go")
    repository.git("merge", "-q", "--no-edit", "side")
    asked = []
    read_rows = history._read_rows
    monkeypatch.setattr(
        history, "_read_rows", lambda r, c: asked.extend(c) or read_rows(r, c)
    )

    after = HistoryIndex.read(repository.root, known=before)

    assert asked == [last, side]
    assert after == HistoryIndex.read(repository.root)
    assert [row.files for row in after.rows] == [
        ("ü d.go",),
        ("c.go",),
        ("b.go",),
        ("a.go",),
    ]
    assert HistoryIndex.read(repository.root, known=after) is after


def test_a_subdirectory_has_its_own_paths_and_commits(repository):
    repository.commit("explorer selection", "pkg/target.py")
    repository.commit("version banner", "target.py")

    index = HistoryIndex.read(repository.root / "pkg")

    assert index.rank_files("explorer", {"target.py"}) == ["target.py"]
    assert index.rank_files("version banner", {"target.py"}) == []


def test_rewritten_commits_leave_the_index(repository):
    repository.commit("one", "a.go")
    repository.commit("wrong", "b.go")
    before = HistoryIndex.read(repository.root)
    repository.git("reset", "-q", "--hard", "HEAD~1")
    repository.commit("right", "c.go")

    after = HistoryIndex.read(repository.root, known=before)

    assert after == HistoryIndex.read(repository.root)
    assert "b.go" not in {name for row in after.rows for name in row.files}


def test_saved_rows_load_again_and_a_damaged_file_does_not(repository, tmp_path):
    repository.commit("one", "a.go")
    index = HistoryIndex.read(repository.root)
    path = tmp_path / "cache" / "history.json"
    index.save(path)

    assert HistoryIndex.load(path) == index
    path.write_text(path.read_text()[:-5])
    assert HistoryIndex.load(path) is None
    assert HistoryIndex.load(tmp_path / "absent.json") is None
