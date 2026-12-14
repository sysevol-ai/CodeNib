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


def _git_repo(root):
    import subprocess

    def git(*args):
        subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)

    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@t", "add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base")
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True
    ).stdout.strip()


def test_only_the_tests_near_a_change_are_chosen(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "loop.py").write_text("X = 1\n")
    (tmp_path / "pkg" / "other.py").write_text("Y = 1\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("# Guide\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_loop.py").write_text("from pkg.loop import X\n")
    (tests / "test_other.py").write_text("from pkg import other\n")
    (tests / "test_docs.py").write_text("FOLDER = 'docs/'\n")
    base = _git_repo(tmp_path)

    (tmp_path / "pkg" / "loop.py").write_text("X = 2\n")
    (tests / "test_new.py").write_text("def test_new():\n    pass\n")
    changed = checks.changed_files(tmp_path, base)
    assert changed == ["pkg/loop.py", "tests/test_new.py"]
    assert checks.tests_near(tmp_path, changed) == [
        "tests/test_loop.py",
        "tests/test_new.py",
    ]
    # A doc: the tests that look at its folder.
    assert checks.tests_near(tmp_path, ["docs/guide.md"]) == ["tests/test_docs.py"]
    # The test set-up or the project's configuration: every test.
    assert checks.tests_near(tmp_path, ["tests/conftest.py"]) is None
    assert checks.tests_near(tmp_path, ["pyproject.toml"]) is None
    # Nothing covers it: no tests.
    assert checks.tests_near(tmp_path, ["notes.txt"]) == []


def test_the_check_runs_the_tests_near_the_change(tmp_path, monkeypatch):
    (tmp_path / "a.py").write_text("A = 1\n")
    (tmp_path / "b.py").write_text("B = 1\n")
    (tmp_path / "test_a.py").write_text("import a\n\ndef test_a():\n    pass\n")
    (tmp_path / "test_b.py").write_text("import b\n\ndef test_b():\n    pass\n")
    base = _git_repo(tmp_path)
    (tmp_path / "a.py").write_text("A = 2\n")
    ran = {}

    def run(argv, **kwargs):
        ran["argv"] = argv

        class Done:
            returncode = 0
            stdout = "1 passed in 0.01s\n"

        return Done()

    monkeypatch.setattr(checks.subprocess, "run", run)
    monkeypatch.setattr(checks, "changed_files", lambda w, b: ["a.py"])

    found = checks.run_checks(tmp_path, tmp_path, tmp_path / "run", base=base)

    assert ran["argv"][-2:] == ["--", "test_a.py"]
    assert found["summary"] == "1 passed in 0.01s (1 of 2 test files, near the change)"

    monkeypatch.setattr(checks, "changed_files", lambda w, b: ["notes.txt"])
    quiet = checks.run_checks(tmp_path, tmp_path, tmp_path / "run", base=base)
    assert quiet["status"] == "none"


def test_the_tests_are_not_given_the_wiki_s_own_key(tmp_path, monkeypatch):
    # They are code the agent may have written, and their output is kept.
    monkeypatch.setenv("CODENIB_LOCAL_SESSION_TOKEN", "the-session-key")
    show = (
        "import os; print(os.environ.get('CODENIB_LOCAL_SESSION_TOKEN', 'not given'))"
    )
    monkeypatch.setattr(
        checks, "detect", lambda *found: ([sys.executable, "-c", show], {}, "tests")
    )

    result = checks.run_checks(tmp_path, tmp_path, tmp_path / "run")

    assert "the-session-key" not in result["output"]
    assert "not given" in result["output"]
