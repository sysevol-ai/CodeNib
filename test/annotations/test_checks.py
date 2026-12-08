# SPDX-FileCopyrightText: 2026 CodeNib Contributors
#
# SPDX-License-Identifier: Apache-2.0
"""A change's tests run on the person's Python, never on CodeNib.app's own."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from codenib.annotations import checks


def _python_at(folder: Path, name: str = "python3") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    program = folder / name
    program.write_text("#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o755)
    return program


def test_checkout_virtual_environment_comes_first(tmp_path, monkeypatch):
    venv = _python_at(tmp_path / "repo" / ".venv" / "bin", "python")
    monkeypatch.setenv("PATH", str(_python_at(tmp_path / "elsewhere").parent))

    assert checks._python(tmp_path / "repo") == str(venv)


def test_the_apps_own_python_is_skipped(tmp_path, monkeypatch):
    app_bin = tmp_path / "CodeNib.app" / "Contents" / "Resources" / "python" / "bin"
    bundled = _python_at(app_bin, "python3.12")
    _python_at(app_bin)
    own = _python_at(tmp_path / "usr" / "bin")
    monkeypatch.setattr(sys, "executable", str(bundled))
    monkeypatch.setenv("PATH", os.pathsep.join([str(app_bin), str(own.parent)]))

    assert checks._python(tmp_path / "repo") == str(own)


def test_outside_the_app_the_first_python_on_path_is_used(tmp_path, monkeypatch):
    first = _python_at(tmp_path / "a")
    _python_at(tmp_path / "b")
    monkeypatch.setattr(sys, "executable", str(first))
    monkeypatch.setenv(
        "PATH", os.pathsep.join([str(first.parent), str(tmp_path / "b")])
    )

    assert checks._python(tmp_path / "repo") == str(first)


def test_missing_pytest_names_the_interpreter():
    summary = checks._summary(
        "pytest", "/usr/bin/python3: No module named pytest\n", 1, "/usr/bin/python3"
    )

    assert summary.startswith(
        "pytest is not installed for this Python (/usr/bin/python3); "
        "this checkout has no .venv."
    )
    in_venv = checks._summary(
        "pytest", "No module named pytest\n", 1, "/r/.venv/bin/python"
    )
    assert in_venv == "pytest is not installed for this Python (/r/.venv/bin/python)"


def test_without_an_environment_or_pytest_uv_runs_the_tests(tmp_path, monkeypatch):
    worktree = tmp_path / "wt"
    (worktree / "tests").mkdir(parents=True)
    (worktree / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")
    (worktree / "pyproject.toml").write_text("[project]\nname = 'x'\n")
    python = _python_at(tmp_path / "bin")
    uv = _python_at(tmp_path / "bin", "uv")
    monkeypatch.setenv("PATH", str(python.parent))
    monkeypatch.setattr(checks, "_has_pytest", lambda program: False)

    argv, env, label = checks.detect(worktree, tmp_path / "repo", tmp_path / "run")

    assert label == "pytest"
    assert argv[:6] == [
        str(uv),
        "run",
        "--isolated",
        "--no-project",
        "--with",
        "pytest",
    ]
    assert argv[6:9] == ["--with-editable", ".", "python"]
    assert argv[9:11] == ["-m", "pytest"]


def test_a_python_with_pytest_runs_the_tests_itself(tmp_path, monkeypatch):
    worktree = tmp_path / "wt"
    worktree.mkdir()
    (worktree / "test_x.py").write_text("def test_x():\n    pass\n")
    python = _python_at(tmp_path / "bin")
    _python_at(tmp_path / "bin", "uv")
    monkeypatch.setenv("PATH", str(python.parent))
    monkeypatch.setattr(checks, "_has_pytest", lambda program: True)

    argv, _, _ = checks.detect(worktree, tmp_path / "repo", tmp_path / "run")

    assert argv[:3] == [str(python), "-m", "pytest"]
