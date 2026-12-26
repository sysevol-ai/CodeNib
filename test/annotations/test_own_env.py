# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""The environment CodeNib makes for a project's tests, where it has none."""

import subprocess
from pathlib import Path

import pytest

from codenib.annotations import checks, own_env

PROJECT = """[project]
name = "x"

[project.optional-dependencies]
test = ["hypothesis"]

[dependency-groups]
dev = ["ruff"]
tests = ["freezegun", {include-group = "base"}]
base = ["pretend", {include-group = "tests"}]
"""


@pytest.fixture
def bare(tmp_path, monkeypatch):
    """A repository with tests, on a machine with no pytest and no uv."""

    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "test_x.py").write_text("def test_x():\n    pass\n")
    (tmp_path / "bin").mkdir()
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setenv("CODENIB_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(checks, "_has_pytest", lambda program: False)
    return worktree, tmp_path / "repo"


def _pretend(monkeypatch, why=""):
    made = []

    def make(folder, worktree, installable, plain):
        made.append(folder)
        if not why:
            python = folder / "venv" / "bin" / "python"
            python.parent.mkdir(parents=True)
            python.write_text("#!/bin/sh\n")
            python.chmod(0o755)
        return why

    monkeypatch.setattr(own_env, "_make", make)
    return made


def test_test_dependencies_are_the_ones_declared_for_tests(tmp_path):
    (tmp_path / "pyproject.toml").write_text(PROJECT)
    assert own_env.declared_test_dependencies(tmp_path) == [
        "hypothesis",
        "freezegun",
        "pretend",
    ]


def test_dev_dependencies_stand_in_where_none_are_for_tests(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "[dependency-groups]\ndev = ['freezegun']\n"
    )
    assert own_env.declared_test_dependencies(tmp_path) == ["freezegun"]


def test_it_is_made_once_outside_the_repository(bare, tmp_path, monkeypatch):
    worktree, repo = bare
    made = _pretend(monkeypatch)

    first = checks.detect(worktree, repo, tmp_path / "run")[0]
    second = checks.detect(worktree, repo, tmp_path / "run")[0]

    assert first == second and first[1:3] == ["-m", "pytest"]
    assert Path(first[0]).is_relative_to(tmp_path / "home")
    assert len(made) == 1
    # Other dependencies are another environment.
    (worktree / "pyproject.toml").write_text(PROJECT)
    checks.detect(worktree, repo, tmp_path / "run")
    assert len(made) == 2


def test_a_failure_is_told_plainly_and_not_tried_at_every_run(
    bare, tmp_path, monkeypatch
):
    worktree, repo = bare
    made = _pretend(monkeypatch, why="no network")

    for _ in range(2):
        argv = checks.detect(worktree, repo, tmp_path / "run")[0]
        assert "test-envs" not in argv[0]
    assert len(made) == 1
    said = checks._summary("pytest", "No module named pytest", 1, "/usr/bin/python3")
    assert said.startswith("not run: this repository has no Python environment")


def test_a_file_the_build_wrote_reaches_the_task_not_the_checkout(tmp_path):
    copy, worktree, repo = (tmp_path / n for n in ("copy", "wt", "repo"))
    for folder in (copy, worktree, repo):
        (folder / "src" / "x").mkdir(parents=True)
        (folder / ".gitignore").write_text("_version.py\n")
        subprocess.run(["git", "init", "-q"], cwd=folder, check=True)
    for name in ("src/x/_version.py", "src/x/tracked.py"):
        (copy / name).write_text("version = '1'\n")
    (copy / "build").mkdir()
    (copy / "build" / "_version.py").write_text("")
    kept = tmp_path / "kept"

    own_env._keep_generated(copy, worktree, kept)
    own_env._place_generated(kept, worktree, repo)
    own_env._place_generated(kept, repo, repo)

    assert (worktree / "src/x/_version.py").is_file()
    assert not (worktree / "src/x/tracked.py").exists()
    assert not (worktree / "build").exists()
    assert not (repo / "src/x/_version.py").exists()
