# SPDX-FileCopyrightText: 2025-2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0

"""Indexing a working checkout leaves out what Git ignores."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

import codenib.repository_filters as repository_filters
from codenib.code_chunker import CodeChunker, RepoChunkingConfig
from codenib.compiler.index_builders import _selection_exclude_hints
from codenib.repository_filters import (
    default_exclude_patterns,
    git_ignored_paths,
    walk_repository_files,
)
from codenib.repository_source_selection import RepositorySourceSelection
from codenib.source_fingerprint import capture_repository_source, fingerprint_repository

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@pytest.fixture(autouse=True)
def _hermetic_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The user's global excludes would otherwise decide what is ignored here.
    empty = tmp_path / "empty.gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=CodeNib Test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "-C",
            str(repo),
            *args,
        ],
        check=True,
        capture_output=True,
    )


def _write(path: Path, text: str = "x = 1\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _repository(path: Path) -> Path:
    path.mkdir()
    _git(path, "init", "-q")
    _write(path / "pkg" / "core.py")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _walked(root: Path) -> set[str]:
    return {path.relative_to(root).as_posix() for path in walk_repository_files(root)}


def _fingerprinted(root: Path) -> set[str]:
    with capture_repository_source(root) as source:
        return {
            record.path
            for record in source.authenticated_identity_snapshot().file_records
        }


def _chunked(root: Path) -> set[str]:
    chunker = CodeChunker(
        language="python",
        repo_config=RepoChunkingConfig(languages=["python"], filter_tests=False),
    )
    return {
        path.relative_to(root.resolve()).as_posix()
        for path, _ in chunker._discover_files(root.resolve(), ["python"])
    }


def _graph_excludes(root: Path) -> list[str]:
    return _selection_exclude_hints(
        default_exclude_patterns(), RepositorySourceSelection(), str(root)
    )


def test_nested_linked_worktree_is_left_out(tmp_path: Path) -> None:
    repo = _repository(tmp_path / "repo")
    (repo / ".git" / "info" / "exclude").write_text(
        ".claude/worktrees/\n", encoding="utf-8"
    )
    _git(repo, "worktree", "add", "-q", ".claude/worktrees/side", "-b", "side")
    _write(repo / ".claude" / "worktrees" / "side" / "pkg" / "extra.py")
    _write(repo / ".claude" / "settings.py")

    assert git_ignored_paths(repo) == (".claude/worktrees",)
    expected = {"pkg/core.py", ".claude/settings.py"}
    assert _walked(repo) == expected
    assert _fingerprinted(repo) == expected
    assert _chunked(repo) == expected
    assert ".claude/worktrees/**" in _graph_excludes(repo)


def test_ignored_build_folder_is_left_out(tmp_path: Path) -> None:
    repo = _repository(tmp_path / "repo")
    _write(repo / ".gitignore", "out/\n*.generated.py\n")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-q", "-m", "ignore")
    _write(repo / "out" / "bundle" / "runtime.py")
    _write(repo / "pkg" / "schema.generated.py")
    _write(repo / "pkg" / "new.py")  # untracked, not ignored: stays

    assert git_ignored_paths(repo) == ("out", "pkg/schema.generated.py")
    expected = {".gitignore", "pkg/core.py", "pkg/new.py"}
    assert _walked(repo) == expected
    assert _fingerprinted(repo) == expected
    assert _chunked(repo) == {"pkg/core.py", "pkg/new.py"}
    excludes = _graph_excludes(repo)
    assert {"out", "out/**", "pkg/schema.generated.py"} <= set(excludes)


def test_tracked_file_inside_an_ignored_folder_stays(tmp_path: Path) -> None:
    repo = _repository(tmp_path / "repo")
    _write(repo / ".gitignore", "generated/\n")
    _write(repo / "generated" / "kept.py")
    _git(repo, "add", ".gitignore")
    _git(repo, "add", "-f", "generated/kept.py")
    _git(repo, "commit", "-q", "-m", "keep one")
    _write(repo / "generated" / "stale.py")
    _write(repo / "generated" / "cache" / "deep.py")

    ignored = git_ignored_paths(repo)
    assert ignored == ("generated/cache", "generated/stale.py")
    expected = {".gitignore", "generated/kept.py", "pkg/core.py"}
    assert _walked(repo) == expected
    assert _fingerprinted(repo) == expected
    assert _chunked(repo) == {"generated/kept.py", "pkg/core.py"}
    # The folder itself is never handed to the graph's indexers as excluded.
    assert "generated/**" not in _graph_excludes(repo)


def test_folder_outside_git_is_indexed_as_before(tmp_path: Path) -> None:
    folder = tmp_path / "plain"
    _write(folder / "pkg" / "core.py")
    _write(folder / "out" / "runtime.py")

    assert git_ignored_paths(folder) == ()
    assert _walked(folder) == {"out/runtime.py", "pkg/core.py"}
    assert _fingerprinted(folder) == {"out/runtime.py", "pkg/core.py"}
    assert _graph_excludes(folder) == default_exclude_patterns()


def test_checkout_without_ignored_paths_keeps_its_identity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repository(tmp_path / "repo")
    _write(repo / ".gitignore", "out/\n__pycache__/\n")
    _write(repo / "pkg" / "__pycache__" / "core.cpython-312.pyc", "")
    _git(repo, "add", ".gitignore")
    _git(repo, "commit", "-q", "-m", "ignore")

    # __pycache__ is ignored by Git too, but the fixed policy already drops it.
    assert git_ignored_paths(repo) == ()
    with_rule = fingerprint_repository(repo)
    hints = _graph_excludes(repo)
    monkeypatch.setattr(repository_filters, "git_ignored_paths", lambda root: ())
    monkeypatch.setattr("codenib.source_fingerprint.git_ignored_paths", lambda root: ())
    assert fingerprint_repository(repo) == with_rule
    assert hints == default_exclude_patterns()


def test_root_ignored_by_an_enclosing_repository_is_indexed(tmp_path: Path) -> None:
    repo = _repository(tmp_path / "repo")
    _write(repo / ".gitignore", "scratch/\n")
    _write(repo / "scratch" / "notes.py")

    assert git_ignored_paths(repo / "scratch") == ()
    assert _walked(repo / "scratch") == {"notes.py"}


def test_git_variables_from_a_parent_command_do_not_redirect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repository(tmp_path / "repo")
    _write(repo / ".gitignore", "out/\n")
    _write(repo / "out" / "runtime.py")
    other = _repository(tmp_path / "other")
    monkeypatch.setenv("GIT_DIR", str(other / ".git"))
    monkeypatch.setenv("GIT_WORK_TREE", str(other))

    assert git_ignored_paths(repo) == ("out",)


def test_a_failing_git_leaves_the_folder_as_before(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repository(tmp_path / "repo")
    _write(repo / ".gitignore", "out/\n")
    _write(repo / "out" / "runtime.py")
    monkeypatch.setenv("PATH", str(tmp_path / "no-git-here"))

    assert git_ignored_paths(repo) == ()
    assert "out/runtime.py" in _walked(repo)
