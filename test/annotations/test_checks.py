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
    (worktree / "pyproject.toml").write_text(
        "[project]\nname = 'x'\n\n[build-system]\nrequires = ['setuptools']\n"
    )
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


def test_a_checkout_that_is_not_a_package_is_not_installed(tmp_path, monkeypatch):
    # As agent-infra-cookbook: several top-level folders, no build system,
    # and uv told it is not a package. Installing it failed before pytest ran.
    worktree = tmp_path / "wt"
    (worktree / "tests").mkdir(parents=True)
    (worktree / "tests" / "test_x.py").write_text("def test_x():\n    pass\n")
    (worktree / "pyproject.toml").write_text(
        "[project]\nname = 'x'\ndependencies = ['rich>=13']\n\n"
        "[tool.uv]\npackage = false\n"
    )
    _python_at(tmp_path / "bin")
    uv = _python_at(tmp_path / "bin", "uv")
    monkeypatch.setenv("PATH", str(uv.parent))
    monkeypatch.setattr(checks, "_has_pytest", lambda program: False)

    argv, env, label = checks.detect(worktree, tmp_path / "repo", tmp_path / "run")

    assert "--with-editable" not in argv
    assert argv[4:9] == ["--with", "pytest", "--with", "rich>=13", "python"]


def test_codenib_s_own_python_path_does_not_reach_the_tests(tmp_path, monkeypatch):
    # CodeNib's `scripts` package shadowed a checkout's own scripts folder.
    monkeypatch.setenv("PYTHONPATH", "/codenib/src")
    (tmp_path / "test_x.py").write_text("def test_x():\n    pass\n")

    _, extra, _ = checks.detect(tmp_path, tmp_path, tmp_path / "run")

    assert extra["PYTHONPATH"].split(os.pathsep) == [str(tmp_path)]


def test_a_test_setup_that_failed_says_why():
    output = (
        "  x Failed to build `cookbook @ file:///wt`\n"
        "      error: Multiple top-level packages discovered in a flat-layout.\n"
        "      hint: This usually indicates a problem with the package or the build\n"
        "      environment.\n"
    )

    summary = checks._summary("pytest", output, 1)

    assert summary == (
        "could not set up the tests: Multiple top-level packages discovered "
        "in a flat-layout."
    )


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


def _package(root: Path, answer: int) -> None:
    pkg = root / "src" / "calc"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text(f"def answer():\n    return {answer}\n")
    tests = root / "tests"
    tests.mkdir()
    (tests / "test_calc.py").write_text(
        "import calc\n\n\ndef test_answer():\n    assert calc.answer() == 42\n"
    )


def test_tests_import_the_change_not_the_checkouts_editable_install(tmp_path):
    import subprocess
    import sysconfig

    repo, worktree = tmp_path / "repo", tmp_path / "worktree"
    _package(repo, 42)  # the checkout passes
    _package(worktree, 41)  # the change breaks it
    subprocess.run(
        [sys.executable, "-m", "venv", "--system-site-packages", "--without-pip"]
        + [str(repo / ".venv")],
        check=True,
    )
    # An editable install of the checkout, as `pip install -e .` leaves it.
    purelib = sysconfig.get_path(
        "purelib", vars={"base": str(repo / ".venv"), "platbase": str(repo / ".venv")}
    )
    Path(purelib).mkdir(parents=True, exist_ok=True)
    (Path(purelib) / "_editable_calc.pth").write_text(str(repo / "src") + "\n")
    import pytest

    # This environment's pytest, for the checkout's (it is a venv of a venv).
    (Path(purelib) / "_pytest_here.pth").write_text(
        str(Path(pytest.__file__).parent.parent) + "\n"
    )

    result = checks.run_checks(worktree, repo, tmp_path / "run")

    assert result["status"] == "failed", result["output"]


def test_declared_heavy_tiers_are_left_out(tmp_path):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\nmarkers = [\n"
        '    "slow: calls a model",\n'
        '    "integration_serial: mutates shared repos",\n'
        '    "parsers: quick",\n]\n'
    )
    (tmp_path / "test_x.py").write_text("def test_x():\n    pass\n")

    argv, extra, _ = checks.detect(tmp_path, tmp_path, tmp_path / "run")

    last = len(argv) - 1 - argv[::-1].index("-m")
    assert argv[last + 1] == "not slow and not integration_serial"
    assert extra["PYTHONPATH"].split(os.pathsep)[0] == str(tmp_path)
